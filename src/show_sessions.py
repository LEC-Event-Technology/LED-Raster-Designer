"""Show sessions: the shows this server holds, one session per show.

The desktop app holds one show, and until now the server kept it in
app.current_project and a handful of module-level dicts (the unsaved flag,
the revision and show counters, the launch and guide state). A hosted
server holds many shows at once, so all of that now lives on a ShowSession,
and each request works on the session its show id names.

Desktop mode (the default): there is one session, DEFAULT_SHOW, and every
request, socket and test uses it, so the app behaves exactly as before.

Multi-show mode (LRD_MULTI_SHOW=1, the hosted server): a request names its
show with the X-LRD-Show header or an `lrd_show` query argument (show_context.js
adds both on the page). A request that touches the show without naming one
is refused (NoShowSelected, 400). A show is loaded from the store
(show_store.py) the first time it is asked for, and made fresh when the
store has none.

What a request is working on is a context variable, set for the request
(activate) and cleared after it (deactivate), so request threads never see
each other's show.
"""
import contextlib
import contextvars
import os
import re
import threading
import time
from collections.abc import MutableMapping

DEFAULT_SHOW = 'default'
SHOW_HEADER = 'X-LRD-Show'
SHOW_ARG = 'lrd_show'

# A show id goes in URLs, headers, socket rooms and store keys.
_SHOW_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')

_current = contextvars.ContextVar('lrd_show_id', default=None)
_lock = threading.RLock()
_sessions = {}
_state_factories = {}
_project_factory = None
_store = None


class NoShowSelected(LookupError):
    """A request in multi-show mode touched the show without naming one."""


class BadShowId(ValueError):
    """A show id that is not one (see _SHOW_ID)."""


def multi_show():
    """True on the hosted server, where one process holds many shows."""
    return os.environ.get('LRD_MULTI_SHOW', '').strip().lower() in ('1', 'true', 'yes')


def valid_show_id(show_id):
    return isinstance(show_id, str) and bool(_SHOW_ID.match(show_id))


def room(show_id):
    """The Socket.IO room every page of this show joins."""
    return 'show:' + show_id


class ShowSession:
    """One show and the state that goes with it."""

    def __init__(self, show_id, project):
        self.id = show_id
        self.project = project
        self.state = {}
        self.lock = threading.RLock()
        self.sockets = set()
        self.last_used = time.time()
        # What was last written to the store (show_store.save_text), so a
        # flush writes only a show that changed.
        self.saved_text = None

    def touch(self):
        self.last_used = time.time()


def set_project_factory(factory):
    """How a show starts when nothing is stored for it (app._build_initial_project)."""
    global _project_factory
    _project_factory = factory


def set_store(store):
    """The store new sessions load from and flush() writes to (None: memory only)."""
    global _store
    _store = store


def store():
    return _store


def _new_project():
    if _project_factory is None:
        raise RuntimeError('show_sessions: no project factory set')
    return _project_factory()


def get(show_id, create=True):
    """The session for SHOW_ID, loaded or made on first use (create=True)."""
    if not valid_show_id(show_id):
        raise BadShowId(show_id)
    with _lock:
        session = _sessions.get(show_id)
        if session is not None or not create:
            return session
        project, saved_text = None, None
        if _store is not None:
            loaded = _store.load(show_id)
            if loaded is not None:
                project, saved_text = loaded
        if project is None:
            project = _new_project()
        session = ShowSession(show_id, project)
        session.saved_text = saved_text
        _sessions[show_id] = session
        return session


def current_id():
    """The show the running request works on."""
    show_id = _current.get()
    if show_id is not None:
        return show_id
    if multi_show():
        raise NoShowSelected('No show selected: name it with the X-LRD-Show header or ?lrd_show=')
    return DEFAULT_SHOW


def current():
    session = get(current_id())
    session.touch()
    return session


def activate(show_id):
    """Work on SHOW_ID until deactivate(token). Returns the token."""
    if show_id is not None and not valid_show_id(show_id):
        raise BadShowId(show_id)
    return _current.set(show_id)


def deactivate(token):
    try:
        _current.reset(token)
    except (ValueError, RuntimeError):
        # A token from another context (a teardown on another thread):
        # nothing of this context to put back.
        _current.set(None)


@contextlib.contextmanager
def use(show_id):
    """with use('show-a'): ... works on show-a, then on what it worked on before."""
    token = activate(show_id)
    try:
        yield get(show_id)
    finally:
        deactivate(token)


def ids():
    with _lock:
        return list(_sessions)


def sessions():
    with _lock:
        return list(_sessions.values())


def drop(show_id):
    """Forget a session (after it was flushed). The next request loads it again."""
    with _lock:
        return _sessions.pop(show_id, None)


def reset_all():
    """Forget every session (tests)."""
    with _lock:
        _sessions.clear()


class SessionState(MutableMapping):
    """A dict that is a different dict for each show.

    Module code that kept show state in a module-level dict
    (routes_project._rev = {'n': 0}) keeps its code: the name now stands for
    the running request's show's own dict, made by FACTORY on first use."""

    def __init__(self, name, factory):
        self._name = name
        self._factory = factory
        _state_factories[name] = factory

    def _data(self):
        session = current()
        data = session.state.get(self._name)
        if data is None:
            data = session.state.setdefault(self._name, self._factory())
        return data

    def __getitem__(self, key):
        return self._data()[key]

    def __setitem__(self, key, value):
        self._data()[key] = value

    def __delitem__(self, key):
        del self._data()[key]

    def __iter__(self):
        return iter(self._data())

    def __len__(self):
        return len(self._data())

    def __contains__(self, key):
        return key in self._data()

    def clear(self):
        self._data().clear()

    def __repr__(self):
        return f'SessionState({self._name!r})'


def state(name, factory=dict):
    """A per-show dict named NAME (see SessionState)."""
    return SessionState(name, factory)
