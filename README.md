# Nebulas KiCad Plugin: Topological Routing

English | [日本語](README.ja.md)

This plugin brings the Nebulas app's topological routing, with bundle planning, to KiCad 10 through its IPC API.
This is the distribution repository. It includes the prebuilt routing program, but not its TypeScript source.

To control KiCad from Claude or another client through a local MCP connection, see the [MCP connection guide](mcp/README.md).

The plugin adds five toolbar buttons. Its buttons, windows and messages are in Japanese; this guide gives each Japanese label with its meaning.

| Button | What it does |
|---|---|
| **部品間を束で接続** (Connect parts as a bundle) | Select parts or pads in a guide window, first on the start side and then on the destination side. The nets they share are routed as a bundle |
| **ピンを最適化** (Optimize pins) | Reassigns microcontroller pins and motor channels and polarity so that bundles do not cross (boards exported from the app). It does not route anything, and pins that already have tracks are not moved |
| **AIアシスタント** (AI assistant) | Opens a chat window where you can ask about the board or request the features above in your own words (see "AI assistant" below) |
| **全体を自動配線** (Route the whole board) | Routes every unrouted net. If parts or pads are selected, it routes only the nets connected to them. It also plans bundles, chooses layers, and uses vias to go around obstacles or drop to the other side |
| **ドラッグで飛び越え（オン/オフ）** (Hop over by dragging, on/off) | Turns on or off rerouting of a track dragged in KiCad, so that it avoids obstacles where you drop it |

## Connecting parts as a bundle

1. Click **部品間を束で接続** on the toolbar
2. In KiCad, click or box-select the parts or pads on the start side, then click **出発を確定** (Confirm start) in the guide window
3. The selection is cleared. Select the destination side in KiCad, then click **束で配線** (Route as a bundle) in the guide window
4. Pins on the same net on both sides are connected. Several nets are routed as one bundle, and a single net as a single track. If they cannot be routed as a bundle, the reason is shown. The new tracks are selected, and one Undo removes them

You can keep using KiCad while selecting; the guide window stays on top. **戻る** (Back) starts again from the start side, and **キャンセル** (Cancel) exits without changing the board. The selection is remembered only for the current operation. If you are updating from the older version with two buttons, restart KiCad to reload the toolbar.

Results appear in a dialog (macOS). On other systems, if a dialog cannot be shown, they are written to `ves-region-connect.log` in the temporary folder.

While connecting a selection, routing the board or optimizing pins, a separate window shows a moving bar and the elapsed seconds. It closes when the work finishes or fails, and the result dialog appears. On macOS the progress window uses the built-in Cocoa, so it does not need wxPython to be installed separately. The bar shows that work is in progress, not how much is complete.

## Routing the whole board

1. To route everything, select nothing. To route only part of the board, select its parts or pads. Then click **全体を自動配線**
2. After a few tens of seconds to several minutes, a dialog shows the result: the number of connections routed, the number of vias added, and the nets that could not be fully routed. The new tracks are selected, and one Undo removes them

- Nets already connected in KiCad are skipped
- Nets with a zone (copper pour), such as GND, are left to the zone and not routed
- When routing a whole board that has no tracks, if there is no pour for nets such as GND, the plugin creates one using the app's rules before routing. Existing KiCad zones are not changed
- Power nets (such as 3V3, VCC and +5V) and GND are inferred from net names. Power nets prefer the front layer
- **Routing the whole of an unrouted board exported from the app, with nothing selected,** runs locally the same process as "Route with the current placement" (現在の配置で配線) in the web app. Pin assignment evaluation, bundle planning, routing, candidate retries, and the checks of exit shapes, the connection graph and KiCad DRC are all shared. Part positions come from the board's current state in KiCad. The circuit is reconstructed from the board and the part catalog, so constraints found only in the web app's original circuit are not carried over
- The shared process checks the generated candidates with KiCad 10's `kicad-cli`. If DRC cannot run or reports errors, the board is not changed. If connections remain unrouted, the result is added for editing, with the number remaining and a note that it does not meet the acceptance criteria. Updating the web app's Design State and manufacturing verification are separate steps
- When routing a selection, or a board that already has copper, the same engine keeps the existing KiCad copper. Pad net assignments are fixed in this case
- Reassignments that the part catalog's rules allow electrically are made from the start without asking for confirmation: moving microcontroller signals to pins with the same function, and swapping motor channels and polarity. The result dialog lists the reassigned pads. Pad nets also change on the board, so update the schematic and the firmware pin definitions to match
- For **boards created in KiCad**, the U part with the most pads is treated as the microcontroller when planning bundles. Pins are not reassigned, because the plugin cannot know which ones may be swapped
- Parts are matched by the app's part ID. If that ID is not registered but exactly one catalog definition matches the KiCad footprint ID, that definition is used. If none or more than one matches, the whole board is routed using KiCad's actual pads, nets and internally connected terminals. Routing does not stop just because a part is missing from the catalog. In this case, the pin assignments stay as they are in KiCad

