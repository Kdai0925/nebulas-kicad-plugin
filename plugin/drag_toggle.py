"""Action: turn "drag across obstacles" on or off. On starts drag_watch.py as its own process beside the PCB editor (it keeps
the KiCad connection this action was given); off stops it."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from drag_watch import STATE
from region_connect_common import notify

PLUGIN_DIR = Path(__file__).resolve().parent
TITLE = "ドラッグで飛び越え"


def running_pid() -> int | None:
    try:
        pid = int(json.loads(STATE.read_text(encoding="utf-8"))["pid"])
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError, KeyError):
        return None


def main() -> None:
    pid = running_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
        STATE.unlink(missing_ok=True)
        notify("ドラッグで飛び越えをオフにしました。", TITLE)
        return
    subprocess.Popen([sys.executable, str(PLUGIN_DIR / "drag_watch.py")], cwd=str(PLUGIN_DIR),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - every failure is reported to the user
        notify(f"切り替えられませんでした：{error}", TITLE)
