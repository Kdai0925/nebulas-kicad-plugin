"""Installs the KiCad plugin into KiCad's per-user plugin folder.

    python3 install.py            # newest KiCad version folder found (9.0 or later)
    python3 install.py --kicad-version 9.0

The routing program is already built (plugin/dist), so no npm or build step is needed. Node.js 18 or later must be
installed. KICAD_DOCUMENTS_HOME overrides the KiCad documents folder, as in KiCad itself.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

IDENTIFIER = "studio.vibeengineering.regionconnect"
SOURCE = Path(__file__).resolve().parent / "plugin"


def documents_home() -> Path:
    configured = os.environ.get("KICAD_DOCUMENTS_HOME")
    if configured:
        return Path(configured).expanduser()
    if platform.system() == "Linux":
        return Path.home() / ".local" / "share" / "KiCad"
    return Path.home() / "Documents" / "KiCad"


def installed_versions(home: Path) -> list[str]:
    found = [p.name for p in home.iterdir() if p.is_dir() and re.fullmatch(r"\d+\.\d+", p.name)] if home.is_dir() else []
    return sorted((v for v in found if int(v.split(".")[0]) >= 9), key=lambda v: tuple(map(int, v.split("."))))


def node_version() -> str | None:
    node = os.environ.get("VES_NODE") or shutil.which("node")
    if not node:
        return None
    try:
        return subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip() or None
    except OSError:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Install the Vibe Engineering Routing plugin into KiCad.")
    parser.add_argument("--kicad-version", help="KiCad version folder such as 9.0 or 10.0 (default: newest found)")
    args = parser.parse_args()

    if not (SOURCE / "dist" / "region-connect.mjs").is_file():
        print(f"The routing program is missing: {SOURCE / 'dist' / 'region-connect.mjs'}", file=sys.stderr)
        return 1
    home = documents_home()
    versions = installed_versions(home)
    version = args.kicad_version or (versions[-1] if versions else None)
    if not version:
        print(f"No KiCad 9 or later folder in {home}. Start KiCad once, or pass --kicad-version.", file=sys.stderr)
        return 1

    target = home / version / "plugins" / IDENTIFIER
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"))
    print(f"Installed to {target}")

    node = node_version()
    print(f"Node.js: {node}" if node else "Node.js was not found. Install Node.js 18 or later before routing.")
    print("In KiCad: Preferences > Plugins > enable the KiCad API, then restart KiCad.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
