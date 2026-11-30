"""Local MCP operations using the installed plugin's planned string-routing entry point."""

from __future__ import annotations

import hashlib
import json
import threading
from typing import Any

from connect_regions import board_identity, effective_net_rules, kicad_rules
from region_connect_common import apply_copper, open_board, run_router, selected_items
from board_edit import run_drc
import conductor_tools

# Serialize this MCP process's operations. KiCad remains editable, so also check freshness before writes.
LOCK = threading.Lock()


def stamp(board: Any, text: str | None = None) -> dict[str, str]:
    identity = json.dumps(board_identity(board), ensure_ascii=False)
    state = json.dumps([text if text is not None else board.get_as_string(), effective_net_rules(board)],
                       ensure_ascii=False, sort_keys=True)
    return {"board_id": hashlib.sha256(identity.encode()).hexdigest(),
            "board_revision": hashlib.sha256(state.encode()).hexdigest()}


def require_stamp(board: Any, board_id: str, board_revision: str) -> None:
    if stamp(board) != {"board_id": board_id, "board_revision": board_revision}:
        raise ValueError("基板または配線条件が変更されています。get_board_summaryで最新のIDとrevisionを取得してください。")


def references(names: list[str]) -> list[dict[str, str]]:
    # A reference selects all pads; U1.3 selects only pad 3. No arbitrary code or paths are accepted.
    result = []
    for name in names:
        reference, _, pad = name.partition(".")
        result.append({"kind": "padRef", "reference": reference, "padNumber": pad} if pad else
                      {"kind": "reference", "reference": reference})
    return result


def invoke(operation: str, args: dict[str, Any]) -> dict[str, Any]:
    with LOCK:
        board = open_board()
        text = board.get_as_string()
        current = stamp(board, text)
        if operation == "get_board_summary":
            result = run_router({"mode": "board-summary", "boardText": text})
            # The native dimensions are authoritative even when the generic summary cannot convert a large board.
            return {**result, **current, "board_name": str(board.name), "effective_net_rules": effective_net_rules(board)}
        if operation == "get_selection":
            return {"ok": True, **current, "items": selected_items(board)}
        if operation == "measure_board":
            return {**run_router({"mode": "board-metrics", "boardText": text}), **current}
        if operation == "run_drc":
            return {**run_drc(board, {}), **current}
        if operation == "assess_routing":
            return {**conductor_tools.assess_routing(board, args), **current}
        if operation == "conduct_routing":
            require_stamp(board, args.pop("board_id"), args.pop("board_revision"))
            result = conductor_tools.conduct_routing(board, args)
            return {**result, **stamp(board)}
        if operation != "connect_regions":
            raise ValueError("未対応の操作です。")
        require_stamp(board, args["board_id"], args["board_revision"])
        result = run_router({"mode": "region-connect", "boardText": text,
                             "first": references(args["first"]), "second": references(args["second"]),
                             **kicad_rules(board)})
        # Reopen the active editor after a long solve: the original Board handle can refer to an old document.
        active = open_board()
        require_stamp(active, current["board_id"], current["board_revision"])
        created = []
        if result.get("ok") and not args["dry_run"]:
            created = apply_copper(active, result, "MCP：部品間を束で接続")
        return {"ok": bool(result.get("ok")), "message": result.get("message"),
                "dry_run": args["dry_run"], "applied": bool(created), "items_added": len(created),
                "planned_track_polylines": len(result.get("tracks", [])), "planned_vias": len(result.get("vias", [])),
                "routes": result.get("routes", []), "pad_net_changes": result.get("padNetChanges", []),
                "manufacturing_verified": False, **stamp(active)}
