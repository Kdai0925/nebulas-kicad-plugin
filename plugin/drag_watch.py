"""Watches the open board while the user edits it, so a wire can be dragged across an obstacle with KiCad's own drag (no
button per move). KiCad tells a plugin nothing about edits, so this polls the tracks; when they have changed and settled
(the drag is over), the board before and after goes to the router (dragRepair.ts). If the new copper of a pad-to-pad wire
lies over another net's pad, hole or track, that wire is re-routed on the side it was put and the dragged copper replaced
(one undo step). Every other edit is left as it is. Started and stopped by drag_toggle.py; ends by itself when KiCad goes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from region_connect_common import apply_copper, open_board, run_router, uuid_of

STATE = Path(tempfile.gettempdir()) / f"ves-drag-watch-{os.getuid()}.json"
POLL_S = 0.4
# KiCad gone (closed, or the API off) for this long: stop.
GONE_S = 15


def toast(message: str) -> None:
    """A banner, not a dialog: the user is in the middle of editing."""
    if sys.platform == "darwin":
        script = f"display notification {json.dumps(message)} with title {json.dumps('ドラッグで飛び越え')}"
        subprocess.run(["osascript", "-e", script], check=False, capture_output=True)


def signature(board) -> tuple:
    return tuple(sorted((uuid_of(t), t.start.x, t.start.y, t.end.x, t.end.y, t.layer, t.width) for t in board.get_tracks()))


def main() -> None:
    STATE.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    board = open_board()
    stable_text, stable = board.get_as_string(), signature(board)
    toast("オンにしました。KiCad のドラッグを「衝突を強調表示」にして、線を障害物の向こうへドラッグしてください。")
    last_seen, seen_at, lost_at = stable, time.monotonic(), None
    while True:
        time.sleep(POLL_S)
        try:
            current = signature(board)
            lost_at = None
        except Exception:  # noqa: BLE001 - busy while dragging, or KiCad gone
            try:
                board = open_board()
            except Exception:  # noqa: BLE001
                lost_at = lost_at or time.monotonic()
                if time.monotonic() - lost_at > GONE_S:
                    return
            continue
        if current != last_seen:
            last_seen, seen_at = current, time.monotonic()
            continue
        # Changed from the last settled board, and unchanged for two polls: the edit is finished.
        if current == stable or time.monotonic() - seen_at < 2 * POLL_S:
            continue
        after_text = board.get_as_string()
        try:
            result = run_router({"mode": "drag-repair", "beforeText": stable_text, "afterText": after_text})
        except Exception as error:  # noqa: BLE001 - keep watching
            toast(f"配線し直せませんでした：{error}")
            result = {"repaired": False}
        if result.get("repaired"):
            gone = set(result["removeUuids"])
            old = [t for t in board.get_tracks() if uuid_of(t) in gone]
            apply_copper(board, result["result"], "ドラッグで飛び越え", remove=old)
            toast(result.get("message", "配線し直しました。"))
        elif result.get("ok") is False:
            toast(result.get("message", ""))
        stable_text, stable = board.get_as_string(), signature(board)
        last_seen, seen_at = stable, time.monotonic()


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            if json.loads(STATE.read_text(encoding="utf-8")).get("pid") == os.getpid():
                STATE.unlink()
        except (OSError, ValueError):
            pass
