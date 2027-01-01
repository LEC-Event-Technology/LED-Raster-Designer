"""A screen on no distro on the hosted server packs to 17.5 A of a 20 A
breaker, and a new one starts at 208 V on a 20 A breaker.

The desktop app packs such a screen to its full Amperage since 1.7.5
(test_no_distro_full_amperage.py) and starts it at 120 V and 15 A. The walls made on
the hosted server for the paperwork are on no distro (app-power.js
HOSTED_NO_DISTRO_PCT, app.py new_screen_power).
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))

pytest.importorskip("playwright.sync_api", reason="playwright not installed")

from test_idle_tab import server  # noqa: E402,F401 - fixture

READ = """() => { const a = window.app, l = a.project.layers.find(x => x.name === 'Main');
    const c = a.circuitCapacity(l);
    return { pct: c.pct, breaker: c.breakerA, rules: a.project.powerRules, kept: !!l.powerOldRules,
             most: Math.max(...a.getSocaPlan(l).flatMap(m => m.legs).map(x => x.watts)), text: a.noDistroPackText(c) }; }"""


def _open(pw_browser, url):
    context = pw_browser.new_context()
    context.add_init_script("try{localStorage.setItem('lrd_quickstart_first_run_done','1');}catch(e){}")
    pg = context.new_page()
    pg.goto(url, wait_until='domcontentloaded', timeout=60000)
    pg.wait_for_function("() => window.app && window.app._initialLoadComplete === true", timeout=60000)
    return context, pg


def _volts(server, volts):
    lid = server.call('GET', '/api/project', show='wall')['layers'][0]['id']
    server.call('PUT', f'/api/layer/{lid}', {'powerVoltage': volts, 'panelWatts': 430}, show='wall')


@pytest.mark.parametrize('volts, pct', [(120, 0.875), (208, 0.875), (230, 1)])
def test_a_hosted_screen_on_no_distro(server, pw_browser, volts, pct):  # noqa: F811
    _volts(server, volts)
    context, pg = _open(pw_browser, server.url + '/?lrd_show=wall')
    try:
        got = pg.evaluate(READ)
    finally:
        context.close()
    assert got['pct'] == pct and got['breaker'] == 20
    assert 0 < got['most'] <= volts * 20 * pct, 'no circuit past its limit'
    assert got['kept'] is False, 'the rule itself, not an old show kept as it was'
    assert got['text'].startswith('A screen on no distro packs to 87.5%')


def test_a_new_hosted_screen_starts_at_208_v_and_20_a(server, pw_browser):  # noqa: F811
    made = server.call('POST', '/api/layer/add', {'name': 'New', 'columns': 2, 'rows': 2}, show='wall')
    assert (made['powerVoltage'], made['powerAmperage']) == (208, 20)
    context, pg = _open(pw_browser, server.url + '/?lrd_show=wall')
    try:
        assert pg.evaluate("""() => { const p = window.app.getPreferencesDefaults();
            return [p.powerVoltage, p.powerAmperage]; }""") == [208, 20]
        # as the page shows it: its breakout is one for 208 V
        assert pg.evaluate("window.app.project.layers.map(l => [l.powerVoltage, l.powerAmperage, l.powerBreakoutType])"
                           ) == [[208, 20, 'soca-true1']] * 2
    finally:
        context.close()
