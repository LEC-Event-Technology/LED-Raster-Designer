"""An idle editor tab lets the hosted server stop (2026-12-31).

The hosted server stops itself when nobody uses it, and an open page's socket
counts as use: a tab forgotten overnight kept it running all night. A page on
the hosted server that nobody touches for ten minutes now lets its socket go
(app-server-link.js _linkSleep) and comes back at the first move, key or
click (_linkWake): in place when the server is still on the same run, by a
reload onto the saved show when it stopped in between.

Nothing may be lost on the way: a field left half typed is entered first, the
input that wakes the page does not reach it, and a page that was away never
writes its old copy over the show.

The server here is the real one (serve_hosted.py, shows in SQLite) in a
process of its own, so it can be stopped and started. The pages' ten minutes
are one second.
"""

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

pytest.importorskip("playwright.sync_api", reason="playwright not installed")

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src')
IDLE = """try{localStorage.setItem('lrd_quickstart_first_run_done','1');}catch(e){}
window.__lrdIdleMs = 1000;"""
ASLEEP = "() => window.app._linkAsleep === true && !window.app.socket.connected"
AWAKE = """() => window.app && window.app._initialLoadComplete === true && !window.app.serverGone()
    && !!window.app.socket && window.app.socket.connected && !document.getElementById('server-gone-overlay')"""


