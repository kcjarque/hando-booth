/* Offline copy of the booth.
   The iPad keeps the last working version, so a refresh or an iPad restart at a
   venue with bad Wi-Fi still opens the booth. With internet the page itself
   always comes from the network, so a new version shows at the next refresh.
   lib/ files carry their version in the name and never change: add new ones
   to FILES and raise CACHE.
   Kill switch, if this ever misbehaves: publish a sw.js that only has
     self.addEventListener('install', () => self.skipWaiting());
     self.addEventListener('activate', e => e.waitUntil(self.registration.unregister()));
*/
const CACHE = 'pngbooth-1';
const FILES = [
  './', 'icon.svg', 'apple-touch-icon.png',
  'lib/qrcode-1.0.0.min.js', 'lib/gifenc-1.0.3.esm.js', 'lib/mediabunny-1.61.3.min.js',
  'lib/fredoka-latin.woff2', 'lib/fredoka-latin-ext.woff2'
];
const HOME = new URL('./', self.location).href;

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE)
    .then(c => c.addAll(FILES.map(f => new Request(f, { cache: 'reload' }))))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(names => Promise.all(names.filter(n => n !== CACHE).map(n => caches.delete(n))))
    .then(() => self.clients.claim()));
});

// Network first; the saved copy if there is no answer within 4 s (dead Wi-Fi)
async function page(event) {
  const cache = await caches.open(CACHE);
  const net = fetch(HOME, { cache: 'no-cache' }).then(async r => {
    if (!r.ok || r.redirected) throw new Error(r.status);
    await cache.put(HOME, r.clone());
    return r;
  });
  event.waitUntil(net.catch(() => {})); // a slow answer still updates the copy for next time
  const saved = await cache.match(HOME);
  if (!saved) return net;
  return Promise.race([net, new Promise(done => setTimeout(done, 4000, saved))]).catch(() => saved);
}

self.addEventListener('fetch', event => {
  const { request } = event;
  if (request.method !== 'GET' || !request.url.startsWith(HOME)) return;
  const path = request.url.slice(HOME.length).split(/[?#]/)[0];
  if (request.mode === 'navigate' && (path === '' || path === 'index.html')) event.respondWith(page(event));
  else if (FILES.includes(path)) {
    event.respondWith(caches.match(request, { ignoreSearch: true }).then(r => r || fetch(request)));
  }
});
