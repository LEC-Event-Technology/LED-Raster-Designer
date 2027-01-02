"""The hosted server draws every Pixel Map in the LEC style
(canvas-lec-style.js, app-map-title.js): three blues in diagonal steps, an X on
each tile, center lines, a dashed circle and diagonals, corner marks, a badge,
and on a solid black canvas the logo, show, map number and version.

There is no switch for it. The desktop app, and every other tab, draw as they
did. The logo is a file of the server's own (cloudflare/README.md), so the
page here is given a plain one.
"""

import base64
import io
import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))

pytest.importorskip("playwright.sync_api", reason="playwright not installed")
Image = pytest.importorskip("PIL.Image", reason="Pillow not installed")

from test_idle_tab import server  # noqa: E402,F401 - fixture

MID, DARK, BRIGHT = (0, 39, 228), (0, 18, 184), (0, 106, 255)
BLACK, WHITE = (0, 0, 0), (255, 255, 255)


def _logo():
    buf = io.BytesIO()
    Image.new('RGBA', (160, 78), (250, 251, 252, 255)).save(buf, 'PNG')
    return buf.getvalue()


def _ready(pg):
    pg.wait_for_function("() => window.app && window.app._initialLoadComplete === true", timeout=60000)


@pytest.fixture
def open_show(server, pw_browser):  # noqa: F811
    """open_show(walls, logo=True, **project) -> the page, on a show with just
    these walls: [name, columns, rows, tile pixels, x, y]."""
    contexts = []

    def go(walls, logo=True, **project):
        for layer in server.call('GET', '/api/project', show='wall')['layers']:
            server.call('DELETE', f"/api/layer/{layer['id']}", show='wall')
        for name, columns, rows, tile, x, y in walls:
            server.call('POST', '/api/layer/add',
                        {'name': name, 'columns': columns, 'rows': rows, 'cabinet_width': tile,
                         'cabinet_height': tile, 'offset_x': x, 'offset_y': y}, show='wall')
        sizes = {k: v for k, v in (('raster_width', 3840), ('raster_height', 2160))}
        server.call('POST', '/api/project', {'name': 'Spring Gala', **sizes, **project}, show='wall')
        context = pw_browser.new_context()
        contexts.append(context)
        context.add_init_script("try{localStorage.setItem('lrd_quickstart_first_run_done','1');}catch(e){}")
        context.route('**/static/brand/**', lambda r: r.fulfill(body=_logo(), content_type='image/png')
                      if logo else r.fulfill(status=404))
        pg = context.new_page()
        pg.goto(server.url + '/?lrd_show=wall', wait_until='domcontentloaded', timeout=60000)
        _ready(pg)
        return pg
    yield go
    for context in contexts:
        context.close()


EXPORT = """async (views) => {
    const a = window.app, out = [], notes = [];
    a.downloadRenderedPNGs = async (items) => { out.push(...items.map(i => i.dataUrl)); };
    a._toast = (m) => { notes.push(m); };
    document.getElementById('export-transparent-bg').checked = true;
    await a.performExport('x', 'png', views, a.project.canvases.map(c => c.id));
    return { out, notes };
}"""


def _export(pg, views=('pixel-map',)):
    got = pg.evaluate(EXPORT, list(views))
    return ([Image.open(io.BytesIO(base64.b64decode(u.split(',')[1]))).convert('RGBA') for u in got['out']],
            got['notes'])


def _share(im, box, color):
    """How much of `box` is exactly `color`."""
    part = im.convert('RGB').crop(box)
    return sum(n for n, c in part.getcolors(1 << 24) if c == color) / (part.width * part.height)


