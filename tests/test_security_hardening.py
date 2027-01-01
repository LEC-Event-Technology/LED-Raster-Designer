"""Security regression tests for Cloudflare-hosted multi-show hardening,
MCP path normalization, imageData & canvas validation, XLSX formula safety,
ZIP member sanitization, and resource/header guards."""

import base64
import io
import json
import os
import socket
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openpyxl
import pytest

HERE = os.path.dirname(__file__)
ROOT = os.path.abspath(os.path.join(HERE, '..'))
sys.path.insert(0, os.path.join(ROOT, 'src'))
sys.path.insert(0, os.path.join(ROOT, 'mcp_server'))

import app as app_module  # noqa: E402
import lrd_hosted_mcp  # noqa: E402
import pull_sheet  # noqa: E402
import routes_dialog  # noqa: E402
import show_jobs  # noqa: E402
import show_sessions  # noqa: E402
import show_store  # noqa: E402
from lrd_mcp import LRDError, LRDTools  # noqa: E402

TINY_PNG_DATA_URL = (
    'data:image/png;base64,'
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='
)


def test_mcp_api_request_blocks_percent_encoded_and_unlisted_routes():
    calls = []
    tools = LRDTools(lambda m, p, b=None: (calls.append((m, p)) or (200, {}, b'{}')))
    blocked_paths = [
        '/api/%6eative-dialog/write-file',
        '/api/%4eative-dialog/read-file',
        '/api/%256eative-dialog/write-file',
        '/api/native-dialog/available',
        '/api/project/../native-dialog/write-file',
        '/api/project/%2e%2e/native-dialog/write-file',
        '/api/app/quit',
        '/api/%61pp/quit',
        '/api/update/install',
        '/api/logs',
        '/api/logs/reveal',
        '/api/output/native',
        '/api/output/feed/1/frame',
        '/api/shows',
        '/api/outputs/123',
        '/api/jobs/123',
        '/api/panel-catalog/refresh',
        'http://127.0.0.1:8080/api/project',
        '/api/project\\..\\native-dialog\\write-file',
    ]
    for path in blocked_paths:
        with pytest.raises(LRDError):
            tools.api_request('POST', path, {})
    assert calls == []

    # Legitimate show routes normalize cleanly and forward
    tools.api_request('GET', '/api/beaches?x=1')
    assert calls == [('GET', '/api/beaches?x=1')]


def test_mcp_api_request_keeps_names_with_spaces_and_accents_encoded():
    calls = []
    tools = LRDTools(lambda m, p, b=None: (calls.append(p) or (200, {}, b'{}')))
    for path in ('/api/presets/My%20Preset', '/api/presets/My Preset',
                 '/api/presets/Caf%C3%A9', '/api/presets/a%3Fb'):
        tools.api_request('GET', path)
    assert calls == ['/api/presets/My%20Preset', '/api/presets/My%20Preset',
                     '/api/presets/Caf%C3%A9', '/api/presets/a%3Fb']


def test_request_size_is_capped_on_the_hosted_server_only():
    script = "import app; print('LIMIT', app.app.config['MAX_CONTENT_LENGTH'])"
    for hosted, want in (('1', 'LIMIT 134217728'), ('', 'LIMIT None')):
        env = {k: v for k, v in os.environ.items() if k != 'LRD_MAX_CONTENT_LENGTH'}
        env['LRD_MULTI_SHOW'] = hosted
        out = subprocess.run([sys.executable, '-c', script], cwd=os.path.join(ROOT, 'src'), env=env,
                             capture_output=True, text=True, check=True, timeout=60).stdout
        assert want in out, (hosted, out)


def test_preset_picker_escapes_the_sizes_a_preset_carries():
    text = open(os.path.join(ROOT, 'src/static/js/app-presets.js'), encoding='utf-8').read()
    assert 'sublabel: this.formatPresetSublabel(' not in text
    assert text.count('sublabel: this.escapeHtml(this.formatPresetSublabel(') == 2


