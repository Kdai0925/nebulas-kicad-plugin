"""The AI assistant's core: a model that uses the plugin's own functions as tools (board summary, region connect,
whole-board routing, pin optimization, a dry run that explains unrouted nets). The chat window (assistant_window.py) calls
chat(); it talks to the KiCad instance that started it (KICAD_API_SOCKET / KICAD_API_TOKEN inherited from the plugin action).
The OpenAI API key comes from OPENAI_API_KEY or ~/.config/ves-kicad-plugin/config.json and is never logged or shown.
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import board_edit
import board_items
import conductor_tools
import snapshots
from region_connect_common import apply_copper, open_board, run_router
from connect_regions import kicad_rules

PLUGIN_DIR = Path(__file__).resolve().parent
CONFIG = Path.home() / ".config" / "ves-kicad-plugin" / "config.json"
DEFAULT_MODEL = "gpt-4o-mini"  # the app assistant's model
# Enough rounds to route, measure, compare and go back a few times in one request.
MAX_TOOL_ROUNDS = 40
# One board operation at a time: KiCad applies them in order and undo stays readable.
BOARD_LOCK = threading.Lock()
# The last vision diagnosis's candidates (geometry the model does not see), for apply_candidate.
CANDIDATES: dict[str, dict[str, Any]] = {}

SYSTEM_PROMPT = """あなたは KiCad の PCB エディターで動く配線アシスタントです。開いている基板について質問に答え、頼まれた操作を道具で実行します。
- 基板の部品やネットは、推測せず必ず get_board_summary で確かめてから答えてください。
- 「U1とJ3を配線して」「ADSとJ3をつないで」のような普通の依頼で実行してください。「束」「アルゴリズム名」「ツール名」や内部IDを利用者に指定させないでください。配線方法は内部で選びます。
- 部品名は基板情報から参照記号に対応させ、対象や電気的な接続意図が曖昧なときだけ確認してください。2つの部品・部品群の間は connect_regions、全体の未配線は route_board を使ってください。結果は部品名・接続数・残った問題で説明し、実行結果なしに配線完了とは答えないでください。
- 操作は道具で行います：connect_regions（2つの範囲のピンを束でつなぐ）、route_board（未配線のネットを配線）、optimize_pins（束が交差しないようにピンを付け替える）。
- 部品カタログの規則で電気的に許されるピンの付け替えやモーターの極性の入れ替えは、確認せずに行ってかまいません（道具が規則を守ります）。
- 「なぜ引けないか」には explain_unrouted（基板を変えずに試しに配線する）の結果に基づいて答えてください。最大長などの決まりで断られた場合はそう伝えてください。
- 操作の結果は、変わったこと（配線した本数、付け替えたピン、残った線と理由）を短く日本語で伝えてください。元に戻すには KiCad で ⌘Z です。
- 「配線や配置に問題はないか」「どう直すとよいか」には diagnose_board（基板を画像にして調べる視覚診断）を使ってください。注意点はシステムが見つけ、画像のAIは候補から選ぶだけです。verification が REJECTED の提案は採らず、ACCEPTED のものを優先順に伝えてください。診断は提案で、基板は変えません。
- 細かい直し：move_part（部品の移動・回転）、remove_routing（配線を消す）、reroute_nets（指定したネットを消して引き直す）、route_path（座標を指定して引く）、set_track_width（線幅）、add_via（ビア）。視覚診断の候補（例 "P1a"）は apply_candidate でシステムが計算したとおりに実行できます。
- 部品を動かしたら、つながっていた配線は元の位置に残るので reroute_nets で引き直してください。route_path・set_track_width・add_via・apply_candidate は、基板を変える前にクリアランス（プロジェクトの規則、無ければ配線器の既定）を確かめ、足りなければ基板を変えずに、近づきすぎる位置・相手・必要な距離を返します。そのときは、返ってきた必要な距離をあけるように点・線幅・位置を選び直してからもう一度実行し、選び直せなければ利用者に伝えてください。点を選ぶ前に probe_passage で通り道の幅を調べると、断られにくくなります。変えたあとは run_drc で最終確認してください。結果に warning があれば必ず伝えてください。
- 配線を試すときは、先に save_snapshot で今の状態を保存し、操作のあと compare_snapshots で比べ、悪くなったら restore_snapshot で戻してください。良し悪しは未接続のネット数→ビア数→配線長の順で判断します。
- reroute_nets では、配線器の結果が悪いネットに order（先に引く順）・layers（使う層）・waypoints（部品のどちら側を通すか）で指示して引き直せます。手で座標を描く route_path より先にこちらを試してください。
- 通過点や層を決める前に probe_passage で、その通り道に線が何本通るかを確かめてください（推測で座標を決めない）。
- GND などの面は add_zone でベタにします。部品や配線を変えたら refill_zones で塗り直してから run_drc で確かめてください。
- 一部分だけ直すときは list_tracks で id を調べ、remove_tracks でその区間だけ消してから引き直してください。
- 結果に busy があれば、KiCad で操作中のツールを Esc で終えるかダイアログを閉じてから頼み直すよう、利用者に伝えてください。
- 座標は mm で、KiCad の基板の座標（get_board_summary と同じ）です。
- 範囲は部品の参照記号（例 "U1"）か、ピン（例 "U1.L2"）で指定します。
""" + conductor_tools.PROMPT

NETS = {"type": "array", "items": {"type": "string"}, "description": "ネット名"}

TOOLS = [
    {"type": "function", "function": {"name": "get_board_summary", "description": "開いている基板の部品・ネット・各ネットのつながりと線幅・既存の配線を返す。",
     "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "connect_regions", "description": "2つの部品・部品群・パッド群の間にある同じネットの接続を配線する。「U1とJ3を配線して」のような通常の依頼に使う。配線方法は内部で自動決定し、基板に配線を追加する。",
     "parameters": {"type": "object", "properties": {
         "first": {"type": "array", "items": {"type": "string"}, "description": "接続元の部品：参照記号（\"U3\"）かピン（\"U3.L9\"）。基板情報から解決する"},
         "second": {"type": "array", "items": {"type": "string"}, "description": "接続先の部品：参照記号かピン。基板情報から解決する"}},
         "required": ["first", "second"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "route_board", "description": "未配線のネットを配線して基板に追加する。parts を指定すると、その部品につながるネットだけ。ピンの付け替えも行う。planner=ai で AI計画（自動計画の核に、層・通す側・順番・ネットの役割の判断をAIが加え、システムが検証する）、既定は自動計画。",
     "parameters": {"type": "object", "properties": {"parts": {"type": "array", "items": {"type": "string"}, "description": "対象の参照記号（省略で全体）"},
         "planner": {"type": "string", "enum": ["auto", "ai"], "description": "計画器。既定は auto（自動計画）"}},
         "additionalProperties": False}}},
    {"type": "function", "function": {"name": "optimize_pins", "description": "配線はせず、束が交差しないようにマイコンのピンとモーターのチャネル・極性を付け替える（基板のパッドのネットを書き換える）。",
     "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "diagnose_board", "description": "基板を画像にして視覚診断する（オントロジーと規則で検査済み）。improve：システムが見つけた注意点（迂回・輪・段差・狭い通路・ピンの不一致）と改善候補から、採る候補と直す順番を返す。free：画像から問題を自由に洗い出す。基板は変えない。1〜数分かかる。",
     "parameters": {"type": "object", "properties": {"kind": {"type": "string", "enum": ["improve", "free"], "description": "既定は improve"}},
         "additionalProperties": False}}},
    {"type": "function", "function": {"name": "move_part", "description": "部品を動かす・回す。x_mm/y_mm で絶対位置、dx_mm/dy_mm でずらす、rotate_deg で今から回す、rotation_deg で角度を指定。ロックされた部品は動かさない。配線は動かない。",
     "parameters": {"type": "object", "properties": {"reference": {"type": "string"}, "x_mm": {"type": "number"}, "y_mm": {"type": "number"},
         "dx_mm": {"type": "number"}, "dy_mm": {"type": "number"}, "rotate_deg": {"type": "number"}, "rotation_deg": {"type": "number"}},
         "required": ["reference"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "remove_routing", "description": "指定したネット（または部品につながるネット）の配線とビアを消す。",
     "parameters": {"type": "object", "properties": {"nets": NETS, "parts": {"type": "array", "items": {"type": "string"}, "description": "参照記号"}},
         "additionalProperties": False}}},
    {"type": "function", "function": {"name": "reroute_nets", "description": "指定したネットの今の配線を外して、配線器で引き直す（1回の取り消しで戻せる）。引けなかったネットは元のまま。order・layers・waypoints で配線器の計画に指示できる（省略時は配線器の計画のまま）。",
     "parameters": {"type": "object", "properties": {"nets": NETS,
         "order": {"type": "array", "items": {"type": "string"}, "description": "先に引くネットの順番（ネット名）。残りは配線器の順"},
         "layers": {"type": "array", "items": {"type": "object", "properties": {"net": {"type": "string"},
             "layers": {"type": "array", "items": {"type": "string", "enum": ["F.Cu", "B.Cu"]}}}, "required": ["net", "layers"]},
             "description": "ネットごとに先に試す層。ほかの層も後で試す"},
         "waypoints": {"type": "array", "items": {"type": "object", "properties": {"net": {"type": "string"},
             "points": {"type": "array", "items": {"type": "object", "properties": {"x_mm": {"type": "number"}, "y_mm": {"type": "number"}},
                 "required": ["x_mm", "y_mm"]}}}, "required": ["net", "points"]},
             "description": "ネットごとの通過点（部品のどちら側を通すか）。通れなければ通過点なしで引く"}},
         "required": ["nets"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "probe_passage", "description": "2点を結ぶ直線の通り道に、配線器と同じ網目で、線が何本通るかを調べる。横切る狭いところ（ゲート）ごとの幅と本数、一番狭いところ、障害物を横切るか。net を指定するとそのネットの線幅・クリアランスで数える。基板は変えない。",
     "parameters": {"type": "object", "properties": {"x1_mm": {"type": "number"}, "y1_mm": {"type": "number"}, "x2_mm": {"type": "number"}, "y2_mm": {"type": "number"},
         "layer": {"type": "string", "enum": ["F.Cu", "B.Cu"]}, "net": {"type": "string"}, "width_mm": {"type": "number"}},
         "required": ["x1_mm", "y1_mm", "x2_mm", "y2_mm"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "list_zones", "description": "ベタ（銅のゾーン）の一覧：id・ネット・層・優先度・塗り済みか・範囲。基板は変えない。",
     "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "add_zone", "description": "ネットのベタを1つの層に置き、塗る。area を省略すると基板全体（外形で切られる）。GND などの面に使う。",
     "parameters": {"type": "object", "properties": {"net": {"type": "string"}, "layer": {"type": "string", "enum": ["F.Cu", "B.Cu"]},
         "area": {"type": "object", "properties": {"x1_mm": {"type": "number"}, "y1_mm": {"type": "number"}, "x2_mm": {"type": "number"}, "y2_mm": {"type": "number"}},
             "required": ["x1_mm", "y1_mm", "x2_mm", "y2_mm"], "description": "長方形の範囲（2つの角、mm）"}, "priority": {"type": "integer", "description": "重なったとき大きい方が優先"}, "clearance_mm": {"type": "number"}},
         "required": ["net", "layer"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "remove_zones", "description": "ベタを消す：ids（list_zones の id）か nets で指定、layer で層を絞れる。",
     "parameters": {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string"}}, "nets": NETS,
         "layer": {"type": "string", "enum": ["F.Cu", "B.Cu"]}}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "refill_zones", "description": "すべてのベタを塗り直す（配線や部品を変えたあとに）。",
     "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "list_tracks", "description": "線の区間とビアを id つきで返す（ネット・層・端点・長さ）。nets・layer・area で絞れる。remove_tracks で1本ずつ消すときに使う。基板は変えない。",
     "parameters": {"type": "object", "properties": {"nets": NETS, "layer": {"type": "string", "enum": ["F.Cu", "B.Cu"]}, "area": {"type": "object", "properties": {"x1_mm": {"type": "number"}, "y1_mm": {"type": "number"}, "x2_mm": {"type": "number"}, "y2_mm": {"type": "number"}},
             "required": ["x1_mm", "y1_mm", "x2_mm", "y2_mm"], "description": "長方形の範囲（2つの角、mm）"}},
         "additionalProperties": False}}},
    {"type": "function", "function": {"name": "remove_tracks", "description": "線の区間・ビアを1つずつ消す：ids（list_tracks の id）か、area（範囲に端が入るもの、nets・layer で絞れる）。ネット全体を消す remove_routing より細かい。",
     "parameters": {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string"}}, "area": {"type": "object", "properties": {"x1_mm": {"type": "number"}, "y1_mm": {"type": "number"}, "x2_mm": {"type": "number"}, "y2_mm": {"type": "number"}},
             "required": ["x1_mm", "y1_mm", "x2_mm", "y2_mm"], "description": "長方形の範囲（2つの角、mm）"}, "nets": NETS,
         "layer": {"type": "string", "enum": ["F.Cu", "B.Cu"]}}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "measure_board", "description": "今の基板の数値：つながったネット数・未接続のネット・配線長・ビア数。nets を指定するとそのネットごとの値も返す。基板は変えない。",
     "parameters": {"type": "object", "properties": {"nets": NETS}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "save_snapshot", "description": "今の配線・ビア・ピンの割り当てを名前を付けて保存し、その数値を返す。試す前に保存しておくと比べたり戻したりできる。",
     "parameters": {"type": "object", "properties": {"name": {"type": "string", "description": "省略すると「案1」「案2」…"}}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "compare_snapshots", "description": "保存した2つの状態（after を省略すると今の基板）を比べ、未接続・配線長・ビア数の差と、どちらが良いか（未接続が少ない→ビアが少ない→短い）を返す。",
     "parameters": {"type": "object", "properties": {"before": {"type": "string"}, "after": {"type": "string", "description": "省略で今の基板（\"現在\"）"}},
         "required": ["before"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "restore_snapshot", "description": "配線・ビア・ピンの割り当てを保存した状態に戻す（1回の取り消しで戻せる）。部品の位置は戻さない。",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "route_path", "description": "1つのネットを、指定した点を順に結ぶ経路で引く。点ごとに層を変えるとそこにビアを打つ。replace で今の配線を消してから引く。引く前にクリアランスを確かめ、足りなければ引かずに、近づきすぎる位置・相手・必要な距離を返す。",
     "parameters": {"type": "object", "properties": {"net": {"type": "string"}, "layer": {"type": "string", "enum": ["F.Cu", "B.Cu"]},
         "points": {"type": "array", "items": {"type": "object", "properties": {"x_mm": {"type": "number"}, "y_mm": {"type": "number"},
             "layer": {"type": "string", "enum": ["F.Cu", "B.Cu"]}}, "required": ["x_mm", "y_mm"]}},
         "width_mm": {"type": "number"}, "replace": {"type": "boolean"}}, "required": ["net", "points"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "set_track_width", "description": "指定したネットの線をすべて指定の幅にする。変える前に、その幅でのクリアランスを確かめ、足りなければ変えずに理由を返す。",
     "parameters": {"type": "object", "properties": {"nets": NETS, "width_mm": {"type": "number"}}, "required": ["nets", "width_mm"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "add_via", "description": "指定した位置にネットのビアを打つ。径と穴は省略すると同じネット（無ければ基板）の既存のビアに合わせる。打つ前にクリアランス（銅箔と穴）を確かめ、足りなければ打たずに理由を返す。",
     "parameters": {"type": "object", "properties": {"net": {"type": "string"}, "x_mm": {"type": "number"}, "y_mm": {"type": "number"},
         "diameter_mm": {"type": "number"}, "drill_mm": {"type": "number"}}, "required": ["net", "x_mm", "y_mm"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "apply_candidate", "description": "直前の視覚診断の改善候補（例 \"P1a\"）を実行する。引き直しは候補の経路で（引く前にクリアランスを確かめ、足りなければ引かない）、移動・回転は部品を動かす（そのネットは reroute_nets で引き直す）。",
     "parameters": {"type": "object", "properties": {"candidate_id": {"type": "string"}}, "required": ["candidate_id"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "run_drc", "description": "KiCad の DRC（kicad-cli）を今の基板（保存前でも）に実行し、違反と未接続を種類・位置つきで返す。nets で関係するネットに絞れる。部品ライブラリの警告は既定で件数だけ。基板は変えない。",
     "parameters": {"type": "object", "properties": {"nets": NETS, "include_library": {"type": "boolean"}}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "explain_unrouted", "description": "基板を変えずに試しに全体を配線し、配線しきれない枝とその理由を返す。",
     "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
]
TOOLS += conductor_tools.TOOLS


def api_settings() -> tuple[str | None, str]:
    key, model = os.environ.get("OPENAI_API_KEY"), DEFAULT_MODEL
    try:
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        key = key or config.get("openai_api_key")
        model = config.get("model") or model
    except (OSError, ValueError):
        pass
    return key, model


def items_of(names: list[str]) -> list[dict[str, str]]:
    """References ("U1") and pins ("U1.L2") as selection items for the router."""
    items = []
    for name in names:
        reference, _, pad = str(name).strip().partition(".")
        items.append({"kind": "padRef", "reference": reference, "padNumber": pad} if pad else {"kind": "reference", "reference": reference})
    return items


def summarize(result: dict[str, Any]) -> dict[str, Any]:
    """What the model needs of a routing result (no geometry)."""
    return {"ok": result.get("ok"), "message": result.get("message"), "tracksAdded": len(result.get("tracks", [])),
            "viasAdded": len(result.get("vias", [])), "padNetChanges": result.get("padNetChanges", []),
            "unrouted": [r for r in result.get("routes", []) if r.get("status") != "ROUTED"]}


# Tools that only read the board (save_snapshot keeps its copy in memory): safe to run again when KiCad was busy.
READ_ONLY = conductor_tools.READ_ONLY | {"probe_passage", "list_zones", "list_tracks", "get_board_summary", "measure_board", "save_snapshot", "compare_snapshots", "run_drc", "explain_unrouted", "diagnose_board"}
BUSY_WAIT_S = 15
NETWORK_ATTEMPTS = 3


def is_busy(error: BaseException) -> bool:
    """KiCad answers AS_BUSY while an interactive tool (routing, moving), a dialog or a zone fill is running."""
    try:
        from kipy.errors import ApiError
        from kipy.proto.common import ApiStatusCode
    except ImportError:
        return False
    return isinstance(error, ApiError) and error.code == ApiStatusCode.AS_BUSY


def run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + BUSY_WAIT_S
    while True:
        try:
            return run_tool_once(name, args)
        except Exception as error:  # noqa: BLE001 - only KiCad's busy answer is handled here
            if not is_busy(error):
                raise
            if name not in READ_ONLY or time.monotonic() > deadline:
                return {"ok": False, "busy": True, "message": "KiCad が操作中のため実行できませんでした（基板は変えていません）。"
                        "配線・移動などのツールを Esc で終えるか、開いているダイアログを閉じてから、もう一度頼んでください"}
            time.sleep(0.5)


def run_tool_once(name: str, args: dict[str, Any]) -> dict[str, Any]:
    with BOARD_LOCK:
        board = open_board()
        text = board.get_as_string()
        if name == "get_board_summary":
            return run_router({"mode": "board-summary", "boardText": text})
        if name == "connect_regions":
            # Natural requests use the same native dimensions and planned routing as the toolbar and MCP.
            result = run_router({"mode": "region-connect", "boardText": text, **kicad_rules(board),
                                 "first": items_of(args.get("first", [])), "second": items_of(args.get("second", []))})
            if result.get("ok"):
                apply_copper(board, result, "AIアシスタント：範囲で囲って接続")
            return summarize(result)
        if name == "route_board":
            selection = items_of(args.get("parts", []))
            planner = "ai" if args.get("planner") == "ai" else "auto"
            env = {"OPENAI_API_KEY": api_settings()[0] or ""} if planner == "ai" else None
            result = run_router({"mode": "auto-route", "boardText": text, "selection": selection, "allowPinSwaps": True,
                                 "planner": planner, **kicad_rules(board)}, env=env, timeout=1200)
            if result.get("ok"):
                apply_copper(board, result, "AIアシスタント：全体を自動配線")
            return summarize(result)
        if name == "optimize_pins":
            result = run_router({"mode": "optimize-pins", "boardText": text})
            if result.get("ok"):
                apply_copper(board, result, "AIアシスタント：ピンを最適化")
            return summarize(result)
        if name == "diagnose_board":
            key, _ = api_settings()
            result = run_router({"mode": "vision", "boardText": text, "kind": args.get("kind", "improve"), "python": sys.executable,
                               "rasterizer": str(PLUGIN_DIR / "rasterize-vision-svg.py")}, env={"OPENAI_API_KEY": key or ""}, timeout=900)
            CANDIDATES.clear()
            CANDIDATES.update(result.pop("candidateActions", None) or {})
            return result
        edits = {"move_part": board_edit.move_part, "remove_routing": board_edit.remove_routing, "reroute_nets": board_edit.reroute_nets,
                 "route_path": board_edit.route_path, "run_drc": board_edit.run_drc, "set_track_width": board_edit.set_track_width, "add_via": board_edit.add_via}
        items = {"probe_passage": board_items.probe_passage, "list_zones": board_items.list_zones, "add_zone": board_items.add_zone,
                 "remove_zones": board_items.remove_zones, "refill_zones": board_items.refill_zones, "list_tracks": board_items.list_tracks,
                 "remove_tracks": board_items.remove_tracks}
        if name in items:
            return items[name](board, args)
        states = {"measure_board": snapshots.measure_board, "save_snapshot": snapshots.save_snapshot,
                  "compare_snapshots": snapshots.compare_snapshots, "restore_snapshot": snapshots.restore_snapshot}
        if name in states:
            return states[name](board, args)
        if name in edits:
            return edits[name](board, args)
        if name == "apply_candidate":
            candidate_id = str(args.get("candidate_id", ""))
            if candidate_id not in CANDIDATES:
                return {"ok": False, "message": f"候補 {candidate_id} がありません。先に diagnose_board を実行してください"}
            return board_edit.apply_candidate(board, CANDIDATES[candidate_id], candidate_id)
        if name in conductor_tools.HANDLERS:
            return conductor_tools.HANDLERS[name](board, args)
        if name == "explain_unrouted":
            return summarize(run_router({"mode": "auto-route", "boardText": text, "allowPinSwaps": True, **kicad_rules(board)}))
    return {"ok": False, "message": f"知らない道具です：{name}"}


def tls_context() -> ssl.SSLContext:
    """KiCad's bundled Python looks for CA certificates in a folder that does not exist (CERTIFICATE_VERIFY_FAILED): use
    certifi's bundle, else macOS's own, else the default."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except (ImportError, OSError):
        pass
    if Path("/etc/ssl/cert.pem").exists():
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()


