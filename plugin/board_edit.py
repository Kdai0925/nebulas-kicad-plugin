"""Direct board edits for the AI assistant: move or rotate a part, remove routing, reroute nets, lay a given path, change
track widths, place a via, and apply a vision-diagnosis candidate. Each edit is one KiCad undo step (⌘Z).

Copper the assistant lays by hand (a given path, a wider track, a via, a diagnosis candidate's path) is checked for
clearance before anything changes: the router's geometry check (check-copper) at the project's clearances (.kicad_pro).
When it finds a violation, or cannot check, the board is left as it was and the reason comes back. A moved part is not
checked here; its nets are laid again with reroute_nets, which keeps the router's clearances."""

from __future__ import annotations

from typing import Any

from kipy.board_types import ArcTrack, Track, Via
from kipy.geometry import Angle, Vector2

from connect_regions import kicad_rules
from region_connect_common import apply_copper, layer_value, run_router, uuid_of

NM = 1_000_000
COPPER = ("F.Cu", "B.Cu")
# A via with no other via of its net to copy from (a common 2-layer size).
DEFAULT_VIA_NM = (600_000, 300_000)


def push(board: Any, label: str, create: list[Any] | None = None, update: list[Any] | None = None, remove: list[Any] | None = None) -> list[Any]:
    commit = board.begin_commit()
    try:
        if remove:
            board.remove_items(remove)
        if update:
            board.update_items(update)
        created = board.create_items(create) if create else []
        board.push_commit(commit, label)
    except BaseException:
        board.drop_commit(commit)
        raise
    # Read back: KiCad gives new copper the net of the pad it touches once the commit is pushed.
    return list(board.get_items_by_id([item.id for item in created])) if created else []


def net_changes(created: list[Any], wanted: str) -> str:
    """Say so when KiCad gave new copper another net than the one asked for."""
    others = sorted({str(item.net.name) for item in created if item.net and str(item.net.name) != wanted})
    return f"KiCad が {len(created)} 個のうち一部を、触れたパッドのネット（{'、'.join(others)}）に付け替えました。別のネットのパッドに触れています。⌘Z で戻して点を見直してください" if others else ""


def footprint_of(board: Any, reference: str) -> Any:
    for footprint in board.get_footprints():
        if str(footprint.reference_field.text.value) == reference:
            return footprint
    raise ValueError(f"{reference} が基板にありません")


def nets_of_part(footprint: Any) -> list[str]:
    return sorted({str(pad.net.name) for pad in footprint.definition.pads if pad.net and str(pad.net.name)})


def copper_of(board: Any, nets: set[str]) -> list[Any]:
    return [item for item in [*board.get_tracks(), *board.get_vias()] if item.net and str(item.net.name) in nets]


def net_objects(board: Any) -> dict[str, Any]:
    return {str(net.name): net for net in board.get_nets()}


def routed_nets(board: Any, nets: list[str]) -> list[str]:
    return sorted({str(item.net.name) for item in copper_of(board, set(nets))})