## AI assistant

The button opens a chat window beside the PCB editor, built with the wxPython included with KiCad. It is a separate window because KiCad plugins cannot add a panel inside the editor. Click the button again to bring the open window to the front.
Ask, for example, "Why can't MOTOR_6V be routed?", "Route U1 to J3" or "Optimize the pins and route the whole board". The AI (OpenAI, gpt-4o-mini by default) uses the plugin's features as tools to answer or carry out your request. You do not need to specify a routing method or mention bundles. Use ⌘Z in KiCad to undo its operations.

- Set the API key in the `OPENAI_API_KEY` environment variable, or put `{"openai_api_key": "...", "model": "gpt-4o-mini"}` in `~/.config/ves-kicad-plugin/config.json`. KiCad may not receive your shell's environment variables when started from the Dock
- The API key is never shown on screen or written to logs. The conversation exists only in the window and is not saved to disk
- The window connects to the KiCad session in which you clicked the button. After restarting KiCad, close the window and click the button again

The AI can use the following tools. Each tool that changes the board can be undone with a single ⌘Z.

### Inspect (does not change the board)

| Tool | Description |
|---|---|
| `get_board_summary` | Parts, nets, each net's connections and track width, and existing routing |
| `measure_board` | Number of connected nets, unconnected nets, track length and number of vias. Also reports per-net values when nets are specified |
| `list_tracks` | Track segments and vias with their ids, optionally filtered by net, layer or area |
| `probe_passage` | How many tracks fit along a straight line between two points, using the same mesh as the router (the width and capacity of narrow places, and the obstacles crossed) |
| `explain_unrouted` | Makes a trial run of the whole board and returns the branches that cannot be routed, with the reasons |
| `run_drc` | Runs KiCad DRC (`kicad-cli pcb drc`) on the board being edited, even before it is saved. Uses the project rules (`.kicad_pro` and `.kicad_dru`) and returns violations and unconnected items with their types and positions. Results can be filtered by net. By default, part library warnings are only counted. Markers in the KiCad editor are not updated |

### Route

| Tool | Description |
|---|---|
| `connect_regions` | Routes connections on the same net between parts or groups of parts. The routing method is chosen automatically |
| `route_board` | Routes unrouted nets, or only those connected to the specified parts. Also reassigns pins |
| `optimize_pins` | Without routing, reassigns microcontroller pins and motor channels and polarity so that bundles do not cross |
| `reroute_nets` | Removes the current routing of the specified nets and routes them again. You can specify the order (`order`), layers (`layers`) and points to pass through (`waypoints`). Nets that cannot be routed are left as they were |

### Conductor (guides the router to fix problems left by automatic routing; shared by the assistant and MCP)

| Tool | Description |
|---|---|
| `assess_routing` | Without changing the board, returns numerical results for unconnected nets and noise: the length over which nets that should be kept apart because of their roles run in parallel closer than required, and where they are closest. With `explain`, it also tries to route the unconnected nets and, for each branch that fails, returns the nets that would have to move to make way for it |
| `conduct_routing` | Runs the router with instructions: nets to remove and reroute, nets to route, their order, layers, positions to pass through, and net roles with the reasons for them. It compares before and after on the same scale (unconnected items → parallel runs with too little spacing → vias → track length) and applies the result only if it is better. If KiCad DRC errors increase, the change is undone |

