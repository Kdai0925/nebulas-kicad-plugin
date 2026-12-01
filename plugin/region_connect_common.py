"""Shared parts of the region connect actions: KiCad selection, the remembered first group, the Node router and
writing its copper back as one KiCad undo step."""

from __future__ import annotations

import contextlib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator

from kipy import KiCad
from kipy.board import BoardLayer
from kipy.board_types import FootprintInstance, Net, Pad, Track, Via, Zone, ZoneConnectionStyle
from kipy.geometry import PolygonWithHoles, PolyLine, PolyLineNode, Vector2

PLUGIN_DIR = Path(__file__).resolve().parent
ROUTER = PLUGIN_DIR / "dist" / "region-connect.mjs"
LOG = Path(tempfile.gettempdir()) / "ves-region-connect.log"
# Whole-board routing may take minutes: the router aims at 8 minutes, but a large board can overrun while a mesh is built.
ROUTER_TIMEOUT_S = 900


def uuid_of(item: Any) -> str:
    return str(item.id.value).lower()


def open_board() -> Any:
    kicad = KiCad()
    # Check the actual IPC peer before any board is read or changed.
    # kipy writes the version as "10.0.5 (10.0.5-…full build…)": the leading number decides.
    if not re.match(r"10\.\d+\.\d+(?![\d.])", str(kicad.get_version()).strip()):
        raise RuntimeError("このプラグインには KiCad 10 が必要です。")
    return kicad.get_board()


def selected_items(board: Any) -> list[dict[str, str]]:
    """Selected pads, and footprints (each stands for all its pads)."""
    items = []
    for item in board.get_selection():
        if isinstance(item, Pad):
            items.append({"kind": "pad", "uuid": uuid_of(item)})
        elif isinstance(item, FootprintInstance):
            items.append({"kind": "footprint", "uuid": uuid_of(item)})
    return items


@contextlib.contextmanager
def progress(title: str, message: str) -> Iterator[None]:
    """Show activity in a separate process so blocking IPC/router calls cannot freeze the animation."""
    window = None
    try:
        # KiCad's plugin virtualenv does not necessarily contain wxPython. Cocoa is built into macOS.
        command = (["/usr/bin/osascript", "-l", "JavaScript", str(PLUGIN_DIR / "progress_window_macos.js")]
                   if sys.platform == "darwin" else [sys.executable, str(PLUGIN_DIR / "progress_window.py")])
        with LOG.open("a", encoding="utf-8") as log:
            window = subprocess.Popen([*command, title, message, str(os.getpid())],
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log)
    except OSError:
        pass
    try:
        yield
    finally:
        if window is not None and window.poll() is None:
            window.terminate()
            try:
                window.wait(timeout=2)
            except subprocess.TimeoutExpired:
                window.kill()
                window.wait()


def notify(message: str, title: str = "範囲で囲って接続") -> None:
    """Shows the result where the user looks; KiCad does not show a plugin's output."""
    with LOG.open("a", encoding="utf-8") as log:
        log.write(message + "\n")
    if sys.platform == "darwin":
        script = f"display dialog {json.dumps(message)} with title {json.dumps(title)} buttons {{\"OK\"}} default button 1"
        subprocess.run(["osascript", "-e", script], check=False, capture_output=True)
        return
    try:
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        messagebox.showinfo(title, message)
        root.destroy()
    except Exception:  # noqa: BLE001 - no GUI toolkit: the log file still has the message
        pass


