"""Make a show's exports server side, with the page's own code.

Nearly every export is drawn by the page (canvas views, binder sheets,
power circuiting, pull list); the server only packages what it is sent.
So the hosted server opens the show in headless Chromium and runs the same
export calls the Export dialog makes. The page's save step
(saveBlobWithPicker / saveMultipleFiles) is replaced, so each file comes
back here instead of going to a picker or a download.

    with HeadlessExporter('http://127.0.0.1:8050') as ex:
        result = ex.export('my-show', ['pixel_map', 'binder', 'pull_sheet'])
    for f in result.files: f.filename, f.mime, f.data (bytes)

One exporter holds one browser and must be used from one thread
(Playwright's sync API). show_jobs.py runs it on its worker thread.

Settings (environment):
  LRD_CHROMIUM   path of the Chromium binary (default: Playwright's own,
                 or /opt/pw-browsers/chromium when that exists)
  LRD_TIMEZONE   time zone of the dates the page prints (binder, pull
                 sheet, labels), such as America/Chicago (default: the
                 machine's own, which is UTC in the container)
"""
import base64
import os
from dataclasses import dataclass, field

import show_sessions

# What can be made, and how. A view kind is one PNG per canvas of that
# view (the Export dialog's PNG format); the others are their own export.
VIEW_KINDS = {
    'pixel_map': 'pixel-map',
    'cabinet_id': 'cabinet-id',
    'show_look': 'show-look',
    'data_flow': 'data-flow',
    'power': 'power',
}
OTHER_KINDS = ('psd', 'binder', 'pull_sheet', 'resolume_xml')
KINDS = tuple(VIEW_KINDS) + OTHER_KINDS
DEFAULT_KINDS = ('pixel_map', 'cabinet_id', 'data_flow', 'power', 'binder', 'pull_sheet')


class ExportError(Exception):
    pass


@dataclass
class ExportedFile:
    kind: str
    filename: str
    mime: str
    data: bytes


@dataclass
class ExportResult:
    files: list = field(default_factory=list)
    notes: list = field(default_factory=list)      # the page's warnings (toasts)
    errors: dict = field(default_factory=dict)     # kind -> message


# Put on the page once it has loaded: every save hands its file to
# window.__lrdFiles, every toast to window.__lrdNotes.
_CAPTURE_JS = r"""() => {
    const app = window.app;
    window.__lrdFiles = [];
    window.__lrdNotes = [];
    const toB64 = (blob) => new Promise((resolve, reject) => {
        const r = new FileReader();
        r.onload = () => resolve(String(r.result).split(',', 2)[1] || '');
        r.onerror = () => reject(r.error);
        r.readAsDataURL(blob);
    });
    app.saveBlobWithPicker = async function (blobOrFn, filename, mimeType) {
        const blob = typeof blobOrFn === 'function' ? await blobOrFn() : blobOrFn;
        window.__lrdFiles.push({
            filename: this.sanitizeFilename(filename),
            mime: mimeType || blob.type || 'application/octet-stream',
            b64: await toB64(blob),
        });
        return { saved: true, path: null, how: 'headless' };
    };
    app.saveMultipleFiles = async function (files) {
        for (const f of files) {
            await this.saveBlobWithPicker(f.blob, f.filename,
                (f.blob && f.blob.type) || 'application/octet-stream');
        }
    };
    const toast = app._toast;
    app._toast = function (msg, isError, ms) {
        window.__lrdNotes.push(String(msg));
        try { return toast.call(this, msg, isError, ms); } catch (_) {}
    };
    return true;
}"""

# One export, by kind. Returns nothing; files land in window.__lrdFiles.
_EXPORT_JS = r"""async ({ kind, view }) => {
    const app = window.app;
    const name = (app.project && app.project.name) || 'Project';
    const canvases = (app.project && Array.isArray(app.project.canvases) && app.project.canvases.length)
        ? app.project.canvases.map(c => c.id) : [null];
    if (view) return await app.performExport(name, 'png', [view], canvases);
    if (kind === 'psd') return await app.performExport(name, 'psd', ['pixel-map'], canvases);
    if (kind === 'binder') return await app.exportBinder(name);
    if (kind === 'pull_sheet') return await app.exportPullSheet(name);
    if (kind === 'resolume_xml') return await app.exportResolumeXml(name);
    throw new Error('unknown export ' + kind);
}"""

_READY_JS = """() => window.app && window.app._initialLoadComplete === true
    && window.app._socketConnects >= 1 && window.app._firstProjectDataSeen === true
    && !window.app._firstConnectCatchUp"""


def chromium_path():
    path = os.environ.get('LRD_CHROMIUM')
    if path:
        return path
    if os.path.exists('/opt/pw-browsers/chromium'):
        return '/opt/pw-browsers/chromium'
    return None


class HeadlessExporter:
    def __init__(self, base_url, timeout_ms=120000):
        self.base_url = base_url.rstrip('/')
        self.timeout_ms = timeout_ms
        self._pw = None
        self._browser = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_exc):
        self.close()

    def start(self):
        if self._browser is not None:
            return
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        kwargs = {'args': ['--no-sandbox']}
        if chromium_path():
            kwargs['executable_path'] = chromium_path()
        self._browser = self._pw.chromium.launch(**kwargs)

    def close(self):
        try:
            if self._browser is not None:
                self._browser.close()
        finally:
            self._browser = None
            if self._pw is not None:
                self._pw.stop()
                self._pw = None

    def export(self, show_id, kinds=DEFAULT_KINDS):
        """Open SHOW_ID and make each of KINDS. A kind that fails is in
        result.errors and the rest still run."""
        unknown = [k for k in kinds if k not in KINDS]
        if unknown:
            raise ExportError(f'unknown export kinds: {", ".join(unknown)}')
        self.start()
        result = ExportResult()
        options = {'viewport': {'width': 1600, 'height': 1000}, 'accept_downloads': False}
        timezone = os.environ.get('LRD_TIMEZONE', '').strip()
        if timezone:
            options['timezone_id'] = timezone
        context = self._browser.new_context(**options)
        page = context.new_page()
        page_errors = []
        page.on('pageerror', lambda e: page_errors.append(str(e)))
        try:
            url = f'{self.base_url}/?{show_sessions.SHOW_ARG}={show_id}'
            page.goto(url, wait_until='domcontentloaded', timeout=self.timeout_ms)
            try:
                page.wait_for_function(_READY_JS, timeout=self.timeout_ms)
            except Exception as exc:
                raise ExportError(f'the show did not open: {"; ".join(page_errors) or exc}') from exc
            page.evaluate(_CAPTURE_JS)
            for kind in kinds:
                page.evaluate('() => { window.__lrdFiles = []; }')
                try:
                    page.evaluate(_EXPORT_JS, {'kind': kind, 'view': VIEW_KINDS.get(kind)})
                except Exception as exc:
                    result.errors[kind] = _page_message(exc)
                    continue
                files = page.evaluate('() => window.__lrdFiles')
                if not files:
                    result.errors[kind] = 'the export made no file'
                for f in files:
                    result.files.append(ExportedFile(kind, f['filename'], f['mime'], base64.b64decode(f['b64'])))
            result.notes = list(dict.fromkeys(page.evaluate('() => window.__lrdNotes')))
        finally:
            context.close()
        return result


def _page_message(exc):
    msg = str(exc)
    # Playwright: "Error: <the page's message>\n    at ..." - keep the line.
    first = msg.split('\n', 1)[0]
    return first.replace('Error: ', '', 1) if first.startswith('Error: ') else first
