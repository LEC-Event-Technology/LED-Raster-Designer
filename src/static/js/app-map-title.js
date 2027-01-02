// app-map-title: the words in the corner of the hosted server's Pixel Maps,
// under the logo (canvas-lec-style.js draws them): the show, venue and year on
// one line, the map's number and size on the next (worked out, never typed),
// and the version on the last.
//
// The four words are saved with the show as project.mapTitle {show, venue,
// year, version}. One left empty follows the show: its name, the binder's
// venue, the year in the binder's dates, and the binder's Rev (1.0 reads V1).
// They are typed in the Map Title panel, which this builds at the top of the
// Pixel Map tab on the hosted server only, or set by the set_map_title tool of
// mcp_server/lrd_hosted_mcp.py.
import { LEDRasterApp } from './app-core.js';
import { sendClientLog } from './helpers.js';

const MAP_TITLE_FIELDS = [
    ['show', 'Show', 'The show\'s name in the corner of every Pixel Map. Left empty, it is the project\'s name.'],
    ['venue', 'Venue', 'The venue after the show\'s name. Left empty, it is the binder\'s venue.'],
    ['year', 'Year', 'The year after the venue. Left empty, it is the year in the binder\'s dates.'],
    ['version', 'Version', 'The version on the last line, like V2. Left empty, it follows the binder\'s Rev: 1.0 reads V1.'],
];
const MAP_TITLE_MAX = 80;

function words(v) {
    return String(v == null ? '' : v).replace(/\s+/g, ' ').trim().slice(0, MAP_TITLE_MAX);
}

// The last year in the binder's free-text dates: 2027, or the 27 of 3/14/27.
function yearIn(dates) {
    const full = String(dates || '').match(/\b(?:19|20)\d{2}\b/g);
    if (full) return full[full.length - 1];
    const short = String(dates || '').match(/\b\d{1,2}[/.-]\d{1,2}[/.-](\d{2})\b/g);
    return short ? '20' + short[short.length - 1].slice(-2) : '';
}

function versionWords(v) {
    const t = words(v).replace(/^(\d+)\.0$/, '$1');
    return /^\d/.test(t) ? 'V' + t : t;
}

class _MapTitle {
    // What each word is when it is left empty.
    mapTitleDefaults() {
        const info = typeof this.getBinderInfo === 'function' ? this.getBinderInfo() : {};
        const name = words(this.project && this.project.name);
        const show = name === 'Untitled Project' ? '' : name;
        const venue = words(info.venue), year = yearIn(info.dates);
        const said = (part) => !!part && show.toUpperCase().includes(part.toUpperCase());
        const rev = typeof this.getPullSheetSettings === 'function' ? this.getPullSheetSettings().rev : '';
        return {
            show,
            // not twice, where the show's own name says it
            venue: said(venue) ? '' : venue,
            year: said(year) ? '' : year,
            version: versionWords(rev) || 'V1',
        };
    }

    mapTitleTyped() {
        const t = this.project && this.project.mapTitle;
        const typed = t && typeof t === 'object' ? t : {};
        return Object.fromEntries(MAP_TITLE_FIELDS.map(([k]) => [k, words(typed[k])]));
    }

    // {title, version}, as they are drawn: SHOW - VENUE YEAR and V1.
    mapTitleLines() {
        const typed = this.mapTitleTyped(), auto = this.mapTitleDefaults();
        const t = (k) => typed[k] || auto[k];
        const where = [t('venue'), t('year')].filter(Boolean).join(' ');
        return {
            title: [t('show'), where].filter(Boolean).join(' - ').toUpperCase(),
            version: (versionWords(typed.version) || auto.version).toUpperCase(),
        };
    }

    setMapTitleField(key, value) {
        const typed = this.mapTitleTyped();
        const v = words(value);
        if (!this.project || !(key in typed) || typed[key] === v) return false;
        this.project.mapTitle = { ...typed, [key]: v };
        this.saveState('Edit Map Title');
        sendClientLog('map_title_set', { field: key, length: v.length });
        const mapTitle = this.project.mapTitle;
        this._mapTitleQueue = (this._mapTitleQueue || Promise.resolve()).then(() => fetch('/api/project', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mapTitle }),
        })).catch(() => {});
        this.syncMapTitle();
        if (window.canvasRenderer) window.canvasRenderer.render();
        return true;
    }

    _wireMapTitle() {
        if (!this.onHostedServer()) return;
        const first = document.querySelector('#left-sidebar .tab-panel[data-tab="pixel-map"]');
        if (!first) return;
        const panel = document.createElement('div');
        panel.className = 'panel tab-panel';
        panel.id = 'map-title-panel';
        panel.dataset.tab = 'pixel-map';
        const head = document.createElement('div');
        head.className = 'panel-header';
        head.setAttribute('data-tooltip', 'Map Title, The words under the logo in the corner of every Pixel Map. '
            + 'The map\'s number and the canvas size are added on their own.');
        const h2 = document.createElement('h2');
        h2.textContent = 'Map Title';
        head.appendChild(h2);
        const body = document.createElement('div');
        body.className = 'panel-content';
        MAP_TITLE_FIELDS.forEach(([key, label, tip]) => {
            const row = document.createElement('div');
            row.className = 'info-row';
            row.setAttribute('data-tooltip', `${label}, ${tip}`);
            const l = document.createElement('label');
            l.htmlFor = `map-title-${key}`;
            l.textContent = label;
            const input = document.createElement('input');
            input.type = 'text';
            input.id = `map-title-${key}`;
            input.maxLength = MAP_TITLE_MAX;
            input.autocomplete = 'off';
            input.addEventListener('change', () => this.setMapTitleField(key, input.value));
            row.append(l, input);
            body.appendChild(row);
        });
        const note = document.createElement('p');
        note.className = 'map-title-note';
        note.textContent = 'Pixel Maps on this server are always drawn in the LEC style. '
            + 'The label, border and color settings on this tab do not change them.';
        body.appendChild(note);
        panel.append(head, body);
        first.parentNode.insertBefore(panel, first);
        // The LEC style has a circle and diagonals of its own.
        const circle = document.getElementById('show-circle-with-x');
        const row = circle && circle.closest('.info-row');
        if (row) row.style.display = 'none';
        this.syncMapTitle();
    }

    syncMapTitle() {
        if (!document.getElementById('map-title-panel') || !this.project) return;
        const typed = this.mapTitleTyped(), auto = this.mapTitleDefaults();
        MAP_TITLE_FIELDS.forEach(([key]) => {
            const el = document.getElementById(`map-title-${key}`);
            if (!el) return;
            if (el !== document.activeElement) el.value = typed[key];
            el.placeholder = auto[key];
        });
    }
}

for (const k of Object.getOwnPropertyNames(_MapTitle.prototype)) {
    if (k !== 'constructor') {
        Object.defineProperty(LEDRasterApp.prototype, k,
            Object.getOwnPropertyDescriptor(_MapTitle.prototype, k));
    }
}
