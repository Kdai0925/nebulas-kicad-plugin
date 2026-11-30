"""Board states the AI assistant can keep, compare and go back to: the copper (tracks, arcs, vias) and the pad nets (pin
swaps change them), with the numbers that judge a state (board-metrics: connected nets, length, vias). Kept in memory for
the assistant window's session; restoring is one KiCad undo step (⌘Z)."""

from __future__ import annotations

from typing import Any

from kipy.board_types import ArcTrack, Net, Track, Via
from kipy.geometry import Vector2

from region_connect_common import run_router

# Name -> {"copper": [...], "padNets": {...}, "metrics": {...}}, in the order they were saved.
SNAPSHOTS: dict[str, dict[str, Any]] = {}
MAX_SNAPSHOTS = 20


def metrics(board: Any) -> dict[str, Any]:
    return run_router({"mode": "board-metrics", "boardText": board.get_as_string()})


def brief(values: dict[str, Any]) -> dict[str, Any]:
    """What the model reads of a state: the totals and the nets still open (not every net)."""
    if not values.get("ok"):
        return values
    return {"totals": values["totals"], "unconnectedNets": values["unconnectedNets"], "note": values.get("note")}


def point(vector: Any) -> list[int]:
    return [vector.x, vector.y]


def copper_state(board: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for track in board.get_tracks():
        net = str(track.net.name) if track.net else ""
        entry = {"kind": "arc" if isinstance(track, ArcTrack) else "track", "net": net, "layer": track.layer, "width": track.width,
                 "start": point(track.start), "end": point(track.end)}
        if isinstance(track, ArcTrack):
            entry["mid"] = point(track.mid)
        items.append(entry)
    for via in board.get_vias():
        items.append({"kind": "via", "net": str(via.net.name) if via.net else "", "position": point(via.position),
                      "diameter": via.diameter, "drill": via.drill_diameter})
    return items


def pad_nets(board: Any) -> dict[str, dict[str, str]]:
    return {str(fp.reference_field.text.value): {str(pad.number): str(pad.net.name) if pad.net else "" for pad in fp.definition.pads}
            for fp in board.get_footprints()}


def save_snapshot(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    name = str(args.get("name") or "").strip() or f"案{len(SNAPSHOTS) + 1}"
    values = metrics(board)
    SNAPSHOTS.pop(name, None)
    SNAPSHOTS[name] = {"copper": copper_state(board), "padNets": pad_nets(board), "metrics": values}
    while len(SNAPSHOTS) > MAX_SNAPSHOTS:
        SNAPSHOTS.pop(next(iter(SNAPSHOTS)))
    # The copper is kept even when the numbers cannot be read (then compare_snapshots cannot judge it, restore still works).
    measured = brief(values) if values.get("ok") else {"metrics": f"数値は取れませんでした（{values.get('message')}）"}
    return {"ok": True, "message": f"今の基板を「{name}」として保存しました（配線 {len(SNAPSHOTS[name]['copper'])} 個）", "name": name, **measured}


def measure_board(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    values = metrics(board)
    if not values.get("ok"):
        return values
    nets = set(map(str, args.get("nets") or []))
    return {**brief(values), "ok": True, "nets": [n for n in values["nets"] if n["name"] in nets] if nets else None}


def state_of(board: Any, name: str) -> dict[str, Any]:
    if name in ("", "現在", "current"):
        return metrics(board)
    if name not in SNAPSHOTS:
        raise ValueError(f"保存した状態「{name}」がありません（保存済み：{'、'.join(SNAPSHOTS) or 'なし'}）")
    return SNAPSHOTS[name]["metrics"]


def compare_snapshots(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Before and after, totals and per-net differences (connected, length, vias). "現在" is the board as it is now."""
    first, second = str(args.get("before") or ""), str(args.get("after") or "現在")
    a, b = state_of(board, first), state_of(board, second)
    if not a.get("ok") or not b.get("ok"):
        return {"ok": False, "message": "比べる状態の数値が取れませんでした", "before": a.get("message"), "after": b.get("message")}
    totals = {key: {"before": a["totals"][key], "after": b["totals"][key], "change": round(b["totals"][key] - a["totals"][key], 3)}
              for key in a["totals"]}
    before_nets = {n["name"]: n for n in a["nets"]}
    nets = []
    for net in b["nets"]:
        old = before_nets.get(net["name"])
        if old and (old["connected"], old["lengthMm"], old["vias"]) != (net["connected"], net["lengthMm"], net["vias"]):
            nets.append({"name": net["name"], "connected": [old["connected"], net["connected"]],
                         "lengthMm": [old["lengthMm"], net["lengthMm"]], "vias": [old["vias"], net["vias"]]})
    gained = sorted(set(a["unconnectedNets"]) - set(b["unconnectedNets"]))
    lost = sorted(set(b["unconnectedNets"]) - set(a["unconnectedNets"]))
    # Better: fewer open nets first, then fewer vias, then shorter.
    key = lambda m: (m["totals"]["unconnected"], m["totals"]["vias"], m["totals"]["lengthMm"])  # noqa: E731
    verdict = "after" if key(b) < key(a) else "before" if key(a) < key(b) else "same"
    return {"ok": True, "before": first, "after": second, "better": verdict, "totals": totals,
            "newlyConnected": gained, "newlyUnconnected": lost, "changedNets": nets[:60]}


def restore_snapshot(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    """The board's copper and pad nets back to a saved state, as one undo step. Parts are not moved back."""
    name = str(args.get("name") or "")
    if name not in SNAPSHOTS:
        return {"ok": False, "message": f"保存した状態「{name}」がありません（保存済み：{'、'.join(SNAPSHOTS) or 'なし'}）"}
    saved = SNAPSHOTS[name]
    nets = {str(net.name): net for net in board.get_nets()}
    missing = sorted({item["net"] for item in saved["copper"] if item["net"] and item["net"] not in nets})
    if missing:
        return {"ok": False, "message": f"保存したときのネット（{'、'.join(missing)}）が今の基板にないので戻せません"}
    footprints = []
    for footprint in board.get_footprints():
        wanted = saved["padNets"].get(str(footprint.reference_field.text.value))
        if not wanted:
            continue
        changed = False
        for pad in footprint.definition.pads:
            net = wanted.get(str(pad.number))
            if net is not None and net != (str(pad.net.name) if pad.net else ""):
                pad.net = nets.get(net) or Net()
                changed = True
        if changed:
            footprints.append(footprint)
    items: list[Any] = []
    for value in saved["copper"]:
        if value["kind"] == "via":
            item = Via()
            item.position = Vector2.from_xy(*value["position"])
            item.diameter, item.drill_diameter = value["diameter"], value["drill"]
        else:
            item = ArcTrack() if value["kind"] == "arc" else Track()
            item.layer, item.width = value["layer"], value["width"]
            item.start, item.end = Vector2.from_xy(*value["start"]), Vector2.from_xy(*value["end"])
            if value["kind"] == "arc":
                item.mid = Vector2.from_xy(*value["mid"])
        if value["net"]:
            item.net = nets[value["net"]]
        items.append(item)
    current = [*board.get_tracks(), *board.get_vias()]
    commit = board.begin_commit()
    try:
        if current:
            board.remove_items(current)
        if footprints:
            board.update_items(footprints)
        if items:
            board.create_items(items)
        board.push_commit(commit, f"AIアシスタント：「{name}」に戻す")
    except BaseException:
        board.drop_commit(commit)
        raise
    measured = brief(saved["metrics"]) if saved["metrics"].get("ok") else {}
    return {"ok": True, "message": f"配線とピンの割り当てを「{name}」に戻しました（部品の位置は戻していません）", **measured}
