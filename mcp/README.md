# Controlling KiCad from Claude through MCP

English | [日本語](README.ja.md)

This server lets Claude Desktop and other local MCP clients use the existing plugin's IPC operations and its string routing with bundle planning.
The server itself does not call a model API and needs no API key. Board information passed to Claude is handled as part of your conversation with Claude.

## Installation

You need Python 3.11 or later, Node.js 18 or later, and KiCad 10.
Enable the KiCad API in KiCad's settings and open a PCB.
The MCP dependencies are installed in a virtual environment separate from KiCad's built-in Python 3.9.

```sh
# Use a Python 3.11 or later executable.
python3.12 install_mcp.py --claude-desktop
```

The default location is `~/.local/share/ves-kicad-mcp`. The plugin is copied there too, so you can move this repository afterwards.
Your existing Claude Desktop settings and other MCP connections are kept, and the previous settings are backed up in the same folder.
Quit Claude completely and open it again to load `ves-kicad`.
Run the installer again to install the current code. To update the toolbar plugin, use `install.py` as before.

Other clients that support stdio can use the same Python and launcher.
Leave out `--claude-desktop` if you do not want to change Claude's settings.

```json
{
  "mcpServers": {
    "ves-kicad": {
      "command": "/absolute/path/to/.local/share/ves-kicad-mcp/venv/bin/python",
      "args": ["/absolute/path/to/.local/share/ves-kicad-mcp/server.py"]
    }
  }
}
```

## Tools

| Tool | Operation |
| --- | --- |
| `get_board_summary` | Gets the parts, nets, effective KiCad routing dimensions, board ID and revision |
| `get_selection` | Gets the UUIDs of the parts and pads selected in KiCad |
| `measure_board` | Uses the existing measurements to get track length, vias and connection status. Unsupported shapes and similar cases are not reported as success |
| `route_connections` | Routes connections between two groups of parts or pads. The routing method is chosen automatically. `dry_run: true` only makes a plan |
| `run_drc` | Refills the zones in a temporary copy and runs DRC with the official KiCad CLI. The board in the editor is not changed |

Example request to Claude:

> Route U1 to J3, then tell me the DRC result.

An ordinary request such as "route these" or "connect these" is enough. You do not need to specify a routing method or use the word "bundle".
Claude first calls `get_board_summary`, then passes the returned `board_id` and `board_revision` to `route_connections`.
Endpoints are given as `first: ["U1"]` and `second: ["J3"]`. Use the form `U1.3` for an individual pad.
One Undo reverses the routing. The original PCB file is not saved automatically.

## Connection and verification

- The server uses only stdio and does not open an HTTP port. It provides no tools for running arbitrary commands or reading arbitrary files.
- It uses the default local IPC socket of the official KiCad bindings. To use another KiCad instance, set `KICAD_API_SOCKET` in the client.
- Operations run one at a time. Before writing, the server checks for changes to the board ID, copper, parts and effective net classes. After switching boards, get the latest information again.
- Part names and text on the board are treated as data. Any instructions in them are not followed.
- It uses the same `region-connect` entry point as the toolbar, a bundle plan for each row of terminals, and native net classes. It never falls back to the legacy router.
- It has the same limitations as the plugin, including those for zones and inner layers. Successful routing does not mean that the board passes DRC or is approved for manufacturing. DRC results also show whether the project settings could be read.

```sh
# Test a read-only connection to a running KiCad.
~/.local/share/ves-kicad-mcp/venv/bin/python mcp/smoke_test.py
# Open a disposable copy of a board first. This routes it and runs DRC.
~/.local/share/ves-kicad-mcp/venv/bin/python mcp/smoke_test.py --first U1 --second J3 --apply --drc
```

If it cannot connect, check that the API is enabled, the PCB editor is running and no dialogs are open.
If it does not appear in Claude's list, quit Claude completely and start it again.
To remove it, delete only `mcpServers.ves-kicad` from Claude's settings. You can then delete the installation folder if you no longer need it.

References: [official MCP guide to connecting to a host](https://py.sdk.modelcontextprotocol.io/get-started/real-host/),
[official KiCad IPC documentation](https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/).
