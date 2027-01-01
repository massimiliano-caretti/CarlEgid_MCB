/**
 * Service worker of the installable app (PWA).
 *
 * App code (HTML, modules, styles): "network first". The request goes through the HTTP cache, which
 * revalidates it with the interface server (ETag -> 304 when unchanged), so an updated interface is
 * always used at the next load; the cached copy is used only when the interface server does not answer.
 * Versioned vendor libraries (vendor/...?v=<hash>): "cache first", their content never changes for a
 * given URL; older versions of the same file are removed from the cache.
 * Calls to the engine never go through the service worker: neither at the engine's own port nor forwarded by this
 * server (server.single_address: /api/ and /a/ at the page's address). Through it, a forwarded event stream
 * (GET /api/artifacts/{id}/live) was read on by cache.put after its page closed, holding one of the browser's six
 * connections to this address each: the seventh artifact opened hung (live check 2026-12-13); its answers (the
 * user's data, artifact pages with their key in the address) were also kept in the Cache Storage.
 *
 * Share target (RG-11, interface.share_target; the manifest offers it only when on, interface/pwa_manifest.py): the
 * phone's share sheet POSTs a link, a text or files to /share-target. The worker keeps them in this browser only
 * (SHARE_CACHE: never sent anywhere by itself) and opens #/share/<id>, where js/components/share_inbox.js shows them in
 * a card above the message box of a new chat, to a signed-in user, never sent by itself. At most SHARE_KEPT items and
 * SHARE_MAX_BYTES of files are kept; an item older than SHARE_MAX_AGE_MS is dropped.
 */

const CACHE_NAME = "carlegid-interface-v20";      // v20: no engine answer kept (the v19 cache may hold some)
const SHARE_CACHE = "carlegid-share-inbox";      // what was shared to CarlEgid, until it is used or discarded
const SHARE_PATH = "/share-target";
const SHARE_KEPT = 5;
const SHARE_MAX_BYTES = 50 * 1024 * 1024;
const SHARE_MAX_AGE_MS = 24 * 3600 * 1000;

function isEngineCall(url) {
  return url.pathname.startsWith("/api/") || url.pathname.startsWith("/a/");
}

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((names) => Promise.all(names.filter((n) => n !== CACHE_NAME && n !== SHARE_CACHE)
    .map((n) => caches.delete(n)))));
  self.clients.claim();
});

function isVersionedVendor(url) {
  return url.pathname.includes("/vendor/") && url.searchParams.has("v");
}

async function cacheFirst(cache, request, url) {
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) {
    // Only the current version of the file stays in the cache
    const stale = (await cache.keys()).filter((key) => {
      const keyUrl = new URL(key.url);
      return keyUrl.pathname === url.pathname && keyUrl.search !== url.search;
    });
    await Promise.all(stale.map((key) => cache.delete(key)));
    await cache.put(request, response.clone());
  }
  return response;
}

async function networkFirst(cache, request, url) {
  try {
    const response = await fetch(request);
    // A URL with a query is not kept: the page reopened after a sign-in carries "?code=...&state=..." (a secret,
    // and a new cache entry at every sign-in); the app files themselves have no query
    if (response.ok && !url.search) cache.put(request, response.clone());
    return response;
  } catch (error) {
    // Offline: the page itself is served from its plain URL whatever query it was opened with
    const cached = await cache.match(request, { ignoreSearch: request.mode === "navigate" });
    if (cached) return cached;
    throw error;
  }
}

// ---------------------------------------------------------------------------
// Share target: what the phone's share sheet sends, kept here until the page shows it
// ---------------------------------------------------------------------------

/** Drops the items older than SHARE_MAX_AGE_MS and the oldest beyond `keep`. */
async function pruneShared(cache, keep) {
  const items = new Map();
  for (const request of await cache.keys()) {
    const id = new URL(request.url).pathname.split("/")[2];
    if (!items.has(id)) items.set(id, []);
    items.get(id).push(request);
  }
  const ordered = [...items.keys()].sort();                  // ids start with the time they were received
  const now = Date.now();
  const dropped = ordered.filter((id, index) => index < ordered.length - keep
    || now - parseInt(id.split("-")[0], 36) > SHARE_MAX_AGE_MS);
  await Promise.all(dropped.flatMap((id) => items.get(id).map((request) => cache.delete(request))));
}

async function receiveShare(request) {
  let form;
  try { form = await request.formData(); } catch (_) { return Response.redirect(`${self.location.origin}/#/share/unavailable`, 303); }
  const cache = await caches.open(SHARE_CACHE);
  await pruneShared(cache, SHARE_KEPT - 1);
  const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  const text = (name) => String(form.get(name) || "").slice(0, 20000);
  const files = [];
  const skipped = [];
  let total = 0;
  for (const file of form.getAll("files")) {
    if (!(file instanceof File) || !file.size) continue;
    if (total + file.size > SHARE_MAX_BYTES) { skipped.push(file.name); continue; }
    total += file.size;
    await cache.put(`/share-inbox/${id}/file/${files.length}`, new Response(file, { headers: { "Content-Type": file.type || "application/octet-stream" } }));
    files.push({ name: file.name || "file", type: file.type || "", size: file.size });
  }
  const meta = { title: text("title"), text: text("text"), url: text("url"), files, skipped, received_at: new Date().toISOString() };
  await cache.put(`/share-inbox/${id}/meta`, new Response(JSON.stringify(meta), { headers: { "Content-Type": "application/json" } }));
  return Response.redirect(`${self.location.origin}/#/share/${id}`, 303);
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method === "POST" && url.origin === self.location.origin && url.pathname === SHARE_PATH) {
    event.respondWith(receiveShare(event.request));
    return;
  }
  if (event.request.method !== "GET" || url.origin !== self.location.origin || url.pathname === "/runtime-config.json"
      || isEngineCall(url)) return;
  event.respondWith(caches.open(CACHE_NAME).then((cache) => (
    isVersionedVendor(url) ? cacheFirst(cache, event.request, url) : networkFirst(cache, event.request, url))));
});

// ---------------------------------------------------------------------------
// Web Push: notifications sent by the engine while the page is closed
// ---------------------------------------------------------------------------

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (_) { data = { title: "CarlEgid", body: event.data ? event.data.text() : "" }; }
  event.waitUntil(self.registration.showNotification(data.title || "CarlEgid", {
    body: data.body || "",
    icon: "assets/carlegid-192.png",
    badge: "assets/carlegid-192.png",
    tag: data.conversation_id || "carlegid",
    data: { conversationId: data.conversation_id || null },
  }));
});

// A click opens the related chat: an already open CarlEgid window is focused, otherwise a new one opens
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const conversationId = event.notification.data && event.notification.data.conversationId;
  const target = conversationId ? `${self.location.origin}/#/c/${conversationId}` : `${self.location.origin}/`;
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
    const open = windows.find((client) => client.url.startsWith(self.location.origin));
    if (open) {
      // Focus first (allowed only during the click); navigate() is refused for a window this worker does not
      // control: then the window stays focused where it was instead of failing silently
      return open.focus().then(() => open.navigate(target)).catch(() => open);
    }
    return self.clients.openWindow(target);
  }));
});