def test_hosted_mode_disables_all_host_only_endpoints_even_from_loopback(monkeypatch):
    monkeypatch.setenv('LRD_MULTI_SHOW', '1')
    store = show_store.SQLiteStore(':memory:')
    saved = dict(show_sessions._sessions)
    show_sessions.reset_all()
    show_sessions.set_store(store)
    try:
        with app_module.app.test_client() as client:
            loopback = {'REMOTE_ADDR': '127.0.0.1'}
            host_routes = [
                ('GET', '/api/native-dialog/available'),
                ('POST', '/api/native-dialog/write-file'),
                ('POST', '/api/native-dialog/write-multiple'),
                ('POST', '/api/native-dialog/read-file'),
                ('POST', '/api/native-dialog/save-file'),
                ('GET', '/api/output/native'),
                ('POST', '/api/output/feed/f1/frame'),
                ('POST', '/api/app/quit'),
                ('POST', '/api/update/download'),
                ('GET', '/api/update/status'),
                ('POST', '/api/update/install'),
                ('GET', '/api/logs'),
                ('DELETE', '/api/logs'),
                ('POST', '/api/logs/reveal'),
                ('GET', '/api/panel-catalog/refresh'),
            ]
            for method, path in host_routes:
                resp = client.open(path, method=method, json={}, environ_overrides=loopback)
                assert resp.status_code == 403, (method, path, resp.status_code)
    finally:
        show_sessions.set_store(None)
        show_sessions.reset_all()
        show_sessions._sessions.update(saved)


def test_host_is_ours_blocks_external_domain_prefix_and_hosted_ip_fallthrough(monkeypatch):
    own = socket.gethostname().lower()
    short = own.split('.', 1)[0]
    monkeypatch.delenv('LRD_MULTI_SHOW', raising=False)
    assert routes_dialog._host_is_ours(f'{own}.evil.example:8050') is False
    assert routes_dialog._host_is_ours(f'{short}.evil.example:8050') is False
    assert routes_dialog._host_is_ours(f'{own}.local:8050') is True

    monkeypatch.setenv('LRD_MULTI_SHOW', '1')
    monkeypatch.setenv('LRD_PUBLIC_HOSTS', 'lrd.example.com')
    assert routes_dialog._host_is_ours('lrd.example.com') is True
    assert routes_dialog._host_is_ours('127.0.0.1:8080') is True
    assert routes_dialog._host_is_ours('192.168.1.50:8080') is False
    assert routes_dialog._host_is_ours(own) is False


def test_image_data_url_and_canvas_color_validation(client):
    for bad_url in (
        'http://files.lrd/show1/job1/secret.png',
        'http://127.0.0.1:8080/api/outputs/1',
        'https://evil.example/beacon.png',
        'javascript:alert(1)',
        'data:text/html;base64,PHNjcmlwdD4=',
    ):
        resp = client.post('/api/layer/add-image', json={'name': 'Bad', 'imageData': bad_url})
        assert resp.status_code == 400, bad_url

    ok = client.post('/api/layer/add-image', json={'name': 'Good', 'imageData': TINY_PNG_DATA_URL})
    assert ok.status_code == 200
    lid = ok.get_json()['id']

    bad_put = client.put(f'/api/layer/{lid}', json={'imageData': 'http://files.lrd/x.png'})
    assert bad_put.status_code == 400

    # Canvas color injection and oversized raster dimensions are sanitized/clamped
    created = client.post('/api/canvas', json={
        'name': 'Test',
        'color': '#4A90E2;" onmouseover="alert(1)',
        'raster_width': 999999,
        'raster_height': 999999,
    }).get_json()
    c = created['canvases'][-1]
    assert '"' not in c['color'] and '<' not in c['color']
    assert c['raster_width'] == 30000 and c['raster_height'] == 30000


def test_pull_sheet_escapes_formula_triggers_in_all_user_cells():
    pull_list = {
        'positions': [{
            'name': '=HYPERLINK("http://evil.example")',
            'rows': [
                {
                    'type': '=WEBSERVICE("http://evil.example")',
                    'length': '+10+10',
                    'qty': 2,
                    'label': '-CMD()',
                    'notes': '@SUM(A1:A5)',
                }
                for _ in range(62)  # triggers Overflow sheet (>60 rows)
            ],
        }],
    }
    meta = {
        'project_name': '=1+1',
        'engineer': '+2+2',
        'rev': '-3+3',
        'date': '@TODAY()',
    }
    xlsx_bytes, _ = pull_sheet.build_workbook(pull_list, meta=meta)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws = wb[pull_sheet.SHEET]
    for ref in ('B2', 'B3', 'E2', 'E3'):
        assert ws[ref].data_type == 's', (ref, ws[ref].data_type)
        assert ws[ref].quotePrefix is True, ref

    col0 = pull_sheet.BLOCK_COLS[0]
    title_cell = ws.cell(pull_sheet.TITLE_ROW, col0)
    assert title_cell.data_type == 's' and title_cell.quotePrefix is True
    for offset in (0, 1, 3, 4):
        c = ws.cell(pull_sheet.FIRST_DATA_ROW, col0 + offset)
        assert c.data_type == 's' and c.quotePrefix is True

    ov = wb[pull_sheet.OVERFLOW]
    for col_idx in (1, 2, 3, 5, 6):
        c = ov.cell(2, col_idx)
        assert c.data_type == 's' and c.quotePrefix is True


