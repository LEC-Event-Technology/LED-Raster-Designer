# LED Raster Designer MCP server

Lets Claude (or any MCP client) read and edit the show that is open in a
running LED Raster Designer: list screens, add walls from the panel
library, move and resize them, swap panel models, and add processors.

It is a small separate program. It talks to the app's own local API at
`http://127.0.0.1:8050`, the same one the browser page uses, so the app
itself is unchanged and every open page redraws as soon as a tool edits the
show.

## Set it up

1. Install Python 3.11+ and the MCP SDK:

   ```
   pip install -r mcp_server/requirements.txt
   ```

2. Add it to your MCP client. For Claude Desktop, in
   `claude_desktop_config.json`:

   ```json
   {
     "mcpServers": {
       "led-raster-designer": {
         "command": "python3",
         "args": ["/path/to/LED-Raster-Designer/mcp_server/lrd_mcp.py"]
       }
     }
   }
   ```

   For Claude Code:

   ```
   claude mcp add led-raster-designer -- python3 /path/to/LED-Raster-Designer/mcp_server/lrd_mcp.py
   ```

3. Open LED Raster Designer. The tools answer only while the app is running.

If the app is on another port or machine (the launcher's network
setting), set `LRD_URL`, for example `LRD_URL=http://192.168.1.20:8050`.

## Tools

| Tool | What it does |
| --- | --- |
| `get_app_status` | App version, show name, unsaved changes, counts |
| `get_show_summary` | Canvases and their rasters, every screen with size, position, panel, watts |
| `list_screens` | Every screen, or those on one canvas |
| `get_screen` | Every field of one screen (by id or name), optionally its cabinets |
| `add_screen` | Add a wall, from a library panel or by cabinet pixels |
| `update_screen` | Change a screen's fields (name, columns, rows, offsets, rotation, power, flow...) |
| `delete_screen` | Remove a screen |
| `search_panel_library` | Search the ~3,000-panel library |
| `apply_panel_model` | Put a library panel on an existing screen |
| `search_processor_catalog` | Processors and cards the app knows |
| `list_processors` / `add_processor` / `delete_processor` | The show's processors |
| `api_request` | Any other `/api` route (port assignment, canvases, groups, snakes, exports) |

## Good to know

- Edits made through MCP are not on the app's undo stack. Save first if
  you want a way back.
- Nothing is written to disk. The show is marked unsaved; save it in the
  app (File > Save) as usual.
- `api_request` refuses routes that act on the computer rather than the
  show: quit, updates, native file dialogs and file writes, output windows.
