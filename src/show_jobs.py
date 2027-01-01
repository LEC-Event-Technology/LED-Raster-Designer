"""Export jobs: make a show's files server side and keep them.

A job is one request for some of a show's exports (headless_export.KINDS).
Jobs wait in a queue and a worker thread runs them one at a time in its own
headless browser (LRD_JOB_WORKERS threads, default 1: each export draws
full-size canvases, so more at once mostly makes each one slower). The
files a job makes go to the blob store, and a record of each to the show
store's outputs table, so the latest pixel map or binder of a show can be
fetched again without making it again.

    POST /api/shows/<id>/exports   {kinds?: [...]} -> 202 {job}
    GET  /api/jobs/<job_id>                        -> {job, outputs}
    GET  /api/shows/<id>/jobs                      -> the show's last jobs
    GET  /api/shows/<id>/outputs   ?job=<job_id>   -> file records
    GET  /api/outputs/<output_id>                  -> the file itself

Settings (environment):
  LRD_OUTPUTS       where files go: dir:<path>, or r2:<gateway url>
  LRD_JOB_WORKERS   worker threads (1)
  LRD_SELF_URL      the URL the headless page opens the show at
                    (http://127.0.0.1:<LRD_PORT>)
  LRD_FILE_KEY      signs download links (/files/<id>?exp=&sig=) that work
                    without signing in, for an MCP client to fetch a file
  LRD_PUBLIC_URL    the address those links start with
"""
import hashlib
import hmac
import json
import os
import queue
import re
import threading
import time
import uuid

from flask import Blueprint, Response, jsonify, request

import headless_export
import show_sessions

jobs_bp = Blueprint('jobs', __name__)


# ── Where the files go ─────────────────────────────────────────────────────

