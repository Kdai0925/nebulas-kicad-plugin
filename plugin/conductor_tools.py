"""The conductor's tools, shared by the AI assistant (assistant_core.py) and the local MCP server (mcp/server.py).

The AI directs the planned string router; it does not draw copper here. Two tools:
  assess_routing   – the board as it is: unconnected nets, the noise report (parallel runs of nets whose roles must be
                     kept apart) and, on request, a dry run of the unconnected nets with the nets blocking each branch.
  conduct_routing  – one directive (take up and lay again, route, order, layers, waypoints, net roles with evidence). The
                     engine scores the board before and after the same way; the copper is applied only when the result is
                     better, then KiCad DRC runs and a result with more DRC errors than before is undone.
Every number comes from the router, the scoring and KiCad; the AI's directive is a proposal that is validated and judged.
"""

from __future__ import annotations

from typing import Any

import snapshots
from board_edit import copper_of, run_drc
from connect_regions import kicad_rules
from region_connect_common import apply_copper, run_router

NM = 1_000_000
ROLES = ["power", "signal", "clock", "analog", "open_drain", "motor"]
SEPARABLE = ["signal", "clock", "analog", "open_drain", "motor"]

_NET_ROLES = {"type": "array", "description": "ネットの電気的な役割と根拠。役割から離すべき間隔（3Wルール）をシステムが決める",
              "items": {"type": "object", "properties": {
                  "net": {"type": "string"},
                  "role": {"type": "string", "enum": ROLES},
                  "evidence": {"type": "string", "description": "その役割と判断した根拠（部品のピン名・データシート・回路の働き）"}},
                  "required": ["net", "role", "evidence"], "additionalProperties": False}}
_NETS = {"type": "array", "items": {"type": "string"}}

TOOLS: list[dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "assess_routing",
        "description": "基板を変えずに、配線の状態を数値で調べる：未接続のネット、ノイズ（役割の上で離すべきネットどうしが、"
                       "必要な間隔より近く・長く並走している箇所）。explain=true なら未接続のネットを試しに配線し、"
                       "引けなかった枝ごとに、通り道をふさいでいるネット（そのネットをどければ通れる）を返す。",
        "parameters": {"type": "object", "properties": {
            "explain": {"type": "boolean", "description": "未接続のネットを試しに配線し、ふさいでいるネットを調べる（時間がかかる）"},
            "net_roles": _NET_ROLES},
            "additionalProperties": False}}},
    {"type": "function", "function": {
        "name": "conduct_routing",
        "description": "配線器に指示して配線し直す。rip_up のネットを外して引き直し、route のネットを配線する。order の順に先に引き、"
                       "layers・waypoints で層と通る位置を指示し、net_roles で役割を伝える（役割どうしの間隔を配線器が守る）。"
                       "前後を同じ尺度（未接続→間隔不足の並走→ビア→配線長）で比べ、良くなったときだけ基板に反映する。"
                       "反映後に KiCad DRC のエラーが増えたら元に戻す。1回の ⌘Z で戻せる。",
        "parameters": {"type": "object", "properties": {
            "rip_up": {**_NETS, "description": "今の配線を外して引き直すネット（道をあける・引き方を変える）"},
            "route": {**_NETS, "description": "配線する未接続のネット"},
            "order": {**_NETS, "description": "先に引くネットの順番"},
            "layers": {"type": "array", "items": {"type": "object", "properties": {
                "net": {"type": "string"}, "layers": {"type": "array", "items": {"type": "string"}}},
                "required": ["net", "layers"], "additionalProperties": False}},
            "waypoints": {"type": "array", "items": {"type": "object", "properties": {
                "net": {"type": "string"},
                "points": {"type": "array", "items": {"type": "object", "properties": {
                    "x_mm": {"type": "number"}, "y_mm": {"type": "number"}}, "required": ["x_mm", "y_mm"], "additionalProperties": False}}},
                "required": ["net", "points"], "additionalProperties": False}},
            "net_roles": _NET_ROLES,
            "separations": {"type": "array", "description": "3Wルールより広く離す役割の組と根拠（狭くはできない）",
                            "items": {"type": "object", "properties": {
                                "first": {"type": "string", "enum": SEPARABLE}, "second": {"type": "string", "enum": SEPARABLE},
                                "minimum_mm": {"type": "number"}, "evidence": {"type": "string"}},
                                "required": ["first", "second", "minimum_mm", "evidence"], "additionalProperties": False}}},
            "additionalProperties": False}}},
]
NAMES = {tool["function"]["name"] for tool in TOOLS}
READ_ONLY = {"assess_routing"}


