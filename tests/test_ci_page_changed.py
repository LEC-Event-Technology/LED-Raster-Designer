"""CI runs the browser tests on a pull request only when the page changed."""

import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'scripts', 'ci_page_changed.py')


def _ask(*paths):
    out = subprocess.run([sys.executable, SCRIPT], input='\n'.join(paths),
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.mark.parametrize('path', [
    'src/static/js/app-core.js', 'src/static/css/style.css', 'src/templates/index.html',
    'tests/conftest.py', 'tests/ci_shard.py', 'tests/test_browser_flows.py',
    '.github/workflows/ci.yml'])
def test_the_page_and_its_tests_need_a_browser(path):
    assert _ask('README.md', path) == 'true'


@pytest.mark.parametrize('path', [
    'README.md', 'cloudflare/src/server.ts', 'mcp_server/lrd_hosted_mcp.py', 'src/show_store.py',
    'tests/test_hosted_mcp.py', 'tests/test_a_file_the_change_deleted.py',
    '.github/workflows/deploy-cloudflare.yml'])
def test_other_changes_do_not(path):
    assert _ask(path) == 'false'


def test_an_empty_list_runs_them():
    assert _ask() == 'true'
