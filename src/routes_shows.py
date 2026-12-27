"""The show library, for the hosted server (multi-show mode).

GET  /api/shows                      every stored show, newest first
POST /api/shows                      {name?, external_ref?, id?} -> a show,
                                     or the one already stored under
                                     external_ref (so a rerun lands on it)
GET  /api/shows/<id>/versions        the show's saved versions, newest first
POST /api/shows/<id>/versions        {note?} keep the show as it is now as
                                     its next version

Who did it comes from the X-LRD-User header, which only the hosted
server's front (the Cloudflare Worker, after sign-in) sets. In the desktop
app there is no store and these answer 404.
"""
import re
import uuid

from flask import Blueprint, jsonify, request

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
