"""LED Raster Designer MCP server.

Lets an MCP client (Claude Desktop, Claude Code, ...) read and edit the show
that is open in a running LED Raster Designer. It is a separate process that
speaks MCP over stdio and talks to the app's own local HTTP API
(http://127.0.0.1:8050 by default), the same routes the browser page uses.
Nothing in the app changes and nothing is read from or written to disk here:
the show the tools see is the one the app holds, and every page that has the
show open redraws when a tool edits it (the app's own project_replaced
event).

Run it:   python mcp_server/lrd_mcp.py
Settings: LRD_URL    the app's address (default http://127.0.0.1:8050)
          LRD_TIMEOUT seconds per request (default 30)

The tool logic lives in LRDTools and needs only the standard library, so it
can be tested without the MCP SDK (tests/test_mcp_server.py). The SDK is
imported only by build_server(); mcp 1.x (FastMCP) and 2.x (MCPServer) both
work.
"""

import json
import os
import posixpath
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = 'http://127.0.0.1:8050'

# The X-LRD-Page header the app logs as the editing page, so a log or an
# open page can tell an MCP edit from a person's.
PAGE_ID = 'mcp'

# Routes the generic api_request tool will not call. They act on the
# machine rather than the show (quit, install an update, native file
# dialogs and file writes, open output windows) or are the page's own
# launch handshake. The named tools never call them either.
BLOCKED_PREFIXES = (
    '/api/app/quit',
    '/api/update/',
    '/api/native-dialog/',
    '/api/launch/',
    '/api/logs',
    '/api/output/',
    '/api/panel-catalog/refresh',
)

# Explicit allowlist of show and catalog API prefixes reachable via api_request.
ALLOWED_API_PREFIXES = (
    '/api/project',
    '/api/beaches',
    '/api/canvas',
    '/api/layer',
    '/api/processors',
    '/api/processor-catalog',
    '/api/snakes',
    '/api/fiber-cables',
    '/api/port-assignments',
    '/api/presets',
    '/api/layouts',
    '/api/distro-presets',
    '/api/cable-stock-presets',
    '/api/preferences',
    '/api/pull-sheet',
    '/api/export',
    '/api/panel-catalog/info',
    '/api/system-fonts',
    '/api/version',
)

# Fields of a screen the summary shows. The rest are styling and the
# per-cabinet list, which get_screen returns on request.
SCREEN_SUMMARY_KEYS = (
    'id', 'name', 'canvas_id', 'group_id', 'columns', 'rows',
    'cabinet_width', 'cabinet_height', 'offset_x', 'offset_y', 'rotation',
    'visible', 'panel_width_mm', 'panel_height_mm', 'panel_weight',
    'weight_unit', 'panelModelId', 'panelModelName', 'panelWatts',
    'panelWattsAvg', 'powerVoltage', 'powerAmperage', 'dataFlowPattern',
    'powerFlowPattern', 'beachId', 'dataMirrorOf',
)


class LRDError(Exception):
    """The app refused a request or could not be reached."""


class HTTPTransport:
    """Sends a request to the running app. Returns (status, headers, body)."""

    def __init__(self, base_url=None, timeout=None):
        self.base_url = (base_url or os.environ.get('LRD_URL') or DEFAULT_URL).rstrip('/')
        self.timeout = float(timeout or os.environ.get('LRD_TIMEOUT') or 30)

    def __call__(self, method, path, body=None):
        data = None
        headers = {'X-LRD-Page': PAGE_ID, 'Accept': 'application/json'}
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(self.base_url + path, data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers or {}), e.read()
        except (urllib.error.URLError, OSError) as e:
            raise LRDError(
                f'LED Raster Designer is not answering at {self.base_url} ({e}). '
                'Open the app (or set LRD_URL to its address) and try again.') from e


def _decode(raw):
    if raw is None or raw == b'':
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else str(raw)
        return {'text': text[:4000]}