def move_part(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    reference = str(args.get("reference", ""))
    footprint = footprint_of(board, reference)
    if footprint.locked:
        return {"ok": False, "message": f"{reference} は固定（ロック）されているので動かしません"}
    old = footprint.position
    x, y = old.x, old.y
    if args.get("x_mm") is not None and args.get("y_mm") is not None:
        x, y = round(float(args["x_mm"]) * NM), round(float(args["y_mm"]) * NM)
    x += round(float(args.get("dx_mm") or 0) * NM)
    y += round(float(args.get("dy_mm") or 0) * NM)
    footprint.position = Vector2.from_xy(x, y)
    turn = float(args.get("rotate_deg") or 0)
    if args.get("rotation_deg") is not None:
        footprint.orientation = Angle.from_degrees(float(args["rotation_deg"]))
    elif turn:
        footprint.orientation = Angle.from_degrees(footprint.orientation.degrees + turn)
    push(board, f"AIアシスタント：{reference} を動かす", update=[footprint])
    left = routed_nets(board, nets_of_part(footprint))
    return {"ok": True, "message": f"{reference} を ({x / NM:.2f}, {y / NM:.2f}) mm・{footprint.orientation.degrees % 360:.0f}° にしました",
            "netsWithCopper": left,
            "note": "つながっていた配線は元の位置に残っています。reroute_nets で引き直してください" if left else ""}


def remove_routing(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    nets = set(map(str, args.get("nets") or []))
    for reference in args.get("parts") or []:
        nets |= set(nets_of_part(footprint_of(board, str(reference))))
    items = copper_of(board, nets)
    if not items:
        return {"ok": True, "message": "消す配線はありませんでした"}
    push(board, "AIアシスタント：配線を消す", remove=items)
    return {"ok": True, "message": f"{len(nets)} ネットの配線・ビアを {len(items)} 個消しました", "nets": sorted(nets)}


def router_hints(args: dict[str, Any]) -> dict[str, Any]:
    """The assistant's order, layers and waypoints (mm) as the router's hints (net names, nm)."""
    hints: dict[str, Any] = {}
    if args.get("order"):
        hints["netOrder"] = [str(n) for n in args["order"]]
    layers = {str(e["net"]): [str(l) for l in e.get("layers") or []] for e in args.get("layers") or [] if e.get("net")}
    if layers:
        hints["layerPreference"] = {net: value for net, value in layers.items() if value}
    waypoints = {str(e["net"]): [{"xNm": round(float(p["x_mm"]) * NM), "yNm": round(float(p["y_mm"]) * NM)} for p in e.get("points") or []]
                 for e in args.get("waypoints") or [] if e.get("net")}
    if waypoints:
        hints["waypoints"] = {net: value for net, value in waypoints.items() if value}
    return hints


def reroute_nets(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Old copper of the nets out and the router's new copper in, as one undo step. A net the router could not finish
    keeps its old copper (its partial new copper is dropped)."""
    nets = [str(n) for n in args.get("nets") or []]
    if not nets:
        return {"ok": False, "message": "ネットを指定してください"}
    result = run_router({"mode": "auto-route", "boardText": board.get_as_string(), "netNames": nets, "reroute": True, "allowPinSwaps": False,
                         **router_hints(args), **kicad_rules(board)})
    if not result.get("ok") or not result.get("tracks"):
        return result
    failed = {r["netName"] for r in result.get("routes", []) if r.get("status") != "ROUTED"}
    done = {t["netName"] for t in result["tracks"]} - failed
    result["tracks"] = [t for t in result["tracks"] if t["netName"] in done]
    result["vias"] = [v for v in result.get("vias", []) if v["netName"] in done]
    if not done:
        return {**result, "ok": False, "message": f"引き直せませんでした（元の配線のままです）。{result.get('message', '')}"}
    old = copper_of(board, done)
    apply_copper(board, result, "AIアシスタント：引き直し", remove=old)
    result["message"] = f"{'、'.join(sorted(done))} を引き直しました。" + (f"{'、'.join(sorted(failed))} は引けなかったので元の配線のままです。" if failed else "")
    return result


def project_rules(board: Any) -> dict[str, Any]:
    """The project's clearances (.kicad_pro): the Default class's, each net's own class (assigned, else by pattern), never
    below the board's minimum clearance; and the copper-to-edge clearance. Empty when the project file cannot be read
    (the check then uses the router's defaults and says so)."""
    import fnmatch
    import json
    from pathlib import Path
    try:
        project = board.get_project()
        name = Path(str(board.name)).stem or "board"
        data = json.loads((Path(str(project.path)) / f"{project.name or name}.kicad_pro").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - no project file: the router's defaults
        return {}
    settings = data.get("net_settings") or {}
    rules = ((data.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    minimum = float(rules.get("min_clearance") or 0)
    classes = {str(c["name"]): float(c.get("clearance") or 0) for c in settings.get("classes") or [] if c.get("name")}
    if "Default" not in classes:
        return {}
    assignments = settings.get("netclass_assignments") or {}

    def clearance_of(net: str) -> float:
        assigned = assignments.get(net)
        names = assigned if isinstance(assigned, list) else [assigned] if assigned else \
            [str(p.get("netclass")) for p in settings.get("netclass_patterns") or [] if fnmatch.fnmatchcase(net, str(p.get("pattern", "")))][:1]
        return max([minimum, classes["Default"], *[classes.get(str(n), 0) for n in names]] if names else [minimum, classes["Default"]])

    default = max(minimum, classes["Default"])
    per_net = {}
    for net in net_objects(board):
        value = clearance_of(net)
        if net and round(value * NM) != round(default * NM):
            per_net[net] = round(value * NM)
    out: dict[str, Any] = {"defaultClearanceNm": round(default * NM), "netClearanceNm": per_net}
    if rules.get("min_copper_edge_clearance"):
        out["edgeClearanceNm"] = round(float(rules["min_copper_edge_clearance"]) * NM)
    return out


def clearance_problem(board: Any, tracks: list[dict[str, Any]], vias: list[dict[str, Any]], remove: list[Any] | None = None) -> dict[str, Any] | None:
    """None when the new copper keeps its clearances; otherwise the refusal to return (nothing on the board changes)."""
    result = run_router({"mode": "check-copper", "boardText": board.get_as_string(), "removeUuids": [uuid_of(item) for item in remove or []],
                         "tracks": tracks, "vias": vias, "rules": project_rules(board)})
    if not result.get("ok"):
        return {"ok": False, "message": f"クリアランスを確かめられないため、基板は変えていません。{result.get('message', '')}"}
    violations = result.get("violations") or []
    if not violations:
        return None
    lines = [f"{'ビア' if v['kind'] == 'via' else '線'}（{v['netName']}、({v['atMm'][0]}, {v['atMm'][1]}) mm 付近）が"
             f"{v['against']}に {v['gapMm']}mm まで近づきます（必要 {v['requiredMm']}mm）" for v in violations[:8]]
    source = "プロジェクトの規則" if result.get("clearanceSource") == "project" else "配線器の既定の規則（プロジェクトファイルなし）"
    return {"ok": False, "violations": violations[:40],
            "message": f"クリアランスが足りないため、基板は変えていません（{source}）：" + "；".join(lines)
            + (f"；ほか {len(violations) - 8} 件" if len(violations) > 8 else ""),
            "note": "経路の点・線幅・ビアの位置を、必要な距離をあけるように直してから、もう一度実行してください"}


def checked_note(board: Any) -> str:
    return "変更前にクリアランスを確かめました（" + ("プロジェクトの規則" if project_rules(board) else "配線器の既定の規則") + \
        "）。ベタの塗り直しなどを含めた最終確認は run_drc で行ってください"


def width_of(board: Any, net: str) -> int:
    widths = [t.width for t in board.get_tracks() if t.net and str(t.net.name) == net]
    return max(widths) if widths else 250_000


def via_size(board: Any, net: str) -> tuple[int, int]:
    vias = [v for v in board.get_vias() if v.net and str(v.net.name) == net] or list(board.get_vias())
    return (vias[0].diameter, vias[0].drill_diameter) if vias else DEFAULT_VIA_NM


def path_copper(name: str, points: list[dict[str, Any]], width: int, via: tuple[int, int]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Segments between consecutive points (positions in nm, each with its layer) and a via where the layer changes, as
    the clearance check reads them."""
    tracks: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    for start, end in zip(points, points[1:]):
        if start["layer"] != end["layer"]:
            vias.append({"netName": name, "position": {"xNm": round(end["xNm"]), "yNm": round(end["yNm"])}, "diameterNm": via[0], "drillNm": via[1]})
        if (start["xNm"], start["yNm"]) == (end["xNm"], end["yNm"]):
            continue
        tracks.append({"netName": name, "layer": end["layer"], "widthNm": width,
                       "start": {"xNm": round(start["xNm"]), "yNm": round(start["yNm"])}, "end": {"xNm": round(end["xNm"]), "yNm": round(end["yNm"])}})
    return tracks, vias


def copper_items(net: Any, tracks: list[dict[str, Any]], vias: list[dict[str, Any]]) -> list[Any]:
    """The checked copper as KiCad items."""
    items: list[Any] = []
    for entry in vias:
        item = Via()
        item.net = net
        item.position = Vector2.from_xy(entry["position"]["xNm"], entry["position"]["yNm"])
        item.diameter, item.drill_diameter = entry["diameterNm"], entry["drillNm"]
        items.append(item)
    for entry in tracks:
        track = Track()
        track.net = net
        track.layer = layer_value(entry["layer"])
        track.width = entry["widthNm"]
        track.start = Vector2.from_xy(entry["start"]["xNm"], entry["start"]["yNm"])
        track.end = Vector2.from_xy(entry["end"]["xNm"], entry["end"]["yNm"])
        items.append(track)
    return items


def layer_name(value: int) -> str:
    for name in COPPER:
        if layer_value(name) == value:
            return name
    return str(value)


def route_path(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    name = str(args.get("net", ""))
    net = net_objects(board).get(name)
    if net is None:
        return {"ok": False, "message": f"ネット {name} が基板にありません"}
    default_layer = str(args.get("layer") or "B.Cu")
    points = [{"xNm": float(p["x_mm"]) * NM, "yNm": float(p["y_mm"]) * NM, "layer": str(p.get("layer") or default_layer)} for p in args.get("points") or []]
    if len(points) < 2 or any(p["layer"] not in COPPER for p in points):
        return {"ok": False, "message": "2点以上、層は F.Cu か B.Cu で指定してください"}
    width = round(float(args["width_mm"]) * NM) if args.get("width_mm") else width_of(board, name)
    tracks, vias = path_copper(name, points, width, via_size(board, name))
    old = copper_of(board, {name}) if args.get("replace") else []
    problem = clearance_problem(board, tracks, vias, old)
    if problem:
        return problem
    created = push(board, f"AIアシスタント：{name} を指定の経路で引く", create=copper_items(net, tracks, vias), remove=old)
    warning = net_changes(created, name)
    return {"ok": not warning, "warning": warning, "message": f"{name} を {len(points) - 1} 区間で引きました（線幅 {width / NM:.2f}mm）" + (f"、古い配線 {len(old)} 個を消しました" if old else ""),
            "note": checked_note(board)}


def set_track_width(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    nets = set(map(str, args.get("nets") or []))
    width = round(float(args.get("width_mm") or 0) * NM)
    if width <= 0:
        return {"ok": False, "message": "線幅（mm）を指定してください"}
    tracks = [t for t in board.get_tracks() if t.net and str(t.net.name) in nets]
    if not tracks:
        return {"ok": False, "message": "指定したネットに配線がありません"}
    if any(isinstance(t, ArcTrack) for t in tracks):
        return {"ok": False, "message": "円弧の線はクリアランスを確かめられないため、線幅を変えていません"}
    # Each track at its new width in place of itself.
    wider = [{"netName": str(t.net.name), "layer": layer_name(t.layer), "widthNm": width,
              "start": {"xNm": t.start.x, "yNm": t.start.y}, "end": {"xNm": t.end.x, "yNm": t.end.y}} for t in tracks]
    problem = clearance_problem(board, wider, [], tracks)
    if problem:
        return problem
    for track in tracks:
        track.width = width
    push(board, "AIアシスタント：線幅を変える", update=tracks)
    return {"ok": True, "message": f"{len(tracks)} 本の線を {width / NM:.2f}mm にしました", "note": checked_note(board)}


def add_via(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    name = str(args.get("net", ""))
    net = net_objects(board).get(name)
    if net is None:
        return {"ok": False, "message": f"ネット {name} が基板にありません"}
    diameter, drill = via_size(board, name)
    entry = {"netName": name, "position": {"xNm": round(float(args["x_mm"]) * NM), "yNm": round(float(args["y_mm"]) * NM)},
             "diameterNm": round(float(args["diameter_mm"]) * NM) if args.get("diameter_mm") else diameter,
             "drillNm": round(float(args["drill_mm"]) * NM) if args.get("drill_mm") else drill}
    problem = clearance_problem(board, [], [entry])
    if problem:
        return problem
    warning = net_changes(push(board, f"AIアシスタント：{name} にビアを打つ", create=copper_items(net, [], [entry])), name)
    return {"ok": not warning, "warning": warning, "note": checked_note(board),
            "message": f"{name} にビア（径 {entry['diameterNm'] / NM:.2f}mm・穴 {entry['drillNm'] / NM:.2f}mm）を ({args['x_mm']}, {args['y_mm']}) mm に打ちました"}


def to_pads(line: list[dict[str, Any]], pads: list[tuple[int, int]]) -> list[dict[str, Any]]:
    """The candidate's path is on the diagnosis grid (0.25mm): each end goes on to the centre of the net's nearest pad."""
    def snap(point: dict[str, Any]) -> list[dict[str, Any]]:
        near = min(pads, key=lambda p: (p[0] - point["xNm"]) ** 2 + (p[1] - point["yNm"]) ** 2, default=None)
        if near is None or (near[0] - point["xNm"]) ** 2 + (near[1] - point["yNm"]) ** 2 > (2 * NM) ** 2:
            return []
        return [{"xNm": near[0], "yNm": near[1], "layer": point["layer"]}]
    return [*snap(line[0]), *line, *snap(line[-1])] if line else line


def apply_candidate(board: Any, candidate: dict[str, Any], candidate_id: str) -> dict[str, Any]:
    """A vision-diagnosis candidate as the system computed it: a reroute replaces the net's copper with the candidate path,
    a move or rotate moves the part (its nets then need rerouting)."""
    action = candidate["action"]
    if action == "move":
        target = candidate["target"]
        return move_part(board, {"reference": candidate["part"], "x_mm": target["xNm"] / NM, "y_mm": target["yNm"] / NM})
    if action == "rotate":
        return move_part(board, {"reference": candidate["part"], "rotate_deg": candidate["rotation"]})
    name = candidate["nets"][0]
    net = net_objects(board).get(name)
    if net is None:
        return {"ok": False, "message": f"ネット {name} が基板にありません"}
    width, via = width_of(board, name), via_size(board, name)
    pads = [(pad.position.x, pad.position.y) for pad in board.get_pads() if pad.net and str(pad.net.name) == name]
    tracks: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    for line in candidate["polylines"]:
        line_tracks, line_vias = path_copper(name, to_pads([{**p, "layer": p.get("layer") or "B.Cu"} for p in line], pads), width, via)
        tracks += line_tracks
        vias += line_vias
    old = copper_of(board, {name})
    problem = clearance_problem(board, tracks, vias, old)
    if problem:
        return {**problem, "candidateNotes": candidate.get("notes", [])}
    warning = net_changes(push(board, f"AIアシスタント：候補 {candidate_id} で {name} を引き直す", create=copper_items(net, tracks, vias), remove=old), name)
    return {"ok": not warning, "warning": warning, "message": f"候補 {candidate_id} の経路で {name} を引き直しました（古い配線 {len(old)} 個を消しました）",
            "candidateNotes": candidate.get("notes", []),
            "note": "候補に「動かす配線」があれば、そのネットを reroute_nets で引き直してください。" + checked_note(board)}


__all__ = ["move_part", "remove_routing", "reroute_nets", "route_path", "set_track_width", "add_via", "apply_candidate", "uuid_of",
           "clearance_problem", "project_rules"]


def find_kicad_cli() -> str:
    """kicad-cli from VES_KICAD_CLI, PATH, or the KiCad app beside the usual install places."""
    import glob
    import os
    import shutil
    candidates = [os.environ.get("VES_KICAD_CLI", ""), shutil.which("kicad-cli") or "",
                  "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli", os.path.expanduser("~/Desktop/KiCad.app/Contents/MacOS/kicad-cli"),
                  *glob.glob("/Applications/KiCad*/KiCad.app/Contents/MacOS/kicad-cli"), "/usr/bin/kicad-cli", "/usr/local/bin/kicad-cli"]
    for candidate in candidates:
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    raise RuntimeError("kicad-cli が見つかりません。環境変数 VES_KICAD_CLI に kicad-cli のパスを設定してください。")


def run_drc(board: Any, args: dict[str, Any]) -> dict[str, Any]:
    """KiCad's own DRC (kicad-cli) on the board as it is in the editor now, saved or not: the board goes to a temporary
    folder with the project's rule files (.kicad_pro net classes, .kicad_dru custom rules). Nothing on the board changes."""
    import json
    import re
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path
    cli = find_kicad_cli()
    # A different executable can be on PATH than the connected editor. Check it before
    # handing over board contents, including internal pad groups.
    try:
        probe = subprocess.run([cli, "version"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {"ok": False, "message": "KiCad CLI のバージョンを確認できません。"}
    version = probe.stdout.strip()
    if probe.returncode != 0 or not re.fullmatch(r"10\.\d+\.\d+(?:[-+][\w.+-]+)?", version):
        return {"ok": False, "message": "DRC には KiCad 10 CLI が必要です。"}
    project = board.get_project()
    name = Path(str(board.name)).stem or "board"
    with tempfile.TemporaryDirectory(prefix="ves-drc-") as folder:
        work = Path(folder)
        (work / f"{name}.kicad_pcb").write_text(board.get_as_string(), encoding="utf-8")
        copied = []
        for suffix in (".kicad_pro", ".kicad_dru"):
            source = Path(str(project.path)) / f"{project.name or name}{suffix}"
            if source.exists():
                shutil.copy(source, work / f"{name}{suffix}")
                copied.append(suffix)
        report = work / "drc.json"
        command = [cli, "pcb", "drc", "--format", "json", "--units", "mm", "--severity-error", "--severity-warning",
                   "--refill-zones", "-o", str(report), str(work / f"{name}.kicad_pcb")]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=300, check=False)
        if not report.exists():
            return {"ok": False, "message": f"DRC を実行できませんでした：{(completed.stderr or completed.stdout).strip()[-400:]}"}
        data = json.loads(report.read_text(encoding="utf-8"))
        if data.get("kicad_version") != version:
            return {"ok": False, "message": "DRC 結果の KiCad バージョンが実行環境と一致しません。"}
    nets = set(map(str, args.get("nets") or []))

    def entry(violation: dict[str, Any]) -> dict[str, Any]:
        items = violation.get("items", [])
        return {"type": violation.get("type"), "severity": violation.get("severity"), "description": violation.get("description"),
                "items": [item.get("description") for item in items][:3],
                "at_mm": [[round(item["pos"]["x"], 2), round(item["pos"]["y"], 2)] for item in items if "pos" in item][:2]}

    def wanted(violation: dict[str, Any]) -> bool:
        return not nets or any(any(net in str(item.get("description", "")) for net in nets) for item in violation.get("items", []))

    # Library checks say nothing about the copper; they are counted, not listed, unless asked for.
    library = [v for v in data.get("violations", []) if str(v.get("type", "")).startswith("lib_")]
    violations = [v for v in data.get("violations", []) if wanted(v) and (args.get("include_library") or v not in library)]
    unconnected = [v for v in data.get("unconnected_items", []) if wanted(v)]
    by_type: dict[str, int] = {}
    for violation in violations:
        by_type[violation.get("type", "?")] = by_type.get(violation.get("type", "?"), 0) + 1
    errors = sum(1 for v in violations if v.get("severity") == "error")
    rules = "プロジェクトの規則" + ("・独自ルール" if ".kicad_dru" in copied else "") if ".kicad_pro" in copied else "基板の規則（プロジェクトファイルなし）"
    return {"ok": True, "message": f"DRC（{rules}）：違反 {len(violations)} 件（エラー {errors}）、未接続 {len(unconnected)} 件",
            "errorCount": errors, "unconnectedCount": len(unconnected), "byType": by_type, "libraryWarningsHidden": 0 if args.get("include_library") else len(library), "violations": [entry(v) for v in violations[:40]], "unconnected": [entry(v) for v in unconnected[:20]],
            "note": "KiCad の画面のマーカーは更新しません。画面で見るには KiCad の DRC を実行してください" if violations or unconnected else ""}
