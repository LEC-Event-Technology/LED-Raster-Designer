"""Does this change need the browser tests? CI asks on a pull request.

    git diff --name-only BASE HEAD | python scripts/ci_page_changed.py

Prints "true" when a changed file is part of the page, or of the browser
tests themselves, else "false". A push to main always runs them, so what a
pull request skips still runs once it is merged.
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = ('src/static/', 'src/templates/')
# What decides how the browser tests run.
RUNNERS = ('.github/workflows/ci.yml', 'scripts/ci_page_changed.py')
BROWSER_TEST = re.compile(r'\b(e2e_server|pw_browser|playwright)\b')


def needs_browser(path, root=ROOT):
    if path.startswith(PAGE) or path in RUNNERS:
        return True
    if not path.startswith('tests/'):
        return False
    if not re.fullmatch(r'tests/test_\w+\.py', path):
        return True         # conftest, a helper or a fixture any test may use
    try:
        with open(os.path.join(root, path), encoding='utf-8') as fh:
            return bool(BROWSER_TEST.search(fh.read()))
    except FileNotFoundError:
        return False        # a test file the change deletes


if __name__ == '__main__':
    changed = [line.strip() for line in sys.stdin if line.strip()]
    # Nothing to go by is not "nothing changed": run them.
    print('true' if not changed or any(map(needs_browser, changed)) else 'false')
