"""Exports made server side (show_jobs.py, headless_export.py): a job runs
on a worker, its files go to the blob store with a record each, and the
routes hand them back. The queue is tested with a stand-in exporter; the
last test runs the real headless page and is skipped without Playwright."""

import datetime
import io
import os
import socket
import sys
import threading
import time
import zipfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from app import app, socketio  # noqa: E402
import headless_export  # noqa: E402
import show_jobs  # noqa: E402
import show_sessions  # noqa: E402
import show_store  # noqa: E402

LAYER = {'name': 'Main', 'columns': 6, 'rows': 3, 'cabinet_width': 104, 'cabinet_height': 208}


class FakeExporter:
    def __init__(self):
        self.calls = []

    def export(self, show_id, kinds):
        self.calls.append((show_id, list(kinds)))
        result = headless_export.ExportResult()
        for kind in kinds:
            if kind == 'resolume_xml':
                result.errors[kind] = 'no screens'
                continue
            result.files.append(headless_export.ExportedFile(
                kind, f'{show_id} {kind}/x.png', 'image/png', f'{kind}-bytes'.encode()))
        result.notes = ['a warning from the page']
        return result


@pytest.fixture()
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv('LRD_MULTI_SHOW', '1')
    app.config['TESTING'] = True
    store = show_store.SQLiteStore(':memory:')
    saved = dict(show_sessions._sessions)
    show_sessions.reset_all()
    show_sessions.set_store(store)
    fake = FakeExporter()
    runner = show_jobs.JobRunner(store, show_jobs.LocalBlobs(str(tmp_path / 'out')), lambda: fake)
    runner.start()
    show_jobs.set_runner(runner)
    try:
        with app.test_client() as client:
            yield client, runner, fake
    finally:
        show_jobs.set_runner(None)
        show_sessions.set_store(None)
        show_sessions.reset_all()
        show_sessions._sessions.update(saved)


def _made_show(client, name='Gala'):
    show_id = client.post('/api/shows', json={'name': name}).get_json()['id']
    client.post('/api/layer/add', json=LAYER, headers={show_sessions.SHOW_HEADER: show_id})
    return show_id


def test_a_job_makes_and_keeps_its_files(hosted):
    client, runner, fake = hosted
    show_id = _made_show(client)
    resp = client.post(f'/api/shows/{show_id}/exports', json={'kinds': ['pixel_map', 'binder', 'resolume_xml']},
                       headers={'X-LRD-User': 'tech@example.com'})
    assert resp.status_code == 202
    job = resp.get_json()['job']
    assert job['state'] == 'queued' and job['kinds'] == ['pixel_map', 'binder', 'resolume_xml']
    done = runner.wait(job['id'], timeout=10)
    assert done['state'] == 'done'
    assert done['requested_by'] == 'tech@example.com'
    assert done['detail']['errors'] == {'resolume_xml': 'no screens'}
    assert done['detail']['notes'] == ['a warning from the page']
    assert fake.calls == [(show_id, ['pixel_map', 'binder', 'resolume_xml'])]

    got = client.get(f'/api/jobs/{job["id"]}').get_json()
    assert sorted(o['kind'] for o in got['outputs']) == ['binder', 'pixel_map']
    one = [o for o in got['outputs'] if o['kind'] == 'binder'][0]
    assert '/' not in one['filename']
    file = client.get(one['url'])
    assert file.status_code == 200
    assert file.data == b'binder-bytes'
    assert file.mimetype == 'image/png'
    assert one['filename'] in file.headers['Content-Disposition']

    listed = client.get(f'/api/shows/{show_id}/outputs').get_json()['outputs']
    assert len(listed) == 2
    assert client.get(f'/api/shows/{show_id}/jobs').get_json()['jobs'][0]['id'] == job['id']


def test_the_default_kinds(hosted):
    client, runner, fake = hosted
    show_id = _made_show(client)
    job = client.post(f'/api/shows/{show_id}/exports', json={}).get_json()['job']
    runner.wait(job['id'], timeout=10)
    assert fake.calls[-1][1] == list(headless_export.DEFAULT_KINDS)


def test_a_job_that_makes_nothing_failed(hosted):
    client, runner, _ = hosted
    show_id = _made_show(client)
    job = client.post(f'/api/shows/{show_id}/exports', json={'kinds': ['resolume_xml']}).get_json()['job']
    done = runner.wait(job['id'], timeout=10)
    assert done['state'] == 'failed'
    assert 'no screens' in done['error']


