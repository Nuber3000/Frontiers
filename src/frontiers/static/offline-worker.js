"use strict";
const PACKAGE = __FRONTIERS_PACKAGE__;
const PREFIX = "frontiers-offline-", CACHE = PREFIX + PACKAGE.version;
const META = "/__frontiers_offline_package__", READY = "/__frontiers_offline_ready__";
const files = new Map(PACKAGE.files.map(file => [file.url, file]));
const pages = new Set(PACKAGE.files.filter(file => !file.url.startsWith("/static/") && !file.url.startsWith("/api/")).map(file => file.url));
let preparation = null;
const watchers = new Set();

async function previousPackage() {
  let fallback = null;
  for (const name of (await caches.keys()).reverse()) {
    if (!name.startsWith(PREFIX) || name === CACHE) continue;
    const cache = await caches.open(name), meta = await cache.match(META);
    if (meta) { const previous = {cache, meta: await meta.json(), ready: !!await cache.match(READY)}; if (previous.ready) return previous; fallback ??= previous; }
  }
  return fallback;
}
async function obtain(file, cache, previous) {
  if (await cache.match(file.url)) return;
  if (!file.core && previous?.meta.files.some(old => old.url === file.url && old.sha256 === file.sha256)) {
    const reused = await previous.cache.match(file.url);
    if (reused) { await cache.put(file.url, reused); return; }
  }
  const response = await fetch(new Request(file.url, {credentials: "omit", cache: "no-store"}));
  await storeResponse(file, response, cache);
}
async function storeResponse(file, response, cache) {
  if (!response.ok || response.status !== 200 || response.redirected) throw new Error("resource_unavailable");
  const bytes = await response.clone().arrayBuffer();
  const hash = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(byte => byte.toString(16).padStart(2, "0")).join("");
  if (hash !== file.sha256) throw new Error("version_changed");
  await cache.put(file.url, response);
}
async function download(all, progress) {
  const cache = await caches.open(CACHE), previous = await previousPackage();
  const list = PACKAGE.files.filter(file => all || file.core);
  let index = 0, done = 0, bytes = 0, failure = null;
  const total = list.reduce((sum, file) => sum + file.bytes, 0);
  const worker = async () => {
    while (index < list.length && !failure) {
      const file = list[index++];
      try { await obtain(file, cache, previous); } catch (error) { failure = error; throw error; }
      done++; bytes += file.bytes; progress?.({done, count: list.length, bytes, total});
    }
  };
  await Promise.allSettled([worker(), worker(), worker()]);
  if (failure) throw failure;
  await cache.put(META, new Response(JSON.stringify(PACKAGE), {headers: {"Content-Type": "application/json"}}));
  if (all) await cache.put(READY, new Response(PACKAGE.version));
}
self.addEventListener("install", event => {
  event.waitUntil((async () => {
    const previous = await previousPackage();
    try { await download(!!previous?.ready); }
    catch (error) { await caches.delete(CACHE); throw error; }
    // Updates wait until old tabs close; an ongoing match keeps its own build.
  })());
});
self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    await Promise.all((await caches.keys()).filter(name => name.startsWith(PREFIX) && name !== CACHE).map(name => caches.delete(name)));
    await self.clients.claim();
  })());
});
self.addEventListener("message", event => {
  const port = event.ports[0]; if (!port) return;
  event.waitUntil((async () => {
    try {
      if (event.data?.type === "status") {
        const cache = await caches.open(CACHE);
        port.postMessage({ready: !!await cache.match(READY), version: PACKAGE.version, total: PACKAGE.bytes});
      } else if (event.data?.type === "prepare") {
        watchers.add(port);
        try {
          preparation ??= download(true, data => { for (const watcher of watchers) watcher.postMessage({progress: data}); }).finally(() => { preparation = null; });
          await preparation; port.postMessage({ready: true, version: PACKAGE.version, total: PACKAGE.bytes});
        } finally { watchers.delete(port); }
      }
    } catch (error) { port.postMessage({error: error.name === "QuotaExceededError" ? "storage_full" : error.message}); }
  })());
});
async function rangeResponse(request, cached) {
  const value = request.headers.get("Range");
  if (!value) return cached;
  const match = /^bytes=(\d*)-(\d*)$/.exec(value);
  if (!match || (!match[1] && !match[2])) return new Response(null, {status: 416});
  const bytes = await cached.arrayBuffer(), size = bytes.byteLength;
  const start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]));
  const end = match[1] && match[2] ? Math.min(Number(match[2]), size - 1) : size - 1;
  if (start >= size || start > end) return new Response(null, {status: 416, headers: {"Content-Range": `bytes */${size}`}});
  const headers = new Headers(cached.headers);
  headers.delete("Content-Encoding"); headers.set("Content-Length", String(end - start + 1));
  headers.set("Content-Range", `bytes ${start}-${end}/${size}`); headers.set("Accept-Ranges", "bytes");
  return new Response(bytes.slice(start, end + 1), {status: 206, headers});
}
self.addEventListener("fetch", event => {
  const request = event.request, url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin) return;
  if (request.mode === "navigate" && (pages.has(url.pathname) || url.pathname === "/")) {
    event.respondWith((async () => {
      // The document and scripts must belong to the same installed build,
      // including while a new worker waits for an ongoing match to finish.
      const cache = await caches.open(CACHE);
      const cached = await cache.match(url.pathname) || (url.pathname === "/" ? await cache.match(self.navigator.language?.startsWith("ru") ? "/ru/" : "/en/") : null);
      return cached || fetch(request);
    })()); return;
  }
  // Only exact public resource URLs are cached. Authentication and games stay network-only.
  if (url.search || !files.has(url.pathname)) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE), cached = await cache.match(url.pathname);
    if (cached) return rangeResponse(request, cached);
    const response = await fetch(request);
    if (response.ok && response.status === 200 && !request.headers.has("Range")) {
      event.waitUntil(storeResponse(files.get(url.pathname), response.clone(), cache).catch(() => {}));
    }
    return response;
  })());
});