def _roles(args: dict[str, Any]) -> list[dict[str, str]]:
    return [{"net": str(r["net"]), "role": str(r["role"]), "evidence": str(r.get("evidence") or "")}
            for r in args.get("net_roles") or [] if r.get("net")]


def directive_of(args: dict[str, Any]) -> dict[str, Any]:
    """The tool's arguments (mm, lists) as the engine's directive (nm, maps)."""
    directive: dict[str, Any] = {}
    for key, name in (("rip_up", "ripUp"), ("route", "route"), ("order", "order")):
        if args.get(key):
            directive[name] = [str(n) for n in args[key]]
    layers = {str(e["net"]): [str(x) for x in e.get("layers") or []] for e in args.get("layers") or [] if e.get("net")}
    if layers:
        directive["layers"] = {k: v for k, v in layers.items() if v}
    points = {str(e["net"]): [{"xNm": round(float(p["x_mm"]) * NM), "yNm": round(float(p["y_mm"]) * NM)} for p in e.get("points") or []]
              for e in args.get("waypoints") or [] if e.get("net")}
    if points:
        directive["waypoints"] = {k: v for k, v in points.items() if v}
    if _roles(args):
        directive["netRoles"] = _roles(args)
    separations = [{"first": str(s["first"]), "second": str(s["second"]), "minimumDistanceNm": round(float(s["minimum_mm"]) * NM),
                    "evidence": str(s.get("evidence") or "")} for s in args.get("separations") or []]
    if separations:
        directive["separations"] = separations
    return directive


def assess_routing(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    request: dict[str, Any] = {"mode": "conductor-assess", "boardText": board.get_as_string(), **kicad_rules(board),
                               "explain": bool(args.get("explain"))}
    if _roles(args):
        request["netRoles"] = _roles(args)
    return run_router(request, timeout=900)


def conduct_routing(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    result = run_router({"mode": "conductor-run", "boardText": board.get_as_string(), **kicad_rules(board),
                         "directive": directive_of(args)}, timeout=900)
    if result.get("verdict") != "BETTER":
        result["applied"] = False
        result.pop("tracks", None)
        result.pop("vias", None)
        return result
    # Applied as one undo step: the old copper of every directed net out, the router's copper in. DRC must not get worse.
    before_drc = run_drc(board, {})
    snapshots.save_snapshot(board, {"name": "司令塔の直前"})
    apply_copper(board, result, "AI司令塔：配線の指示", remove=copper_of(board, set(result.get("removeNets") or [])))
    after_drc = run_drc(board, {})
    result.pop("tracks", None)
    result.pop("vias", None)
    if before_drc.get("ok") and after_drc.get("ok") and after_drc.get("errorCount", 0) > before_drc.get("errorCount", 0):
        snapshots.restore_snapshot(board, {"name": "司令塔の直前"})
        return {**result, "applied": False, "verdict": "DRC_WORSE",
                "message": f"DRC のエラーが {before_drc['errorCount']}→{after_drc['errorCount']} 件に増えたので元に戻しました。{result.get('message', '')}",
                "drc": after_drc.get("byType")}
    if not after_drc.get("ok"):
        return {**result, "applied": True, "warning": f"反映しましたが DRC を確かめられませんでした（{after_drc.get('message')}）。",
                "drc": None}
    return {**result, "applied": True, "drc": {"errors": after_drc.get("errorCount"), "unconnected": after_drc.get("unconnectedCount")}}


HANDLERS = {"assess_routing": assess_routing, "conduct_routing": conduct_routing}

PROMPT = """- 自動配線で残った問題は、司令塔として配線器に指示して直してください：まず assess_routing（explain=true）で未接続と、ふさいでいるネットを調べ、conduct_routing で「ふさいでいるネットを rip_up、詰まったネットを order の先頭」のように指示します。良くならなければ反映されないので、別の指示（層・通る位置・順番）を試してください。
- ノイズは、ネットの役割（クロック・アナログ・モーターなど）を net_roles で根拠つきで伝えると、システムが離すべき間隔（3Wルール）を決め、assess_routing が並走を数値で返し、conduct_routing がその間隔を守って引き直します。役割は部品のピン名・データシート・回路の働きから判断し、推測だけで決めないでください。間隔の数値はシステムが決めます。"""
