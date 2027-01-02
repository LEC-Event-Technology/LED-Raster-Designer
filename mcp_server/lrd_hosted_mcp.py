"""The hosted LED Raster Designer MCP server (streamable HTTP).

The desktop MCP server (lrd_mcp.py) edits the one show open in a person's
app. This one runs next to the hosted server (src/serve_hosted.py), which
keeps many shows, and is what Claude's connector talks to: an automated
paperwork task makes or finds a show, sets its walls, and asks for the
pixel maps, binder and pull sheet, which come back as download links.

Every show tool takes show_id. The tool logic is LRDTools from lrd_mcp.py,
pointed at one show by the X-LRD-Show header; the new tools (shows, walls,
paperwork) are HostedTools below and, like LRDTools, need only the
standard library, so tests run them without the MCP SDK.

The Cloudflare Worker in front signs people in (OAuth, Claude auto-connect)
and passes the user's email in X-LRD-User; this server trusts that header,
so it must only ever be reachable through the Worker (it is: the container
has no public address).

Run it:   python mcp_server/lrd_hosted_mcp.py   (serve_hosted.py starts it)
Settings: LRD_URL       the hosted app (default http://127.0.0.1:8050)
          LRD_MCP_HOST / LRD_MCP_PORT   where to listen (127.0.0.1:8051)
"""

import contextvars
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lrd_mcp import HTTPTransport, LRDError, LRDTools  # noqa: E402

SHOW_HEADER = 'X-LRD-Show'
USER_HEADER = 'X-LRD-User'

# The signed-in user of the MCP request being answered (set by the ASGI
# wrapper in build_app from the Worker's X-LRD-User header).
current_user = contextvars.ContextVar('lrd_mcp_user', default=None)

EXPORT_KINDS = ('pixel_map', 'cabinet_id', 'show_look', 'data_flow', 'power',
                'psd', 'binder', 'pull_sheet', 'resolume_xml')
DEFAULT_KINDS = ('pixel_map', 'cabinet_id', 'data_flow', 'power', 'binder', 'pull_sheet')

# The words of a pixel map's title, as app-map-title.js keeps them.
MAP_TITLE_WORDS = ('show', 'venue', 'year', 'version')
MAP_TITLE_MAX = 80

# Space left between walls that set_walls places side by side, in pixels.
WALL_GAP_PX = 0


class ShowTransport(HTTPTransport):
    """HTTPTransport that names a show and the user on every request."""

    def __init__(self, show_id=None, base_url=None, timeout=None):
        super().__init__(base_url, timeout)
        self.show_id = show_id

    def __call__(self, method, path, body=None):
        import json
        import urllib.error
        import urllib.request
        data = None
        headers = {'X-LRD-Page': 'mcp', 'Accept': 'application/json'}
        if self.show_id:
            headers[SHOW_HEADER] = self.show_id
        user = current_user.get()
        if user:
            headers[USER_HEADER] = user
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers or {}), e.read()
        except (urllib.error.URLError, OSError) as e:
            raise LRDError(f'The LED Raster Designer server is not answering ({e}).') from e