def test_a_broken_exporter_fails_the_job_and_the_next_one_runs(hosted):
    client, runner, fake = hosted
    show_id = _made_show(client)
    made = []

    def factory():
        made.append(1)
        if len(made) == 1:
            class Broken:
                def export(self, *_):
                    raise RuntimeError('browser crashed')

                def close(self):
                    pass
            return Broken()
        return fake
    runner.exporter_factory = factory
    first = client.post(f'/api/shows/{show_id}/exports', json={'kinds': ['power']}).get_json()['job']
    assert runner.wait(first['id'], timeout=10)['error'] == 'browser crashed'
    second = client.post(f'/api/shows/{show_id}/exports', json={'kinds': ['power']}).get_json()['job']
    assert runner.wait(second['id'], timeout=10)['state'] == 'done'


def test_bad_requests(hosted):
    client, _, _ = hosted
    show_id = _made_show(client)
    assert client.post(f'/api/shows/{show_id}/exports', json={'kinds': ['nope']}).status_code == 400
    assert client.post('/api/shows/no-such-show/exports', json={}).status_code == 404
    assert client.post('/api/shows/a.b/exports', json={}).status_code == 400
    assert client.get('/api/jobs/nope').status_code == 404
    assert client.get('/api/outputs/nope').status_code == 404


def test_blob_keys_stay_in_their_folder(tmp_path):
    blobs = show_jobs.LocalBlobs(str(tmp_path))
    with pytest.raises(ValueError):
        blobs.put('../escape', b'x')
    blobs.put('a/b/c.png', b'x')
    assert blobs.get('a/b/c.png') == b'x'
    assert blobs.get('a/b/none.png') is None


def test_the_desktop_app_makes_no_exports(monkeypatch):
    monkeypatch.delenv('LRD_MULTI_SHOW', raising=False)
    show_jobs.set_runner(None)
    with app.test_client() as client:
        assert client.post('/api/shows/default/exports', json={}).status_code == 404


# ── The real page ──────────────────────────────────────────────────────────

def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def test_the_headless_page_makes_every_export(monkeypatch):
    pytest.importorskip('playwright.sync_api')
    if not headless_export.chromium_path() and not os.environ.get('PLAYWRIGHT_BROWSERS_PATH'):
        pytest.skip('no Chromium for Playwright')
    monkeypatch.setenv('LRD_MULTI_SHOW', '1')
    # A zone whose date is not the UTC one at this hour: the paperwork carries
    # the date where LRD_TIMEZONE says, not the container's (UTC).
    now = datetime.datetime.now(datetime.timezone.utc)
    zone, hours = ('Pacific/Kiritimati', 14) if now.hour >= 10 else ('Pacific/Pago_Pago', -11)
    monkeypatch.setenv('LRD_TIMEZONE', zone)
    store = show_store.SQLiteStore(':memory:')
    saved = dict(show_sessions._sessions)
    show_sessions.reset_all()
    show_sessions.set_store(store)
    port = _free_port()
    threading.Thread(target=lambda: socketio.run(app, host='127.0.0.1', port=port, allow_unsafe_werkzeug=True,
                                                 use_reloader=False, log_output=False), daemon=True).start()
    try:
        with app.test_client() as client:
            client.post('/api/layer/add', json=LAYER, headers={show_sessions.SHOW_HEADER: 'real'})
        for _ in range(50):
            with socket.socket() as s:
                if s.connect_ex(('127.0.0.1', port)) == 0:
                    break
            time.sleep(0.1)
        # On a thread of its own, as the job runner runs it: Playwright's sync
        # API refuses a thread that already runs the browser tests' driver.
        out = {}

        def run():
            try:
                with headless_export.HeadlessExporter(f'http://127.0.0.1:{port}') as ex:
                    out['result'] = ex.export('real', list(headless_export.KINDS))
            except Exception as exc:  # reported by the assert below
                out['error'] = exc
        worker = threading.Thread(target=run)
        worker.start()
        worker.join(300)
        assert 'error' not in out, out.get('error')
        result = out['result']
        assert result.errors == {}
        by_kind = {f.kind: f for f in result.files}
        assert set(by_kind) == set(headless_export.KINDS)
        assert by_kind['pixel_map'].data[:8] == b'\x89PNG\r\n\x1a\n'
        assert by_kind['binder'].data[:5] == b'%PDF-'
        assert by_kind['pull_sheet'].data[:2] == b'PK'
        day = ((now + datetime.timedelta(hours=hours)).date() - datetime.date(1899, 12, 30)).days
        with zipfile.ZipFile(io.BytesIO(by_kind['pull_sheet'].data)) as z:
            assert f'<v>{day}</v>' in z.read('xl/worksheets/sheet1.xml').decode()
        assert by_kind['psd'].data[:4] == b'8BPS'
        assert b'<?xml' in by_kind['resolume_xml'].data[:100]
    finally:
        show_sessions.set_store(None)
        show_sessions.reset_all()
        show_sessions._sessions.update(saved)
