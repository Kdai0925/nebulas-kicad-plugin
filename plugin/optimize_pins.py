"""Action 4: optimize pins. MCU pin swaps and motor channel/polarity changes the part catalog allows, made without asking on
a board exported by the app; the pad nets change on the board (one undo step) and the changed pads are listed."""

from __future__ import annotations

from region_connect_common import progress, apply_copper, notify, open_board, run_router

TITLE = "ピンを最適化"


def main() -> None:
    with progress(TITLE, "ピンの付け替えを計算しています…"):
        board = open_board()
        result = run_router({"mode": "optimize-pins", "boardText": board.get_as_string()})
        if result.get("ok"):
            apply_copper(board, result, TITLE)
    changes = result.get("padNetChanges", [])
    detail = "".join(f"\n{c['reference']} {c['padNumber']} → {c.get('netName') or '（未接続）'}" for c in changes)
    notify(result.get("message", "") + (f"\n\n付け替えたパッド：{detail}" if changes else ""), TITLE)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - every failure is reported to the user
        notify(f"最適化できませんでした：{error}", TITLE)
