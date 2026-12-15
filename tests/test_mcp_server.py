"""The MCP server's tools (mcp_server/lrd_mcp.py), run against the Flask
test client instead of a live app. The MCP SDK is not needed: the tools are
plain methods over a transport, and only build_server() imports the SDK."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'mcp_server'))

import lrd_mcp  # noqa: E402
from lrd_mcp import LRDError, LRDTools  # noqa: E402


class FlaskTransport:
    def __init__(self, client):
        self.client = client
        self.calls = []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path))
        kwargs = {'headers': {'X-LRD-Page': lrd_mcp.PAGE_ID}}
        if body is not None:
            kwargs['json'] = body
        resp = self.client.open(path, method=method, **kwargs)
        return resp.status_code, dict(resp.headers), resp.data


@pytest.fixture
def tools(client):
    return LRDTools(FlaskTransport(client))


def test_status_and_summary(tools):
    status = tools.get_app_status()
    assert status['app_version']
    assert status['canvases'] >= 1
    summary = tools.get_show_summary()
    assert summary['canvases'][0]['raster_width']
    assert isinstance(summary['screens'], list)


def test_add_screen_with_library_panel(tools):
    found = tools.search_panel_library('Black Pearl BP2V2', 'ROE', 5)
    assert found['matches'] >= 1
    panel = found['panels'][0]
    screen = tools.add_screen(name='MCP Wall', columns=10, rows=6,
                              manufacturer='ROE', model=panel['model'])
    assert screen['name'] == 'MCP Wall'
    assert (screen['cabinet_width'], screen['cabinet_height']) == (panel['pixels_w'], panel['pixels_h'])
    assert screen['width_px'] == 10 * panel['pixels_w']
    assert screen['panelModelId'] == f"ROE|{panel['model']}"
    assert screen['panelWatts'] == panel['watts_max']
    assert screen['cabinets'] == 60
    # the cabinets themselves were resized, not just the header fields
    full = tools.get_screen('MCP Wall', include_cabinets=True)
    assert full['panels'][0]['width'] == panel['pixels_w']
    assert tools.get_app_status()['unsaved_changes'] is True


def test_update_and_delete_screen_by_name(tools):
    tools.add_screen(name='Side', columns=4, rows=3, cabinet_width=128, cabinet_height=128)
    moved = tools.update_screen('side', {'offset_x': 640, 'name': 'SR Side'})
    assert moved['offset_x'] == 640 and moved['name'] == 'SR Side'
    assert tools.delete_screen('SR Side')['deleted']['name'] == 'SR Side'
    assert all(s['name'] != 'SR Side' for s in tools.list_screens())


def test_unknown_screen_and_panel_are_clear_errors(tools):
    with pytest.raises(LRDError, match='No screen'):
        tools.get_screen('no such screen')
    with pytest.raises(LRDError, match='library panels match'):
        tools.add_screen(manufacturer='ROE', model='not a real panel 12345')
    with pytest.raises(LRDError):
        tools.update_screen(1, {'panels': []})


def test_processors(tools):
    found = tools.search_processor_catalog('MX40')
    device = next(d for d in found['devices'] if d['id'] == 'novastar-mx40-pro')
    proc = tools.add_processor(device['id'], 'Main')
    assert proc['name'] == 'Main'
    assert any(p['id'] == proc['id'] for p in tools.list_processors()['processors'])
    assert tools.delete_processor(proc['id'])['processors_left'] == 0


def test_api_request_blocks_machine_routes(tools):
    for path in ('/api/app/quit', '/api/native-dialog/write-file',
                 '/api/update/install', 'api/../api/app/quit', '/static/x'):
        with pytest.raises(LRDError):
            tools.api_request('POST', path, {})
    assert tools.transport.calls == []
    assert 'beaches' in tools.api_request('GET', '/api/beaches')


def test_tool_list_matches_methods():
    """Every tool build_server registers has its LRDTools method (checked
    from the source, so the SDK need not be installed)."""
    src = open(lrd_mcp.__file__, encoding='utf-8').read()
    registered = [line.split('def ')[1].split('(')[0]
                  for line in src.split('@server.tool()')[1:]
                  for line in [line.strip().splitlines()[0]]]
    assert registered
    for name in registered:
        assert callable(getattr(LRDTools, name)), name