class HostedTools:
    """The hosted tools. TRANSPORT_FOR(show_id) gives the transport for a
    show (None: the library, no show); tests pass the Flask test client's."""

    def __init__(self, transport_for=None, file_url=None):
        self.transport_for = transport_for or (lambda show_id: ShowTransport(show_id))
        # output record -> a download link that works without signing in
        self.file_url = file_url or _default_file_url
        self._catalog = None

    # ── plumbing ────────────────────────────────────────────────────────

    def show(self, show_id):
        """LRDTools for one show (sharing one copy of the panel library)."""
        if not show_id or not isinstance(show_id, str):
            raise LRDError('show_id is required: open_show or list_shows gives it.')
        tools = LRDTools(self.transport_for(show_id))
        tools._panel_catalog = self._catalog
        if self._catalog is None:
            self._catalog = tools._catalog()
            tools._panel_catalog = self._catalog
        return tools

    def _lib(self):
        return LRDTools(self.transport_for(None))

    def library(self):
        """LRDTools with no show, for the panel library and processor catalog."""
        tools = self._lib()
        if self._catalog is None:
            self._catalog = tools._catalog()
        tools._panel_catalog = self._catalog
        return tools

    def _out(self, o):
        out = {k: o.get(k) for k in ('id', 'kind', 'filename', 'mime', 'size', 'created_at')}
        out['download_url'] = self.file_url(o)
        return out

    # ── shows ───────────────────────────────────────────────────────────

    def list_shows(self):
        data = self._lib()._get('/api/shows') or {}
        return {'shows': [{k: s.get(k) for k in ('id', 'name', 'external_ref', 'updated_at', 'updated_by')}
                          for s in data.get('shows') or []]}

    def open_show(self, name, external_ref=None):
        body = {'name': name}
        if external_ref:
            body['external_ref'] = external_ref
        data, _ = self._lib()._call('POST', '/api/shows', body)
        return {'show_id': data['id'], 'created': data.get('created', False), 'name': name}

    def save_version(self, show_id, note=None):
        data, _ = self.show(show_id)._call('POST', f'/api/shows/{_q(show_id)}/versions',
                                           {'note': note} if note else {})
        return {'show_id': show_id, 'version': data.get('version')}

    def list_versions(self, show_id):
        return self.show(show_id)._get(f'/api/shows/{_q(show_id)}/versions')

    # ── walls ───────────────────────────────────────────────────────────

    def set_walls(self, show_id, walls, replace=True, fit_canvas=True):
        """Make the show's screens these WALLS: [{name, manufacturer, model,
        columns, rows, offset_x?, offset_y?, canvas_id?}]. A wall with no
        offset goes to the right of the one before it on the top row.
        FIT_CANVAS grows each canvas's raster to hold its walls."""
        if not isinstance(walls, list) or not walls:
            raise LRDError('walls must be a list of at least one wall.')
        t = self.show(show_id)
        for i, w in enumerate(walls):
            if not isinstance(w, dict):
                raise LRDError(f'wall {i + 1} must be an object.')
            if not w.get('model'):
                raise LRDError(f'wall {i + 1} needs a panel model (search_panel_library).')
            for k in ('columns', 'rows'):
                if not isinstance(w.get(k), int) or w[k] < 1:
                    raise LRDError(f'wall {i + 1} needs {k}, a whole number of cabinets.')
            t._find_panel(w.get('manufacturer'), w['model'])   # every panel exists before anything changes
        removed = []
        if replace:
            project, _ = t._project()
            for layer in list(project.get('layers') or []):
                if layer.get('type', 'screen') == 'screen':
                    t._call('DELETE', f"/api/layer/{layer['id']}")
                    removed.append(layer.get('name'))
        made = []
        next_x = 0
        if not replace:
            project, _ = t._project()
            for layer in project.get('layers') or []:
                right = (layer.get('offset_x') or 0) + (layer.get('columns') or 0) * (layer.get('cabinet_width') or 0)
                next_x = max(next_x, right + WALL_GAP_PX)
        for i, w in enumerate(walls):
            panel = t._find_panel(w.get('manufacturer'), w['model'])
            x = w.get('offset_x')
            y = w.get('offset_y')
            if x is None:
                x = next_x
            if y is None:
                y = 0
            screen = t.add_screen(name=w.get('name') or f'Wall {i + 1}', columns=w['columns'], rows=w['rows'],
                                  offset_x=x, offset_y=y, canvas_id=w.get('canvas_id'),
                                  manufacturer=panel['_mfr'], model=panel.get('name'))
            made.append(screen)
            next_x = max(next_x, x + screen['width_px'] + WALL_GAP_PX)
        canvases = self._fit_canvases(t) if fit_canvas else []
        return {'show_id': show_id, 'removed': removed, 'walls': made, 'canvases_resized': canvases}

    @staticmethod
    def _fit_canvases(t):
        """Grow each canvas's raster to hold its screens: a wall past the
        raster's edge is cut off in every export."""
        project, _ = t._project()
        canvases = project.get('canvases') or []
        active = project.get('active_canvas_id') or (canvases[0]['id'] if canvases else None)
        need = {}
        for layer in project.get('layers') or []:
            cid = layer.get('canvas_id') or active
            right = (layer.get('offset_x') or 0) + (layer.get('columns') or 0) * (layer.get('cabinet_width') or 0)
            bottom = (layer.get('offset_y') or 0) + (layer.get('rows') or 0) * (layer.get('cabinet_height') or 0)
            w, h = need.get(cid, (0, 0))
            need[cid] = (max(w, int(right + 0.999)), max(h, int(bottom + 0.999)))
        resized = []
        for c in canvases:
            w, h = need.get(c.get('id'), (0, 0))
            rw, rh = c.get('raster_width') or 0, c.get('raster_height') or 0
            if w <= rw and h <= rh:
                continue
            fields = {'raster_width': max(w, rw), 'raster_height': max(h, rh)}
            # A show raster that matched the pixel raster keeps matching it.
            if (c.get('show_raster_width'), c.get('show_raster_height')) in ((rw, rh), (None, None)):
                fields.update(show_raster_width=fields['raster_width'], show_raster_height=fields['raster_height'])
            t._call('PUT', f"/api/canvas/{_q(c['id'])}", fields)
            resized.append({'id': c['id'], 'name': c.get('name'), **fields})
        return resized

    def set_map_title(self, show_id, show=None, venue=None, year=None, version=None):
        """The words under the logo on the show's pixel maps, kept as the
        project's mapTitle (src/static/js/app-map-title.js). None keeps a
        word as it is; an empty one goes back to following the show."""
        t = self.show(show_id)
        project, _ = t._project()
        stored = project.get('mapTitle')
        title = {k: str((stored if isinstance(stored, dict) else {}).get(k) or '') for k in MAP_TITLE_WORDS}
        for k, v in zip(MAP_TITLE_WORDS, (show, venue, year, version)):
            if v is not None:
                title[k] = ' '.join(str(v).split())[:MAP_TITLE_MAX]
        t._call('POST', '/api/project', {'mapTitle': title})
        return {'show_id': show_id, 'map_title': title}

    # ── paperwork ───────────────────────────────────────────────────────

    def generate_paperwork(self, show_id, kinds=None, wait_seconds=150):
        """Make the show's files (EXPORT_KINDS) and, unless WAIT_SECONDS is
        0, wait for them. Returns the job and its files with download links."""
        kinds = list(kinds or DEFAULT_KINDS)
        bad = [k for k in kinds if k not in EXPORT_KINDS]
        if bad:
            raise LRDError(f'Unknown kinds {bad}. Kinds: {", ".join(EXPORT_KINDS)}.')
        t = self.show(show_id)
        data, _ = t._call('POST', f'/api/shows/{_q(show_id)}/exports', {'kinds': kinds}, ok=(202,))
        job_id = data['job']['id']
        deadline = time.time() + max(0, min(float(wait_seconds or 0), 280))
        while True:
            result = self.get_job(job_id)
            if result['state'] in ('done', 'failed') or time.time() >= deadline:
                return result
            time.sleep(1)

    def get_job(self, job_id):
        data = self._lib()._get(f'/api/jobs/{_q(job_id)}') or {}
        job = data.get('job') or {}
        detail = job.get('detail') if isinstance(job.get('detail'), dict) else {}
        return {
            'job_id': job.get('id'), 'show_id': job.get('show_id'), 'state': job.get('state'),
            'kinds': job.get('kinds'), 'error': job.get('error'),
            'errors': detail.get('errors') or {}, 'warnings': detail.get('notes') or [],
            'files': [self._out(o) for o in data.get('outputs') or []],
        }

    def list_files(self, show_id, job_id=None):
        path = f'/api/shows/{_q(show_id)}/outputs' + (f'?job={_q(job_id)}' if job_id else '')
        data = self.show(show_id)._get(path) or {}
        return {'show_id': show_id, 'files': [self._out(o) for o in data.get('outputs') or []]}


