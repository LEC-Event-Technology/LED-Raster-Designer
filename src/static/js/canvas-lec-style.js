// canvas.js mixin: The LEC style: how the hosted server draws every Pixel Map.
// Classic script. Loads after canvas.js (which declares class CanvasRenderer)
// and before main.js; every method here lands on CanvasRenderer.prototype by
// name, so a name defined in two canvas-*.js files is a silent overwrite -
// tests/test_js_modules.py fails on that.
//
// The style is the hosted server's only Pixel Map style, so there is nothing
// to switch on (2027-01-02). The desktop app draws its own, and so do the
// other tabs, the binder's sheets, the 3D wall's textures and the IDM
// Locator. Each wall gets three blues in diagonal steps, an X on every tile,
// solid center lines, a dashed circle and diagonals, corner marks, a pale
// logo and a badge with its name, place and size. Each canvas gets a black
// page and a title block: the logo, the show, the map number and the version.
//
// The sizes are in units of a wall 448 pixels on its shorter side (`s`), and
// the title block's in pixels of a 3840 x 2160 canvas (`k`).
const LEC_TILE = { mid: '#0027E4', dark: '#0012B8', bright: '#006AFF' };
const LEC_MARK = { top: 'rgb(255, 216, 27)', bottom: 'rgb(255, 149, 0)' };
const LEC_BADGE_FONT = '"Liberation Sans", Arial, Helvetica, sans-serif';
const LEC_TITLE_FONT = 'Share, "Liberation Sans", Arial, sans-serif';
// The logo is not in the repository (cloudflare/README.md): a server without
// the file draws its maps without one.
const LEC_LOGO_URL = '/static/brand/logo-white.png';
const LEC_HEX = [0, 60, 120, 180, 240, 300].map(a => a * Math.PI / 180);
const LEC_PLATE_1 = [[-97.5, -76], [97.5, -76], [135, 0], [-135, 0]];
const LEC_PLATE_2 = [[-139.5, 0.5], [139.5, 0.5], [116, 49.5], [-116, 49.5]];
// The badge's blurred shadow is painted once, this many pixels to a unit.
const LEC_SHADOW = { scale: 2, half: 170 };