The AI provides net roles (such as clock, analog or motor) with its reasons, and the system determines the required spacing from those roles (the 3W rule, `ir/netSeparation.ts`). The AI cannot reduce the spacing. Noise is assessed only from parallel tracks; gaps in copper pours (return paths) are not measured yet.

### Fine adjustments (made directly by the AI)

| Tool | Description |
|---|---|
| `move_part` | Moves or rotates a part (absolute position, offset or rotation angle). Locked parts are not moved. Connected tracks stay in place, so reroute them afterwards with `reroute_nets` |
| `remove_routing` | Deletes the tracks and vias of the specified nets, or of the nets connected to the specified parts |
| `remove_tracks` | Deletes individual track segments or vias, specified by `list_tracks` ids or by area |
| `route_path` | Routes one net through the specified coordinates. A via is added wherever the layer changes between points |
| `set_track_width` | Changes the track width of the specified nets |
| `add_via` | Adds a via at the specified position, with the diameter and drill size of existing vias |
| `apply_candidate` | Applies an improvement candidate from the latest visual diagnosis (for example, `P1a`) exactly as calculated by the system: the candidate path for rerouting, or the part for a move or rotation |

`route_path`, `set_track_width`, `add_via` and `apply_candidate` (for rerouting candidates) **check clearances before changing the board**.

- New copper (tracks and vias) is combined with the current board, excluding any old tracks being replaced, and put through the same geometry check as the router uses. It is checked against pads on other nets and their holes, tracks and vias on other nets, holes, keepouts (rule areas and the copper of parts), and the board edge. Copper on the same net is not checked. Tracks on the nets joined by a net-tie part may touch that part's copper
- Required distances come from the project rules (`.kicad_pro`): the Default clearance, the clearance of each net's net class (by assignment or, if there is none, by pattern), and the minimum distance from copper to the board edge. Neither clearance can be less than the minimum clearance. If the project file cannot be read, the router's defaults are used and the result says so
- If there is not enough space, **the board is not changed**. The tool returns each place that is too close, what it is too close to, and the current and required distances. The assistant uses this to choose different points, widths or positions. The board also stays unchanged if the check cannot be made, for example when the board's geometry cannot be read
- Moving or rotating a part (`move_part`, or a move or rotation candidate) adds no copper, so this check is not used. Reroute its nets with `reroute_nets`; the router maintains the clearances
- This check does not cover operations such as refilling zones. Use `run_drc` for the final check

If a specified point touches a pad on another net, KiCad changes the track's net, so the tool reports a failure. Normally, the check above refuses the operation first. If `kicad-cli` cannot be found, set its path in the `VES_KICAD_CLI` environment variable.

### Copper pours (zones)

| Tool | Description |
|---|---|
| `list_zones` | Lists zones with their id, net, layer, priority, fill status and area |
| `add_zone` | Adds and fills a zone for a net on one layer. If no area is specified, it covers the whole board |
| `remove_zones` | Deletes zones specified by id or net, optionally filtered by layer |
| `refill_zones` | Refills all zones |

### Try and compare

| Tool | Description |
|---|---|
| `save_snapshot` | Saves the current tracks, vias and pin assignments under a name and returns their measurements |
| `compare_snapshots` | Compares two saved states, or a saved state with the current board, by unconnected items → number of vias → track length |
| `restore_snapshot` | Restores the saved tracks, vias and pin assignments. Part positions are not restored |

### Visual diagnosis

If you ask "Are there any problems with the routing?" or "How should it be improved?", the assistant uses the `diagnose_board` tool to examine an image of the board. This is a copy of the app's visual diagnosis (its ontology and rules). It only makes suggestions and does not change the board.

- **improve (default)**: The system finds points to check (detours, loops, duplicate segments, jogs, narrow passages, and pins that do not match at the two ends of a bundle) and improvement candidates (rerouting paths, and moves for parts that can be moved). The vision AI looks at the whole board and a close-up of each point, and only chooses which candidates to use and in what order. The ontology and rules check its answer and mark it `ACCEPTED` or `REJECTED`
- **free**: The AI looks for any problems it can see in the image. Its answer is checked in the same way
- The vision AI is OpenAI's gpt-5.2 (Responses API, store false). You can change it with the `VES_VISION_MODEL` environment variable. Each run takes from one to several minutes
- The images remain in a temporary folder (`ves-vision-…`), and its location is shown in the window

