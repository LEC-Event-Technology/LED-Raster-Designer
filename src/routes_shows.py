"""The show library, for the hosted server (multi-show mode).

GET  /api/shows                      every stored show, newest first
POST /api/shows                      {name?, external_ref?, id?} -> a show,
                                     or the one already stored under
                                     external_ref (so a rerun lands on it)
GET  /shows                          the library as a page (hosted editor)
GET  /api/shows/<id>/versions        the show's saved versions, newest first
POST /api/shows/<id>/versions        {note?} keep the show as it is now as
                                     its next version

Who did it comes from the X-LRD-User header, which only the hosted
server's front (the Cloudflare Worker, after sign-in) sets. In the desktop
app there is no store and these answer 404.
"""
import re
import uuid

import datetime
import html

from flask import Blueprint, Response, jsonify, request

import show_sessions
import show_store

shows_bp = Blueprint('shows', __name__)

USER_HEADER = 'X-LRD-User'


def request_user():
    user = (request.headers.get(USER_HEADER) or '').strip()
    return user[:200] or None


def _store_or_404():
    store = show_sessions.store()
    if store is None:
        return None, (jsonify({'ok': False, 'error': 'This server keeps no show library.'}), 404)
    return store, None


def _slug(text):
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', text or '').strip('-_')[:40]
    return slug


@shows_bp.route('/api/shows', methods=['GET'])
def list_shows():
    store, refused = _store_or_404()
    if refused:
        return refused
    return jsonify({'ok': True, 'shows': store.list_shows(
        include_archived=request.args.get('archived') in ('1', 'true'))})


@shows_bp.route('/api/shows', methods=['POST'])
def create_show():
    store, refused = _store_or_404()
    if refused:
        return refused
    data = request.get_json(silent=True) or {}
    name = data.get('name') if isinstance(data.get('name'), str) else None
    external_ref = data.get('external_ref') if isinstance(data.get('external_ref'), str) else None
    if external_ref:
        found = store.find_by_external_ref(external_ref)
        if found:
            return jsonify({'ok': True, 'id': found, 'created': False})
    show_id = data.get('id') if isinstance(data.get('id'), str) else None
    if show_id and not show_sessions.valid_show_id(show_id):
        return jsonify({'ok': False, 'error': 'Not a show id.'}), 400
    if not show_id:
        show_id = (_slug(name) + '-' if _slug(name) else '') + uuid.uuid4().hex[:8]
    if store.load(show_id) is not None:
        return jsonify({'ok': False, 'error': 'A show with that id exists.'}), 409
    with show_sessions.use(show_id) as session:
        if name:
            session.project['name'] = name
        store.save(show_id, show_store.show_text(session.project), by=request_user())
        session.saved_text = show_store.show_text(session.project)
    if external_ref:
        store.set_external_ref(show_id, external_ref)
    return jsonify({'ok': True, 'id': show_id, 'created': True}), 201


@shows_bp.route('/api/shows/<show_id>/versions', methods=['GET'])
def list_versions(show_id):
    store, refused = _store_or_404()
    if refused:
        return refused
    if not show_sessions.valid_show_id(show_id):
        return jsonify({'ok': False, 'error': 'Not a show id.'}), 400
    return jsonify({'ok': True, 'versions': store.versions(show_id)})


@shows_bp.route('/api/shows/<show_id>/versions', methods=['POST'])
def save_version(show_id):
    store, refused = _store_or_404()
    if refused:
        return refused
    if not show_sessions.valid_show_id(show_id):
        return jsonify({'ok': False, 'error': 'Not a show id.'}), 400
    data = request.get_json(silent=True) or {}
    note = data.get('note') if isinstance(data.get('note'), str) else None
    session = show_sessions.get(show_id)
    version = show_store.save_version(session, by=request_user(), note=note)
    return jsonify({'ok': True, 'version': version})


@shows_bp.route('/shows', methods=['GET'])
def shows_page():
    """The show library for a tech in a browser: open a show, or make one."""
    store, refused = _store_or_404()
    if refused:
        return refused
    rows = []
    for s in store.list_shows():
        when = s.get('updated_at')
        stamp = datetime.datetime.fromtimestamp(when, datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC') if when else ''
        rows.append(
            f'<tr><td><a href="/?lrd_show={html.escape(s["id"])}">{html.escape(s.get("name") or s["id"])}</a></td>'
            f'<td>{html.escape(s.get("external_ref") or "")}</td><td>{html.escape(stamp)}</td>'
            f'<td>{html.escape(s.get("updated_by") or "")}</td></tr>')
    body = ''.join(rows) or '<tr><td colspan="4">No shows yet.</td></tr>'
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Shows - LED Raster Designer</title>
<style>body{{font-family:system-ui,sans-serif;max-width:56rem;margin:2rem auto;padding:0 1rem;color:#111}}
table{{border-collapse:collapse;width:100%}}td,th{{text-align:left;padding:.4rem .6rem;border-bottom:1px solid #ddd}}
th{{background:#111;color:#fff}}form{{margin:1rem 0}}input,button{{font:inherit;padding:.35rem .6rem}}</style></head>
<body><h1>Shows</h1>
<form id="new"><input name="name" placeholder="New show name" required> <button>Make show</button></form>
<table><tr><th>Show</th><th>Reference</th><th>Changed</th><th>By</th></tr>{body}</table>
<script>
document.getElementById('new').addEventListener('submit', async (e) => {{
  e.preventDefault();
  const name = e.target.name.value.trim();
  const r = await fetch('/api/shows', {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, body: JSON.stringify({{name}})}});
  const d = await r.json();
  if (d.id) location.href = '/?lrd_show=' + encodeURIComponent(d.id); else alert(d.error || 'Could not make the show.');
}});
</script></body></html>"""
    return Response(page, mimetype='text/html')
