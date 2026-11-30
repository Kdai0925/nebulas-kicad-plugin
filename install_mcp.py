"""Install an isolated local MCP runtime and optionally register it with Claude Desktop."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
import venv
from pathlib import Path

SOURCE = Path(__file__).resolve().parent


def claude_config_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Claude/claude_desktop_config.json"
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "Claude/claude_desktop_config.json"
    return Path.home() / ".config/Claude/claude_desktop_config.json"


def register_claude(path: Path, command: str, script: str, server_name: str = "ves-kicad") -> None:
    # Preserve other MCP servers and application settings. Never print config contents or credentials.
    if path.is_symlink():
        raise ValueError("Claude設定ファイルがシンボリックリンクのため更新できません。")
    original = path.read_bytes() if path.exists() else None
    config = json.loads(original) if original else {}
    if not isinstance(config, dict) or not isinstance(config.get("mcpServers", {}), dict):
        raise ValueError("Claude設定ファイルの形式が不正です。")
    entry = {"command": command, "args": [script]}
    servers = config.setdefault("mcpServers", {})
    previous = servers.get(server_name)
    if previous and previous != entry:
        raise ValueError(f"別の{server_name}設定が既にあります。既存の接続を確認してください。")
    if previous == entry:
        return
    servers[server_name] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    if original is not None:
        backup = path.with_name(path.name + ".backup-" + uuid.uuid4().hex)
        with backup.open("xb") as file:
            os.chmod(backup, 0o600)
            file.write(original)
    fd, temporary = tempfile.mkstemp(prefix=".ves-mcp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(config, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, default=Path.home() / ".local/share/ves-kicad-mcp")
    parser.add_argument("--claude-desktop", action="store_true", help="Merge the ves-kicad server into Claude Desktop config")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("MCPにはPython 3.11以降が必要です（KiCad内蔵Pythonとは別に実行します）。")
    if not (SOURCE / "plugin/dist/region-connect.mjs").is_file():
        parser.error("plugin/dist/region-connect.mjsが見つかりません。リポジトリを取得し直してください。")
    target = args.prefix.expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    environment = target / "venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(SOURCE / "mcp/requirements.txt")], check=True)
    # Versioned application directories keep an update from replacing files used by a running MCP process.
    application = target / ("app-" + uuid.uuid4().hex)
    application.mkdir()
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "tests")
    for folder in ("plugin", "mcp"):
        shutil.copytree(SOURCE / folder, application / folder, ignore=ignore)
    script = application / "mcp/server.py"
    # Use a stable launcher path in Claude config; replace only a launcher owned by this installer.
    launcher = target / "server.py"
    content = ('"""Installed VES MCP launcher; stdout belongs to JSON-RPC."""\n'
               'import runpy\nimport sys\n'
               f'sys.path.insert(0, {str(script.parent)!r})\n'
               f'runpy.run_path({str(script)!r}, run_name="__main__")\n')
    staged = target / (".launcher-" + uuid.uuid4().hex)
    staged.write_text(content, encoding="utf-8")
    staged.replace(launcher)
    if args.claude_desktop:
        register_claude(claude_config_path(), str(python), str(launcher))
    print(f"Installed MCP server: {launcher}")
    print(f"Python: {python}")
    if args.claude_desktop:
        print("Claude Desktop: ves-kicad registered. Restart Claude to load it.")


if __name__ == "__main__":
    main()
