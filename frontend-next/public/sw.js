/* AXS: cache only the public offline screen and branding. Never cache visits,
   IDs, authentication responses, API calls, or authenticated HTML. */
const CACHE = "axs-public-v1";
const PUBLIC_ASSETS = ["/offline.html", "/brand/axs-icon-192.png", "/brand/axs-icon-512.png"];
self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(PUBLIC_ASSETS)));
});
self.addEventListener("activate", event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(key => key.startsWith("axs-public-") && key !== CACHE).map(key => caches.delete(key)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", event => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (event.request.mode === "navigate" && url.pathname.startsWith("/dashboard")) {
    event.respondWith(fetch(event.request).catch(() => caches.match("/offline.html")));
  } else if (PUBLIC_ASSETS.includes(url.pathname) && !url.search) {
    event.respondWith(caches.match(url.pathname).then(cached => cached || fetch(event.request)));
  }
});
self.addEventListener("push", event => {
  let data;
  try { data = event.data.json(); } catch { return; }
  if (!data || !/^[a-f0-9]{64}$/.test(data.event_id) || !/^[A-Za-z0-9_-]{1,128}$/.test(data.visita_id) || !["entrada", "salida"].includes(data.movimiento)) return;
  const url = `/dashboard/residente?vista=movimientos&visita=${encodeURIComponent(data.visita_id)}`;
  const title = data.movimiento === "entrada" ? "AXS · Entrada registrada" : "AXS · Salida registrada";
  event.waitUntil(self.registration.showNotification(title, {
    body: typeof data.body === "string" ? data.body.slice(0, 200) : "Consulta el movimiento en AXS.",
    icon: "/brand/axs-icon-192.png", badge: "/brand/axs-icon-192.png",
    tag: `axs-${data.event_id}`, renotify: false, data: { url },
  }));
});
self.addEventListener("notificationclick", event => {
  event.notification.close();
  let target;
  try {
    target = new URL(event.notification.data?.url, self.location.origin);
    if (target.origin !== self.location.origin || target.pathname !== "/dashboard/residente") return;
  } catch { return; }
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(async clients => {
    const existing = clients.find(client => new URL(client.url).origin === target.origin && new URL(client.url).pathname.startsWith("/dashboard/residente"));
    if (existing) { await existing.navigate(target.href); return existing.focus(); }
    return self.clients.openWindow(target.href);
  }));
});
