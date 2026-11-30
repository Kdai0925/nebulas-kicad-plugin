"""Board items the AI assistant edits one by one: copper zones (add, remove, refill) and single track segments or vias
(list them with their ids, remove by id or by area). Each change is one KiCad undo step (⌘Z)."""

from __future__ import annotations

import math
from typing import Any

from kipy.board_types import ArcTrack, Via, Zone
from kipy.geometry import PolygonWithHoles, PolyLine, PolyLineNode

from board_edit import NM, net_objects, push
from region_connect_common import layer_value, run_router, uuid_of

COPPER = ("F.Cu", "B.Cu")
MAX_LISTED = 200


def mm(value: float) -> float:
    return round(value / NM, 3)


def board_box(board: Any) -> tuple[float, float, float, float]:
    """The board outline's bounding box in mm (left, top, right, bottom), from KiCad's own Edge.Cuts shapes (the router's
    board reading may refuse a board whose app data it cannot verify; the outline does not need that)."""
    edges = [shape for shape in board.get_shapes() if shape.layer == layer_value("Edge.Cuts")]
    boxes = [box for box in (board.get_item_bounding_box(shape) for shape in edges) if box is not None]
    if not boxes:
        raise ValueError("基板外形（Edge.Cuts）がないので、範囲を指定してください")
    return (min(b.pos.x for b in boxes) / NM, min(b.pos.y for b in boxes) / NM,
            max(b.pos.x + b.size.x for b in boxes) / NM, max(b.pos.y + b.size.y for b in boxes) / NM)


def rect_of(args: dict[str, Any], board: Any) -> tuple[float, float, float, float]:
    area = args.get("area")
    if not area:
        return board_box(board)
    x1, y1, x2, y2 = (float(area[k]) for k in ("x1_mm", "y1_mm", "x2_mm", "y2_mm"))
    if x1 == x2 or y1 == y2:
        raise ValueError("範囲の幅か高さが 0 です")
    return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)


def zone_entry(zone: Any) -> dict[str, Any]:
    box = zone.bounding_box()
    return {"id": uuid_of(zone), "net": str(zone.net.name) if zone.net else "", "layers": [layer_name(l) for l in zone.layers],
            "priority": zone.priority, "filled": zone.filled, "clearanceMm": mm(zone.clearance) if zone.clearance else None,
            "box": {"x1_mm": mm(box.pos.x), "y1_mm": mm(box.pos.y), "x2_mm": mm(box.pos.x + box.size.x), "y2_mm": mm(box.pos.y + box.size.y)}}


def layer_name(value: int) -> str:
    for name in COPPER:
        if layer_value(name) == value:
            return name
    return str(value)


def copper_zones(board: Any) -> list[Any]:
    return [zone for zone in board.get_zones() if not zone.is_rule_area()]


