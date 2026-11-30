"""A small "working" window shown while a plugin action runs (KiCad shows nothing while a plugin works): a moving bar and
the seconds passed. Started as its own process by region_connect_common.progress(); it closes when the action ends, and by
itself if the action's process is gone.

Usage: progress_window.py <title> <message> <action pid>"""

from __future__ import annotations

import os
import sys
import time

import wx


class ProgressFrame(wx.Frame):
    def __init__(self, title: str, message: str, owner: int) -> None:
        super().__init__(None, title=title, style=wx.CAPTION | wx.STAY_ON_TOP | wx.FRAME_TOOL_WINDOW)
        self.owner, self.started, self.message = owner, time.monotonic(), message
        panel = wx.Panel(self)
        self.label = wx.StaticText(panel, label=message)
        self.gauge = wx.Gauge(panel, range=100, size=(320, -1), style=wx.GA_HORIZONTAL | wx.GA_SMOOTH)
        self.elapsed = wx.StaticText(panel, label="0 秒")
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(self.label, 0, wx.ALL, 12)
        sizer.Add(self.gauge, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 12)
        sizer.Add(self.elapsed, 0, wx.ALL, 12)
        panel.SetSizer(sizer)
        sizer.Fit(self)
        self.Centre()
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.tick, self.timer)
        self.timer.Start(100)

    def tick(self, _event: wx.TimerEvent) -> None:
        try:
            os.kill(self.owner, 0)
        except OSError:  # the action ended without closing this window (crash, kill)
            self.timer.Stop()
            self.Destroy()
            return
        self.gauge.Pulse()
        self.elapsed.SetLabel(f"{int(time.monotonic() - self.started)} 秒")


def main() -> None:
    title, message, owner = sys.argv[1], sys.argv[2], int(sys.argv[3])
    app = wx.App(False)
    frame = ProgressFrame(title, message, owner)
    frame.Show()
    frame.Raise()
    app.MainLoop()


if __name__ == "__main__":
    main()