Object.assign(CanvasRenderer.prototype, {
    // Whether this pass is a Pixel Map in the LEC style.
    _lecStyle() {
        return typeof window !== 'undefined' && !!window.LRD_SHOW
            && this.viewMode === 'pixel-map' && !this._idmPass
            && !this.printerMode && !this.ignoreRasterBounds;
    },

    // ---- the logo and the title's font -------------------------------------

    // Both, loaded: an export waits for this before it draws. Resolves with
    // {logo: the image or null, font: true or false}, and never rejects.
    lecStyleReady() {
        if (this._lecReady) return this._lecReady;
        const logo = new Promise(resolve => {
            const img = new Image();
            img.onload = () => resolve(img.naturalWidth > 0 ? img : null);
            img.onerror = () => resolve(null);
            img.src = LEC_LOGO_URL;
        });
        const font = document.fonts && typeof document.fonts.load === 'function'
            ? document.fonts.load('bold 30px Share').then(f => f.length > 0, () => false)
            : Promise.resolve(false);
        this._lecReady = Promise.all([logo, font]).then(([img, ok]) => {
            this._lecLogo = img;
            if (!this.exportMode) this.render();
            return { logo: img, font: ok };
        });
        return this._lecReady;
    },

    // The logo in one color at half strength with a black shadow beside it,
    // as it stands on a wall. `off` is the shadow's step in logo pixels.
    _lecPaleLogo(off) {
        const img = this._lecLogo;
        const step = Math.max(1, Math.round(off));
        if (this._lecPale && this._lecPale.step === step && this._lecPale.img === img) return this._lecPale;
        const w = img.naturalWidth, h = img.naturalHeight;
        const paint = (color) => {
            const c = document.createElement('canvas');
            c.width = w + step;
            c.height = h + step;
            const x = c.getContext('2d');
            const at = color === '#000000' ? step : 0;
            x.drawImage(img, at, at);
            x.globalCompositeOperation = 'source-in';
            x.fillStyle = color;
            x.fillRect(0, 0, c.width, c.height);
            return { c, x };
        };
        const shadow = paint('#000000');
        // the shadow never darkens the logo itself
        shadow.x.globalCompositeOperation = 'destination-out';
        shadow.x.drawImage(img, 0, 0);
        const white = paint('#ffffff');
        shadow.x.globalCompositeOperation = 'source-over';
        shadow.x.drawImage(white.c, 0, 0);
        this._lecPale = { img, step, canvas: shadow.c, w: w + step, h: h + step };
        return this._lecPale;
    },

    // ---- tiles ---------------------------------------------------------------

    // One tile, in renderPanel's clip: its blue by column + row, a light line
    // along its top and left, a dark one along its bottom and right, and a
    // thin X. A hidden tile is not on the wall, so it is left out of an export;
    // the editor still shows where it was.
    renderLecTile(panel, layer) {
        const ctx = this.ctx;
        const { x, y, width: w, height: h } = panel;
        if (panel.hidden) {
            if (this.exportMode || !this._stageOn('Borders')) return;
            ctx.strokeStyle = 'rgba(255, 255, 255, 0.3)';
            ctx.lineWidth = 1;
            ctx.setLineDash([5, 5]);
            ctx.strokeRect(x, y, w, h);
            ctx.setLineDash([]);
            return;
        }
        if (this._stageOn('Panels')) {
            const step = (Number(panel.col) || 0) + (Number(panel.row) || 0);
            ctx.fillStyle = [LEC_TILE.mid, LEC_TILE.dark, LEC_TILE.bright][((step % 3) + 3) % 3];
            ctx.fillRect(x, y, w, h);
            if (this._rlFrame) this._rlPanel(panel, layer);
        }
        if (!this._stageOn('Borders')) return;
        this._svgGroup('Borders', layer);
        ctx.fillStyle = LEC_TILE.bright;
        ctx.fillRect(x, y, w, 1);
        ctx.fillRect(x, y, 1, h);
        ctx.fillStyle = LEC_TILE.dark;
        ctx.fillRect(x + w - 1, y, 1, h);
        ctx.fillRect(x, y + h - 1, w, 1);
        ctx.strokeStyle = 'rgba(0, 0, 0, 0.5)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.lineTo(x + w, y + h);
        ctx.moveTo(x, y + h);
        ctx.lineTo(x + w, y);
        ctx.stroke();
    },

    // ---- one wall ------------------------------------------------------------

    // The wall `layer` draws for: its own, or its group's when the group is
    // named as one (the Names switch on Group) and this is the member that
    // draws last. null when another member draws it.
    _lecWall(layer) {
        const plan = this._groupNameMode(layer) === 'group' ? this._groupLabelPlan(layer) : null;
        if (plan && plan.host !== layer) return null;
        const b = plan ? this._groupUnionBounds(plan.members, layer) : this.getLayerFootprintBounds(layer);
        if (!(b.width > 0 && b.height > 0)) return null;
        return {
            plan,
            members: plan ? plan.members : [layer],
            name: String((plan && plan.group && plan.group.name) || (plan ? plan.cfg : layer).name || ''),
            ...b,
            cx: b.x + b.width / 2,
            cy: b.y + b.height / 2,
            s: Math.min(b.width, b.height) / 448,
        };
    },

    // Keeps what is drawn next on the wall's own tiles, on the page: a wall
    // with a hole in it keeps the hole.
    _lecClipToTiles(wall) {
        const ctx = this.ctx;
        ctx.beginPath();
        wall.members.forEach(m => {
            const panels = Array.isArray(m.panels) ? m.panels : [];
            const frame = this._layerDrawFrame(m);
            const rect = (x, y, w, h) => {
                const a = this._drawnPoint(frame, x, y);
                const b = this._drawnPoint(frame, x + w, y + h);
                ctx.rect(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(b.x - a.x), Math.abs(b.y - a.y));
            };
            const shown = panels.filter(p => !p.hidden);
            const own = this.getLayerBounds(m);
            // one rectangle where the tiles fill it, so no edge between two
            // tiles shows through at a broken zoom
            const area = shown.reduce((n, p) => n + p.width * p.height, 0);
            if (!panels.length || Math.abs(area - own.width * own.height) < 0.5) {
                rect(own.x, own.y, own.width, own.height);
            } else {
                shown.forEach(p => rect(p.x, p.y, p.width, p.height));
            }
        });
        ctx.clip();
    },

    _lecPath(points, cx, cy, s) {
        points.forEach(([x, y], i) => this.ctx[i ? 'lineTo' : 'moveTo'](cx + x * s, cy + y * s));
        this.ctx.closePath();
    },

    _lecHex(r) {
        return LEC_HEX.map(a => [r * Math.sin(a), -r * Math.cos(a)]);
    },

    _lecGradient(y0, y1, from, to) {
        const g = this.ctx.createLinearGradient(0, y0, 0, y1);
        g.addColorStop(0, from);
        g.addColorStop(1, to);
        return g;
    },

    // The center lines, the border, the logo, the corner marks, the dashed
    // circle and the dashed diagonals.
    renderLecPattern(layer) {
        if ((layer.type || 'screen') !== 'screen') return;
        const wall = this._lecWall(layer);
        if (!wall) return;
        const ctx = this.ctx;
        const { x, y, width: W, height: H, cx, cy, s } = wall;
        ctx.save();
        this._clipToActiveRaster();
        const leavePage = this._enterPageFrame(layer);
        this._lecClipToTiles(wall);

        const mx = x + Math.floor(W / 2), my = y + Math.floor(H / 2);
        const lines = (style, wide) => {
            ctx.fillStyle = style;
            ctx.fillRect(mx - wide / 2, y, wide, H);
            ctx.fillRect(x, my - wide / 2, W, wide);
        };
        const border = (style, wide) => {
            ctx.strokeStyle = style;
            ctx.lineWidth = wide;
            ctx.strokeRect(x + wide / 2, y + wide / 2, W - wide, H - wide);
        };
        lines('rgba(255, 255, 255, 0.5)', 4);
        lines('#ffffff', 2);
        border('rgba(255, 255, 255, 0.5)', 2);
        border('#ffffff', 1);

        // Across the top, as wide as the room above the badge lets it be.
        if (this._lecLogo) {
            const img = this._lecLogo;
            const ratio = img.naturalWidth / img.naturalHeight;
            const room = H / 2 - (118 + 24) * s;
            const lw = Math.min(295 / 448 * W, room * 0.9 * ratio);
            if (lw >= 8) {
                const scale = lw / img.naturalWidth;
                const pale = this._lecPaleLogo(Math.max(1, 4 * s) / scale);
                ctx.save();
                ctx.globalAlpha = 0.5;
                this._lecSmooth();
                ctx.drawImage(pale.canvas, cx - lw / 2, y + 12 * s, pale.w * scale, pale.h * scale);
                ctx.restore();
            }
        }

        // The rest stands inside the border line.
        ctx.beginPath();
        ctx.rect(x + 1, y + 1, W - 2, H - 2);
        ctx.clip();
        const k = 21 * s;
        const mark = (px, py, dx, dy, color) => {
            ctx.fillStyle = color;
            ctx.beginPath();
            this._lecPath([[0, 0], [dx, 0], [0, dy]], px, py, 1);
            ctx.fill();
        };
        mark(x, y, k, k, LEC_MARK.top);
        mark(x + W, y, -k, k, LEC_MARK.top);
        mark(x, y + H, k, -k, LEC_MARK.bottom);
        mark(x + W, y + H, -k, -k, LEC_MARK.bottom);

        const R = 179.5 * s;
        const n = Math.max(8, Math.round(2 * Math.PI * R / (19.5 * s)));
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = Math.max(1, 3 * s);
        ctx.beginPath();
        for (let i = 0; i < n; i++) {
            const at = 2 * Math.PI * i / n, half = Math.PI / (2 * n);
            ctx.moveTo(cx + R * Math.cos(at - half), cy + R * Math.sin(at - half));
            ctx.arc(cx, cy, R, at - half, at + half);
        }
        ctx.stroke();
        const far = Math.hypot(W / 2, H / 2);
        if (far > R) {
            ctx.lineWidth = Math.max(1, 4 * s);
            ctx.setLineDash([12.5 * s, 7.5 * s]);
            [[-1, -1], [1, -1], [-1, 1], [1, 1]].forEach(([sx, sy]) => {
                const ux = sx * W / 2 / far, uy = sy * H / 2 / far;
                ctx.beginPath();
                ctx.moveTo(cx + ux * far, cy + uy * far);
                ctx.lineTo(cx + ux * R, cy + uy * R);
                ctx.stroke();
            });
            ctx.setLineDash([]);
        }
        leavePage();
        ctx.restore();
    },

    // The render turns smoothing off for the tiles; a picture wants it.
    _lecSmooth() {
        this.ctx.imageSmoothingEnabled = true;
        this.ctx.imageSmoothingQuality = 'high';
    },

    _lecBadgeShadow() {
        if (this._lecShadow) return this._lecShadow;
        const { scale, half } = LEC_SHADOW;
        const c = document.createElement('canvas');
        c.width = c.height = half * 2 * scale;
        const main = this.ctx;
        const x = c.getContext('2d');
        // Only the shadow lands on the canvas: the shape itself is drawn a
        // whole canvas to the left of it.
        x.shadowColor = 'rgba(0, 0, 0, 0.5)';
        x.shadowBlur = 14 * scale;
        x.shadowOffsetX = c.width * 2;
        x.fillStyle = '#000000';
        try {
            this.ctx = x;
            x.beginPath();
            this._lecPath(this._lecHex(117.5), half * scale - c.width * 2, half * scale, scale);
            this._lecPath(this._lecHex(106).reverse(), half * scale - c.width * 2, half * scale, scale);
            this._lecPath(LEC_PLATE_1, half * scale - c.width * 2, half * scale, scale);
            this._lecPath(LEC_PLATE_2, half * scale - c.width * 2, half * scale, scale);
            x.fill();
        } finally {
            this.ctx = main;
        }
        this._lecShadow = c;
        return c;
    },

    // `text` with its capitals `cap` high, squeezed to `squeeze` of its own
    // width and never wider than `room`, centered on cx over `base`.
    _lecSqueezed(text, cx, base, cap, room, squeeze, color) {
        const ctx = this.ctx;
        ctx.save();
        ctx.textAlign = 'left';
        ctx.textBaseline = 'alphabetic';
        ctx.font = `bold 100px ${LEC_BADGE_FONT}`;
        const size = 100 * cap / (ctx.measureText('H').actualBoundingBoxAscent || 69);
        ctx.font = `bold ${size}px ${LEC_BADGE_FONT}`;
        const m = ctx.measureText(text);
        const left = m.actualBoundingBoxLeft || 0;
        const ink = (left + (m.actualBoundingBoxRight || m.width)) || 1;
        const sx = Math.min(room, ink * squeeze) / ink;
        ctx.translate(cx - ink * sx / 2, base);
        ctx.scale(sx, 1);
        ctx.fillStyle = color;
        ctx.fillText(text, left, 0);
        ctx.restore();
    },

    // The badge in the middle of the wall: a hexagon with the name and place
    // on one plate and the size in pixels on the other.
    renderLecBadge(layer) {
        // No label of the other style is there to be picked up and dragged.
        layer._screenNameHitRect = null;
        layer._groupNameHitRect = null;
        this._clearLabelBlockRects(layer);
        if ((layer.type || 'screen') !== 'screen') return;
        const wall = this._lecWall(layer);
        if (!wall) return;
        const ctx = this.ctx;
        const { cx, cy, s } = wall;
        ctx.save();
        this._clipToActiveRaster();
        if (wall.plan) this._clipOutGroupCovers(wall.plan, layer);
        // Over a hole too: an arch's badge still says all of it.
        const leavePage = this._enterPageFrame(layer);

        const { half } = LEC_SHADOW;
        ctx.save();
        this._lecSmooth();
        ctx.drawImage(this._lecBadgeShadow(), cx - half * s, cy - (half - 3) * s, half * 2 * s, half * 2 * s);
        ctx.restore();

        const ring = (outer, inner, fill) => {
            ctx.fillStyle = fill;
            ctx.beginPath();
            this._lecPath(this._lecHex(outer), cx, cy, s);
            this._lecPath(this._lecHex(inner).reverse(), cx, cy, s);
            ctx.fill();
        };
        ring(117.5, 106, this._lecGradient(cy - 118 * s, cy + 118 * s, 'rgb(0, 0, 0)', 'rgb(64, 64, 64)'));
        ring(106, 102.5, this._lecGradient(cy - 106 * s, cy + 20 * s, 'rgb(190, 190, 190)', 'rgb(252, 252, 252)'));

        // the hexagon's spokes show through the plates, and only there
        ctx.save();
        ctx.beginPath();
        this._lecPath(LEC_PLATE_1, cx, cy, s);
        this._lecPath(LEC_PLATE_2, cx, cy, s);
        ctx.clip();
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = Math.max(1, 3 * s);
        ctx.beginPath();
        this._lecHex(103).filter(([hx]) => Math.abs(hx) > 1).forEach(([hx, hy]) => {
            ctx.moveTo(cx, cy);
            ctx.lineTo(cx + hx * s, cy + hy * s);
        });
        ctx.stroke();
        ctx.restore();

        const plate = (points, y0, y1, from, to) => {
            ctx.fillStyle = this._lecGradient(cy + y0 * s, cy + y1 * s, from, to);
            ctx.beginPath();
            this._lecPath(points, cx, cy, s);
            ctx.fill();
        };
        plate(LEC_PLATE_1, -76, 0, 'rgba(80, 80, 80, 0.784)', 'rgba(26, 28, 38, 0.886)');
        plate(LEC_PLATE_2, 0, 49.5, 'rgba(202, 205, 210, 0.871)', 'rgba(146, 150, 158, 0.871)');

        const t = this.lecBadgeText(wall);
        this._lecSqueezed(t[0], cx, cy - 20.5 * s, 40 * s, 186 * s, 0.615, '#ffffff');
        this._lecSqueezed(t[1], cx, cy + 37.7 * s, 25.7 * s, 208 * s, 0.8, '#000000');
        leavePage();
        ctx.restore();
    },

    // The badge's two lines, like MAIN (0,0) and W 448  X  H 1008.
    lecBadgeText(wall) {
        const n = (v) => String(Math.round(v) || 0);
        return [
            `${wall.name.toUpperCase()} (${n(wall.x)},${n(wall.y)})`.trim(),
            `W ${n(wall.width)}  X  H ${n(wall.height)}`,
        ];
    },

    // ---- the canvas's title block --------------------------------------------

    // {canvas id: [map number, how many]}: the visible canvases with a wall
    // showing, in the show's order. An export hides every canvas but one while
    // it draws, so it works this out first (app-export-io.js) and leaves it
    // in _lecMapNumbers.
    lecMapNumbers() {
        const p = window.app && window.app.project;
        if (!p || !Array.isArray(p.canvases)) return {};
        const walled = p.canvases.filter(c => c && c.visible !== false && this._lecWallBoxes(c).length);
        const out = {};
        walled.forEach((c, i) => { out[c.id] = [i + 1, walled.length]; });
        return out;
    },

    _lecWallBoxes(canvas) {
        const layers = (window.app && window.app.project && window.app.project.layers) || [];
        return layers
            .filter(l => l && l.visible && (l.type || 'screen') === 'screen' && l.canvas_id === canvas.id)
            .map(l => this.getLayerFootprintBounds(l));
    },

    // Where the block goes: bottom right, then bottom left, then top right,
    // the first that stands clear of every wall. null when none does.
    _lecTitlePlace(size, CW, CH, k, boxes) {
        const side = 109 * k, end = 64 * k;
        // A line wider than the logo takes the block's width with it, not its
        // distance from the edge.
        const right = CW - side - size.w, low = CH - end - size.h;
        return [[right, low], [side, low], [right, end]].find(([x, y]) => x >= 0 && y >= 0
            && !boxes.some(b => x < b.x + b.width && b.x < x + size.w
                && y < b.y + b.height && b.y < y + size.h)) || null;
    },

    // Every canvas's block, in the frame the canvases are drawn in. What was
    // left out for want of room is noted in _lecTitleLeftOut (canvas names).
    renderLecTitles() {
        const p = window.app && window.app.project;
        if (!p || !Array.isArray(p.canvases)) return;
        const numbers = this._lecMapNumbers || this.lecMapNumbers();
        this._lecTitleLeftOut = [];
        p.canvases.forEach(canvas => {
            if (!canvas || canvas.visible === false || !numbers[canvas.id]) return;
            const { wx, wy } = this._canvasWorkspace(canvas);
            this._svgGroup('Screen name');
            if (!this._lecTitleBlock(canvas, numbers[canvas.id], wx, wy)) {
                this._lecTitleLeftOut.push(canvas.name || 'Canvas');
            }
        });
    },

    _lecTitleBlock(canvas, number, wx, wy) {
        const CW = Number(canvas.raster_width) || 0, CH = Number(canvas.raster_height) || 0;
        if (!(CW > 0 && CH > 0)) return true;
        const ctx = this.ctx;
        const k = Math.min(CW / 3840, CH / 2160);
        const title = window.app.mapTitleLines ? window.app.mapTitleLines() : { title: '', version: '' };
        const lines = [title.title, `MAP ${number[0]}/${number[1]} @ ${CW}x${CH}`, title.version];
        ctx.save();
        ctx.textAlign = 'left';
        ctx.textBaseline = 'alphabetic';
        ctx.font = `bold 100px ${LEC_TITLE_FONT}`;
        const px = 30 * k * 100 / (ctx.measureText('H').actualBoundingBoxAscent || 70);
        ctx.font = `bold ${px}px ${LEC_TITLE_FONT}`;
        const gap = 3.9 * k;
        const wide = (t) => [...t].reduce((n, c) => n + ctx.measureText(c).width + gap, 0) - (t ? gap : 0);
        // No line runs past half the canvas: a longer one is squeezed.
        const most = CW / 2;
        const set = lines.map(t => {
            const w = wide(t);
            return { t, w, sx: w > most ? most / w : 1 };
        });
        const logoW = 428 * k, logoH = 209 * k;
        const size = { w: Math.max(logoW, ...set.map(l => l.w * l.sx)), h: (274 + 56 * 2 + 12) * k };
        const at = this._lecTitlePlace(size, CW, CH, k, this._lecWallBoxes(canvas));
        if (at) {
            ctx.translate(wx + at[0], wy + at[1]);
            if (this._lecLogo) {
                this._lecSmooth();
                const img = this._lecLogo;
                const fit = Math.min(logoW / img.naturalWidth, logoH / img.naturalHeight);
                ctx.drawImage(img, (size.w - img.naturalWidth * fit) / 2, 0,
                    img.naturalWidth * fit, img.naturalHeight * fit);
            }
            ctx.fillStyle = '#ffffff';
            set.forEach((l, i) => {
                ctx.save();
                ctx.translate((size.w - l.w * l.sx) / 2, (274 + 56 * i) * k);
                ctx.scale(l.sx, 1);
                let x = 0;
                for (const c of l.t) {
                    ctx.fillText(c, x, 0);
                    x += ctx.measureText(c).width + gap;
                }
                ctx.restore();
            });
        }
        ctx.restore();
        return !!at;
    },
});
