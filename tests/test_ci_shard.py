"""The CI shard split (ci_shard.py) runs every test exactly once."""

import json
import os
import re
import subprocess
import sys

import pytest

from ci_shard import (SPLIT_MODULES, assign_shards, item_weight, load_seconds,
                      parse_shard, run_order, seconds_from_junit, unit_of,
                      unit_weights)

TESTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS)


def test_parse_shard():
    assert parse_shard('2/4') == (2, 4)
    for bad in ('0/4', '5/4', '4', 'a/b', ''):
        with pytest.raises(ValueError):
            parse_shard(bad)


def test_browser_tests_weigh_more():
    assert item_weight(['pw_browser', 'request']) > item_weight(['client'])


def test_every_unit_lands_in_exactly_one_shard_and_the_split_is_stable():
    weights = {f'tests/test_{i:03}.py': (i * 37) % 50 + 1 for i in range(120)}
    a = assign_shards(weights, 4)
    assert set(a) == set(weights) and set(a.values()) == {1, 2, 3, 4}
    assert a == assign_shards(dict(reversed(list(weights.items()))), 4)
    loads = [sum(w for m, w in weights.items() if a[m] == k) for k in (1, 2, 3, 4)]
    assert max(loads) - min(loads) <= max(weights.values())


def test_measured_seconds_win_and_a_new_module_is_estimated():
    tests = [('tests/test_old.py::a', ['pw_browser']), ('tests/test_new.py::a', ['pw_browser']),
             ('tests/test_new.py::b', ['pw_browser'])]
    w = unit_weights(tests, {'tests/test_old.py': 300, 'tests/test_gone.py': 9})
    assert w == {'tests/test_old.py': 300,
                 'tests/test_new.py': 2 * item_weight(['pw_browser'])}


def test_only_the_split_modules_are_split():
    split = sorted(SPLIT_MODULES)[0]
    assert unit_of(f'{split}::test_a[x::y]') == f'{split}::test_a[x::y]'
    assert unit_of('tests/test_other.py::test_a[1]') == 'tests/test_other.py'
    for module in SPLIT_MODULES:
        assert os.path.exists(os.path.join(ROOT, module)), module


def test_the_longest_module_runs_first_and_keeps_its_own_order():
    tests = ['tests/a.py::t2', 'tests/a.py::t1', 'tests/b.py::t1', 'tests/a.py::t0']
    order = run_order(tests, {'tests/a.py': 1, 'tests/b.py': 5})
    assert [tests[i] for i in order] == ['tests/b.py::t1', 'tests/a.py::t2',
                                         'tests/a.py::t1', 'tests/a.py::t0']


def test_seconds_come_from_a_junit_file(tmp_path):
    split = sorted(SPLIT_MODULES)[0]
    xml = tmp_path / 't.xml'
    xml.write_text(
        '<testsuites><testsuite>'
        '<testcase name="a" file="tests/test_x.py" time="1.5"/>'
        '<testcase name="b" file="tests/test_x.py" time="2.4"/>'
        '<testcase name="q" file="tests/test_quick.py" time="0.1"/>'
        f'<testcase name="t[1]" file="{split}" time="7.2"/>'
        '</testsuite></testsuites>')
    assert seconds_from_junit(xml) == {'tests/test_x.py': 4, f'{split}::t[1]': 7}


def _collect(tmp_path, shard):
    """(the tests that shard runs, {every test: its shard})"""
    where = tmp_path / 'map.json'
    env = dict(os.environ, LRD_CI_SHARD=shard, LRD_CI_SHARD_MAP=str(where))
    out = subprocess.run(
        [sys.executable, '-m', 'pytest', 'tests', '--collect-only', '-q',
         '-p', 'no:cacheprovider', '-p', 'no:xdist'],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
    ran = [line for line in out.stdout.splitlines() if re.match(r'tests/\S+\.py::', line)]
    return ran, json.loads(where.read_text(encoding='utf-8'))


def _ci_shards():
    with open(os.path.join(ROOT, '.github', 'workflows', 'ci.yml'), encoding='utf-8') as fh:
        yml = fh.read()
    listed = [int(k) for k in re.search(r'shard: \[([\d, ]+)\]', yml).group(1).split(',')]
    counts = {int(n) for n in re.findall(r'matrix\.shard \}\}/(\d+)', yml)}
    return listed, counts


def test_ci_runs_every_shard_of_the_split():
    listed, counts = _ci_shards()
    assert counts == {len(listed)} and listed == list(range(1, len(listed) + 1))


def test_the_real_suite_lands_whole_in_the_shards(tmp_path):
    n = len(_ci_shards()[0])
    ran, where = _collect(tmp_path, f'2/{n}')
    assert set(where.values()) == set(range(1, n + 1))
    assert sorted(ran) == sorted(t for t, k in where.items() if k == 2)
    homes = {}
    for test, k in where.items():
        homes.setdefault(unit_of(test), set()).add(k)
    assert all(len(ks) == 1 for ks in homes.values()), 'a module ran in two shards'


def test_the_measured_suite_is_balanced():
    """No shard waits on one long module. By the measured times alone: where
    Playwright is not installed the browser modules are not collected."""
    seconds = load_seconds()
    n = len(_ci_shards()[0])
    loads = dict.fromkeys(range(1, n + 1), 0)
    for unit, k in assign_shards(seconds, n).items():
        loads[k] += seconds[unit]
    assert max(loads.values()) < 1.1 * min(loads.values()), loads
