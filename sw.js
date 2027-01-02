/* DSK PARTNERS MONTHLY BRIEF — offline fallback service worker (network first) */
const CACHE_NAME = 'dsk-brief-v33-2027-01';
const CORE_ASSETS = [
  './',
  './index.html',
  './daily-brief.json',
  './market-rates.json',
  './market-history.json',
  './manifest.json',
  './assets/daily-lookbook.png',
  './assets/icon-192.png',
  './assets/icon-512.png',
  './assets/apple-touch-icon.png',
  './2027-01/assets/hero-visual.png',
  './2027-01/assets/visual-us-rates.png',
  './2027-01/assets/visual-global-markets.png',
  './2027-01/page1.png',
  './2027-01/page2.png',
  './2027-01/page3.png',
  './2027-01/page4.png',
  './2027-01/dsk_letter_2027_01_card.png',
  './2027-01/dsk_letter_2027_01.pdf'
];

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(function (cache) { return cache.addAll(CORE_ASSETS); })
      .then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys()
      .then(function (keys) {
        return Promise.all(keys.filter(function (k) { return k !== CACHE_NAME; }).map(function (k) { return caches.delete(k); }));
      })
      .then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (event) {
  var req = event.request;
  if (req.method !== 'GET') return;
  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  /* v33: 오디오(BGM) 스트리밍은 프리캐시·SW 개입 없이 브라우저가 네트워크에서 직접 Range 요청으로 받는다 */
  if (/\.(mp3|m4a|aac|ogg|wav)$/i.test(url.pathname)) return;

  event.respondWith(
    fetch(req)
      .then(function (res) {
        if (res && res.ok && res.status === 200 && res.type === 'basic') {
          var copy = res.clone();
          caches.open(CACHE_NAME)
            .then(function (cache) { return cache.put(req, copy); })
            .catch(function () {});
        }
        return res;
      })
      .catch(function () {
        return caches.match(req).then(function (hit) {
          if (hit) return hit;
          if (req.mode === 'navigate') return caches.match('./index.html');
          return new Response('오프라인 상태입니다.', {
            status: 503,
            headers: { 'Content-Type': 'text/plain; charset=utf-8' }
          });
        });
      })
  );
});