def list_zones(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    zones = [zone_entry(zone) for zone in copper_zones(board)]
    return {"ok": True, "message": f"ベタは {len(zones)} 個です", "zones": zones}


def refill(board: Any) -> str:
    try:
        board.refill_zones(block=True, max_poll_seconds=60.0)
        return "塗り直しました"
    except Exception as error:  # noqa: BLE001 - the zone stays; the model is told to refill again
        return f"塗り直しに失敗しました（{error}）。refill_zones でもう一度塗ってください"


def add_zone(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    """A copper zone of a net on one layer: the given rectangle, else the board's outline box (KiCad clips the fill to the
    board edge), then all zones are refilled so the router sees the new copper."""
    name, layer = str(args.get("net") or ""), str(args.get("layer") or "")
    nets = net_objects(board)
    if name not in nets:
        return {"ok": False, "message": f"ネット {name} が基板にありません"}
    if layer not in COPPER:
        return {"ok": False, "message": f"層は {'・'.join(COPPER)} のどちらかです"}
    left, top, right, bottom = rect_of(args, board)
    outline = PolyLine()
    for x, y in ((left, top), (right, top), (right, bottom), (left, bottom)):
        outline.append(PolyLineNode.from_xy(round(x * NM), round(y * NM)))
    outline.closed = True
    polygon = PolygonWithHoles()
    polygon.outline = outline
    zone = Zone()
    zone.net = nets[name]
    zone.layers = [layer_value(layer)]
    zone.outline = polygon
    zone.priority = int(args.get("priority") or 0)
    if args.get("clearance_mm") is not None:
        zone.clearance = round(float(args["clearance_mm"]) * NM)
    created = push(board, f"AIアシスタント：{name} のベタ（{layer}）", create=[zone])
    note = refill(board)
    # Read the zone back after the refill, so "filled" is what KiCad has now.
    zone_id = uuid_of(created[0]) if created else None
    now = next((z for z in copper_zones(board) if uuid_of(z) == zone_id), created[0] if created else None)
    return {"ok": True, "message": f"{name} のベタを {layer} の ({left:g}, {top:g})–({right:g}, {bottom:g}) mm に置き、{note}",
            "zone": zone_entry(now) if now is not None else None}


def remove_zones(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    ids = {str(i).lower() for i in args.get("ids") or []}
    nets = set(map(str, args.get("nets") or []))
    layer = str(args.get("layer") or "")
    if not ids and not nets:
        return {"ok": False, "message": "消すベタを ids か nets で指定してください"}
    chosen = [zone for zone in copper_zones(board)
              if (uuid_of(zone) in ids or (zone.net and str(zone.net.name) in nets)) and (not layer or layer_value(layer) in zone.layers)]
    if not chosen:
        return {"ok": True, "message": "消すベタはありませんでした"}
    push(board, "AIアシスタント：ベタを消す", remove=chosen)
    return {"ok": True, "message": f"ベタを {len(chosen)} 個消しました", "removed": [zone_entry(z)["id"] for z in chosen]}


def refill_zones(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "message": f"ベタ {len(copper_zones(board))} 個を{refill(board)}"}


def item_entry(item: Any) -> dict[str, Any]:
    net = str(item.net.name) if item.net else ""
    if isinstance(item, Via):
        return {"id": uuid_of(item), "kind": "via", "net": net, "x_mm": mm(item.position.x), "y_mm": mm(item.position.y),
                "diameterMm": mm(item.diameter)}
    start, end = item.start, item.end
    return {"id": uuid_of(item), "kind": "arc" if isinstance(item, ArcTrack) else "track", "net": net, "layer": layer_name(item.layer),
            "widthMm": mm(item.width), "from": [mm(start.x), mm(start.y)], "to": [mm(end.x), mm(end.y)],
            "lengthMm": mm(math.hypot(end.x - start.x, end.y - start.y))}


def in_area(item: Any, box: tuple[float, float, float, float]) -> bool:
    """Any part of the item inside the rectangle (mm): an end, or the via's centre."""
    left, top, right, bottom = box
    points = [item.position] if isinstance(item, Via) else [item.start, item.end]
    return any(left <= p.x / NM <= right and top <= p.y / NM <= bottom for p in points)


def select_items(board: Any, args: dict[str, Any]) -> list[Any]:
    nets = set(map(str, args.get("nets") or []))
    layer = str(args.get("layer") or "")
    box = rect_of(args, board) if args.get("area") else None
    items = [*board.get_tracks(), *board.get_vias()]
    return [item for item in items
            if (not nets or (item.net and str(item.net.name) in nets))
            and (not layer or isinstance(item, Via) or item.layer == layer_value(layer))
            and (box is None or in_area(item, box))]


def list_tracks(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    items = select_items(board, args)
    return {"ok": True, "message": f"{len(items)} 個あります" + (f"（先頭の {MAX_LISTED} 個を返します）" if len(items) > MAX_LISTED else ""),
            "items": [item_entry(item) for item in items[:MAX_LISTED]]}


def remove_tracks(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Single segments, arcs or vias by id (from list_tracks), or every one inside an area (optionally of some nets)."""
    ids = {str(i).lower() for i in args.get("ids") or []}
    if ids:
        chosen = [item for item in [*board.get_tracks(), *board.get_vias()] if uuid_of(item) in ids]
        missing = len(ids) - len(chosen)
    elif args.get("area"):
        chosen, missing = select_items(board, args), 0
    else:
        return {"ok": False, "message": "消す線を ids（list_tracks の id）か area で指定してください"}
    if not chosen:
        return {"ok": True, "message": "消す線はありませんでした"}
    push(board, "AIアシスタント：線を消す", remove=chosen)
    return {"ok": True, "message": f"線・ビアを {len(chosen)} 個消しました" + (f"（{missing} 個の id は見つかりませんでした）" if missing else ""),
            "removed": [item_entry(item) for item in chosen[:MAX_LISTED]]}


def probe_passage(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    request: dict[str, Any] = {"mode": "probe-passage", "boardText": board.get_as_string(), "layer": str(args.get("layer") or "F.Cu"),
                               "from": {"xNm": round(float(args["x1_mm"]) * NM), "yNm": round(float(args["y1_mm"]) * NM)},
                               "to": {"xNm": round(float(args["x2_mm"]) * NM), "yNm": round(float(args["y2_mm"]) * NM)}}
    if args.get("net"):
        request["netName"] = str(args["net"])
    if args.get("width_mm") is not None:
        request["widthNm"] = round(float(args["width_mm"]) * NM)
    return run_router(request)