## Installation

The prebuilt routing program (`plugin/dist/region-connect.mjs`) is included, so you do not need npm or a build step. You need KiCad 9 or later and Node.js 18 or later.

1. Run the installer with Python 3. It installs the plugin into the folder of the newest KiCad version it finds

   ```sh
   python3 install.py
   ```

   On Windows, use `py install.py`. Add `--kicad-version 9.0` to choose a version. Instead of using the installer, you can copy the `plugin` folder into KiCad's plugin folder and name it `studio.vibeengineering.regionconnect`

   | OS | Plugin folder |
   |---|---|
   | macOS | `~/Documents/KiCad/<version>/plugins` |
   | Windows | `C:\Users\<user name>\Documents\KiCad\<version>\plugins` |
   | Linux | `~/.local/share/KiCad/<version>/plugins` |

2. In KiCad, go to Preferences → Plugins, turn on "Enable KiCad API", and restart KiCad
3. KiCad automatically creates the Python environment from `plugin/requirements.txt` (kicad-python). The buttons appear on the toolbar when it is ready

- If Node.js cannot be found, set the path to `node` in the `VES_NODE` environment variable
- Routing covers the area within 15 mm of the selected pads. You can change this with the `VES_MARGIN_MM` environment variable

## Files

| File | Purpose |
|---|---|
| `plugin/plugin.json` | KiCad IPC plugin definition (five actions) |
| `plugin/connect_regions.py` / `auto_route.py` / `optimize_pins.py` / `assistant.py` | The actions. They read the selection, run the routing program and add the result to the board as one undo step |
| `plugin/selection_window_wx.py` / `selection_window.py` | Step-by-step guide window for choosing the start and destination while using KiCad (KiCad's wxPython on macOS, Tk on Windows and Linux) |
| `plugin/region_connect_common.py` | Reads selections, stores the remembered selection, runs Node, and adds tracks, vias and copper pours |
| `plugin/assistant_core.py`, `assistant_window.py` | The AI assistant (its tool list, tool calls and conversation) and its chat window |
| `plugin/board_edit.py`, `board_items.py`, `snapshots.py` | Tools the AI uses to change the board directly (moving, routing, track widths, vias and applying candidates), list and delete zones and tracks, and save and compare states |
| `plugin/rasterize-vision-svg.py` | Creates images for visual diagnosis (Pillow in the Python included with KiCad) |
| `plugin/dist/region-connect.mjs` | Prebuilt routing program |

## Current limitations

- Connecting a selection routes only within the area around the selected pads. The board outline is treated as its bounding rectangle, without cutouts
- Power and GND branches and bundle ribbons do not use vias to drop to the other side. As in the app, this would need separate via planning that takes current and bundles into account
- If a bundle ribbon cannot be routed as a whole, it is not split into individual tracks, because bundles are always routed as parallel ribbons
- When converting a KiCad board, up to 64 footprints with copper pads in the target area are supported. If there are more, processing stops rather than leaving parts out. Whole-board routing accepts up to 64 footprints in total, including decorative ones. Standard KiCad boards support up to 127 nets, not counting one net used for obstacles
- Filled copper polygons in footprints (line width 0) are treated as obstacles to tracks and vias on their original layer. For example, a jumper's copper and the separate nets of its pads are kept as they are. Boards with other copper shapes in footprints are not converted
- Only the front and back layers are used for routing. Copper on inner layers is not treated as an obstacle
- Zones (copper pours) are not treated as obstacles. Refill the zones in KiCad after routing. Mounting holes and KiCad rule areas (keepouts) are avoided
- **部品間を束で接続** reads each net's effective net class through KiCad IPC and uses its track width, clearance, via diameter and drill size. Older bindings that cannot provide this information use the previous defaults. Other features use their own settings
- For parts with several physical rows of terminals, a bundle is planned for each row while keeping the selected connections. A bundle is never applied only in part

## License

The plugin is released under the [MIT License](LICENSE). The licenses of libraries included in the routing program are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
