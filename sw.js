/* SAYO 서비스 워커 — 앱 셸과 data.json 은 network-first.
 *  · 온라인: 항상 네트워크에서 최신 UI·시세를 받고, 받은 사본을 캐시에 갱신
 *  · 오프라인: 캐시된 앱 셸 + 직전에 받아 둔 data.json 으로 화면이 열림
 *  · 교차 출처(업비트·코인베이스·공포탐욕·카운터·환율)는 캐시하지 않고 네트워크 직통
 *  · 새 버전: activate에서 구 캐시 삭제 → client.navigate로 열린 화면을 같은 버전으로 맞추고,
 *    페이지 쪽 sw-register.js의 controllerchange 리로드 가드(hadController + 10초 쿨다운)가 한 번만 새로 띄운다
 *  · 캐시 분리: 셸(HTML·CSS·JS·manifest·data/news)은 CACHE_NAME(버전 갱신), 글꼴·아이콘(/fonts/·/icons/)은
 *    ASSET_CACHE(고정 버전, cache-first)로 나눠 셸만 바꿀 때 글꼴(pretendard-subset 417KB 등)을 다시 받지 않는다.
 *    activate 는 두 캐시를 keep 목록으로 남기고 예전 이름만 지운다.
 */
const CACHE_NAME = 'sayo-shell-v31'; // v31: 푸터 출품작 배지 제거 (2027-01-02) · v30: 푸터 '☕ 크립토 후원하기' 버튼·주소 복사 모달(BTC 라이트닝·EVM) 추가 (2027-01-02)· v29: SW 캐시 분리(셸 v29 / 글꼴·아이콘 고정 v1) + '/'·'/index.html' 중복 제거 (2026-12-31) — 아래 v28 이하 이력 유지
const ASSET_VERSION = 'v1';
const ASSET_CACHE = `sayo-assets-${ASSET_VERSION}`; // v28: ♿ Origin 다크 가독성·접근성 업그레이드 — 뮤트 글자 대비 4.5:1↑(--fog #8e8f91), 작은 라벨 타이포 한 단계 확대, 40점 미만 문구 통일('적립 유지'), 뉴스 제어 오매칭 2중 방어+감시, 백테스트 모달 초점 가둠·뉴스 지연 로딩 (2026-12-26) / v27: 🎨 Origin Financial 다크 디자인 업그레이드 — Obsidian/Abyss/Graphite/Steel 플랫 표면·헤어라인, 세리프(DM Serif Display+Noto Serif KR)·Inter/Pretendard·JetBrains Mono 3종 타이포(자체 호스팅 woff2), Cyan Signal/Iris Gleam 절제, 활성 탭·CTA 흰 배경+검정 글씨, 그림자·장식 그라데이션 제거 (2026-12-20) / v26: 🚦 신호등 감각 복원 — 카드 상단 신호색 액센트 바·3구 미니 램프·은은한 색 틴트, 서랍 행 램프 레일, 매매 체크·모달 신호 불빛 (모던 미니멀 유지, 2026-12-11) / v25: 📰 뉴스 탭 가독성 개편 — 반복 [왜] 박스 제거(성격 태그만), 기사 카드 → 1px 구분선 에디토리얼 리스트, '전체'는 자산군마다 3건 + '나머지 N건 더 보기' (2026-12-11) / v24: UI·디자인 피로감 개선 — 최하단 푸터를 면책 1줄 + 접이식(데이터 출처·갱신 주기)으로 축약, 지표 카드의 장문 해설을 ⓘ 접이식으로 이동, 차분한 슬레이트 표면·여백 정리 (2026-12-11) / v23: 매매 체크 서버 방어(도배·금지어 안내) + 방문자 수 Supabase RPC 전환 + 44px 터치 타깃 (2026-12-09) / v22: 📰 뉴스 탭 가시성 개편 — Sticky Liquid Glass 자산군 필터·자산군 섹션 컨테이너·기사 카드 계층 (2026-12-09) / v21: 📰 자산군별 뉴스 탭 + news.json network-first

const SHELL_URLS = [
  '/index.html',
  '/app.js',
  '/sw-register.js',
  '/style.css',
  '/manifest.webmanifest',
  '/data.json',
  '/news.json'
];
/* 버전 고정 정적 자산 — 글꼴·아이콘. 셸만 바꿀 때 다시 받지 않도록 별도 캐시에 둔다. */
const ASSET_URLS = [
  '/fonts/dm-serif-display.woff2',
  '/fonts/inter-latin.woff2',
  '/fonts/jetbrains-mono-latin.woff2',
  '/fonts/noto-serif-kr-subset.woff2',
  '/fonts/pretendard-subset.woff2',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/icon-maskable-512.png',
  '/icons/apple-touch-icon-180.png'
];
function isAssetPath(path) {
  return path.startsWith('/fonts/') || path.startsWith('/icons/');
}