def test_every_part_of_the_style_is_on_the_exported_map(open_show):
    pg = open_show([['Main', 4, 9, 112, 0, 0]])
    (im,), notes = _export(pg)
    assert notes == []
    assert im.size == (3840, 2160)
    assert im.getchannel('A').getextrema() == (255, 255), 'solid black, though the checkbox says transparent'
    px = lambda x, y: im.getpixel((x, y))[:3]  # noqa: E731
    # tiles by column + row, clear of every line, the X and the logo
    for col, row, want in ((0, 2, BRIGHT), (1, 2, MID), (2, 2, DARK), (0, 7, DARK), (0, 8, BRIGHT)):
        assert px(col * 112 + 56, row * 112 + 20) == want, (col, row)
    # the X: the middle of a tile is darker than its blue
    assert sum(px(56, 2 * 112 + 56)) < sum(BRIGHT) - 60
    # the solid center lines and the border
    assert px(224, 300) == WHITE and px(20, 503) == WHITE
    assert px(0, 500) == WHITE and px(447, 600) == WHITE
    # the corner marks: yellow on top, orange at the bottom
    assert px(16, 2) == (255, 216, 27) and px(431, 1004) == (255, 149, 0)
    # the dashed circle: some of it is there and some is not
    ring = [px(round(224 + 179.5 * math.cos(a / 50)), round(504 + 179.5 * math.sin(a / 50))) for a in range(314)]
    assert 0.3 < sum(c == WHITE for c in ring) / len(ring) < 0.7
    # the logo lies pale over the tiles
    assert px(150, 40) not in (MID, DARK, BRIGHT)
    # the badge: white name on the dark plate, black size on the light one
    assert _share(im, (130, 440, 318, 500), WHITE) > 0.1
    assert _share(im, (115, 512, 333, 548), BLACK) > 0.05
    # the title block, bottom right, and nothing on the rest of the canvas
    assert _share(im, (3200, 1690, 3840, 1900), (250, 251, 252)) > 0.5
    assert _share(im, (3200, 1905, 3840, 2120), WHITE) > 0.05
    assert _share(im, (460, 0, 3100, 2160), BLACK) == 1


def test_the_badge_and_the_title_say_what_they_should(open_show):
    pg = open_show([['Main', 4, 9, 112, 0, 0]], binder={'venue': 'Town Hall', 'dates': '3/12/27 to 3/14/27'})
    badge = """() => { const r = window.canvasRenderer;
        return r.lecBadgeText(r._lecWall(window.app.project.layers[0])); }"""
    assert pg.evaluate(badge) == ['MAIN (0,0)', 'W 448  X  H 1008']
    lines = "() => window.app.mapTitleLines()"
    assert pg.evaluate(lines) == {'title': 'SPRING GALA - TOWN HALL 2027', 'version': 'V1'}
    # typed in the panel, one undo step, saved with the show
    pg.evaluate("""() => { const f = (id, v) => { const el = document.getElementById(id);
        el.value = v; el.dispatchEvent(new Event('change')); };
        f('map-title-venue', 'City Park'); f('map-title-version', '2.1'); }""")
    assert pg.evaluate(lines) == {'title': 'SPRING GALA - CITY PARK 2027', 'version': 'V2.1'}
    pg.wait_for_function("""() => fetch('/api/project').then(r => r.json())
        .then(p => p.mapTitle && p.mapTitle.version === '2.1')""")
    pg.evaluate("() => window.app.undo()")
    pg.wait_for_function("() => window.app.mapTitleLines().version === 'V1'")
    assert pg.evaluate("() => document.getElementById('map-title-show').placeholder") == 'Spring Gala'


def test_the_title_takes_the_first_free_corner(open_show):
    # a wall across the bottom right: bottom left. A full canvas: left out, and said.
    pg = open_show([['Main', 10, 10, 128, 2560, 880]])
    (im,), notes = _export(pg)
    assert notes == []
    assert _share(im, (60, 1690, 700, 2120), BLACK) < 0.9
    pg = open_show([['Main', 30, 17, 128, 0, 0]])
    (im,), notes = _export(pg)
    assert len(notes) == 1 and 'left out' in notes[0]


def test_each_canvas_says_which_map_it_is(open_show, server):  # noqa: F811
    pg = open_show([['Main', 4, 4, 128, 0, 0]])
    server.call('POST', '/api/canvas', {'name': 'Two'}, show='wall')
    second = server.call('GET', '/api/project', show='wall')['canvases'][1]['id']
    numbers = "() => window.canvasRenderer.lecMapNumbers()"
    pg.reload()
    _ready(pg)
    first = pg.evaluate("() => window.app.project.canvases[0].id")
    assert pg.evaluate(numbers) == {first: [1, 1]}, 'an empty canvas is no map'
    server.call('POST', '/api/layer/add', {'name': 'Side', 'columns': 2, 'rows': 2, 'cabinet_width': 128,
                                           'cabinet_height': 128, 'canvas_id': second}, show='wall')
    pg.reload()
    _ready(pg)
    assert pg.evaluate(numbers) == {first: [1, 2], second: [2, 2]}
    images, _ = _export(pg)
    assert len(images) == 2
    assert pg.evaluate("() => window.canvasRenderer._lecMapNumbers") is None


