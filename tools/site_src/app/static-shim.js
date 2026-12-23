// GeoOperate app on a static web host (the atlas site, e.g. GitHub Pages under /geooperate/app/).
// `geooperate app` serves the app with a small Python server; this shim stands in for the parts of it the app uses,
// so the app's own files run here unchanged:
//   GET  /__alive, POST /__bye   heartbeat that stops the local server  -> answered here (404: "no server", pings stay off)
//   GET  /Input/sites.json       the server's own site list             -> ./sites.json (static, empty: no server sites)
//   GET  /examples/<file>        packaged demo sites (app ref ../../examples/<file>) -> ./examples/<file> next to the app
//   GET  /site.json              `geooperate app --site FILE`           -> use "Open site file..." (kept in this browser)
// Everything else (simulation, plans, replay, editing, results, exports) already runs in the browser.
(() => {
  const base = new URL('.', location.href);                 // the folder of the app's index.html
  const atRoot = base.pathname === '/';
  function mapUrl(input) {
    let u;
    try { u = new URL(typeof input === 'string' ? input : input.url, location.href); } catch { return { kind: 'pass' }; }
    if (u.origin !== location.origin) return { kind: 'pass' };
    const p = u.pathname;
    if (p === '/__alive' || p === '/__bye') return { kind: 'none' };
    if (p === '/Input/sites.json') return { kind: 'url', url: new URL('sites.json', base).href };
    if (!atRoot && p.startsWith('/examples/')) return { kind: 'url', url: new URL(`examples/${p.slice(10)}`, base).href + u.search };
    return { kind: 'pass' };
  }
  const realFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const m = mapUrl(input);
    if (m.kind === 'none') return Promise.resolve(new Response(null, { status: 404, statusText: 'static site: no server' }));
    if (m.kind === 'url') return realFetch(m.url, init);
    return realFetch(input, init);
  };
  if (navigator.sendBeacon) {
    const realBeacon = navigator.sendBeacon.bind(navigator);
    navigator.sendBeacon = (url, data) => (mapUrl(url).kind === 'none' ? true : realBeacon(url, data));
  }
})();