def test_zip_exports_sanitize_path_traversal_and_deduplicate_entries(client):
    resp = client.post('/api/export/zip-images', json={
        'project_name': 'Show',
        'images': [
            {'name': '../../etc/cron.d/pwn', 'data': TINY_PNG_DATA_URL},
            {'name': '..\\..\\evil.sh', 'data': TINY_PNG_DATA_URL},
            {'name': 'dir/pwn.png', 'data': TINY_PNG_DATA_URL},
        ],
    })
    assert resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
        names = zf.namelist()
    assert len(names) == 3
    for name in names:
        assert '/' not in name and '\\' not in name and '..' not in name
        assert name.endswith('.png')


def test_file_signer_gateway_and_bounded_job_queue(monkeypatch, tmp_path):
    class SignHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            assert self.path == '/sign-file'
            payload = json.dumps({'url': f'https://mcp.example/files/{body["output_id"]}?exp=9&sig=abc'}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(('127.0.0.1', 0), SignHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.delenv('LRD_FILE_KEY', raising=False)
        monkeypatch.setenv('LRD_FILE_SIGNER', f'http://127.0.0.1:{server.server_address[1]}/sign-file')
        assert show_jobs.signed_file_url('out99') == 'https://mcp.example/files/out99?exp=9&sig=abc'
    finally:
        server.shutdown()

    # Bounded export queue rejects overflow without starting workers
    store = show_store.SQLiteStore(':memory:')
    jr = show_jobs.JobRunner(store, show_jobs.LocalBlobs(str(tmp_path / 'b')), lambda: None, max_queue=2)
    jr.submit('s1', ['pixel_map'])
    jr.submit('s1', ['pixel_map'])
    import queue
    with pytest.raises(queue.Full):
        jr.submit('s1', ['pixel_map'])


def test_security_headers_limits_and_no_js_function_constructor(client):
    assert app_module.Image.MAX_IMAGE_PIXELS is not None and app_module.Image.MAX_IMAGE_PIXELS <= 900_000_000
    assert app_module.app.config['SECRET_KEY'] != 'led-raster-designer-secret'

    # Grid clamp prevents unbounded panel allocation
    clamped = {'rows': 50000, 'columns': 50000, 'cabinet_width': 100, 'cabinet_height': 100}
    panels = app_module._build_panels(clamped)
    assert len(panels) <= app_module.MAX_CABINETS_PER_LAYER

    resp = client.get('/api/version')
    assert resp.headers.get('X-Content-Type-Options') == 'nosniff'
    assert resp.headers.get('X-Frame-Options') == 'DENY'
    assert "frame-ancestors 'none'" in (resp.headers.get('Content-Security-Policy') or '')
    assert "img-src 'self' data: blob:" in (resp.headers.get('Content-Security-Policy') or '')

    # Verify new Function() was removed from helpers.js and app-stage3d-panel.js
    for rel in ('src/static/js/helpers.js', 'src/static/js/app-stage3d-panel.js'):
        text = open(os.path.join(ROOT, rel), encoding='utf-8').read()
        assert 'new Function' not in text, rel

    # Verify arithmetic parser evaluates expressions accurately as an ES module under Node
    node_script = """
    import assert from 'node:assert';
    globalThis.window = globalThis;
    Object.defineProperty(globalThis, 'navigator', {
      value: { platform: 'MacIntel', userAgent: 'Mac' },
      configurable: true,
    });
    globalThis.document = {
      documentElement: { classList: { add(){} } },
      querySelectorAll(){ return []; },
      addEventListener(){},
    };
    const { evaluateMathExpression, _parseArithmeticExpression } = await import('./src/static/js/helpers.js');
    assert.strictEqual(evaluateMathExpression('10 + 20 * 2'), 50);
    assert.strictEqual(evaluateMathExpression('(10 + 20) / 2'), 15);
    assert.strictEqual(evaluateMathExpression('-5 + 3.5'), -1.5);
    assert.strictEqual(_parseArithmeticExpression('100 / (2 + 3)'), 20);
    let threw = false;
    try { _parseArithmeticExpression('2+'); } catch (_) { threw = true; }
    assert.strictEqual(threw, true);
    """
    subprocess.run(['node', '--input-type=module', '-e', node_script], cwd=ROOT, check=True, timeout=10)