def call_model(messages: list[dict[str, Any]], key: str, model: str) -> dict[str, Any]:
    body = json.dumps({"model": model, "messages": messages, "tools": TOOLS}).encode("utf-8")
    request = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    # A dropped name lookup or connection (Wi-Fi waking up, a moment without network) is tried again a few times.
    for attempt in range(NETWORK_ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=120, context=tls_context()) as response:
                return json.loads(response.read().decode("utf-8"))["choices"][0]["message"]
        except urllib.error.HTTPError as error:
            if error.code in (429, 500, 502, 503, 504) and attempt + 1 < NETWORK_ATTEMPTS:
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"AIの呼び出しに失敗しました（HTTP {error.code}）") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            if attempt + 1 < NETWORK_ATTEMPTS:
                time.sleep(2 * (attempt + 1))
                continue
            reason = getattr(error, "reason", error)
            raise RuntimeError(f"OpenAI に接続できませんでした（{reason}）。ネットワークを確かめてから、もう一度頼んでください") from None
    raise RuntimeError("OpenAI に接続できませんでした")


def chat(history: list[dict[str, str]]) -> dict[str, Any]:
    key, model = api_settings()
    if not key:
        return {"reply": f"APIキーがありません。環境変数 OPENAI_API_KEY か {CONFIG} の \"openai_api_key\" に設定してください。", "actions": []}
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += [{"role": m["role"], "content": str(m["content"])[:4000]} for m in history[-20:] if m.get("role") in ("user", "assistant")]
    actions: list[dict[str, Any]] = []
    for _ in range(MAX_TOOL_ROUNDS):
        message = call_model(messages, key, model)
        calls = message.get("tool_calls") or []
        if not calls:
            return {"reply": message.get("content") or "", "actions": actions}
        messages.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
                output = run_tool(name, args)
            except Exception as error:  # noqa: BLE001 - the model and the user see the failure
                args, output = {}, {"ok": False, "message": f"{error}"}
            message = output.get("message") if isinstance(output, dict) else None
            if isinstance(output, dict) and output.get("image"):
                message = f"{message}（画像：{output['image']}）"
            actions.append({"tool": name, "args": args, "message": message})
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(output, ensure_ascii=False)[:20000]})
    return {"reply": "道具の呼び出しが多すぎたので、ここで止めました。依頼を分けてください。", "actions": actions}
