"""Interactive macOS guide using the same wxPython runtime as KiCad itself."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import wx


class SelectionFrame(wx.Frame):
    def __init__(self, state_path: Path, owner: int) -> None:
        # Keep the guide visible when the user selects components in KiCad. The ordinary
        # modeless Frame still lets KiCad receive input; repeatedly raising it would steal focus.
        style = (wx.DEFAULT_FRAME_STYLE & ~wx.MAXIMIZE_BOX & ~wx.RESIZE_BORDER) | wx.STAY_ON_TOP
        super().__init__(None, title="部品間を束で接続", style=style)
        self.state_path, self.owner = state_path, owner
        self.state = None
        self.finished = False
        panel = wx.Panel(self)
        box = wx.BoxSizer(wx.VERTICAL)
        self.labels = {}
        for key in ("heading", "instructions", "summary", "message"):
            label = wx.StaticText(panel, label=" ", size=(520, -1))
            self.labels[key] = label
            box.Add(label, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 16)
        self.labels["heading"].SetFont(self.GetFont().Larger().Bold())
        self.labels["message"].SetForegroundColour(wx.Colour(180, 35, 35))
        self.cancel = wx.Button(panel, label="キャンセル")
        self.back = wx.Button(panel, label="戻る")
        self.next = wx.Button(panel, label="出発を確定")
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.cancel)
        row.AddStretchSpacer()
        row.Add(self.back, 0, wx.RIGHT, 8)
        row.Add(self.next)
        box.Add(row, 0, wx.ALL | wx.EXPAND, 16)
        panel.SetSizer(box)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizerAndFit(outer)
        self.SetMinSize((560, 300))
        self.SetSize((560, 300))
        self.cancel.Bind(wx.EVT_BUTTON, lambda _event: self.emit("cancel"))
        self.back.Bind(wx.EVT_BUTTON, lambda _event: self.emit("back"))
        self.next.Bind(wx.EVT_BUTTON, lambda _event: self.emit("next"))
        self.Bind(wx.EVT_CLOSE, lambda _event: self.emit("cancel"))
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.refresh, self.timer)
        self.refresh()
        if not self.finished:
            self.timer.Start(100)
        self.Centre()

    def emit(self, command: str) -> None:
        if self.finished or self.state is None:
            return
        if command != "cancel" and not self.next.IsEnabled():
            return
        self.next.Disable()
        self.back.Disable()
        # Flush each event before waiting for the controller's acknowledgement.
        print(json.dumps({"command": command, "phase": self.state["phase"]}), flush=True)
        if command == "cancel":
            self.finished = True
            self.timer.Stop()
            self.Destroy()

    def refresh(self, _event=None) -> None:
        # A dead controller must not leave a window that still looks usable.
        if os.getppid() != self.owner or not self.state_path.exists():
            self.finished = True
            self.timer.Stop()
            self.Destroy()
            return
        updated = json.loads(self.state_path.read_text(encoding="utf-8"))
        if self.state is not None and updated["revision"] == self.state["revision"]:
            return
        self.state = updated
        for key, label in self.labels.items():
            label.SetLabel(updated[key])
            label.Wrap(520)
        self.next.SetLabel(updated["nextTitle"])
        self.next.Enable()
        self.back.Enable(updated["canBack"])
        self.Layout()


def main() -> None:
    app = wx.App(False)
    app.SetAppName("VES Selection Guide")
    frame = SelectionFrame(Path(sys.argv[1]), int(sys.argv[2]))
    if frame.finished:
        return
    frame.Show()
    frame.Raise()
    app.MainLoop()


if __name__ == "__main__":
    main()