def test_a_hidden_tile_is_black_and_a_turned_wall_reads_level(open_show):
    pg = open_show([['Main', 6, 4, 128, 0, 0], ['Turned', 6, 3, 128, 1500, 300]])
    got = pg.evaluate("""() => { const a = window.app, r = window.canvasRenderer;
        const [main, turned] = a.project.layers;
        main.panels.find(p => p.row === 3 && p.col === 4).hidden = true;
        turned.rotation = 90;
        return r.lecBadgeText(r._lecWall(turned)); }""")
    assert got == ['TURNED (1692,108)', 'W 384  X  H 768']
    (im,), _ = _export(pg)
    assert _share(im, (4 * 128, 3 * 128, 5 * 128, 4 * 128), BLACK) == 1
    # upright: the top marks are yellow where the wall stands on the page
    assert im.getpixel((1692 + 14, 108 + 2))[:3] == (255, 216, 27)
    assert _share(im, (1692 + 100, 108 + 340, 1692 + 290, 108 + 380), WHITE) > 0.05


def test_a_group_named_as_one_is_one_wall(open_show):
    pg = open_show([['Left', 3, 3, 128, 0, 0], ['Right', 3, 3, 128, 384, 0]])
    got = pg.evaluate("""() => { const a = window.app, r = window.canvasRenderer, [l, m] = a.project.layers;
        a.project.groups = [{ id: 'g1', name: 'Wide', layer_ids: [l.id, m.id] }];
        l.group_id = m.group_id = 'g1';
        const text = (x) => { const w = r._lecWall(x); return w && r.lecBadgeText(w); };
        return [text(l), text(m)]; }""")
    assert got == [None, ['WIDE (0,0)', 'W 768  X  H 384']]


def test_a_server_with_no_logo_still_draws_and_says_so(open_show):
    pg = open_show([['Main', 4, 4, 128, 0, 0]], logo=False)
    (im,), notes = _export(pg)
    assert len(notes) == 1 and 'no logo' in notes[0]
    assert _share(im, (3200, 1905, 3840, 2120), WHITE) > 0.05


def test_the_other_tabs_keep_their_own_look(open_show):
    pg = open_show([['Main', 4, 4, 128, 0, 0]])
    (im,), notes = _export(pg, ['show-look'])
    assert notes == [] and im.getchannel('A').getextrema()[0] == 0, 'transparent as picked'
    assert _share(im, (0, 0, 512, 512), MID) == 0


def test_the_desktop_app_is_as_it_was(pw_browser, e2e_server):
    """Its own style, canvas size and panels."""
    context = pw_browser.new_context()
    pg = context.new_page()
    pg.goto(e2e_server + '/', wait_until='domcontentloaded', timeout=60000)
    _ready(pg)
    got = pg.evaluate("""() => { const r = window.canvasRenderer, a = window.app; r.viewMode = 'pixel-map';
        const p = a.getPreferencesDefaults();
        return [r._lecStyle(), !!document.getElementById('map-title-panel'), p.rasterWidth, p.rasterHeight,
                document.getElementById('show-circle-with-x').closest('.info-row').style.display]; }""")
    context.close()
    assert got == [False, False, 1920, 1080, '']


def test_a_new_hosted_show_has_a_3840_by_2160_canvas(server, pw_browser):  # noqa: F811
    server.call('POST', '/api/project/new', {}, show='fresh')
    canvas = server.call('GET', '/api/project', show='fresh')['canvases'][0]
    assert [canvas[k] for k in ('raster_width', 'raster_height', 'show_raster_width', 'show_raster_height')] \
        == [3840, 2160, 3840, 2160]
