"""Run the app as the hosted server: many shows, kept in a store.

    LRD_MULTI_SHOW=1 LRD_STORE=sqlite:/data/shows.db python serve_hosted.py

Settings (environment):
  LRD_MULTI_SHOW   must be 1: every request names its show (show_sessions.py)
  LRD_STORE        where shows are kept (show_store.store_from_env)
  LRD_HOST/PORT    where to listen (127.0.0.1:8050)
  LRD_FLUSH_SECONDS, LRD_IDLE_SECONDS   see show_store.start_flusher
  LRD_OUTPUTS, LRD_JOB_WORKERS, LRD_SELF_URL   see show_jobs.py

The desktop launchers are not used: no tray icon, no browser window, no
update check.
"""
import atexit
import os
import sys


def main():
    os.environ.setdefault('LRD_MULTI_SHOW', '1')
    import show_sessions
    import show_store
    if not show_sessions.multi_show():
        sys.exit('serve_hosted: LRD_MULTI_SHOW must be 1')
    store = show_store.store_from_env()
    if store is None:
        sys.exit('serve_hosted: set LRD_STORE (for example sqlite:/data/shows.db)')
    show_sessions.set_store(store)
    import app
    import show_jobs
    show_store.start_flusher()
    atexit.register(show_store.flush_all)
    host = os.environ.get('LRD_HOST', '127.0.0.1')
    port = int(os.environ.get('LRD_PORT', '8050'))
    jobs = show_jobs.start_from_env(port)
    print(f'[serve_hosted] {host}:{port}, store {store.__class__.__name__}, '
          f'exports {"on" if jobs else "off (set LRD_OUTPUTS)"}')
    app.BOUND_HOST = host
    app.socketio.run(app.app, host=host, port=port, debug=False, allow_unsafe_werkzeug=True)


if __name__ == '__main__':
    main()
