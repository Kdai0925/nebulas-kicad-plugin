"""Real MCP/IPC smoke test. Run against a disposable board copy for --apply. No model API is used."""

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main(args: argparse.Namespace) -> None:
    async with stdio_client(StdioServerParameters(command=sys.executable, args=[str(args.server)])) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=960)) as session:
            await session.initialize()
            tools = await session.list_tools()
            print(json.dumps({"tools": [tool.name for tool in tools.tools]}))

            async def call(name: str, values: dict | None = None) -> dict:
                result = await session.call_tool(name, values or {})
                if result.isError:
                    raise RuntimeError(str(result.content))
                if result.structuredContent is None:
                    raise RuntimeError("Missing structured MCP result")
                return result.structuredContent

            summary = await call("get_board_summary")
            print(json.dumps({"board": summary["board_name"], "parts": len(summary.get("parts", [])),
                              "copper": summary.get("existingCopper")}, ensure_ascii=False))
            if args.first and args.second:
                result = await call("route_connections", {"first": args.first, "second": args.second,
                                    "board_id": summary["board_id"], "board_revision": summary["board_revision"],
                                    "dry_run": not args.apply})
                print(json.dumps(result, ensure_ascii=False))
            if args.drc:
                result = await call("run_drc")
                print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, default=Path(__file__).resolve().with_name("server.py"))
    parser.add_argument("--first", nargs="+")
    parser.add_argument("--second", nargs="+")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--drc", action="store_true")
    asyncio.run(main(parser.parse_args()))
