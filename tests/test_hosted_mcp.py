"""The hosted server's MCP tools and its Cloudflare pieces on the Python
side: mcp_server/lrd_hosted_mcp.py (run over the Flask test client, no
MCP SDK needed), the D1 store and R2 files through a stand-in gateway,
signed download links, the show library page, and the D1 migration."""

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..', 'src'))
sys.path.insert(0, os.path.join(HERE, '..', 'mcp_server'))

from app import app  # noqa: E402
import headless_export  # noqa: E402
import lrd_hosted_mcp  # noqa: E402
from lrd_mcp import LRDError  # noqa: E402
import show_jobs  # noqa: E402
import show_sessions  # noqa: E402
import show_store  # noqa: E402

FILE_KEY = 'k' * 40


class FlaskShowTransport:
    def __init__(self, client, show_id, user='tech@example.com'):
        self.client, self.show_id, self.user = client, show_id, user

    def __call__(self, method, path, body=None):
        headers = {'X-LRD-Page': 'mcp', 'X-LRD-User': self.user}
        if self.show_id:
            headers[show_sessions.SHOW_HEADER] = self.show_id
        kwargs = {'headers': headers}
        if body is not None:
            kwargs['json'] = body
        resp = self.client.open(path, method=method, **kwargs)
        return resp.status_code, dict(resp.headers), resp.data


class FakeExporter:
    def export(self, show_id, kinds):
        result = headless_export.ExportResult()
        for kind in kinds:
            result.files.append(headless_export.ExportedFile(kind, f'{kind}.png', 'image/png', kind.encode()))
        result.notes = ['a page warning']
        return result


@pytest.fixture()
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv('LRD_MULTI_SHOW', '1')
    monkeypatch.setenv('LRD_FILE_KEY', FILE_KEY)
    monkeypatch.setenv('LRD_PUBLIC_URL', 'https://lrd.mcp.example')
    app.config['TESTING'] = True
    store = show_store.SQLiteStore(':memory:')
    saved = dict(show_sessions._sessions)
    show_sessions.reset_all()
    show_sessions.set_store(store)
    runner = show_jobs.JobRunner(store, show_jobs.LocalBlobs(str(tmp_path / 'out')), FakeExporter)
    runner.start()
    show_jobs.set_runner(runner)
    try:
        with app.test_client() as client:
            yield client, store
    finally:
        show_jobs.set_runner(None)
        show_sessions.set_store(None)
        show_sessions.reset_all()
        show_sessions._sessions.update(saved)


@pytest.fixture()
def tools(hosted):
    client, _ = hosted
    return lrd_hosted_mcp.HostedTools(lambda show_id: FlaskShowTransport(client, show_id))


# ── the MCP tools ──────────────────────────────────────────────────────────

def test_open_show_reuses_the_external_ref(tools):
    a = tools.open_show('Spring Gala', '26-0648')
    b = tools.open_show('Spring Gala again', '26-0648')
    assert a['created'] is True and b['created'] is False
    assert a['show_id'] == b['show_id']
    assert [s['id'] for s in tools.list_shows()['shows']] == [a['show_id']]


def test_set_walls_places_lec_tiles_and_fits_the_canvas(tools):
    sid = tools.open_show('Gala')['show_id']
    out = tools.set_walls(sid, [
        {'name': 'Main', 'manufacturer': 'Absen', 'model': 'VN4.8 Pro', 'columns': 22, 'rows': 6},
        {'name': 'SR IMAG', 'manufacturer': 'Absen', 'model': 'JP8 Pro', 'columns': 4, 'rows': 3},
        {'name': 'Fill', 'manufacturer': 'Absen', 'model': 'VN 8.3', 'columns': 2, 'rows': 2, 'offset_x': 0, 'offset_y': 1300},
    ])
    main, imag, fill = out['walls']
    # LEC's record: a 22x6 VN4.8 wall is 2288 x 1248
    assert (main['width_px'], main['height_px']) == (2288, 1248)
    assert main['panelModelName'] == 'Absen VN4.8 Pro'
    assert (imag['offset_x'], imag['offset_y']) == (2288, 0)
    assert (imag['cabinet_width'], imag['cabinet_height']) == (112, 112)
    assert (fill['cabinet_width'], fill['cabinet_height']) == (60, 120)
    # a new hosted show's 3840 x 2160 canvas holds them as it is
    assert out['canvases_resized'] == []
    summary = tools.show(sid).get_show_summary()
    assert [summary['canvases'][0][k] for k in ('raster_width', 'raster_height')] == [3840, 2160]
    # and grows, in width or height, for walls it does not hold
    out = tools.set_walls(sid, [{'name': 'Wide', 'manufacturer': 'Absen', 'model': 'VN4.8 Pro', 'columns': 48, 'rows': 6}])
    canvas = out['canvases_resized'][0]
    assert (canvas['raster_width'], canvas['raster_height']) == (48 * 104, 2160)
    assert canvas['show_raster_width'] == 48 * 104