def _norm(text):
    return ''.join(ch for ch in str(text or '').lower() if ch.isalnum())


class LRDTools:
    """The MCP tools, as plain methods over a transport."""

    def __init__(self, transport=None):
        self.transport = transport or HTTPTransport()
        self._panel_catalog = None

    # ── HTTP ────────────────────────────────────────────────────────────

    def _call(self, method, path, body=None, ok=(200, 201)):
        status, headers, raw = self.transport(method, path, body)
        data = _decode(raw)
        if status not in ok:
            msg = data.get('error') if isinstance(data, dict) else None
            raise LRDError(f'{method} {path} failed ({status}): {msg or data}')
        return data, headers

    def _get(self, path):
        return self._call('GET', path)[0]

    def _mark_unsaved(self):
        # The page's title-bar dot and the save prompt on close read this.
        # The app's own edit routes leave it to the page, so a tool says it.
        try:
            self._call('POST', '/api/project/unsaved', {'unsaved': True})
        except LRDError:
            pass

    def _project(self):
        data, headers = self._call('GET', '/api/project')
        lower = {k.lower(): v for k, v in (headers or {}).items()}
        return data, lower.get('x-project-unsaved') == '1'

    def _layer(self, project, screen_id):
        for layer in project.get('layers') or []:
            if str(layer.get('id')) == str(screen_id):
                return layer
        names = [l for l in project.get('layers') or []
                 if _norm(l.get('name')) == _norm(screen_id)]
        if len(names) == 1:
            return names[0]
        raise LRDError(f'No screen with id or name {screen_id!r}. '
                       'list_screens shows the screens in the show.')

    @staticmethod
    def _screen_summary(layer):
        out = {k: layer.get(k) for k in SCREEN_SUMMARY_KEYS if k in layer}
        cols, rows = layer.get('columns') or 0, layer.get('rows') or 0
        cw, ch = layer.get('cabinet_width') or 0, layer.get('cabinet_height') or 0
        out['width_px'] = cols * cw
        out['height_px'] = rows * ch
        panels = layer.get('panels') or []
        if panels:
            out['cabinets'] = sum(1 for p in panels
                                  if not p.get('blank') and not p.get('hidden'))
            out['cabinets_hidden'] = sum(1 for p in panels if p.get('hidden'))
            out['cabinets_blank'] = sum(1 for p in panels if p.get('blank'))
        return out

    # ── Show ────────────────────────────────────────────────────────────

    def get_app_status(self):
        """App version and a one-line view of the open show."""
        version = self._get('/api/version')
        project, unsaved = self._project()
        return {
            'app_version': (version or {}).get('version'),
            'show_name': project.get('name'),
            'unsaved_changes': unsaved,
            'format_version': project.get('format_version'),
            'canvases': len(project.get('canvases') or []),
            'screens': len(project.get('layers') or []),
            'groups': len(project.get('groups') or []),
        }

    def get_show_summary(self):
        """The open show: name, canvases with their raster sizes, screens."""
        project, unsaved = self._project()
        canvases = [{k: c.get(k) for k in ('id', 'name', 'raster_width', 'raster_height',
                                           'show_raster_width', 'show_raster_height',
                                           'visible')}
                    for c in project.get('canvases') or []]
        return {
            'show_name': project.get('name'),
            'unsaved_changes': unsaved,
            'active_canvas_id': project.get('active_canvas_id'),
            'cable_unit': project.get('cableUnit'),
            'canvases': canvases,
            'screens': [self._screen_summary(l) for l in project.get('layers') or []],
            'groups': [{k: g.get(k) for k in ('id', 'name') if k in g}
                       for g in project.get('groups') or []],
            'beaches': [{k: b.get(k) for k in ('id', 'name') if k in b}
                        for b in project.get('beaches') or []],
        }

    def list_screens(self, canvas_id=None):
        """Every screen (layer) with its size, position and panel."""
        project, _ = self._project()
        layers = project.get('layers') or []
        if canvas_id:
            layers = [l for l in layers if str(l.get('canvas_id')) == str(canvas_id)]
        return [self._screen_summary(l) for l in layers]

    def get_screen(self, screen_id, include_cabinets=False):
        """One screen's every field. include_cabinets adds the per-cabinet list."""
        project, _ = self._project()
        layer = dict(self._layer(project, screen_id))
        if not include_cabinets:
            panels = layer.pop('panels', None) or []
            layer['cabinet_count'] = len(panels)
        return layer

    # ── Screens: add, change, delete ────────────────────────────────────

    def add_screen(self, name=None, columns=8, rows=5, cabinet_width=None,
                   cabinet_height=None, offset_x=0, offset_y=0, canvas_id=None,
                   manufacturer=None, model=None):
        """Add a screen. Name a library panel (manufacturer + model) to take its
        pixels, size, weight and watts; otherwise cabinet_width/height in px."""
        panel = None
        if manufacturer or model:
            panel = self._find_panel(manufacturer, model)
        body = {'columns': int(columns), 'rows': int(rows),
                'offset_x': offset_x, 'offset_y': offset_y}
        if name:
            body['name'] = name
        if canvas_id:
            body['canvas_id'] = canvas_id
        if panel:
            body['cabinet_width'] = panel['pixels_w']
            body['cabinet_height'] = panel['pixels_h']
        if cabinet_width:
            body['cabinet_width'] = int(cabinet_width)
        if cabinet_height:
            body['cabinet_height'] = int(cabinet_height)
        layer, _ = self._call('POST', '/api/layer/add', body)
        if panel:
            layer = self._apply_panel(layer, panel)
        self._mark_unsaved()
        return self._screen_summary(layer)

    def update_screen(self, screen_id, fields):
        """Change fields on a screen (name, columns, rows, offset_x, ...)."""
        if not isinstance(fields, dict) or not fields:
            raise LRDError('fields must be an object of the screen fields to change.')
        if 'panels' in fields or 'id' in fields:
            raise LRDError('id and panels cannot be set here: use the cabinet '
                           'routes through api_request for single cabinets.')
        project, _ = self._project()
        layer = self._layer(project, screen_id)
        result, _ = self._call('PUT', f"/api/layer/{layer['id']}?edited=1", fields)
        self._mark_unsaved()
        updated = result.get('layer', result) if isinstance(result, dict) else result
        if isinstance(updated, dict) and 'columns' in updated:
            return self._screen_summary(updated)
        project, _ = self._project()
        return self._screen_summary(self._layer(project, layer['id']))

    def delete_screen(self, screen_id):
        """Delete a screen from the show."""
        project, _ = self._project()
        layer = self._layer(project, screen_id)
        self._call('DELETE', f"/api/layer/{layer['id']}")
        self._mark_unsaved()
        return {'deleted': {'id': layer['id'], 'name': layer.get('name')}}

    # ── Panel library ───────────────────────────────────────────────────

    def _catalog(self):
        if self._panel_catalog is None:
            self._panel_catalog = self._get('/static/data/panel_catalog.json') or {}
        return self._panel_catalog

    @staticmethod
    def _panel_row(mfr, p):
        row = {'manufacturer': mfr, 'model': p.get('name')}
        for k in ('pixels_w', 'pixels_h', 'width_mm', 'height_mm', 'pitch_mm',
                  'weight_kg', 'weight_lb', 'watts_max', 'watts_ave', 'connector'):
            if p.get(k) is not None:
                row[k] = p.get(k)
        return row

    def search_panel_library(self, query='', manufacturer=None, limit=25):
        """Search the app's LED panel library by model and/or manufacturer."""
        q = _norm(query)
        m = _norm(manufacturer)
        hits = []
        for mfr, panels in self._catalog().items():
            if m and m not in _norm(mfr):
                continue
            for p in panels or []:
                if q and q not in _norm(p.get('name')) and q not in _norm(f"{mfr} {p.get('name')}"):
                    continue
                hits.append(self._panel_row(mfr, p))
        limit = max(1, min(int(limit or 25), 200))
        return {'matches': len(hits), 'panels': hits[:limit]}

    def _find_panel(self, manufacturer, model):
        if not model:
            raise LRDError('Name the panel model (search_panel_library finds it).')
        cat = self._catalog()
        mfrs = [k for k in cat if not manufacturer or _norm(k) == _norm(manufacturer)]
        if manufacturer and not mfrs:
            mfrs = [k for k in cat if _norm(manufacturer) in _norm(k)]
        exact = [(k, p) for k in mfrs for p in cat[k] or []
                 if _norm(p.get('name')) == _norm(model)]
        found = exact or [(k, p) for k in mfrs for p in cat[k] or []
                          if _norm(model) in _norm(p.get('name'))]
        if len(found) != 1:
            names = [f'{k} {p.get("name")}' for k, p in found[:10]]
            raise LRDError(
                f'{"No" if not found else str(len(found))} library panels match '
                f'{manufacturer or ""} {model}'.strip()
                + (f': {", ".join(names)}' if names else '')
                + '. Name it exactly as search_panel_library shows it.')
        mfr, p = found[0]
        return dict(p, _mfr=mfr)

    def _apply_panel(self, layer, panel):
        mfr = panel['_mfr']
        unit = layer.get('weight_unit') or 'kg'
        weight = panel.get('weight_lb') if unit == 'lb' else panel.get('weight_kg')
        fields = {
            'cabinet_width': panel['pixels_w'],
            'cabinet_height': panel['pixels_h'],
            'panel_width_mm': panel.get('width_mm'),
            'panel_height_mm': panel.get('height_mm'),
            'panelModelId': f"{mfr}|{panel.get('name')}",
            'panelModelName': f"{mfr.replace('_', ' ')} {panel.get('name')}".strip(),
            # The page fills the halves in when it next reads the library.
            'panelModelHalves': {'height': None, 'width': None},
        }
        if weight is not None:
            fields['panel_weight'] = round(float(weight), 2)
        if panel.get('watts_max') is not None:
            fields['panelWatts'] = panel['watts_max']
        if panel.get('watts_ave') is not None:
            fields['panelWattsAvg'] = panel['watts_ave']
        result, _ = self._call('PUT', f"/api/layer/{layer['id']}?edited=1", fields)
        project, _ = self._project()
        return self._layer(project, layer['id'])

    def apply_panel_model(self, screen_id, manufacturer, model):
        """Put a library panel on a screen: pixels, mm size, weight, watts."""
        panel = self._find_panel(manufacturer, model)
        project, _ = self._project()
        layer = self._layer(project, screen_id)
        updated = self._apply_panel(layer, panel)
        self._mark_unsaved()
        return self._screen_summary(updated)

    # ── Processors ──────────────────────────────────────────────────────

    def search_processor_catalog(self, query='', limit=40):
        """Processors and cards the app knows (NovaStar, Brompton, ...)."""
        data = self._get('/api/processor-catalog') or {}
        q = _norm(query)
        rows = []
        for d in data.get('devices') or []:
            if q and q not in _norm(d.get('name')) and q not in _norm(d.get('id')) \
                    and q not in _norm(d.get('family')):
                continue
            rows.append({k: d.get(k) for k in ('id', 'name', 'kind', 'family', 'form',
                                               'connector', 'note') if d.get(k) is not None})
        limit = max(1, min(int(limit or 40), 300))
        return {'matches': len(rows), 'devices': rows[:limit]}

    def list_processors(self):
        """The show's processors, with their cards and how they are networked."""
        data = self._get('/api/processors') or {}
        return {k: data.get(k) for k in ('processors', 'network', 'snakes', 'fiberCables')
                if k in data}

    def add_processor(self, device_id, name=''):
        """Add a processor to the show by its catalog id."""
        data, _ = self._call('POST', '/api/processors', {'deviceId': device_id, 'name': name or ''})
        self._mark_unsaved()
        procs = (data or {}).get('processors') or []
        return procs[-1] if procs else data

    def delete_processor(self, processor_id):
        """Remove a processor from the show."""
        data, _ = self._call('DELETE', f'/api/processors/{urllib.parse.quote(str(processor_id), safe="")}')
        self._mark_unsaved()
        return {'deleted': processor_id,
                'processors_left': len((data or {}).get('processors') or [])}

    # ── Anything else ───────────────────────────────────────────────────

    def api_request(self, method, path, body=None):
        """Call any of the app's /api routes the named tools do not cover."""
        method = str(method or 'GET').upper()
        if method not in ('GET', 'POST', 'PUT', 'DELETE'):
            raise LRDError('method must be GET, POST, PUT or DELETE.')
        raw_split = urllib.parse.urlsplit(str(path or '').strip())
        if raw_split.scheme or raw_split.netloc:
            raise LRDError('path must be a relative /api/ route.')
        decoded = urllib.parse.unquote(raw_split.path)
        if '%' in decoded or '\\' in decoded or '\x00' in decoded:
            raise LRDError('Encoded or invalid path characters are not allowed.')
        raw_path = '/' + decoded.lstrip('/')
        if not raw_path.startswith('/api/'):
            raise LRDError('path must start with /api/.')
        if '..' in raw_path.split('/'):
            raise LRDError(f'{raw_path} is not available through MCP.')
        bare = posixpath.normpath(raw_path)
        if (any(bare == p.rstrip('/') or bare.startswith(p) for p in BLOCKED_PREFIXES)
                or not any(bare == p or bare.startswith(p + '/') for p in ALLOWED_API_PREFIXES)):
            raise LRDError(f'{bare} acts on the computer, not the show, and is not '
                           'available through MCP.')
        # Checked decoded, sent encoded: a name may hold spaces or accents.
        clean_url = urllib.parse.quote(bare, safe='/') + (('?' + raw_split.query) if raw_split.query else '')
        data, _ = self._call(method, clean_url, body, ok=range(200, 300))
        if method != 'GET':
            self._mark_unsaved()
        return data