async function precache(cache, urls) {
  // 일부 파일이 실패해도 설치는 계속 진행한다 (하나라도 빠지면 오프라인 셸이 깨지므로 각각 담는다)
  await Promise.all(urls.map(async (url) => {
    /* 이미 그 캐시에 있으면 다시 받지 않는다 — 셸만 올렸을 때 글꼴·아이콘을 재다운로드하지 않게. */
    try { if (await cache.match(url)) return; } catch (e) { /* 매칭 실패는 받기로 */ }
    try {
      const res = await fetch(new Request(url, { cache: 'reload' }));
      if (res && res.ok) await cache.put(url, res.clone());
    } catch (e) { /* 오프라인이면 다음 기회에 */ }
  }));
}

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    const assets = await caches.open(ASSET_CACHE);
    await Promise.all([precache(cache, SHELL_URLS), precache(assets, ASSET_URLS)]);
    // 새 버전은 바로 활성화합니다. 예전에는 사용자가 배너의 '새로고침'을 눌러야 했는데,
    // 지금은 activate 에서 열려 있는 화면을 한 번 새로 띄워 HTML·CSS·JS 를 같은 버전으로 맞춥니다.
    await self.skipWaiting();
  })());
});

// 페이지의 '새 버전이 준비됐어요 → 새로고침' 버튼이 보내는 신호
self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    /* 지금 쓰는 셸·자산 캐시는 keep 목록으로 남기고 예전 이름(sayo-shell-v28 등)만 지운다. */
    const keep = new Set([CACHE_NAME, ASSET_CACHE]);
    const keys = await caches.keys();
    const stale = keys.filter((k) => k.startsWith('sayo-') && !keep.has(k));
    await Promise.all(stale.map((k) => caches.delete(k)));
    await self.clients.claim();
    /* 옛 캐시가 있었다는 것은 지금 열려 있는 화면이 옛 index.html·app.js 로 돌고 있을 수 있다는 뜻이다.
       새 SW가 제어를 가진 뒤 화면을 한 번 다시 띄워 같은 버전으로 맞춘다(첫 설치에는 옛 캐시가 없어 건너뜀). */
    if (stale.length) {
      const list = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      list.forEach((client) => { try { client.navigate(client.url); } catch (e) { /* noop */ } });
    }
  })());
});

function putInCache(request, response, cacheName) {
  if (!response || !response.ok || response.type === 'opaque') return;
  const copy = response.clone();
  caches.open(cacheName || CACHE_NAME).then((cache) => cache.put(request, copy)).catch(() => {});
}

async function networkFirst(request, fallbackUrl) {
  const cache = await caches.open(CACHE_NAME);
  try {
    const response = await fetch(request);
    if (response && response.ok) putInCache(request, response);
    return response;
  } catch (e) {
    const cached = await cache.match(request, { ignoreSearch: true });
    if (cached) return cached;
    if (fallbackUrl) {
      const fallback = await cache.match(fallbackUrl);
      if (fallback) return fallback;
    }
    return new Response(
      '<!doctype html><meta charset="utf-8"><title>SAYO — 오프라인</title>' +
      '<body style="background:#0f1011;color:#f5f5f7;font-family:system-ui;padding:40px;text-align:center">' +
      '<h1>오프라인 상태예요</h1><p>저장된 화면이 아직 없습니다. 인터넷에 연결한 뒤 한 번 열어 주세요.</p></body>',
      { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
    );
  }
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  // 교차 출처 API 는 서비스 워커가 개입하지 않고 브라우저가 그대로 네트워크로 보낸다.
  if (url.origin !== self.location.origin) return;

  // 페이지 이동은 항상 index.html 네트워크 우선, 오프라인이면 캐시된 셸
  if (request.mode === 'navigate') {
    event.respondWith(networkFirst(request, '/index.html'));
    return;
  }

  const path = url.pathname;
  if (path === '/' || path === '/index.html' || path === '/app.js' || path === '/sw-register.js' ||
      path === '/style.css' ||
      path === '/manifest.webmanifest' || path === '/data.json' || path === '/news.json') {
    event.respondWith(networkFirst(request));
    return;
  }

  // 글꼴·아이콘(/fonts/·/icons/)은 버전 고정 자산 캐시에서 캐시 우선으로, 그 밖의 같은 출처 자원(파비콘 등)은 셸 캐시에서
  const targetCache = isAssetPath(path) ? ASSET_CACHE : CACHE_NAME;
  event.respondWith((async () => {
    const cache = await caches.open(targetCache);
    const cached = await cache.match(request, { ignoreSearch: true });
    if (cached) return cached;
    try {
      const response = await fetch(request);
      if (response && response.ok) putInCache(request, response, targetCache);
      return response;
    } catch (e) {
      return Response.error();
    }
  })());
});