def _q(text):
    return urllib.parse.quote(str(text), safe='')


def _default_file_url(o):
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src')
    if src not in sys.path:
        sys.path.insert(0, src)
    import show_jobs
    return show_jobs.signed_file_url(o['id'])


INSTRUCTIONS = """\
LED Raster Designer makes the paperwork for LED video walls: pixel maps,
cabinet ID, data and power maps, the cable binder PDF and the pull sheet.
Shows are kept on the server. Start with open_show (give external_ref, such as
the Flex quote number, so a rerun lands on the same show) or list_shows. A
"screen" or wall is columns x rows of cabinets of one panel model placed on a
canvas in pixels. set_walls sets every wall of a show at once from library
panels (search_panel_library finds them, e.g. Absen "VN4.8 Pro", "VN 8.3",
"JP8 Pro"). The other screen tools adjust one wall, and api_request reaches
any other /api route of the show (processors, port assignment, power).
Pixel maps are always drawn in the LEC style, with the logo, show, venue, year,
map number and version in a corner: set_map_title gives those words.
generate_paperwork makes the files and returns download links valid for a
day. save_version keeps the show as it is now.
"""


def build_server(tools=None):
    """The MCP server with every tool registered."""
    try:
        from mcp.server.mcpserver import MCPServer as Server  # mcp >= 2
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:
        from mcp.server.fastmcp import FastMCP as Server  # mcp 1.x
        from mcp.server.fastmcp.exceptions import ToolError

    h = tools or HostedTools()
    server = Server('LED Raster Designer', instructions=INSTRUCTIONS)

    def run(fn, *a, **k):
        try:
            return fn(*a, **k)
        except LRDError as e:
            raise ToolError(str(e)) from None

    @server.tool()
    def list_shows() -> dict:
        """Every show kept on the server, newest first."""
        return run(h.list_shows)

    @server.tool()
    def open_show(name: str, external_ref: str | None = None) -> dict:
        """Make a show, or find the one already made with this external_ref
        (such as a Flex quote or job number). Returns its show_id."""
        return run(h.open_show, name, external_ref)

    @server.tool()
    def get_show_summary(show_id: str) -> dict:
        """A show's canvases and every screen with its size in cabinets and
        pixels, position, panel model, weight and watts per cabinet."""
        return run(lambda: h.show(show_id).get_show_summary())

    @server.tool()
    def set_walls(show_id: str, walls: list[dict], replace: bool = True, fit_canvas: bool = True) -> dict:
        """Set a show's walls at once. Each wall: {"name", "manufacturer",
        "model", "columns", "rows", "offset_x"?, "offset_y"?, "canvas_id"?}
        with a library panel (search_panel_library). A wall without offsets
        goes to the right of the one before. replace (default) removes the
        show's screens first; false adds these to them. fit_canvas (default)
        grows the canvas raster to hold the walls, so no export cuts one off."""
        return run(h.set_walls, show_id, walls, replace, fit_canvas)

    @server.tool()
    def set_map_title(show_id: str, show: str | None = None, venue: str | None = None,
                      year: str | None = None, version: str | None = None) -> dict:
        """Set the words in the corner of a show's pixel maps, drawn as SHOW -
        VENUE YEAR, then MAP 1/1 @ 3840x2160 (worked out), then the version
        (V1). A word not given stays as it is. An empty one follows the show:
        its name, the binder's venue, the year in the binder's dates and the
        binder's Rev."""
        return run(h.set_map_title, show_id, show, venue, year, version)

    @server.tool()
    def search_panel_library(query: str = '', manufacturer: str | None = None, limit: int = 25) -> dict:
        """Search the LED panel library by model and/or manufacturer: pixels,
        mm size, pitch, weight and watts."""
        return run(lambda: h.library().search_panel_library(query, manufacturer, limit))

    @server.tool()
    def list_screens(show_id: str, canvas_id: str | None = None) -> list:
        """Every screen of a show, or only those on one canvas."""
        return run(lambda: h.show(show_id).list_screens(canvas_id))

    @server.tool()
    def get_screen(show_id: str, screen_id: str, include_cabinets: bool = False) -> dict:
        """Every field of one screen, by id or exact name."""
        return run(lambda: h.show(show_id).get_screen(screen_id, include_cabinets))

    @server.tool()
    def add_screen(show_id: str, name: str | None = None, columns: int = 8, rows: int = 5,
                   manufacturer: str | None = None, model: str | None = None,
                   cabinet_width: int | None = None, cabinet_height: int | None = None,
                   offset_x: float = 0, offset_y: float = 0, canvas_id: str | None = None) -> dict:
        """Add one screen of columns x rows cabinets at offset_x/offset_y px,
        of a library panel (manufacturer + model) or of cabinet_width x
        cabinet_height px."""
        return run(lambda: h.show(show_id).add_screen(name, columns, rows, cabinet_width, cabinet_height,
                                                      offset_x, offset_y, canvas_id, manufacturer, model))

    @server.tool()
    def update_screen(show_id: str, screen_id: str, fields: dict) -> dict:
        """Change fields on a screen, by id or exact name (name, columns,
        rows, offset_x, offset_y, powerVoltage, dataFlowPattern, ...)."""
        return run(lambda: h.show(show_id).update_screen(screen_id, fields))

    @server.tool()
    def delete_screen(show_id: str, screen_id: str) -> dict:
        """Delete a screen, by id or exact name."""
        return run(lambda: h.show(show_id).delete_screen(screen_id))

    @server.tool()
    def apply_panel_model(show_id: str, screen_id: str, manufacturer: str, model: str) -> dict:
        """Put a library panel on an existing screen."""
        return run(lambda: h.show(show_id).apply_panel_model(screen_id, manufacturer, model))

    @server.tool()
    def search_processor_catalog(query: str = '', limit: int = 40) -> dict:
        """Processors and cards the app knows, with the id add_processor takes."""
        return run(lambda: h.library().search_processor_catalog(query, limit))

    @server.tool()
    def list_processors(show_id: str) -> dict:
        """A show's processors, their cards and ports, and the network."""
        return run(lambda: h.show(show_id).list_processors())

    @server.tool()
    def add_processor(show_id: str, device_id: str, name: str = '') -> dict:
        """Add a processor to a show by catalog id."""
        return run(lambda: h.show(show_id).add_processor(device_id, name))

    @server.tool()
    def delete_processor(show_id: str, processor_id: str) -> dict:
        """Remove a processor from a show."""
        return run(lambda: h.show(show_id).delete_processor(processor_id))

    @server.tool()
    def generate_paperwork(show_id: str, kinds: list[str] | None = None, wait_seconds: int = 150) -> dict:
        """Make a show's files and return download links (valid a day).
        kinds: pixel_map, cabinet_id, show_look, data_flow, power (PNGs),
        psd, binder (cable binder PDF), pull_sheet (xlsx), resolume_xml.
        Default: pixel_map, cabinet_id, data_flow, power, binder,
        pull_sheet. Check the words on the pixel map first (set_map_title). If it is still running after wait_seconds, get_job
        checks on it."""
        return run(h.generate_paperwork, show_id, kinds, wait_seconds)

    @server.tool()
    def get_job(job_id: str) -> dict:
        """The state of a generate_paperwork job, and its files when done."""
        return run(h.get_job, job_id)

    @server.tool()
    def list_files(show_id: str, job_id: str | None = None) -> dict:
        """Files made for a show (or one job), newest first, with download links."""
        return run(h.list_files, show_id, job_id)

    @server.tool()
    def save_version(show_id: str, note: str | None = None) -> dict:
        """Keep the show as it is now as its next numbered version."""
        return run(h.save_version, show_id, note)

    @server.tool()
    def list_versions(show_id: str) -> dict:
        """A show's saved versions, newest first."""
        return run(h.list_versions, show_id)

    @server.tool()
    def api_request(show_id: str, method: str, path: str, body: dict | list | None = None) -> dict | list | None:
        """Call any other /api route of a show the way its page does (port
        assignments, canvases, groups, beaches, snakes, power). Routes that
        act on the computer are refused."""
        return run(lambda: h.show(show_id).api_request(method, path, body))

    return server


