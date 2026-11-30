"""Nonmodal selection guide for Windows/Linux using Python's standard Tk toolkit."""

import json
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk


def main() -> None:
    state_path = Path(sys.argv[1])
    root = tk.Tk()
    root.title("部品間を束で接続")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=20)
    panel.pack(fill="both", expand=True)
    labels = {}
    for key in ("heading", "instructions", "summary", "message"):
        labels[key] = ttk.Label(panel, wraplength=500, justify="left")
        labels[key].pack(anchor="w", pady=(0, 12))
    row = ttk.Frame(panel)
    row.pack(fill="x")
    state = None

    def emit(command: str) -> None:
        # Await an acknowledged state revision before allowing another Next click.
        next_button.state(["disabled"])
        back_button.state(["disabled"])
        print(json.dumps({"command": command, "phase": state["phase"]}), flush=True)
        if command == "cancel":
            root.destroy()

    ttk.Button(row, text="キャンセル", command=lambda: emit("cancel")).pack(side="left")
    next_button = ttk.Button(row, command=lambda: emit("next"))
    next_button.pack(side="right")
    back_button = ttk.Button(row, text="戻る", command=lambda: emit("back"))
    back_button.pack(side="right", padx=8)
    root.protocol("WM_DELETE_WINDOW", lambda: emit("cancel"))

    def refresh() -> None:
        nonlocal state
        # The parent owns this private directory; its removal also cleans up an orphan window.
        try:
            updated = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            root.destroy()
            return
        if state is None or updated["revision"] != state["revision"]:
            state = updated
            for key, label in labels.items():
                label.configure(text=state[key])
            next_button.configure(text=state["nextTitle"])
            next_button.state(["!disabled"])
            back_button.state(["!disabled"] if state["canBack"] else ["disabled"])
        root.after(100, refresh)

    refresh()
    root.mainloop()


if __name__ == "__main__":
    main()