INSTRUCTIONS = """\
LED Raster Designer plans LED video walls. These tools read and edit the show
that is open in the running app (a person may be looking at it: every open page
redraws after an edit). A "screen" is a wall (the app's layer): columns x rows
of cabinets, each cabinet_width x cabinet_height pixels, placed at offset_x /
offset_y pixels on a canvas (the raster). Start with get_show_summary. Use
search_panel_library to find a real panel and add_screen / apply_panel_model
to use it, so pixels, size, weight and watts are right. Edits here do not go
on the app's undo stack, and nothing is saved to disk until the person saves
the show in the app (File > Save). api_request reaches any other /api route
(port assignment, canvases, groups, snakes, exports) as the page uses it.
"""


def build_server(tools=None):
    """The MCP server with every tool registered."""
    try:
        from mcp.server.mcpserver import MCPServer as Server  # mcp >= 2
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:
        from mcp.server.fastmcp import FastMCP as Server  # mcp 1.x
        from mcp.server.fastmcp.exceptions import ToolError

    t = tools or LRDTools()
    server = Server('LED Raster Designer', instructions=INSTRUCTIONS)

    def wrap(fn):
        def run(*a, **k):
            try:
                return fn(*a, **k)
            except LRDError as e:
                # ToolError's message reaches the client as the tool's error.
                raise ToolError(str(e)) from None
        return run

    @server.tool()
    def get_app_status() -> dict:
        """App version, the open show's name, whether it has unsaved changes,
        and how many canvases, screens and groups it has."""
        return wrap(t.get_app_status)()

    @server.tool()
    def get_show_summary() -> dict:
        """The open show: canvases with their raster sizes, and every screen
        with its size in cabinets and pixels, position, panel model, weight
        and watts per cabinet."""
        return wrap(t.get_show_summary)()

    @server.tool()
    def list_screens(canvas_id: str | None = None) -> list:
        """Every screen (wall) in the show, or only those on one canvas."""
        return wrap(t.list_screens)(canvas_id)

    @server.tool()
    def get_screen(screen_id: str, include_cabinets: bool = False) -> dict:
        """Every field of one screen, by id or exact name. include_cabinets
        adds the per-cabinet list (position, number, hidden, blank, half tile)."""
        return wrap(t.get_screen)(screen_id, include_cabinets)

    @server.tool()
    def add_screen(name: str | None = None, columns: int = 8, rows: int = 5,
                   cabinet_width: int | None = None, cabinet_height: int | None = None,
                   offset_x: float = 0, offset_y: float = 0, canvas_id: str | None = None,
                   manufacturer: str | None = None, model: str | None = None) -> dict:
        """Add a screen of columns x rows cabinets at offset_x/offset_y pixels.
        Give manufacturer + model from search_panel_library to use a real panel
        (its pixels, mm size, weight and watts); otherwise cabinet_width /
        cabinet_height in pixels. canvas_id defaults to the active canvas."""
        return wrap(t.add_screen)(name, columns, rows, cabinet_width, cabinet_height,
                                  offset_x, offset_y, canvas_id, manufacturer, model)

    @server.tool()
    def update_screen(screen_id: str, fields: dict) -> dict:
        """Change fields on a screen, by id or exact name: e.g. {"name": "SR IMAG",
        "columns": 10, "rows": 6, "offset_x": 1920, "offset_y": 0, "rotation": 0,
        "visible": true, "powerVoltage": 208, "dataFlowPattern": "..."}.
        get_screen shows every field and its current value."""
        return wrap(t.update_screen)(screen_id, fields)

    @server.tool()
    def delete_screen(screen_id: str) -> dict:
        """Delete a screen from the show, by id or exact name."""
        return wrap(t.delete_screen)(screen_id)

    @server.tool()
    def search_panel_library(query: str = '', manufacturer: str | None = None,
                             limit: int = 25) -> dict:
        """Search the app's LED panel library (about 3,000 panels) by model name
        and/or manufacturer: pixels, mm size, pitch, weight and watts."""
        return wrap(t.search_panel_library)(query, manufacturer, limit)

    @server.tool()
    def apply_panel_model(screen_id: str, manufacturer: str, model: str) -> dict:
        """Put a library panel on an existing screen: its cabinet pixels, mm
        size, weight and watts, and the screen remembers the model."""
        return wrap(t.apply_panel_model)(screen_id, manufacturer, model)

    @server.tool()
    def search_processor_catalog(query: str = '', limit: int = 40) -> dict:
        """Processors and cards the app knows, with the id add_processor takes."""
        return wrap(t.search_processor_catalog)(query, limit)

    @server.tool()
    def list_processors() -> dict:
        """The show's processors, their cards and ports, and the network."""
        return wrap(t.list_processors)()

    @server.tool()
    def add_processor(device_id: str, name: str = '') -> dict:
        """Add a processor to the show by catalog id (search_processor_catalog)."""
        return wrap(t.add_processor)(device_id, name)

    @server.tool()
    def delete_processor(processor_id: str) -> dict:
        """Remove a processor from the show by its id (list_processors)."""
        return wrap(t.delete_processor)(processor_id)

    @server.tool()
    def api_request(method: str, path: str, body: dict | list | None = None) -> dict | list | None:
        """Call any other LED Raster Designer /api route the way its page does
        (port assignments, canvases, groups, beaches, snakes, presets, exports).
        Routes that act on the computer (quit, updates, file dialogs) are refused."""
        return wrap(t.api_request)(method, path, body)

    return server


def main():
    build_server().run()


if __name__ == '__main__':
    sys.exit(main())