def find_node() -> str:
    """Node from VES_NODE, PATH, or the usual install places (KiCad starts plugins with a short PATH)."""
    candidates = [os.environ.get("VES_NODE", ""), shutil.which("node") or "",
                  "/opt/homebrew/bin/node", "/usr/local/bin/node", "/usr/bin/node",
                  *sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/node")), reverse=True)]
    for candidate in candidates:
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    raise RuntimeError("Node.js が見つかりません。インストールするか、環境変数 VES_NODE に node のパスを設定してください。")


def run_router(request: dict[str, Any], env: dict[str, str] | None = None,
               timeout: float = ROUTER_TIMEOUT_S) -> dict[str, Any]:
    if not ROUTER.exists():
        raise RuntimeError(f"配線プログラムがありません（{ROUTER}）。リポジトリを取得し直して、もう一度インストールしてください。")
    completed = subprocess.run([find_node(), str(ROUTER)], input=json.dumps(request), capture_output=True,
                               text=True, timeout=timeout, check=False,
                               env={**os.environ, **env} if env else None)
    if completed.returncode != 0 or not completed.stdout:
        raise RuntimeError(f"配線プログラムが失敗しました：{completed.stderr.strip()[-500:]}")
    return json.loads(completed.stdout)


def layer_value(name: str) -> int:
    return getattr(BoardLayer, f"BL_{name.replace('.', '_')}")


def changed_footprints(board: Any, nets: dict[str, Any], changes: list[dict[str, Any]]) -> list[Any]:
    """Footprints with the pad nets the pin plan changed (every pad of that number), ready for update_items."""
    by_reference = {str(fp.reference_field.text.value): fp for fp in board.get_footprints()}
    touched: dict[str, Any] = {}
    for change in changes:
        footprint = by_reference.get(change["reference"])
        if footprint is None:
            raise ValueError(f"{change['reference']} が基板にありません")
        name = change.get("netName") or ""
        net = nets.get(name) if name else Net()
        if net is None:
            raise ValueError(f"ネット {name} が基板にありません")
        for pad in footprint.definition.pads:
            if str(pad.number) == change["padNumber"]:
                pad.net = net
        touched[change["reference"]] = footprint
    return list(touched.values())


def new_zone(value: dict[str, Any], net: Any) -> Any:
    """A pour the router's plan made, set as the app exports its planes: its clearance and width, pads connected solid."""
    outline = PolyLine()
    for point in value["points"]:
        outline.append(PolyLineNode.from_xy(point["xNm"], point["yNm"]))
    outline.closed = True
    polygon = PolygonWithHoles()
    polygon.outline = outline
    zone = Zone()
    zone.net = net
    zone.layers = [layer_value(layer) for layer in value["layers"]]
    zone.outline = polygon
    zone.clearance = value["clearanceNm"]
    zone.min_thickness = value["minThicknessNm"]
    zone.connection.zone_connection = ZoneConnectionStyle.ZCS_FULL
    return zone


def apply_copper(board: Any, result: dict[str, Any], undo_label: str = "範囲で囲って接続", remove: list[Any] | None = None) -> list[Any]:
    """Adds the router's tracks (one KiCad segment per leg), vias and planes (then filled), with any pad net changes of the pin plan, as one undo
    step (with the items in remove taken out in the same step); returns the new items."""
    nets = {str(item.name): item for item in board.get_nets()}
    footprints = changed_footprints(board, nets, result.get("padNetChanges", []))
    items: list[Any] = []
    for value in result.get("tracks", []):
        points = value["points"]
        for start, end in zip(points, points[1:]):
            track = Track()
            track.net = nets[value["netName"]]
            track.layer = layer_value(value["layer"])
            track.width = value["widthNm"]
            track.start = Vector2.from_xy(start["xNm"], start["yNm"])
            track.end = Vector2.from_xy(end["xNm"], end["yNm"])
            items.append(track)
    for value in result.get("vias", []):
        via = Via()
        via.net = nets[value["netName"]]
        via.position = Vector2.from_xy(value["xNm"], value["yNm"])
        via.diameter = value["diameterNm"]
        via.drill_diameter = value["drillNm"]
        items.append(via)
    zones = result.get("zones") or []
    items.extend(new_zone(value, nets[value["netName"]]) for value in zones)
    if not items and not footprints:
        return []
    commit = board.begin_commit()
    try:
        if remove:
            board.remove_items(remove)
        if footprints:
            board.update_items(footprints)
        created = board.create_items(items) if items else []
        board.push_commit(commit, undo_label)
    except BaseException:
        board.drop_commit(commit)
        raise
    if zones:
        try:
            board.refill_zones(block=True, max_poll_seconds=60.0)
        except Exception as error:  # noqa: BLE001 - the copper is in KiCad already; only the fill is missing
            result["message"] = f"{result.get('message', '')}\nベタを塗れませんでした（{error}）。KiCadで B キーを押して塗ってください。"
    return list(created)
