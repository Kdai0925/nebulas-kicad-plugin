"""Action: staged AI placement. The system leads the stages (parts fixed by the specification and cabling, block cores,
supply parts, the rest), read from the board's references, values, descriptions, pin types and net names; the AI places
one part at a time and the host checks the outline, cutouts, overlaps and the project's copper-to-edge clearance.
Connectors stay where the board draws them. Every move is one undo step. Routing is left
alone: tracks of moved parts stay where they were."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from kipy.geometry import Angle, Vector2

from assistant_core import api_settings
from board_edit import push
from connect_regions import kicad_board_rules
from region_connect_common import notify, open_board, progress, run_router

TITLE = "AIで段階的に配置"


def default_track_pitch(board: Any) -> int | None:
    """One track and its clearance in the project's Default net class (.kicad_pro): the room a fan-out track takes."""
    try:
        project = board.get_project()
        path = Path(str(project.path)) / f"{project.name or Path(str(board.name)).stem}.kicad_pro"
        classes = json.loads(path.read_text(encoding="utf-8"))["net_settings"]["classes"]
        default = next(c for c in classes if c.get("name") == "Default")
        return round((float(default["track_width"]) + float(default["clearance"])) * 1_000_000)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, StopIteration):
        return None


def main() -> None:
    key, _ = api_settings()
    if not key:
        notify("APIキーがありません。環境変数 OPENAI_API_KEY か設定ファイルの \"openai_api_key\" に設定してください。", TITLE)
        return
    with progress(TITLE, "段階ごとにAIが部品を配置しています…（部品数に応じて数分かかります）"):
        board = open_board()
        snapshot = board.get_as_string()
        request = {"mode": "staged-place", "boardText": snapshot}
        board_rules = kicad_board_rules(board)
        edge = board_rules.get("edgeClearanceNm")
        if edge is not None:
            request["copperEdgeClearanceNm"] = edge
        hole = board_rules.get("holeClearanceNm")
        if hole is not None:
            request["holeClearanceNm"] = hole
        pitch = default_track_pitch(board)
        if pitch is not None:
            request["trackPitchNm"] = pitch
        result = run_router(request, env={"OPENAI_API_KEY": key}, timeout=3600)
        if result.get("ok"):
            if board.get_as_string() != snapshot:
                raise RuntimeError("配置中に基板が変更されました。現在の基板で実行し直してください。")
            by_uuid = {str(fp.id.value).lower(): fp for fp in board.get_footprints()}
            moved = []
            for move in result.get("moves", []):
                footprint = by_uuid.get(str(move["uuid"]).lower())
                if footprint is None:
                    raise RuntimeError(f"{move['reference']} が基板にありません")
                footprint.position = Vector2.from_xy(int(move["xNm"]), int(move["yNm"]))
                footprint.orientation = Angle.from_degrees(float(move["rotationDeg"]))
                moved.append(footprint)
            if moved:
                push(board, TITLE, update=moved)
    notify(result.get("message", ""), TITLE)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - every failure is reported to the user
        notify(f"配置できませんでした：{error}", TITLE)
