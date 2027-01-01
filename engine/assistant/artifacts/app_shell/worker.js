/**
 * The service worker of ONE AppliCE installed as an app (engine/assistant/artifacts/install_app.py). The engine
 * serves it as /a/<id>/@<key>/_app/sw.js with CONFIG filled in and the scope /a/<id>/@<key>/ (Service-Worker-Allowed).
 *
 * It answers only:
 *   - the AppliCE's own address CONFIG.prefix (not its old versions v/<n>/, not the install page _app/);
 *   - the public vendored libraries /a/_vendor/ (the owner's page loads them from there).
 * Everything else (another AppliCE, any other origin) is left to the browser untouched. Only GET answers 200 of the
 * same origin are kept, at their address without the query, up to CONFIG.maxBytes each, in the cache CONFIG.cache:
 * one per AppliCE and key, so nothing of another AppliCE or of the user's other data ever enters it.
 *
 * Network first: online, the page is always the engine's current one (and the copy is refreshed). When the engine
 * cannot be reached, the saved copy is answered with the headers it came with (its Content-Security-Policy and
 * sandbox unchanged); a saved page gets a banner first saying it is a saved copy and since when (never shown as fresh).
 */

"use strict";

const CONFIG = __CARLEGID_APP_CONFIG__;
const VENDOR = "/a/_vendor/";

function owned(url) {
  if (url.origin !== self.location.origin) return false;
  if (url.pathname.startsWith(VENDOR)) return true;
  return url.pathname.startsWith(CONFIG.prefix) && !url.pathname.startsWith(`${CONFIG.prefix}v/`)
    && !url.pathname.startsWith(`${CONFIG.prefix}_app/`);
}

function keepable(response) {
  if (!response || response.status !== 200 || response.type !== "basic") return false;
  const size = Number(response.headers.get("content-length") || 0);
  return size <= CONFIG.maxBytes;
}

function cacheKey(url) {
  return url.origin + url.pathname;              // never the query: one entry per file
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CONFIG.cache);
    const wanted = new Set();
    for (const path of CONFIG.files) {
      const url = new URL(path, self.location.origin);
      if (!owned(url)) continue;
      wanted.add(cacheKey(url));
      try {
        const response = await fetch(url.href, { cache: "no-cache", credentials: "omit" });
        if (keepable(response)) await cache.put(cacheKey(url), response);
      } catch (_) { /* offline now: kept when next fetched */ }
    }
    // A file the new version no longer has goes (the assets and libraries stay: they are kept when used)
    for (const request of await cache.keys()) {
      const url = new URL(request.url);
      if (!wanted.has(cacheKey(url)) && !url.pathname.startsWith(VENDOR) && !url.pathname.startsWith(`${CONFIG.prefix}_assets/`)) {
        await cache.delete(request);
      }
    }
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

/** The saved page with the banner that says it is a saved copy, and since when. */
async function labelled(saved) {
  const html = await saved.clone().text();
  const date = saved.headers.get("date");
  let when = CONFIG.texts.unknown;
  if (date && !Number.isNaN(Date.parse(date))) when = new Date(date).toLocaleString(CONFIG.lang || undefined);
  const banner = `<div role="status" data-carlegid-offline="1" style="position:fixed;left:8px;right:8px;bottom:8px;`
    + "z-index:2147483647;padding:8px 12px;border-radius:8px;background:#7a4b00;color:#fff;"
    + `font:14px/1.4 system-ui,sans-serif;text-align:center;box-shadow:0 2px 8px rgba(0,0,0,.35)">`
    + `${escapeHtml(CONFIG.texts.offline.replace("{date}", when))}</div>`;
  const body = html.match(/<body[^>]*>/i);
  const page = body ? html.slice(0, body.index + body[0].length) + banner + html.slice(body.index + body[0].length)
    : banner + html;
  const headers = new Headers(saved.headers);
  for (const name of ["content-length", "content-encoding", "etag"]) headers.delete(name);
  return new Response(page, { status: 200, statusText: "OK", headers });
}

async function networkFirst(request, url) {
  const cache = await caches.open(CONFIG.cache);
  try {
    const response = await fetch(request);
    if (keepable(response)) cache.put(cacheKey(url), response.clone()).catch(() => {});
    return response;
  } catch (error) {
    const saved = await cache.match(cacheKey(url));
    if (!saved) throw error;
    const html = (saved.headers.get("content-type") || "").startsWith("text/html");
    return request.mode === "navigate" && html ? labelled(saved) : saved;
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET" || request.headers.has("range")) return;
  const url = new URL(request.url);
  if (!owned(url)) return;
  event.respondWith(networkFirst(request, url));
});
