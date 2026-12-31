"""The hosted server holds many shows at once (show_sessions.py,
show_store.py, routes_shows.py): each request works on the show it names,
a show's events reach that show's pages only, and shows are written to the
store and read back."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import app as app_module  # noqa: E402
from app import app, socketio  # noqa: E402
import show_sessions  # noqa: E402
import show_store  # noqa: E402

LAYER = {'name': 'Wall', 'columns': 4, 'rows': 2, 'cabinet_width': 104, 'cabinet_height': 208}


def H(show):
    return {show_sessions.SHOW_HEADER: show}


@pytest.fixture()
def hosted(monkeypatch):
    """Multi-show mode with an in-memory store, every session forgotten
    before and after (the desktop tests keep their one default show)."""
    monkeypatch.setenv('LRD_MULTI_SHOW', '1')
    app.config['TESTING'] = True
    store = show_store.SQLiteStore(':memory:')
    saved = dict(show_sessions._sessions)
    show_sessions.reset_all()
    show_sessions.set_store(store)
    try:
        with app.test_client() as client:
            yield client, store
    finally:
        show_sessions.set_store(None)
        show_sessions.reset_all()
        show_sessions._sessions.update(saved)


def _layers(client, show):
    resp = client.get('/api/project', headers=H(show))
    assert resp.status_code == 200
    return resp.get_json()['layers']


def test_each_request_works_on_the_show_it_names(hosted):
    client, _ = hosted
    assert client.post('/api/layer/add', json=dict(LAYER, name='A wall'), headers=H('show-a')).status_code == 200
    assert client.post('/api/layer/add', json=dict(LAYER, name='B wall'), headers=H('show-b')).status_code == 200
    assert client.post('/api/layer/add', json=dict(LAYER, name='B wall 2'), headers=H('show-b')).status_code == 200
    assert [layer['name'] for layer in _layers(client, 'show-a')] == ['A wall']
    assert [layer['name'] for layer in _layers(client, 'show-b')] == ['B wall', 'B wall 2']


def test_the_query_argument_names_the_show_too(hosted):
    client, _ = hosted
    client.post('/api/layer/add?lrd_show=show-q', json=LAYER)
    assert len(_layers(client, 'show-q')) == 1


def test_layer_ids_count_per_show(hosted):
    client, _ = hosted
    a1 = client.post('/api/layer/add', json=LAYER, headers=H('show-a')).get_json()
    b1 = client.post('/api/layer/add', json=LAYER, headers=H('show-b')).get_json()
    a2 = client.post('/api/layer/add', json=LAYER, headers=H('show-a')).get_json()
    assert a1['id'] == b1['id'] == 1
    assert a2['id'] == 2


def test_no_show_named_is_refused(hosted):
    client, _ = hosted
    resp = client.get('/api/project')
    assert resp.status_code == 400
    assert 'No show selected' in resp.get_json()['error']


def test_a_bad_show_id_is_refused(hosted):
    client, _ = hosted
    assert client.get('/api/project', headers=H('../etc')).status_code == 400
    assert client.get('/api/project?lrd_show=a.b').status_code == 400


def test_routes_that_need_no_show_still_answer(hosted):
    client, _ = hosted
    assert client.get('/api/version').status_code == 200


def test_the_unsaved_flag_is_per_show(hosted):
    client, _ = hosted
    client.post('/api/project/unsaved', json={'unsaved': True}, headers=H('show-a'))
    a = client.get('/api/project', headers=H('show-a'))
    b = client.get('/api/project', headers=H('show-b'))
    assert a.headers.get('X-Project-Unsaved') == '1'
    assert b.headers.get('X-Project-Unsaved') != '1'


def test_events_reach_only_the_shows_own_pages(hosted):
    client, _ = hosted
    page_a = socketio.test_client(app, query_string='lrd_show=show-a')
    page_b = socketio.test_client(app, query_string='lrd_show=show-b')
    try:
        assert page_a.is_connected() and page_b.is_connected()
        page_a.get_received()
        page_b.get_received()
        client.post('/api/layer/add', json=dict(LAYER, name='Only A'), headers=H('show-a'))
        a_events = [e['name'] for e in page_a.get_received()]
        b_events = [e['name'] for e in page_b.get_received()]
        assert 'layer_added' in a_events
        assert 'layer_added' not in b_events
    finally:
        page_a.disconnect()
        page_b.disconnect()


def test_a_socket_naming_no_show_is_refused(hosted):
    page = socketio.test_client(app)
    assert not page.is_connected()


def test_a_connecting_page_gets_its_own_show(hosted):
    client, _ = hosted
    client.post('/api/layer/add', json=dict(LAYER, name='Mine'), headers=H('show-c'))
    page = socketio.test_client(app, query_string='lrd_show=show-c')
    try:
        data = [e for e in page.get_received() if e['name'] == 'project_data'][0]['args'][0]
        assert [layer['name'] for layer in data['layers']] == ['Mine']
        assert show_sessions.get('show-c').sockets
    finally:
        page.disconnect()
    assert not show_sessions.get('show-c').sockets


def test_shows_are_written_to_the_store_and_read_back(hosted):
    client, store = hosted
    client.post('/api/layer/add', json=dict(LAYER, name='Kept'), headers=H('show-k'))
    assert show_store.flush_all() >= 1
    assert show_store.flush_all() == 0          # nothing changed since
    assert store.load('show-k') is not None
    # nobody on it for an hour: written and forgotten, then read back
    gone = show_store.evict_idle(3600, now=show_sessions.get('show-k').last_used + 3601)
    assert 'show-k' in gone
    assert show_sessions.get('show-k', create=False) is None
    assert [layer['name'] for layer in _layers(client, 'show-k')] == ['Kept']
    # and its next screen takes the next id, not 1 again
    new = client.post('/api/layer/add', json=LAYER, headers=H('show-k')).get_json()
    assert new['id'] == 2


def test_a_show_with_a_page_open_is_not_forgotten(hosted):
    client, _ = hosted
    page = socketio.test_client(app, query_string='lrd_show=show-open')
    try:
        assert show_store.evict_idle(0, now=show_sessions.get('show-open').last_used + 10**6) == []
    finally:
        page.disconnect()


def test_the_show_library(hosted):
    client, store = hosted
    made = client.post('/api/shows', json={'name': 'Spring Gala', 'external_ref': 'flex-26-0648'})
    assert made.status_code == 201
    show_id = made.get_json()['id']
    assert show_id.startswith('Spring-Gala-')
    again = client.post('/api/shows', json={'name': 'Spring Gala', 'external_ref': 'flex-26-0648'})
    assert again.get_json() == {'ok': True, 'id': show_id, 'created': False}
    listed = client.get('/api/shows').get_json()['shows']
    assert [s['id'] for s in listed] == [show_id]
    assert listed[0]['name'] == 'Spring Gala'
    assert listed[0]['external_ref'] == 'flex-26-0648'

    client.post('/api/layer/add', json=LAYER, headers=H(show_id))
    saved = client.post(f'/api/shows/{show_id}/versions', json={'note': 'first cut'},
                        headers={'X-LRD-User': 'tech@example.com'})
    assert saved.get_json() == {'ok': True, 'version': 1}
    versions = client.get(f'/api/shows/{show_id}/versions').get_json()['versions']
    assert versions[0]['version'] == 1
    assert versions[0]['note'] == 'first cut'
    assert versions[0]['saved_by'] == 'tech@example.com'
    assert len(store.load_version(show_id, 1)['layers']) == 1


def test_the_desktop_app_is_one_show(monkeypatch):
    monkeypatch.delenv('LRD_MULTI_SHOW', raising=False)
    app.config['TESTING'] = True
    with app.test_client() as client:
        assert client.get('/api/project').status_code == 200
        assert client.get('/api/shows').status_code == 404
    assert show_sessions.current_id() == show_sessions.DEFAULT_SHOW
    assert app_module.current_project is show_sessions.get(show_sessions.DEFAULT_SHOW).project
