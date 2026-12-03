// 외대人사이드 서비스워커(작업 57, PWA 최소 구성)
// - 화면 파일(screens/·common/·assets/)만 캐시한다. 서버 함수 호출·다른 주소(글꼴 CDN 등)·data/는 건드리지 않는다(11/19 보강).
// - 늘 네트워크 먼저: 인터넷이 되면 언제나 최신 화면을 받고, 받은 사본을 캐시에 둔다.
//   인터넷이 끊겼을 때만 캐시 사본을 보여 준다 → 시연 중 옛 화면이 남아 막는 일이 없다.
// - 글꼴(Pretendard, jsDelivr)은 캐시하지 않는다 — 오프라인이면 시스템 글꼴로 보인다(PRD 57 비고, 12/2 결정).
// 캐시를 비우려면 VERSION을 올린다(옛 캐시는 activate에서 지움).

const VERSION = "vcc-screens-v1";
const ROOT = new URL("../", self.location).pathname; // 저장소 맨 위(/hufsinside/ 또는 로컬 /)
const CACHE_DIRS = ["screens/", "common/", "assets/"].map((d) => ROOT + d);
const START = new URL("./login/", self.location).href;

self.addEventListener("install", (event) => {
  // 처음 설치 때 로그인 화면만 미리 받아 둔다. 실패해도 설치는 끝낸다
  event.waitUntil(caches.open(VERSION).then((c) => c.add(START)).catch(() => {}));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) if (key !== VERSION) await caches.delete(key);
    await self.clients.claim();
  })());
});

function cacheable(request) {
  if (request.method !== "GET") return false;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return false; // 서버 함수·CDN은 그대로 통과
  return CACHE_DIRS.some((d) => url.pathname.startsWith(d));
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (!cacheable(request)) return;
  event.respondWith((async () => {
    try {
      const res = await fetch(request);
      if (res.ok && res.type === "basic") {
        const copy = res.clone();
        caches.open(VERSION).then((c) => c.put(request, copy)).catch(() => {});
      }
      return res;
    } catch (err) {
      // 오프라인: 같은 주소 사본 → 쿼리(?id= 등)를 뺀 사본 → 화면 이동이면 로그인 화면
      const cache = await caches.open(VERSION);
      const hit = (await cache.match(request)) || (await cache.match(request, { ignoreSearch: true }));
      if (hit) return hit;
      if (request.mode === "navigate") {
        const start = await cache.match(START);
        if (start) return start;
      }
      throw err;
    }
  })());
});
