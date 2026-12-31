"""Run the app as the hosted server: many shows, kept in a store.

    LRD_MULTI_SHOW=1 LRD_STORE=sqlite:/data/shows.db python serve_hosted.py

Settings (environment):
  LRD_MULTI_SHOW   must be 1: every request names its show (show_sessions.py)
  LRD_STORE        where shows are kept (show_store.store_from_env)
  LRD_HOST/PORT    where to listen (127.0.0.1:8050)
  LRD_FLUSH_SECONDS, LRD_IDLE_SECONDS   see show_store.start_flusher
  LRD_OUTPUTS, LRD_JOB_WORKERS, LRD_SELF_URL, LRD_FILE_KEY,
  LRD_PUBLIC_URL   see show_jobs.py
  LRD_PUBLIC_HOSTS the host names the editor is opened at (lrd.example.com);
                   requests naming any other are refused (routes_dialog)
  LRD_MCP_PORT     the MCP server (mcp_server/lrd_hosted_mcp.py) listens
                   here on LRD_HOST; 0 leaves it off (8051)

The desktop launchers are not used: no tray icon, no browser window, no
update check.
"""
import atexit
import os
import signal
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

    def stop(_sig, _frame):
        # The container is stopped with SIGTERM (idle, or a new deploy):
        # write every changed show first.
        show_store.flush_all()
        os._exit(0)
    signal.signal(signal.SIGTERM, stop)
    host = os.environ.get('LRD_HOST', '127.0.0.1')
    port = int(os.environ.get('LRD_PORT', '8050'))
    jobs = show_jobs.start_from_env(port)
    print(f'[serve_hosted] {host}:{port}, store {store.__class__.__name__}, '
          f'exports {"on" if jobs else "off (set LRD_OUTPUTS)"}')
    mcp_port = int(os.environ.get('LRD_MCP_PORT', '8051'))
    if mcp_port:
        start_mcp(host, mcp_port, port)
    app.BOUND_HOST = host
    app.socketio.run(app.app, host=host, port=port, debug=False, allow_unsafe_werkzeug=True)


def start_mcp(host, mcp_port, app_port):
    """The hosted MCP server, on a thread of its own, talking to this app."""
    import threading
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.join(os.path.dirname(here), 'mcp_server'))
    os.environ.setdefault('LRD_URL', f'http://127.0.0.1:{app_port}')
    import uvicorn
    import lrd_hosted_mcp
    config = uvicorn.Config(lrd_hosted_mcp.build_app(), host=host, port=mcp_port, log_level='warning')
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, name='mcp-server', daemon=True).start()
    print(f'[serve_hosted] MCP at {host}:{mcp_port}/mcp')


if __name__ == '__main__':
    main()