def build_app(server=None):
    """The ASGI app: streamable HTTP at /mcp, stateless (any instance can
    answer any request), with the Worker's X-LRD-User put in current_user."""
    server = server or build_server()
    kwargs = {'stateless_http': True, 'json_response': True}
    try:
        from mcp.server.transport_security import TransportSecuritySettings
        # The Worker is the gate and reaches this server under its own host
        # name, which DNS-rebinding protection (for local servers) would refuse.
        kwargs['transport_security'] = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    except ImportError:
        pass
    try:
        inner = server.streamable_http_app(**kwargs)
    except TypeError:  # mcp 1.x: settings on the server, not the call
        server.settings.stateless_http = True
        server.settings.json_response = True
        inner = server.streamable_http_app()

    async def app(scope, receive, send):
        if scope.get('type') == 'http':
            user = None
            for k, v in scope.get('headers') or []:
                if k.decode('latin-1').lower() == USER_HEADER.lower():
                    user = v.decode('utf-8', 'replace').strip()[:200] or None
            token = current_user.set(user)
            try:
                await inner(scope, receive, send)
            finally:
                current_user.reset(token)
        else:
            await inner(scope, receive, send)
    return app


def serve(host=None, port=None):
    import uvicorn
    host = host or os.environ.get('LRD_MCP_HOST', '127.0.0.1')
    port = int(port or os.environ.get('LRD_MCP_PORT', '8051'))
    uvicorn.run(build_app(), host=host, port=port, log_level='warning')


if __name__ == '__main__':
    serve()
