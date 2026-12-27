/*
 * Which show this page works on, for the hosted server (show_sessions.py).
 *
 * A page opened as /?lrd_show=<id> works on that show: every request it
 * sends to this server names it (the X-LRD-Show header on fetch, the
 * lrd_show query argument where no header can go: a beacon, the socket's
 * handshake, a window it opens). A page opened without it (the desktop app)
 * is left exactly as it was.
 *
 * Loaded right after socket.io.min.js and before every other script, so
 * the wrappers are in place before the first request.
 */
(function () {
    'use strict';
    const SHOW_ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
    let show = null;
    try { show = new URLSearchParams(window.location.search).get('lrd_show'); } catch (_) { show = null; }
    if (!show || !SHOW_ID.test(show)) return;
    window.LRD_SHOW = show;

    const sameOrigin = (url) => {
        try { return new URL(url, window.location.href).origin === window.location.origin; } catch (_) { return false; }
    };
    const withArg = (url) => {
        if (typeof url !== 'string' || !sameOrigin(url)) return url;
        const u = new URL(url, window.location.href);
        if (!u.searchParams.has('lrd_show')) u.searchParams.set('lrd_show', show);
        return u.pathname + u.search + u.hash;
    };
    window.lrdShowUrl = withArg;

    if (typeof window.fetch === 'function') {
        const nativeFetch = window.fetch.bind(window);
        window.fetch = function (input, init) {
            const url = typeof input === 'string' ? input : (input && input.url) || String(input);
            if (sameOrigin(url)) {
                const opts = Object.assign({}, init);
                const headers = new Headers(opts.headers || (input instanceof Request ? input.headers : undefined));
                headers.set('X-LRD-Show', show);
                opts.headers = headers;
                return nativeFetch(input, opts);
            }
            return nativeFetch(input, init);
        };
    }

    if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
        const nativeBeacon = navigator.sendBeacon.bind(navigator);
        try {
            navigator.sendBeacon = function (url, data) { return nativeBeacon(withArg(url), data); };
        } catch (_) { /* left as it was */ }
    }

    if (typeof window.io === 'function') {
        const nativeIo = window.io;
        const io = function (uri, opts) {
            if (uri && typeof uri === 'object') { opts = uri; uri = undefined; }
            const o = Object.assign({}, opts);
            o.query = Object.assign({}, o.query, { lrd_show: show });
            return uri === undefined ? nativeIo(o) : nativeIo(uri, o);
        };
        Object.keys(nativeIo).forEach((k) => { io[k] = nativeIo[k]; });
        window.io = io;
    }

    const nativeOpen = window.open;
    window.open = function (url, ...rest) {
        return nativeOpen.call(window, withArg(url), ...rest);
    };
})();
