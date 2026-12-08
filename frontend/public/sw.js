// Service worker minimal : l'application s'installe (PWA) et l'interface s'ouvre hors connexion ;
// les données (/api) ne sont jamais mises en cache.
const CACHE = 'yfood-shell-v1'
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(['/', '/manifest.webmanifest', '/icons/icon.svg'])))
  self.skipWaiting()
})
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))))
  self.clients.claim()
})
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url)
  if (e.request.method !== 'GET' || url.pathname.startsWith('/api/') || url.origin !== location.origin) return
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).catch(() => caches.match('/')))
    return
  }
  e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request).then((resp) => {
    if (resp.ok && url.pathname.startsWith('/assets/')) {
      const copy = resp.clone()
      caches.open(CACHE).then((c) => c.put(e.request, copy))
    }
    return resp
  })))
})
