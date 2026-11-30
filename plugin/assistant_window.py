"""The AI assistant's chat window: a native wxPython window (the toolkit KiCad itself is built with, shipped with KiCad's
Python) that floats beside the PCB editor. The model is called off the UI thread, so the window stays responsive while it
routes; the conversation lives only in this window."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import wx

from assistant_core import CONFIG, api_settings, chat

STATE = Path(tempfile.gettempdir()) / f"ves-assistant-{os.getuid()}.json"
TOOL_NAMES = {"get_board_summary": "基板を読む", "connect_regions": "部品間を配線する", "route_board": "全体を自動配線",
              "optimize_pins": "ピンを最適化", "diagnose_board": "視覚診断", "move_part": "部品を動かす", "remove_routing": "配線を消す", "reroute_nets": "引き直す",
              "route_path": "経路を指定して引く", "set_track_width": "線幅を変える", "add_via": "ビアを打つ", "apply_candidate": "候補を実行", "run_drc": "DRC", "explain_unrouted": "試しに配線して理由を調べる",
              "probe_passage": "通れる本数を調べる", "list_zones": "ベタの一覧", "add_zone": "ベタを置く", "remove_zones": "ベタを消す",
              "refill_zones": "ベタを塗り直す", "list_tracks": "線の一覧", "remove_tracks": "線を1本ずつ消す", "measure_board": "数値を測る",
              "save_snapshot": "状態を保存", "compare_snapshots": "状態を比べる", "restore_snapshot": "状態に戻す"}


class ChatFrame(wx.Frame):
    def __init__(self) -> None:
        super().__init__(None, title="配線アシスタント", size=(460, 640))
        self.history: list[dict[str, str]] = []
        panel = wx.Panel(self)
        hint = wx.StaticText(panel, label="開いている基板について質問したり、「U1とJ3を配線して」のように頼めます。\n"
                                          "操作は KiCad で ⌘Z で元に戻せます。")
        hint.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))
        self.log = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2 | wx.TE_WORDWRAP)
        self.input = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_PROCESS_ENTER, size=(-1, 64))
        self.input.SetHint("依頼や質問を入力（Enter で送信、Shift+Enter で改行）")
        self.send = wx.Button(panel, label="送信")
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.input, 1, wx.EXPAND | wx.RIGHT, 8)
        row.Add(self.send, 0, wx.EXPAND)
        box = wx.BoxSizer(wx.VERTICAL)
        box.Add(hint, 0, wx.ALL, 10)
        box.Add(self.log, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        box.Add(row, 0, wx.EXPAND | wx.ALL, 10)
        panel.SetSizer(box)
        self.send.Bind(wx.EVT_BUTTON, lambda _: self.submit())
        self.input.Bind(wx.EVT_KEY_DOWN, self.on_key)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        if not api_settings()[0]:
            self.write("お知らせ", f"APIキーがありません。環境変数 OPENAI_API_KEY か {CONFIG} の \"openai_api_key\" に設定してから、もう一度開いてください。")
        self.input.SetFocus()

    def write(self, who: str, text: str, muted: bool = False) -> None:
        start = self.log.GetLastPosition()
        self.log.AppendText(f"{who}\n{text}\n\n")
        if muted:
            self.log.SetStyle(start, self.log.GetLastPosition(), wx.TextAttr(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT)))
        self.log.ShowPosition(self.log.GetLastPosition())

    def on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ShiftDown():
            self.submit()
        else:
            event.Skip()

    def submit(self) -> None:
        text = self.input.GetValue().strip()
        if not text or not self.send.IsEnabled():
            return
        self.input.SetValue("")
        self.send.Disable()
        self.write("あなた", text)
        self.history.append({"role": "user", "content": text})
        self.write("…", "考えています（配線を伴う場合は数十秒かかります）", muted=True)
        history = list(self.history)
        threading.Thread(target=self.ask, args=(history,), daemon=True).start()

    def ask(self, history: list[dict[str, str]]) -> None:
        try:
            result: dict[str, Any] = chat(history)
        except Exception as error:  # noqa: BLE001 - shown in the window
            result = {"reply": f"エラー：{error}", "actions": []}
        wx.CallAfter(self.answered, result)

    def answered(self, result: dict[str, Any]) -> None:
        for action in result.get("actions", []):
            name = TOOL_NAMES.get(action.get("tool"), action.get("tool"))
            self.write("▶", f"{name}{'：' + action['message'] if action.get('message') else ''}", muted=True)
        reply = result.get("reply") or "（返答がありません）"
        self.write("アシスタント", reply)
        self.history.append({"role": "assistant", "content": reply})
        self.send.Enable()
        self.input.SetFocus()

    def on_close(self, event: wx.CloseEvent) -> None:
        STATE.unlink(missing_ok=True)
        event.Skip()


def main() -> None:
    app = wx.App()
    frame = ChatFrame()
    STATE.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    frame.Show()
    frame.Raise()
    app.MainLoop()


if __name__ == "__main__":
    main()
    sys.exit(0)
