"""Split the tests into CI shards (2026-10-16; by measured time 2026-12-31).

CI's browser job runs as several parallel jobs; each sets
LRD_CI_SHARD="k/n" and conftest keeps only the tests that land in shard k.
A module is never split, so the module-scoped project guards still hold,
except the few in SPLIT_MODULES, whose every test sets up for itself. Every
test lands in exactly one shard, so the shards together run the whole suite.

The modules are packed longest first onto the lightest shard. A module's
length comes from ci_seconds.json, the seconds each took on a full run. The
file is only a hint: a module it does not name is estimated from its tests,
and a stale number costs balance, never a test. Counting tests alone was far
off: one module of 19 tests took 17 minutes and held up its whole shard.

To measure again, after a full run with --junitxml=times.xml:
    python tests/ci_shard.py times.xml
"""

import json
import os
import sys

BROWSER_SECONDS = 1.4
OTHER_SECONDS = 0.05
BROWSER_FIXTURES = frozenset({'e2e_server', 'pw_browser', 'server_project_guard'})
SECONDS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ci_seconds.json')

# Modules long enough to hold up a shard whose tests do not lean on each
# other: each test starts its own guide, or puts the project back first.
SPLIT_MODULES = frozenset({
    'tests/test_all_fields_sweep.py',
    'tests/test_guide_windows.py',
})


def parse_shard(spec):
    """(k, n) from "k/n" with 1 <= k <= n, else ValueError."""
    try:
        k, n = (int(part) for part in str(spec).split('/'))
    except ValueError:
        raise ValueError(f'LRD_CI_SHARD must look like "2/4", not {spec!r}')
    if not 1 <= k <= n:
        raise ValueError(f'LRD_CI_SHARD {spec!r}: shard must be 1..{n}')
    return k, n


def item_weight(fixturenames):
    return BROWSER_SECONDS if BROWSER_FIXTURES.intersection(fixturenames) else OTHER_SECONDS


def unit_of(nodeid):
    """What has to stay in one shard: the module, or the test itself in a
    module that may be split."""
    module = nodeid.split('::', 1)[0]
    return nodeid if module in SPLIT_MODULES else module


def load_seconds(path=SECONDS_FILE):
    try:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def unit_weights(tests, seconds):
    """{unit: seconds} for TESTS [(nodeid, fixturenames)]: the measured time
    where there is one, else an estimate from the unit's tests."""
    out = {}
    for nodeid, fixturenames in tests:
        unit = unit_of(nodeid)
        out[unit] = out.get(unit, 0) + item_weight(fixturenames)
    return {unit: seconds.get(unit, estimate) for unit, estimate in out.items()}


def assign_shards(weights, n):
    """{unit: shard 1..n} for WEIGHTS {unit: weight}: heaviest unit first
    onto the lightest shard, ties broken by name and shard number so every
    worker and every job computes the same split."""
    loads = [0] * n
    out = {}
    for unit in sorted(weights, key=lambda u: (-weights[u], u)):
        shard = min(range(n), key=lambda i: (loads[i], i))
        out[unit] = shard + 1
        loads[shard] += weights[unit]
    return out


def run_order(tests, weights):
    """The positions of TESTS (nodeids) with the longest module first, each
    module's own tests in their order: a long module started last runs on
    alone after the other worker is done."""
    total = {}
    for nodeid in tests:
        unit, module = unit_of(nodeid), nodeid.split('::', 1)[0]
        if unit == module:
            total[module] = weights[unit]
        else:
            total[module] = total.get(module, 0) + weights[unit]
    modules = [nodeid.split('::', 1)[0] for nodeid in tests]
    return sorted(range(len(tests)), key=lambda i: (-total[modules[i]], modules[i], i))


def seconds_from_junit(path, at_least=2):
    """{unit: seconds} from a pytest --junitxml file (junit_family=xunit1,
    which names each test's file)."""
    import xml.etree.ElementTree as ET
    out = {}
    for case in ET.parse(path).getroot().iter('testcase'):
        module = case.get('file').replace(os.sep, '/')
        unit = unit_of(f"{module}::{case.get('name')}")
        out[unit] = out.get(unit, 0) + float(case.get('time'))
    return {u: round(s) for u, s in sorted(out.items()) if s >= at_least}


if __name__ == '__main__':
    with open(SECONDS_FILE, 'w', encoding='utf-8') as fh:
        json.dump(seconds_from_junit(sys.argv[1]), fh, indent=0)
        fh.write('\n')
