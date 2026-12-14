// Geoprancha – app instalável. Sempre busca a versão nova na internet; o cache só serve se estiver sem sinal.
// Nada da /api (leituras, pagamentos, downloads) passa pelo cache.
const CACHE = 'geoprancha-v1';
const BASE = ['/app', '/assets/geoprancha_simbolo.svg', '/assets/geoprancha_icone.svg', '/assets/app_192.png'];
self.addEventListener('install', e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(BASE)).catch(() => {})); self.skipWaiting(); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))); self.clients.claim(); });
self.addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== 'GET' || u.origin !== location.origin || u.pathname.startsWith('/api/')) return;
  e.respondWith(fetch(r).then(resp => {
    if (resp.ok && (r.mode === 'navigate' || u.pathname.startsWith('/assets/'))) { const c = resp.clone(); caches.open(CACHE).then(x => x.put(r.mode === 'navigate' ? '/app' : r, c)); }
    return resp;
  }).catch(() => caches.match(r.mode === 'navigate' ? '/app' : r).then(x => x || new Response('Sem internet. Conecte-se e abra o Geoprancha de novo.', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } }))));
});
