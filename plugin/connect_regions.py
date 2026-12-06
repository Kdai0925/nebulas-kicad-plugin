"""One toolbar action: select the source, select the destination, then route their shared nets as a bundle."""

from __future__ import annotations

import json
import contextlib
import hashlib
import os
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from region_connect_common import LOG, PLUGIN_DIR, apply_copper, notify, open_board, progress, run_router, selected_items

TITLE = "部品間を束で接続"


def effective_net_rules(board: Any) -> dict[str, dict[str, int]]:
    """Read actual KiCad rules over IPC; do not infer narrow tracks from package geometry."""
    if not hasattr(board, "get_netclass_for_nets"):
        return {}
    classes = board.get_netclass_for_nets(board.get_nets())
    fields = {"trackWidthNm": "track_width", "clearanceNm": "clearance",
              "viaDiameterNm": "via_diameter", "viaDrillNm": "via_drill"}
    result = {}
    for name, netclass in classes.items():
        if not name:
            continue
        values = {}
        for field, attribute in fields.items():
            value = getattr(netclass, attribute, None)
            if value is not None:
                if type(value) is not int or not 0 < value <= 1_000_000_000:
                    raise ValueError(f"KiCadのネット {name} の配線寸法が不正です。")
                values[field] = value
        if values:
            result[name] = values
    return result


def kicad_board_rules(board: Any) -> dict[str, int]:
    """The project's board-wide limits (Board Setup → Constraints). KiCad keeps them in the .kicad_pro next to the board,
    not in the board itself; the saved project is read, so an unsaved change in Board Setup is not seen."""
    try:
        project = board.get_project()
        path = Path(str(project.path)) / f"{project.name or Path(str(board.name)).stem}.kicad_pro"
        rules = json.loads(path.read_text(encoding="utf-8"))["board"]["design_settings"]["rules"]
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return {}
    fields = {"edgeClearanceNm": "min_copper_edge_clearance", "minTrackWidthNm": "min_track_width",
              "minClearanceNm": "min_clearance", "holeClearanceNm": "min_hole_clearance"}
    result = {}
    for field, key in fields.items():
        value = rules.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1000:
            result[field] = round(value * 1_000_000)
    return result


def kicad_rules(board: Any) -> dict[str, Any]:
    """Both rule sources for a routing request: net classes per net (over IPC) and the project's board-wide limits."""
    request: dict[str, Any] = {}
    net_rules = effective_net_rules(board)
    if net_rules:
        request["netRules"] = net_rules
    # The hole clearance is for staged placement only; the router's board rules take the other three limits.
    board_rules = {k: v for k, v in kicad_board_rules(board).items() if k != "holeClearanceNm"}
    if board_rules:
        request["boardRules"] = board_rules
    return request


def board_identity(board: Any) -> tuple[str, str]:
    # A board's basename alone is ambiguous when multiple projects contain board.kicad_pcb.
    return str(board.get_project().path), str(board.name)


class SelectionWorkflow:
    def __init__(self, board: Any) -> None:
        self.identity = board_identity(board)
        self.phase = "source"
        self.first: list[dict[str, str]] = []
        self.second: list[dict[str, str]] = []
        self.message = ""
        self.revision = 0

    def state(self) -> dict[str, Any]:
        source = self.phase == "source"
        return {
            "revision": self.revision,
            "phase": self.phase,
            "heading": "1 / 2　出発側を選択" if source else "2 / 2　到着側を選択",
            "instructions": "KiCadで出発の部品またはパッドを選択し、\n「出発を確定」を押してください。" if source else
                            "KiCadで到着の部品またはパッドを選択し、\n「束で配線」を押してください。",
            "summary": "複数の部品・パッドを範囲選択できます。" if source else
                       f"出発側：{len(self.first)} 個を記憶しました。到着側と共通するネットを接続します。",
            "message": self.message,
            "nextTitle": "出発を確定" if source else "束で配線",
            "canBack": not source,
        }

    def handle(self, command: dict[str, str], board: Any) -> bool:
        """Return true only after both selections have been explicitly confirmed."""
        if board_identity(board) != self.identity:
            raise RuntimeError("選択中に基板が切り替わりました。対象の基板で実行し直してください。")
        # Ignore double clicks still queued from the previous phase.
        if command.get("phase") != self.phase:
            return False
        self.revision += 1
        self.message = ""
        if command.get("command") == "back":
            self.phase, self.first, self.second = "source", [], []
            board.clear_selection()
            return False
        if command.get("command") != "next":
            return False
        items = selected_items(board)
        if not items:
            self.message = "部品またはパッドが選択されていません。KiCadで選択してください。"
            return False
        if self.phase == "source":
            self.first = items
            board.clear_selection()
            self.phase = "destination"
            return False
        # Selecting a remembered item again must not count it as a destination.
        first_ids = {item["uuid"] for item in self.first}
        self.second = [item for item in items if item["uuid"] not in first_ids]
        if not self.second:
            self.message = "出発側とは別の部品またはパッドを選択してください。"
            return False
        return True