def test_set_map_title_keeps_the_words_it_is_not_given(tools):
    sid = tools.open_show('Gala')['show_id']
    tools.set_map_title(sid, venue=' Town  Hall ', version='V2')
    out = tools.set_map_title(sid, year=2027, version='')
    want = {'show': '', 'venue': 'Town Hall', 'year': '2027', 'version': ''}
    assert out['map_title'] == want
    assert tools.show(sid)._project()[0]['mapTitle'] == want


def test_set_walls_replaces_and_checks_everything_first(tools):
    sid = tools.open_show('Gala')['show_id']
    tools.set_walls(sid, [{'name': 'Old', 'manufacturer': 'Absen', 'model': 'JP8 Pro', 'columns': 2, 'rows': 2}])
    with pytest.raises(LRDError):
        tools.set_walls(sid, [{'name': 'Bad', 'manufacturer': 'Absen', 'model': 'No Such Tile', 'columns': 2, 'rows': 2}])
    # a bad wall changed nothing
    assert [s['name'] for s in tools.show(sid).list_screens()] == ['Old']
    out = tools.set_walls(sid, [{'name': 'New', 'manufacturer': 'Absen', 'model': 'JP8 Pro', 'columns': 3, 'rows': 2}])
    assert out['removed'] == ['Old']
    assert [s['name'] for s in tools.show(sid).list_screens()] == ['New']
    more = tools.set_walls(sid, [{'name': 'Side', 'manufacturer': 'Absen', 'model': 'JP8 Pro', 'columns': 1, 'rows': 1}], replace=False)
    assert more['walls'][0]['offset_x'] == 3 * 112
    with pytest.raises(LRDError):
        tools.set_walls(sid, [{'model': 'JP8 Pro', 'columns': 0, 'rows': 2}])


def test_shows_do_not_see_each_other(tools):
    a = tools.open_show('A')['show_id']
    b = tools.open_show('B')['show_id']
    tools.set_walls(a, [{'name': 'Only A', 'manufacturer': 'Absen', 'model': 'JP8 Pro', 'columns': 2, 'rows': 2}])
    assert tools.show(b).list_screens() == []


def test_generate_paperwork_returns_signed_links(tools, hosted):
    client, _ = hosted
    sid = tools.open_show('Gala')['show_id']
    tools.set_walls(sid, [{'name': 'Main', 'manufacturer': 'Absen', 'model': 'VN4.8 Pro', 'columns': 4, 'rows': 2}])
    res = tools.generate_paperwork(sid, ['pixel_map', 'binder'], wait_seconds=20)
    assert res['state'] == 'done'
    assert res['warnings'] == ['a page warning']
    assert sorted(f['kind'] for f in res['files']) == ['binder', 'pixel_map']
    link = [f for f in res['files'] if f['kind'] == 'binder'][0]['download_url']
    assert link.startswith('https://lrd.mcp.example/files/')
    path = link[len('https://lrd.mcp.example'):]
    assert client.get(path).data == b'binder'
    assert client.get(path[:-2] + '00').status_code == 403
    assert len(tools.list_files(sid)['files']) == 2
    with pytest.raises(LRDError):
        tools.generate_paperwork(sid, ['nope'])


def test_versions(tools):
    sid = tools.open_show('Gala')['show_id']
    assert tools.save_version(sid, 'first')['version'] == 1
    assert tools.list_versions(sid)['versions'][0]['saved_by'] == 'tech@example.com'


def test_a_show_id_is_required(tools):
    with pytest.raises(LRDError):
        tools.show('')


def test_the_server_registers_every_tool():
    pytest.importorskip('mcp')
    server = lrd_hosted_mcp.build_server(lrd_hosted_mcp.HostedTools(lambda s: None))
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    # On a thread of its own: a browser test earlier in the same process leaves
    # an event loop running on this one, and asyncio.run refuses that.
    with ThreadPoolExecutor(1) as pool:
        tools = pool.submit(lambda: asyncio.run(server.list_tools())).result()
    names = {t.name for t in tools}
    assert {'open_show', 'set_walls', 'set_map_title', 'generate_paperwork', 'get_job', 'list_files', 'api_request'} <= names