class HostedServer:
    """serve_hosted.py on one address for its whole life."""

    def __init__(self, folder):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(('127.0.0.1', 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.folder = str(folder)
        self.url = f'http://127.0.0.1:{self.port}'
        self.proc = None
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def start(self):
        env = dict(os.environ, PYTHONIOENCODING='utf-8', LRD_MULTI_SHOW='1',
                   LRD_STORE='sqlite:' + os.path.join(self.folder, 'shows.db'),
                   LRD_PORT=str(self.port), LRD_MCP_PORT='0')
        env.pop('LRD_OUTPUTS', None)
        with open(os.path.join(self.folder, 'server.txt'), 'a') as log:
            self.proc = subprocess.Popen([sys.executable, 'serve_hosted.py'], cwd=SRC, env=env,
                                         stdout=log, stderr=subprocess.STDOUT)
        deadline = time.time() + 90
        while time.time() < deadline:
            assert self.proc.poll() is None, f'the server exited at start (log in {self.folder})'
            try:
                return self.call('GET', '/api/server-session')['session_id']
            except OSError:
                time.sleep(0.1)
        raise AssertionError('the server did not come up within 90 s')

    def stop(self):
        """As the container is stopped: SIGTERM, and every show is saved."""
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            self.proc.wait(30)
        self.proc = None

    def call(self, method, path, body=None, show=None):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
        if show:
            req.add_header('X-LRD-Show', show)
        with self._opener.open(req, timeout=10) as r:
            return json.loads(r.read())

    def names(self, show='wall'):
        return [layer['name'] for layer in self.call('GET', '/api/project', show=show)['layers']]


@pytest.fixture
def server(tmp_path):
    srv = HostedServer(tmp_path)
    srv.start()
    srv.call('POST', '/api/shows', {'name': 'Wall', 'id': 'wall'})
    srv.call('POST', '/api/layer/add', {'name': 'Main', 'columns': 4, 'rows': 3,
                                        'cabinet_width': 128, 'cabinet_height': 128}, show='wall')
    yield srv
    srv.stop()


@pytest.fixture
def page(server, pw_browser):
    context = pw_browser.new_context(viewport={'width': 1400, 'height': 900})
    context.add_init_script(IDLE)
    pg = context.new_page()
    errors = []
    pg.on('pageerror', lambda e: errors.append(str(e)))
    pg.goto(server.url + '/?lrd_show=wall', wait_until='domcontentloaded', timeout=60000)
    pg.wait_for_function("() => window.app && window.app._initialLoadComplete === true", timeout=60000)
    yield pg
    assert errors == []
    context.close()


def _asleep(pg):
    pg.wait_for_function(ASLEEP, timeout=15000)


def _awake(pg):
    pg.wait_for_function(AWAKE, timeout=40000)


def _names(pg):
    return pg.evaluate("() => window.app.project.layers.map(l => l.name)")


def _rename(pg, name):
    """This page's own edit, with its undo step."""
    pg.evaluate("""(n) => { const l = window.app.project.layers.find(x => x.name === 'Main');
        window.app.selectLayer(l); l.name = n; window.app.updateLayers([l], true, 'Rename'); }""", name)


def _wait_names(server, want):
    deadline = time.time() + 10
    while server.names() != want and time.time() < deadline:
        time.sleep(0.1)
    assert server.names() == want


def test_an_untouched_tab_lets_go_and_sends_nothing_more(server, page):
    # the page's own start-up check, 3 s after it opened
    page.wait_for_function("() => performance.getEntriesByType('resource').some(e => e.name.includes('/api/update/check'))",
                           timeout=20000)
    _asleep(page)
    assert page.evaluate("document.getElementById('status-message').textContent") == 'Paused'
    assert page.evaluate("document.getElementById('server-gone-overlay')") is None, 'nothing covers the show'
    page.wait_for_timeout(1000)     # the line the page logs as it goes
    sent = []
    page.on('request', lambda r: sent.append(r.url))
    page.wait_for_timeout(4000)
    assert sent == [], 'the server hears nothing, so it can stop'


def test_a_tab_in_use_stays(page):
    for i in range(25):
        page.mouse.move(600 + i, 500)
        page.wait_for_timeout(100)
    assert page.evaluate("window.app.socket.connected") is True
    # an output display fed by this page is in use with nobody at the page
    page.evaluate("""() => { window.app._outputDisplayWindows = [{}];
        window.app.__live = window.app._outputDisplayLive; window.app._outputDisplayLive = () => true; }""")
    page.wait_for_timeout(3000)
    assert page.evaluate("window.app.socket.connected") is True
    page.evaluate("() => { window.app._outputDisplayWindows = []; window.app._outputDisplayLive = window.app.__live; }")
    _asleep(page)


def test_a_tab_waiting_for_an_export_stays(page):
    """The app still works on this page's export: nobody has left."""
    held = []
    page.route('**/api/export/held', lambda route: held.append(route))
    page.evaluate("() => { window.fetch('/api/export/held', { method: 'POST' }); }")
    page.wait_for_timeout(3000)
    assert held and page.evaluate("window.app.socket.connected") is True
    held[0].fulfill(status=200, body='')
    _asleep(page)


def test_it_comes_back_in_place_with_what_changed_meanwhile(server, page):
    """The same run: the undo history stays, and a change made while the tab
    was away is on it."""
    _rename(page, 'Mine')
    _wait_names(server, ['Mine'])
    page.evaluate("() => { window.__same = true; }")
    steps = page.evaluate("window.app.history.length")
    _asleep(page)
    server.call('POST', '/api/layer/add', {'name': 'Side', 'columns': 2, 'rows': 2,
                                           'cabinet_width': 128, 'cabinet_height': 128}, show='wall')
    page.mouse.move(700, 450)
    _awake(page)
    assert page.evaluate("window.__same") is True, 'no reload'
    assert _names(page) == ['Mine', 'Side'] == server.names()
    assert page.evaluate("window.app.history.length") >= steps
    assert page.evaluate("document.getElementById('status-message').textContent") == 'Connected'
    assert page.evaluate("[...document.body.children].some(c => c.inert)") is False
    # and it writes again, and can go idle again
    page.evaluate("""() => { const l = window.app.project.layers[0]; l.name = 'Again'; window.app.updateLayers([l]); }""")
    _wait_names(server, ['Again', 'Side'])
    _asleep(page)
    page.mouse.move(720, 460)
    _awake(page)


def test_it_comes_back_on_the_saved_show_after_the_server_stopped(server, page):
    """A new run: the page reloads onto the show as saved, on the tab it was."""
    _rename(page, 'Kept')
    _wait_names(server, ['Kept'])
    page.locator('#view-tabs .view-tab[data-mode="power"]').click()
    _asleep(page)
    server.stop()
    page.wait_for_timeout(1500)
    assert page.evaluate("document.getElementById('server-gone-overlay')") is None, 'an idle tab does not mind'
    page.mouse.move(700, 450)
    page.wait_for_function("() => !!document.getElementById('server-gone-overlay')", timeout=5000)
    assert page.inner_text('#server-gone-text') == 'Reconnecting…'
    server.start()
    page.wait_for_function("() => !!window.app && window.app._linkWaking !== true", timeout=40000)
    _awake(page)
    assert _names(page) == ['Kept'] == server.names()
    page.wait_for_function("() => document.querySelector('#view-tabs .view-tab.active').dataset.mode === 'power'",
                           timeout=10000)


def test_the_key_that_wakes_it_does_nothing_else(server, page):
    """Delete pressed on a tab that was away wakes it and deletes nothing."""
    server.call('POST', '/api/layer/add', {'name': 'Side', 'columns': 2, 'rows': 2,
                                           'cabinet_width': 128, 'cabinet_height': 128}, show='wall')
    page.wait_for_function("() => window.app.project.layers.length === 2")
    page.evaluate("() => window.app.selectLayer(window.app.project.layers[1])")
    _asleep(page)
    page.keyboard.press('Delete')
    _awake(page)
    page.wait_for_timeout(500)
    assert _names(page) == ['Main', 'Side'] == server.names()
    page.keyboard.press('Delete')   # the same key on the page awake
    _wait_names(server, ['Main'])


def test_a_field_left_half_typed_is_entered_first(server, page):
    page.evaluate("() => window.app.selectLayer(window.app.project.layers[0])")
    box = page.locator('#screen-columns')
    box.click()
    box.fill('7')
    _asleep(page)
    assert server.call('GET', '/api/project', show='wall')['layers'][0]['columns'] == 7


def test_an_old_copy_is_never_written_over_the_show(server, page):
    """A write the page tries while it is away is refused, and the page
    comes back on the server's show."""
    _asleep(page)
    page.evaluate("""() => { const l = window.app.project.layers[0]; l.name = 'Old copy';
        window.app.updateLayers([l]); }""")
    server.call('POST', '/api/layer/add', {'name': 'Side', 'columns': 2, 'rows': 2,
                                           'cabinet_width': 128, 'cabinet_height': 128}, show='wall')
    page.mouse.move(700, 450)
    page.wait_for_function("() => !!window.app && window.app._linkWaking !== true", timeout=40000)
    _awake(page)
    assert _names(page) == ['Main', 'Side'] == server.names()


def test_the_desktop_app_s_page_never_does_this(e2e_server, pw_browser):
    context = pw_browser.new_context()
    try:
        context.add_init_script(IDLE)
        pg = context.new_page()
        pg.goto(e2e_server, wait_until='domcontentloaded', timeout=60000)
        pg.wait_for_function("() => window.app && window.app._initialLoadComplete === true", timeout=60000)
        pg.wait_for_function("() => window.app.socket && window.app.socket.connected", timeout=20000)
        pg.wait_for_timeout(4000)
        assert pg.evaluate("window.app.socket.connected") is True
        assert pg.evaluate("window.app.serverGone()") is False
    finally:
        context.close()