def write_state(path: Path, state: dict[str, Any]) -> None:
    # The UI reads a complete JSON snapshot; a partially written state never reaches the window.
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def stop_window(window: subprocess.Popen) -> None:
    if window.poll() is None:
        window.terminate()
        try:
            window.wait(timeout=2)
        except subprocess.TimeoutExpired:
            window.kill()
            window.wait()
    if window.stdout:
        window.stdout.close()


def selection_command(state_file: Path, gui_env: dict[str, str]) -> list[str]:
    # KiCad's actual Python runtime includes wxPython on macOS. Use its native event loop,
    # rather than a background JXA applet whose activation differs from ordinary GUI apps.
    helper = "selection_window_wx.py" if sys.platform == "darwin" else "selection_window.py"
    return [sys.executable, str(PLUGIN_DIR / helper), str(state_file), str(os.getpid())]


@contextlib.contextmanager
def selection_lock(identity: tuple[str, str]):
    # Advisory locks are released by the OS even if the controller crashes. The private directory
    # keeps another local user from replacing lock files with links to unrelated files.
    user = str(os.getuid()) if hasattr(os, "getuid") else "user"
    directory = Path(tempfile.gettempdir()) / f"ves-selection-locks-{user}"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or (hasattr(os, "getuid") and directory.stat().st_uid != os.getuid()):
        raise RuntimeError("選択ガイドの作業ディレクトリを使用できません。")
    key = hashlib.sha256(json.dumps(identity).encode("utf-8")).hexdigest()
    with (directory / f"{key}.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.write(b"0")
                lock.flush()
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("この基板の選択ガイドは既に開いています。既存の画面を使用してください。") from error
        yield


def select_endpoints(board: Any) -> SelectionWorkflow | None:
    with selection_lock(board_identity(board)):
        return _select_endpoints(board)


def _select_endpoints(board: Any) -> SelectionWorkflow | None:
    workflow = SelectionWorkflow(board)
    # No persistent remembered-selection file: cancel, crashes and a new invocation start afresh.
    with tempfile.TemporaryDirectory(prefix="ves-connect-selection-") as folder:
        state_file = Path(folder) / "state.json"
        write_state(state_file, workflow.state())
        with LOG.open("a", encoding="utf-8") as log:
            # The display helper needs no IPC authority or OpenAI credential; keep those in the controller.
            gui_env = {key: value for key, value in os.environ.items()
                       if key not in {"KICAD_API_SOCKET", "KICAD_API_TOKEN", "OPENAI_API_KEY"}}
            window = subprocess.Popen(selection_command(state_file, gui_env),
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
                                      text=True, encoding="utf-8", env=gui_env)
        events = queue.Queue()

        def read_events() -> None:
            try:
                while True:
                    line = window.stdout.readline(1024)
                    events.put(line)
                    if not line:
                        return
            except (OSError, ValueError):
                events.put("")

        reader = threading.Thread(target=read_events, daemon=True)
        reader.start()
        try:
            while True:
                try:
                    line = events.get(timeout=1)
                except queue.Empty:
                    # KiCad may close while the user is choosing a component. Detect a lost IPC
                    # session instead of leaving an orphaned, apparently usable guide forever.
                    current = open_board()
                    if board_identity(current) != workflow.identity:
                        raise RuntimeError("対象の基板が切り替わりました。実行し直してください。")
                    continue
                if not line:
                    raise RuntimeError(f"選択ウィンドウが終了しました。詳細：{LOG}")
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise RuntimeError("選択ウィンドウから不正な応答を受信しました。")
                if event.get("command") == "cancel":
                    return None
                if workflow.handle(event, open_board()):
                    return workflow
                write_state(state_file, workflow.state())
        finally:
            stop_window(window)
            reader.join(timeout=2)


def route_selection(workflow: SelectionWorkflow) -> dict[str, Any]:
    with progress(TITLE, "選んだ部品の間を束で配線しています…"):
        board = open_board()
        if board_identity(board) != workflow.identity:
            raise RuntimeError("対象の基板が切り替わりました。実行し直してください。")
        snapshot = board.get_as_string()
        request = {"mode": "region-connect", "boardText": snapshot,
                   "first": workflow.first, "second": workflow.second}
        request.update(kicad_rules(board))
        if os.environ.get("VES_MARGIN_MM"):
            request["marginMm"] = float(os.environ["VES_MARGIN_MM"])
        result = run_router(request)
        # The nonmodal selection/progress windows leave KiCad editable. Never apply an obsolete result.
        if result.get("ok") and board.get_as_string() != snapshot:
            raise RuntimeError("配線中に基板が変更されました。現在の基板で実行し直してください。")
        if result.get("ok"):
            created = apply_copper(board, result, TITLE)
            if created:
                board.clear_selection()
                board.add_to_selection(created)
        return result


def main() -> None:
    workflow = select_endpoints(open_board())
    if workflow is not None:
        result = route_selection(workflow)
        notify(result.get("message", "配線結果がありません。"), TITLE)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # Every failure is reported without leaving a remembered source behind.
        notify(f"配線できませんでした：{error}", TITLE)