# ── signed links ───────────────────────────────────────────────────────────

def test_signed_links_expire(monkeypatch):
    monkeypatch.setenv('LRD_FILE_KEY', FILE_KEY)
    monkeypatch.setenv('LRD_PUBLIC_URL', 'https://x.example/')
    url = show_jobs.signed_file_url('abc', seconds=60, now=1000)
    assert url.startswith('https://x.example/files/abc?exp=1060&sig=')
    sig = url.split('sig=')[1]
    assert not show_jobs._file_link_ok('abc', '1060', sig)       # long past
    fresh = show_jobs.signed_file_url('abc')
    exp, sig = fresh.split('exp=')[1].split('&sig=')
    assert show_jobs._file_link_ok('abc', exp, sig)
    assert not show_jobs._file_link_ok('abd', exp, sig)
    monkeypatch.setenv('LRD_FILE_KEY', 'short')
    assert show_jobs.signed_file_url('abc') is None


# ── D1 and R2 through a stand-in for the Worker's gateways ─────────────────

class Gateway(BaseHTTPRequestHandler):
    db = None
    files = {}

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert self.path == '/query'
        cur = Gateway.db._db.execute(body['sql'], body['params'])
        rows = [dict(r) for r in cur.fetchall()]
        Gateway.db._db.commit()
        out = json.dumps({'rows': rows}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_PUT(self):
        Gateway.files[self.path] = (self.rfile.read(int(self.headers['Content-Length'])), self.headers['Content-Type'])
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        hit = Gateway.files.get(self.path)
        self.send_response(200 if hit else 404)
        self.end_headers()
        if hit:
            self.wfile.write(hit[0])


@pytest.fixture()
def gateway():
    Gateway.db = show_store.SQLiteStore(':memory:')
    Gateway.files = {}
    server = ThreadingHTTPServer(('127.0.0.1', 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}'
    finally:
        server.shutdown()


def test_the_d1_store_through_the_gateway(gateway, monkeypatch):
    monkeypatch.setenv('LRD_STORE', f'd1:{gateway}')
    store = show_store.store_from_env()
    assert isinstance(store, show_store.D1Store)
    store.save('s1', json.dumps({'name': 'Gala', 'layers': []}), by='a@example.com')
    store.save('s1', json.dumps({'name': 'Gala 2', 'layers': []}))
    assert store.load('s1')[0]['name'] == 'Gala 2'
    assert store.list_shows()[0]['rev'] == 2
    assert store.add_version('s1', '{"v":1}') == 1
    assert store.add_version('s1', '{"v":2}') == 2
    assert store.load_version('s1', 2) == {'v': 2}
    store.set_external_ref('s1', 'ref-1')
    assert store.find_by_external_ref('ref-1') == 's1'
    store.add_job({'id': 'j1', 'show_id': 's1', 'kinds': '[]', 'state': 'queued', 'created_at': 1.0})
    store.update_job('j1', state='done')
    assert store.get_job('j1')['state'] == 'done'


def test_r2_files_through_the_gateway(gateway, monkeypatch):
    monkeypatch.setenv('LRD_OUTPUTS', f'r2:{gateway}')
    blobs = show_jobs.blobs_from_env()
    blobs.put('show 1/job/a b.png', b'png!', 'image/png')
    assert blobs.get('show 1/job/a b.png') == b'png!'
    assert Gateway.files['/show%201/job/a%20b.png'][1] == 'image/png'
    assert blobs.get('show 1/job/none.png') is None
    with pytest.raises(ValueError):
        blobs.put('../x', b'')


# ── the library page, and the D1 migration ─────────────────────────────────

def test_the_editor_starts_at_the_show_library(hosted):
    client, _ = hosted
    resp = client.get('/')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/shows')
    client.post('/api/shows', json={'name': 'Gala <b>'})
    page = client.get('/shows').get_data(as_text=True)
    assert 'Gala &lt;b&gt;' in page and '/?lrd_show=Gala-b-' in page


def test_the_d1_migration_has_the_stores_tables():
    with open(os.path.join(HERE, '..', 'cloudflare', 'migrations', '0001_init.sql')) as f:
        migration = f.read()
    for statement in show_store.SCHEMA.split(';'):
        if statement.strip():
            assert statement.strip() in migration, statement.strip()[:60]
