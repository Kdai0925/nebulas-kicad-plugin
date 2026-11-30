"""Action 5: the AI assistant. Opens the native chat window (assistant_window.py) once; it runs as its own process beside
the PCB editor and keeps the KiCad connection this action was given. Pressing again brings the open window to the front."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from region_connect_common import notify

PLUGIN_DIR = Path(__file__).resolve().parent
STATE = Path(tempfile.gettempdir()) / f"ves-assistant-{os.getuid()}.json"
TITLE = "AIアシスタント"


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
        if sys.platform == "darwin":
            script = f'tell application "System Events" to set frontmost of (first process whose unix id is {pid}) to true'
            subprocess.run(["osascript", "-e", script], check=False, capture_output=True)
        return
    STATE.unlink(missing_ok=True)
    # A detached child: it outlives this action and inherits the KiCad API socket and token from the environment.
    subprocess.Popen([sys.executable, str(PLUGIN_DIR / "assistant_window.py")], cwd=str(PLUGIN_DIR),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - every failure is reported to the user
        notify(f"アシスタントを開けませんでした：{error}", TITLE)
