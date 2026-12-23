// GeoOperate app: where sites come from - the browser's site store (IndexedDB), recent sites, packaged demos.
export const siteStore = {
  db: null,
  open() {
    if (this.db) return this.db;
    this.db = new Promise((ok, fail) => {
      const rq = indexedDB.open('geooperate', 1);
      rq.onupgradeneeded = () => rq.result.createObjectStore('sites');
      rq.onsuccess = () => ok(rq.result); rq.onerror = () => fail(rq.error);
    });
    return this.db;
  },
  async tx(mode, fn) {
    const db = await this.open();
    return new Promise((ok, fail) => { const t = db.transaction('sites', mode), rq = fn(t.objectStore('sites')); t.oncomplete = () => ok(rq?.result); t.onerror = () => fail(t.error); });
  },
  get(key) { return this.tx('readonly', (s) => s.get(key)); },
  put(key, text) { return this.tx('readwrite', (s) => s.put(text, key)); },
  del(key) { return this.tx('readwrite', (s) => s.delete(key)); },
};
export const RECENT_KEY = 'geooperate.recentSites', RECENT_MAX = 10;
export function recentSites() { try { return JSON.parse(localStorage.getItem(RECENT_KEY)) || []; } catch { return []; } }
export function saveRecent(list) { try { localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, RECENT_MAX))); } catch { /* storage off */ } }
export function addRecent(name, ref) {
  const list = [{ name, ref, when: new Date().toISOString() }, ...recentSites().filter((r) => r.ref !== ref)];
  for (const r of list.slice(RECENT_MAX)) if (r.ref.startsWith('local:') && !list.slice(0, RECENT_MAX).some((k) => k.ref === r.ref)) siteStore.del(r.ref.slice(6)).catch(() => {});
  saveRecent(list);
}
export function dropRecent(ref) { saveRecent(recentSites().filter((r) => r.ref !== ref)); }
export const siteRef = (ref) => `?site=${encodeURIComponent(ref)}`;
// packaged demo sites (src/geooperate/examples; `geooperate app` serves them at /examples/)
export const DEMO_SITES = [{ name: 'Demo Open Pit', ref: '../../examples/demo_open_pit.json' }, { name: 'Demo Underground', ref: '../../examples/demo_underground.json' }];
