"""Action 3: route every unrouted net (or only the nets of the selection) with the copied engine: the bundle plan first,
then branch by branch with vias. Pin swaps and motor channel/polarity changes the part catalog allows are made without
asking (the best routing from the first press); the changed pads are listed so the schematic can follow."""

from __future__ import annotations

from board_edit import run_drc
from connect_regions import kicad_rules
from region_connect_common import progress, apply_copper, notify, open_board, run_router, selected_items

TITLE = "全体を自動配線"


def main() -> None:
    with progress(TITLE, "基板全体を配線しています…（大きな基板では数分かかります）"):
        board = open_board()
        snapshot = board.get_as_string()
        # Leave time for the final native check after the shared pipeline's routing deadline.
        result = run_router({"mode": "auto-route", "boardText": snapshot, "selection": selected_items(board),
                             "allowPinSwaps": True, **kicad_rules(board)}, timeout=1050)
        if result.get("ok") and board.get_as_string() != snapshot:
            raise RuntimeError("配線中に基板が変更されました。現在の基板で実行し直してください。")
        created = apply_copper(board, result, TITLE) if result.get("ok") else []
        if created:
            board.clear_selection()
            board.add_to_selection(created)
            # The check that counts is KiCad's own DRC with the project's rules, on the board as it now is.
            drc = run_drc(board, {})
            result["message"] = f"{result.get('message', '')}\n{drc.get('message', '')}"
    changes = result.get("padNetChanges", [])
    detail = "".join(f"\n{c['reference']} {c['padNumber']} → {c.get('netName') or '（未接続）'}" for c in changes)
    notify(result.get("message", "") + (f"\n\n付け替えたパッド：{detail}" if changes else ""), TITLE)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - every failure is reported to the user
        notify(f"配線できませんでした：{error}", TITLE)