class LocalBlobs:
    """Files in a folder, by key (show/job/filename)."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def _path(self, key):
        path = os.path.abspath(os.path.join(self.root, key))
        if not path.startswith(self.root + os.sep):
            raise ValueError('bad blob key')
        return path

    def put(self, key, data, mime=None):
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)

    def get(self, key):
        try:
            with open(self._path(key), 'rb') as f:
                return f.read()
        except FileNotFoundError:
            return None


class GatewayBlobs:
    """Files in Cloudflare R2, through the Worker's file gateway
    (cloudflare/src/gateways.ts): PUT and GET http://<gateway>/<key>."""

    def __init__(self, url, timeout=60):
        self.url = url.rstrip('/')
        self.timeout = timeout

    def _req(self, method, key, data=None, mime=None):
        import urllib.parse
        import urllib.request
        if '..' in key.split('/'):
            raise ValueError('bad blob key')
        url = self.url + '/' + urllib.parse.quote(key)
        headers = {'Content-Type': mime} if mime else {}
        return urllib.request.Request(url, data=data, method=method, headers=headers)

    def put(self, key, data, mime=None):
        import urllib.request
        with urllib.request.urlopen(self._req('PUT', key, data, mime or 'application/octet-stream'),
                                    timeout=self.timeout):
            pass

    def get(self, key):
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(self._req('GET', key), timeout=self.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise


def blobs_from_env():
    spec = os.environ.get('LRD_OUTPUTS', '').strip()
    if not spec:
        return None
    if spec.startswith('dir:'):
        return LocalBlobs(spec[len('dir:'):])
    if spec.startswith('r2:'):
        return GatewayBlobs(spec[len('r2:'):])
    raise ValueError(f'LRD_OUTPUTS: unknown blob store {spec!r}')


# ── The queue ──────────────────────────────────────────────────────────────

_SAFE_NAME = re.compile(r'[^A-Za-z0-9 ._()-]+')


def _job_view(job):
    if job is None:
        return None
    out = dict(job)
    for key in ('kinds', 'detail'):
        if isinstance(out.get(key), str):
            try:
                out[key] = json.loads(out[key])
            except ValueError:
                pass
    return out


class JobRunner:
    """The queue and its workers. EXPORTER_FACTORY() makes one exporter
    per worker (a HeadlessExporter, or a stand-in in tests)."""

    def __init__(self, store, blobs, exporter_factory, workers=1, max_queue=None):
        self.store = store
        self.blobs = blobs
        self.exporter_factory = exporter_factory
        self.workers = max(1, int(workers))
        q_max = int(max_queue if max_queue is not None else (os.environ.get('LRD_JOB_QUEUE_MAX') or 32))
        self._queue = queue.Queue(maxsize=max(1, q_max))
        self._threads = []
        self._lock = threading.Lock()

    def start(self):
        with self._lock:
            if self._threads:
                return
            for n in range(self.workers):
                t = threading.Thread(target=self._work, name=f'export-worker-{n}', daemon=True)
                t.start()
                self._threads.append(t)

    def submit(self, show_id, kinds, by=None):
        job_id = uuid.uuid4().hex
        job = {
            'id': job_id,
            'show_id': show_id,
            'kinds': json.dumps(list(kinds)),
            'state': 'queued',
            'requested_by': by,
            'created_at': time.time(),
        }
        self.store.add_job(job)
        try:
            self._queue.put_nowait(job_id)
        except queue.Full:
            self.store.update_job(job_id, state='failed', error='Export queue is full',
                                  finished_at=time.time())
            raise
        return _job_view(job)

    def wait(self, job_id, timeout=None):
        """Block until JOB_ID is done or failed (tests, and an MCP call that
        wants the files in its answer). Returns the job."""
        deadline = None if timeout is None else time.time() + timeout
        while True:
            job = self.store.get_job(job_id)
            if job is None or job['state'] in ('done', 'failed'):
                return _job_view(job)
            if deadline is not None and time.time() > deadline:
                return _job_view(job)
            time.sleep(0.1)

    def _work(self):
        exporter = None
        while True:
            job_id = self._queue.get()
            try:
                if exporter is None:
                    exporter = self.exporter_factory()
                self._run(exporter, job_id)
            except Exception as exc:  # a broken browser: start a new one next job
                self.store.update_job(job_id, state='failed', error=str(exc)[:2000],
                                      finished_at=time.time())
                try:
                    if exporter is not None and hasattr(exporter, 'close'):
                        exporter.close()
                finally:
                    exporter = None
            finally:
                self._queue.task_done()

    def _run(self, exporter, job_id):
        job = self.store.get_job(job_id)
        if job is None:
            return
        kinds = json.loads(job['kinds'])
        self.store.update_job(job_id, state='running', started_at=time.time())
        result = exporter.export(job['show_id'], kinds)
        now = time.time()
        for f in result.files:
            name = _SAFE_NAME.sub('_', f.filename).strip() or 'file'
            key = f'{job["show_id"]}/{job_id}/{name}'
            self.blobs.put(key, f.data, f.mime)
            self.store.add_output({
                'id': uuid.uuid4().hex, 'show_id': job['show_id'], 'job_id': job_id,
                'kind': f.kind, 'filename': name, 'mime': f.mime, 'size': len(f.data),
                'blob_key': key, 'created_at': now,
            })
        failed_all = bool(result.errors) and not result.files
        self.store.update_job(
            job_id, state='failed' if failed_all else 'done', finished_at=time.time(),
            error='; '.join(f'{k}: {v}' for k, v in result.errors.items()) or None,
            detail=json.dumps({'errors': result.errors, 'notes': result.notes,
                               'files': len(result.files)}))


_runner = None


def set_runner(runner):
    global _runner
    _runner = runner


def runner():
    return _runner


def start_from_env(port):
    """The hosted server's queue: headless Chromium against this server."""
    store = show_sessions.store()
    blobs = blobs_from_env()
    if store is None or blobs is None:
        return None
    base = os.environ.get('LRD_SELF_URL') or f'http://127.0.0.1:{port}'
    jr = JobRunner(store, blobs, lambda: headless_export.HeadlessExporter(base),
                   workers=os.environ.get('LRD_JOB_WORKERS') or 1)
    jr.start()
    set_runner(jr)
    return jr


# ── Download links ─────────────────────────────────────────────────────────

FILE_LINK_SECONDS = 24 * 3600


def _file_key():
    key = os.environ.get('LRD_FILE_KEY', '')
    return key.encode('utf-8') if len(key) >= 32 else None


def _file_sig(output_id, exp, key):
    return hmac.new(key, f'{output_id}.{exp}'.encode('utf-8'), hashlib.sha256).hexdigest()


def signed_file_url(output_id, seconds=FILE_LINK_SECONDS, now=None):
    """A link to one file that works for SECONDS without signing in, or
    None when the server has neither LRD_FILE_SIGNER nor LRD_FILE_KEY."""
    signer = os.environ.get('LRD_FILE_SIGNER', '').strip()
    if signer:
        import urllib.request
        body = json.dumps({'output_id': output_id}).encode('utf-8')
        req = urllib.request.Request(signer, data=body, method='POST',
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return (json.loads(resp.read()) or {}).get('url')
    key = _file_key()
    if key is None:
        return None
    exp = int((time.time() if now is None else now) + seconds)
    base = (os.environ.get('LRD_PUBLIC_URL') or '').rstrip('/')
    return f'{base}/files/{output_id}?exp={exp}&sig={_file_sig(output_id, exp, key)}'


def _file_link_ok(output_id, exp, sig):
    key = _file_key()
    if key is None or not exp or not sig:
        return False
    try:
        if int(exp) < time.time():
            return False
    except ValueError:
        return False
    return hmac.compare_digest(_file_sig(output_id, exp, key), sig)


# ── Routes ─────────────────────────────────────────────────────────────────

def _runner_or_404():
    if _runner is None:
        return None, (jsonify({'ok': False, 'error': 'This server makes no exports.'}), 404)
    return _runner, None


def _bad_show(show_id):
    if not show_sessions.valid_show_id(show_id):
        return jsonify({'ok': False, 'error': 'Not a show id.'}), 400
    return None


def _output_view(o):
    return {k: o[k] for k in ('id', 'show_id', 'job_id', 'kind', 'filename', 'mime', 'size', 'created_at')} | {
        'url': f'/api/outputs/{o["id"]}'}


@jobs_bp.route('/api/shows/<show_id>/exports', methods=['POST'])
def start_export(show_id):
    jr, refused = _runner_or_404()
    if refused:
        return refused
    bad = _bad_show(show_id)
    if bad:
        return bad
    if jr.store.load(show_id) is None and show_sessions.get(show_id, create=False) is None:
        return jsonify({'ok': False, 'error': 'No such show.'}), 404
    data = request.get_json(silent=True) or {}
    kinds = data.get('kinds') or list(headless_export.DEFAULT_KINDS)
    if not isinstance(kinds, list) or any(k not in headless_export.KINDS for k in kinds):
        return jsonify({'ok': False, 'error': 'Unknown export kind.',
                        'kinds': list(headless_export.KINDS)}), 400
    from routes_shows import request_user
    try:
        job = jr.submit(show_id, list(dict.fromkeys(kinds)), by=request_user())
    except queue.Full:
        return jsonify({'ok': False, 'error': 'Too many exports are queued right now. Try again shortly.'}), 429
    return jsonify({'ok': True, 'job': job}), 202


@jobs_bp.route('/api/jobs/<job_id>', methods=['GET'])
def get_job(job_id):
    jr, refused = _runner_or_404()
    if refused:
        return refused
    job = jr.store.get_job(job_id)
    if job is None:
        return jsonify({'ok': False, 'error': 'No such job.'}), 404
    return jsonify({'ok': True, 'job': _job_view(job),
                    'outputs': [_output_view(o) for o in jr.store.list_outputs(job_id=job_id)]})


@jobs_bp.route('/api/shows/<show_id>/jobs', methods=['GET'])
def list_jobs(show_id):
    jr, refused = _runner_or_404()
    if refused:
        return refused
    bad = _bad_show(show_id)
    if bad:
        return bad
    return jsonify({'ok': True, 'jobs': [_job_view(j) for j in jr.store.list_jobs(show_id)]})


@jobs_bp.route('/api/shows/<show_id>/outputs', methods=['GET'])
def list_outputs(show_id):
    jr, refused = _runner_or_404()
    if refused:
        return refused
    bad = _bad_show(show_id)
    if bad:
        return bad
    outputs = jr.store.list_outputs(show_id=show_id, job_id=request.args.get('job') or None)
    return jsonify({'ok': True, 'outputs': [_output_view(o) for o in outputs]})


@jobs_bp.route('/api/outputs/<output_id>', methods=['GET'])
def get_output(output_id):
    return _send_output(output_id)


@jobs_bp.route('/files/<output_id>', methods=['GET'])
def get_signed_output(output_id):
    """A download link from signed_file_url: no sign-in, the signature is
    the permission (the Worker lets /files/ through without one)."""
    if not _file_link_ok(output_id, request.args.get('exp'), request.args.get('sig')):
        return jsonify({'ok': False, 'error': 'This link is not valid or has expired.'}), 403
    return _send_output(output_id)


def _send_output(output_id):
    jr, refused = _runner_or_404()
    if refused:
        return refused
    o = jr.store.get_output(output_id)
    data = jr.blobs.get(o['blob_key']) if o else None
    if data is None:
        return jsonify({'ok': False, 'error': 'No such file.'}), 404
    resp = Response(data, mimetype=o['mime'])
    resp.headers['Content-Disposition'] = f'attachment; filename="{o["filename"]}"'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Cache-Control'] = 'private, no-store'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp
