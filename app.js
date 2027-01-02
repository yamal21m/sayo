let currentPeriod = '1D';          // 전역 기간 상태: '1D' | '1W' (레이더·서랍·모달 공통)
let selectedCatId = null;
let greensOnly = false;            // '지금 사요!만 모아보기' 토글 상태
const GREEN_MIN = 80;             // 🟢 '지금 사요!' 커트라인(점) — 범례·필터·모달이 모두 이 값을 쒤니다
let drawerMode = null;             // null | { kind: 'cat', catId } | { kind: 'greens' }
let modalTicker = null;            // 모달에 열려 있는 종목

// data.json 을 받기 전에는 임시 샘플 수치를 절대 그리지 않습니다.
//   (예전엔 하드코딩된 옛날 시세가 실제 시세처럼 2~3초 노출됐음)
//   카테고리 이름만 미리 잡아 두고 값은 불러온 뒤에 채웁니다.
let appData = null;
let dataState = 'loading'; // loading | ready | error

// ── ☕ 크립토 후원 주소 (2027-01-02) ─────────────────────────────────
//   화면에 노출되는 유일한 후원 주소 목록입니다. address 가 비어 있으면
//   푸터의 '☕ 크립토 후원하기' 버튼 자체를 그리지 않습니다(빈·가짜 주소 배포 방지).
const DONATE_ADDRESSES = [
  { id: 'btc-ln', label: 'BTC 라이트닝', address: 'venus2100@oksu.su' },
  { id: 'evm', label: 'EVM (ETH · Base · Arbitrum)', address: '0x887905dd468a8687d8799416a0100afe16e03b65' }
];

// ── 문자열·수치 안전 도우미 ─────────────────────────────────────────
//  data.json 값은 자동 파이프라인 산출물이지만, HTML 로 넣기 전에는 항상 이스케이프합니다.
function esc(v) {
  return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}
function escAttr(v) { return esc(v); }

// 최상단 요약 — 이름은 크게, 점수는 숫자만 차분하게
function topItemHtml(it) {
  return '<span class="tv-item"><span class="tv-name">' + esc(it.name) + '</span>'
    + '<span class="tv-score">' + esc(it.score) + '</span></span>';
}
function num(v, fallback) {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}

const CATEGORY_SHELL = [
  { id: 'bonds', icon: '💵', name: '채권 · 환율' },
  { id: 'metals', icon: '🥈', name: '귀금속 (금·은)' },
  { id: 'reits', icon: '🏢', name: '부동산 리츠' },
  { id: 'commodities', icon: '🛢️', name: '원자재 (유가·구리)' },
  { id: 'stocks', icon: '📈', name: '주식 (미·한)' },
  { id: 'crypto', icon: '🪙', name: '크립토 (코인)' }
];

function setText(id, text) {
  const el = document.getElementById(id);
  if (el) el.textContent = text;
}

// ─────────────────────────────────────────────────────────────
// Lucian 공통 도우미 — 움직임 줄이기 설정을 모든 모션에서 존중합니다
// ─────────────────────────────────────────────────────────────
function prefersReducedMotion() {
  try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) { return false; }
}

// #098 자리마다 굴러가는 실시간 지표
//   이전 값에서 목표 값까지 ease-out 으로 차오릅니다. 첫 렌더는 0 에서 시작합니다.
function rollNumber(el, to, opts) {
  if (!el) return;
  const target = Number(to);
  if (!isFinite(target)) return;
  const o = opts || {};
  const fmt = o.format || function (v) { return String(Math.round(v)); };
  const from = (typeof o.from === 'number' && isFinite(o.from)) ? o.from : (el._rollValue != null ? el._rollValue : 0);
  el._rollValue = target;
  if (el._rollRaf) { cancelAnimationFrame(el._rollRaf); el._rollRaf = 0; }
  const dur = prefersReducedMotion() ? 0 : (o.duration || 640);
  if (!dur || Math.abs(target - from) < 1e-9) { el.textContent = fmt(target); return; }
  const start = performance.now();
  function tick(now) {
    // rAF 타임스탬프가 시작 시각보다 조금 이르면 t 가 음수가 되어 첫 프레임에 -1 이 스칠 수 있어 0 으로 자릅니다
    const t = Math.min(1, Math.max(0, (now - start) / dur));
    const e = 1 - Math.pow(1 - t, 3);
    el.textContent = fmt(from + (target - from) * e);
    if (t < 1) el._rollRaf = requestAnimationFrame(tick);
    else { el.textContent = fmt(target); el._rollRaf = 0; }
  }
  el._rollRaf = requestAnimationFrame(tick);
}

// #228 커서 빛이 번지는 카드 테두리 — 문서 전체 커서 위치를 카드마다 상자 기준 좌표론 변환
const spot = { x: -500, y: -500, o: 0, target: 0, raf: 0, last: 0, movedAt: 0 };
function spotPaint() {
  const cards = document.querySelectorAll('.spot');
  // 읽기(레이아웃)를 먼저 모두 끝낸 뒤 쓰기(스타일)를 해야 프레임마다 재배치가 한 번만 일어납니다
  const rects = new Array(cards.length);
  for (let i = 0; i < cards.length; i++) rects[i] = cards[i].getBoundingClientRect();
  const oText = spot.o.toFixed(3);
  for (let i = 0; i < cards.length; i++) {
    const el = cards[i];
    const r = rects[i];
    if (r.width === 0 || r.bottom < -80 || r.top > window.innerHeight + 80) continue;
    el.style.setProperty('--cx', (spot.x - r.left).toFixed(1) + 'px');
    el.style.setProperty('--cy', (spot.y - r.top).toFixed(1) + 'px');
    el.style.setProperty('--o', oText);
  }
}
function spotFrame(now) {
  spot.raf = 0;
  const dt = Math.min(0.05, Math.max(0, (now - spot.last) / 1000));
  spot.last = now;
  const rate = spot.target ? 9 : 2.6;
  spot.o += (spot.target - spot.o) * (prefersReducedMotion() ? 1 : Math.min(1, dt * rate));
  spotPaint();
  if (Math.abs(spot.target - spot.o) > 0.004 || (now - spot.movedAt) < 140) spot.raf = requestAnimationFrame(spotFrame);
}
function spotKick() {
  if (spot.raf) return;
  spot.last = performance.now();
  spot.raf = requestAnimationFrame(spotFrame);
}
// 호버가 없는 터치 기기(hover: none)에서는 스포트라이트를 아예 켜지 않습니다
const spotPointerQuery = window.matchMedia ? window.matchMedia('(hover: hover) and (pointer: fine)') : null;
document.addEventListener('pointermove', function (e) {
  if (spotPointerQuery && !spotPointerQuery.matches) return;
  if (e.pointerType && e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
  spot.x = e.clientX;
  spot.y = e.clientY;
  spot.target = 1;
  spot.movedAt = performance.now();
  spotKick();
}, { passive: true });
document.addEventListener('pointerleave', function () { spot.target = 0; spotKick(); });
window.addEventListener('blur', function () { spot.target = 0; spotKick(); });

// 로딩 중 스켈레톤 (실제 시세처럼 보이는 숫자는 하나도 없음)
function renderLoading() {
  dataState = 'loading';
  setText('update-time', '시세 스냅샷 불러오는 중…');
  const top = document.getElementById('top-summary');
  if (top) top.innerHTML = '<span class="tv-empty">계산 중…</span>';
  const pills = document.getElementById('mover-pills');
  if (pills) pills.innerHTML = '<p class="mv-empty">가격 데이터를 불러오는 중…</p>';
  const grid = document.getElementById('category-grid');
  if (grid) {
    grid.innerHTML = CATEGORY_SHELL.map(c => `
      <div class="cat-card is-skeleton" aria-hidden="true">
        <span class="cat-name">${c.name}</span>
        <span class="cat-score-row"><span class="skel skel-score"></span></span>
        <span class="skel skel-label"></span>
      </div>`).join('');
  }
  const ratios = document.getElementById('ratios-list');
  if (ratios) {
    ratios.innerHTML = Array.from({ length: 6 }).map(() => `
      <div class="bg-slate-950/60 border border-slate-800/80 rounded-xl p-3 animate-pulse">
        <div class="flex items-center justify-between mb-2">
          <div class="h-2.5 w-8 bg-slate-800 rounded"></div>
          <div class="h-2.5 w-16 bg-slate-800 rounded-full"></div>
          <div class="h-2.5 w-8 bg-slate-800 rounded"></div>
        </div>
        <div class="h-2.5 w-full bg-slate-800 rounded-full"></div>
        <div class="h-2 w-2/3 bg-slate-800 rounded mt-2"></div>
      </div>`).join('');
  }
  renderEtfFlows('loading');
  renderMvrv('loading');
}

// data.json 을 끝내 받지 못했을 때: 가짜 수치 대신 분명한 실패 안내
function renderLoadError() {
  dataState = 'error';
  setText('update-time', '데이터 불러오기 실패');
  const top = document.getElementById('top-summary');
  if (top) top.innerHTML = '<span class="tv-empty is-bad">시세 데이터를 불러오지 못했습니다</span>';
  const pills = document.getElementById('mover-pills');
  if (pills) pills.innerHTML = '<button type="button" data-retry="1" class="link-quiet">다시 불러오기</button>';
  const grid = document.getElementById('category-grid');
  if (grid) {
    grid.innerHTML = `
      <div class="cat-empty">
        <p class="cat-empty-title">시세 데이터(data.json)를 받지 못했습니다</p>
        <p class="cat-empty-desc">자동 갱신은 하루 3번(07·16·23시 KST) 돌고 있습니다. 잠시 뒤 다시 열어 주세요.</p>
        <button type="button" data-retry="1" class="link-quiet">다시 불러오기</button>
      </div>`;
  }
  const ratios = document.getElementById('ratios-list');
  if (ratios) ratios.innerHTML = '<p class="text-xs text-slate-500">데이터를 받지 못해 표시할 수 없습니다.</p>';
  renderEtfFlows('error');
  renderMvrv('error');
}

function getSignalInfo(score, it) {
  // tone 은 신호등 색 이름입니다 — 카드 램프·액센트 바·서랍 행이 모두 이 값을 씁니다.
  if (score >= GREEN_MIN) return { label: "지금 사요", tone: "green", cls: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40", textCls: "text-emerald-400" };
  if (score >= 40) return { label: "나눠 사요", tone: "amber", cls: "bg-amber-500/20 text-amber-300 border-amber-500/40", textCls: "text-amber-400" };
  // 같은 빨강이라도 크립토는 의미가 다릅니다(§3): 기존 역발상 산식에서 초록불이 더 위험했습니다.
  const cryptoRed = isRoundTheClock(it);
  return {
    // 문구 통일(2026-12-26): 범례·모달과 같은 '적립 유지'로 맞춥니다. 크립토 빨강은 의미가 달라 따로 둡니다.
    label: cryptoRed ? "고점권 · 신규 자제" : "적립 유지",
    tone: "rose",
    cls: "bg-rose-500/20 text-rose-300 border-rose-500/40",
    textCls: "text-rose-400"
  };
}

// data.json 의 updatedAt 은 KST 로 만들어진 문자열입니다. 'KST' 를 붙여 기준 시각을 분명히 하고,
// 이는 시세·지표 스냅샷 파일이 만들어진 시각임을 '시세 스냅샷' 으로 명시합니다.
function updatedAtClock(raw) {
  if (!raw) return null;
  let t = String(raw).replace(/\s*업데이트\s*$/, '').trim();
  if (!t) return null;
  if (!/KST/i.test(t)) t += ' KST';
  return t;
}

// 헤더 알약은 '12.08 19:52 갱신' 처럼 짧게 — 전체 문구는 title(툴팁)에 둡니다.
function fullUpdatedAt(raw) {
  const t = updatedAtClock(raw);
  return t ? '시세 스냅샷 ' + t : '시세 스냅샷 시각 정보 없음';
}

function formatUpdatedAt(raw) {
  const t = updatedAtClock(raw);
  if (!t) return '갱신 시각 정보 없음';
  const m = t.match(/(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})/);
  if (!m) return t;
  return Number(m[2]) + '.' + m[3] + ' ' + m[4] + ':' + m[5] + ' 갱신';
}

// '2026.11.23 07:39' (KST 문자열) → epoch ms. 형식이 다르면 null.
function parseUpdatedAt(raw) {
  const m = String(raw || '').match(/(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})/);
  if (!m) return null;
  return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5])) - 9 * 3600 * 1000;
}

// 스냅샷이 9시간 이상 지났으면 '· N시간 전' (하루를 넘으면 'N일 M시간 전'), 아니면 null
//   하루 3회(07·16·23시) 갱신이라 정상 지연(최대 8시간)은 경고로 띄우지 않습니다.
function snapshotAgeText(raw) {
  // data.json 이 epoch ms(updatedAtTs)를 주면 그 값을 우선 — 기기 시계 오차는 9시간 고정 보정으로 완화합니다.
  let ts = appData && Number.isFinite(Number(appData.updatedAtTs)) ? Number(appData.updatedAtTs) : parseUpdatedAt(raw);
  if (ts == null) return null;
  let hours = Math.floor((Date.now() - ts) / 3600000);
  if (!Number.isFinite(hours)) return null;
  hours = Math.max(0, Math.min(hours, 24 * 365));   // 음수·과대 값 클램프
  if (hours < 9) return null;
  if (hours >= 24) return '· ' + Math.floor(hours / 24) + '일 ' + (hours % 24) + '시간 전';
  return '· ' + hours + '시간 전';
}

function renderSnapshotAge() {
  const el = document.getElementById('update-age');
  if (!el) return;
  const text = appData ? snapshotAgeText(appData.updatedAt) : null;
  if (text) {
    el.textContent = text;
    el.classList.remove('hidden');
  } else {
    el.textContent = '';
    el.classList.add('hidden');
  }
}

// '2026-11-20' → '11/20 종가' (목록·카드의 asof 표기 통일)
function asofLabel(asof, suffix) {
  if (asof == null || asof === '') return '기준일 미상';
  const m = String(asof).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return '기준일 미상';   // 낯선 형식은 원문을 그대로 붙이지 않고 통일
  return Number(m[2]) + '/' + Number(m[3]) + (suffix === false ? '' : ' 종가');
}

// 크립토도 일봉은 UTC 00:00(=KST 09:00)에 마감됩니다. 진행 중인 봉은 종가가 아니므로
// update_data.py 가 마지막 '완료 봉'만 써서 지표를 계산합니다(그래서 기준일이 하루 전일 수 있음).
function isRoundTheClock(it) {
  return !!(it && (it.catId === 'crypto' || String(it.catName || '').indexOf('크립토') === 0));
}

// 행의 종가 라벨은 '가격의 기준일'임을 명시 (등락률 기간은 따로 붙입니다)
function priceBasisLabel(it) {
  const date = asofLabel(it && it.asof, false);
  if (date === '기준일 미상') return '가격 기준 미상';
  if (isRoundTheClock(it)) {
    // 크립토 현재가는 스팟(Coinbase·CoinGecko)이고, 점수·지표는 완료 일봉
    // (UTC 00:00 마감) 기준입니다 — 둘의 기준일이 다를 수 있어 함께 적습니다.
    if (it.priceSpot) {
      const ts = it.priceAsOf ? new Date(it.priceAsOf).getTime() : NaN;
      const clock = Number.isFinite(ts) ? ' ' + hhmm(ts) : '';
      return '가격 스팟' + clock + ' · 점수 기준 ' + date + ' UTC 마감';
    }
    return '가격 기준 ' + date + ' UTC 마감 · 야후 기준';
  }
  return '가격 기준 ' + asofLabel(it.asof);
}

// KST 기준 'HH:MM' (보는 사람의 기기 시간대와 무관하게 통일)
function hhmm(ts) {
  const d = new Date(Number(ts) + 9 * 60 * 60 * 1000);
  return String(d.getUTCHours()).padStart(2, '0') + ':' + String(d.getUTCMinutes()).padStart(2, '0');
}

// 등락률 표기 통일 — 0 도 '0.0%' 로 (0% 로 툭 끊겨 보이지 않게)
function pct1(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return (n > 0 ? '+' : '') + n.toFixed(1) + '%';
}

function getAllItems() {
  const list = [];
  appData.categories.forEach(c => {
    c.items.forEach(it => list.push({ ...it, catId: c.id, catName: c.name, catIcon: c.icon }));
  });
  return list;
}

// data.json 의 status.degraded — 일부 소스가 실패해 직전 값을 유지한 상태를 숨기지 않고 알립니다.
function renderStatus() {
  const el = document.getElementById('degraded-banner');
  const title = document.getElementById('degraded-title');
  const detail = document.getElementById('degraded-detail');
  if (!el || !title || !detail) return;
  const st = (appData && appData.status) || null;
  const failed = st && Array.isArray(st.failed) ? st.failed.filter(Boolean) : [];
  if (!st || !st.degraded || !failed.length) {
    el.classList.add('hidden');
    return;
  }
  const total = st.sources && Number(st.sources.total) ? Number(st.sources.total) : null;
  const shown = failed.slice(0, 8).join(' · ');
  const more = failed.length > 8 ? ' 외 ' + (failed.length - 8) + '개' : '';
  title.textContent = total
    ? '일부 데이터가 갱신되지 않았습니다 · 실패 ' + failed.length + '/' + total + ' 소스'
    : '일부 데이터가 갱신되지 않았습니다';
  detail.textContent = shown + more + ' — 해당 항목은 직전 스냅샷 값을 그대로 보여 줍니다.';
  el.classList.remove('hidden');
}

function renderAll() {
  if (!appData || !Array.isArray(appData.categories) || !appData.categories.length) return;
  const updatedText = formatUpdatedAt(appData.updatedAt);
  const updateEl = document.getElementById('update-time');
  if (updateEl) {
    updateEl.textContent = updatedText;
    updateEl.title = fullUpdatedAt(appData.updatedAt)
      + ' · 시세 하루 3회(07·16·23시 무렵) GitHub Actions 자동 갱신'
      + ' · 크립토 신호(점수)는 완료 일봉 기준으로 하루 1회 반영';
  }
  renderSnapshotAge();
  renderStatus();
  const footerUpdated = document.getElementById('footer-updated');
  if (footerUpdated) {
    const clock = updatedAtClock(appData.updatedAt);
    footerUpdated.textContent = clock ? clock + ' 기준' : updatedText;
  }

  // 최상단 TOP 2 저평가 자산 자동 추출 (받은 종목이 1개뿐이어도 문구가 로딩 상태로 남지 않게)
  const sortedByScore = getAllItems().sort((a, b) => b.score - a.score);
  const topEl = document.getElementById('top-summary');
  if (topEl) {
    if (sortedByScore.length >= 2) {
      topEl.innerHTML = topItemHtml(sortedByScore[0]) + '<span class="tv-sep" aria-hidden="true">·</span>' + topItemHtml(sortedByScore[1]);
    } else if (sortedByScore.length === 1) {
      topEl.innerHTML = topItemHtml(sortedByScore[0]);
    } else {
      topEl.innerHTML = '<span class="tv-empty">지금은 표시할 종목 데이터가 없습니다.</span>';
    }
  }

  renderMovers();
  renderCategories();
  renderRatios();
  renderEtfFlows('ready');
  renderMvrv('ready');
  paintNewsScores();   // 📰 뉴스 섹션 헤더의 레이더 평균 점수·신호 배지
  renderMarket();
  renderUsFng();
  renderLevelCards();
}

// #039 알약 인디케이터를 선택된 탭 자리로 미끄러뜨립니다
function movePeriodPill() {
  const pill = document.getElementById('period-pill');
  const active = document.getElementById(currentPeriod === '1D' ? 'btn-1d' : 'btn-1w');
  if (!pill || !active || !active.offsetWidth) return;
  pill.style.width = active.offsetWidth + 'px';
  pill.style.transform = 'translateX(' + active.offsetLeft + 'px)';
}

function setPeriod(p) {
  currentPeriod = p;
  const isDay = p === '1D';
  [['btn-1d', isDay], ['btn-1w', !isDay]].forEach(function (pair) {
    const b = document.getElementById(pair[0]);
    if (!b) return;
    b.classList.toggle('is-active', pair[1]);
    b.setAttribute('aria-selected', pair[1] ? 'true' : 'false');
  });
  movePeriodPill();
  renderMovers();
  // 열려 있는 서랍·모달도 같은 기간으로 다시 그립니다 (반쪽 토글 방지)
  renderDrawer();
  if (modalTicker && isModalOpen()) renderModal(modalTicker);
}

function renderMovers() {
  const key = currentPeriod === '1D' ? 'chg1d' : 'chg1w';
  const word = currentPeriod === '1D' ? '오늘' : '이번 주';
  const all = getAllItems();
  const drops = [...all].sort((a, b) => a[key] - b[key]).slice(0, 3);
  const rises = [...all].sort((a, b) => b[key] - a[key]).slice(0, 2);

  function chip(it, tone) {
    return '<button type="button" data-ticker="' + escAttr(it.ticker) + '" class="mv-chip is-' + tone + '">'
      + '<span class="mv-sym">' + esc(it.ticker) + '</span>'
      + '<span class="mv-pct">' + esc(pct1(it[key])) + '</span>'
      + '<span class="mv-score">' + esc(it.score) + '점</span></button>';
  }

  // 모바일에서는 칩이 여러 줄로 쌓여 카드가 길어지던 문제 → 줄마다 가로 스크롤 한 줄로
  let html = '';
  html += '<div class="mv-row"><span class="mv-label">많이 빠진</span>'
    + '<div class="mv-scroll">' + drops.map(d => chip(d, 'down')).join('') + '</div></div>';
  html += '<div class="mv-row"><span class="mv-label">많이 오른</span>'
    + '<div class="mv-scroll">' + rises.map(r => chip(r, 'up')).join('') + '</div></div>';
  html += '<p class="vh">등락률 순위는 점수와 별개입니다. 점수는 100점 만점 매수 매력도입니다.</p>';
  document.getElementById('mover-pills').innerHTML = html;
}

const scoreMemo = new Map();   // 카드가 다시 그려져도 점수가 0부터 다시 돌지 않도록 이전 값을 기억

function renderCategories() {
  if (!appData) return;
  const grid = document.getElementById('category-grid');
  let html = '';
  const cats = appData.categories.filter(cat => !greensOnly || cat.items.some(i => i.score >= GREEN_MIN));
  cats.forEach(cat => {
    const avgScore = cat.items.length
      ? Math.round(cat.items.reduce((s, i) => s + i.score, 0) / cat.items.length)
      : 0;
    const sig = getSignalInfo(avgScore, { catId: cat.id });
    const greens = cat.items.filter(i => i.score >= GREEN_MIN).length;
    const tone = sig.tone;
    html += `
      <button type="button" data-cat-id="${escAttr(cat.id)}" data-tone="${tone}" class="cat-card is-${tone}${selectedCatId === cat.id ? ' is-open' : ''}" aria-label="${escAttr(cat.name)} 평균 ${avgScore}점 · ${escAttr(sig.label)}">
        <span class="cat-top">
          <span class="cat-name">${esc(cat.name)}${greensOnly ? `<span class="cat-greens" title="이 카테고리의 ${GREEN_MIN}점 이상(지금 사요) 종목 ${greens}개">${greens}</span>` : ''}</span>
          <span class="cat-lamp" data-tone="${tone}" aria-hidden="true"><i></i><i></i><i></i></span>
        </span>
        <span class="cat-score-row"><span class="cat-score" data-roll data-cat="${cat.id}" data-score="${avgScore}">0</span><span class="cat-unit">점</span></span>
        <span class="cat-signal is-${tone}"><i class="dot" aria-hidden="true"></i>${sig.label}</span>
      </button>
    `;
  });
  if (!cats.length) {
    html = `<div class="cat-empty">지금은 ${GREEN_MIN}점 이상인 자산이 없습니다. 전체 보기로 돌아가 점수를 확인해 보세요.</div>`;
  }
  grid.innerHTML = html;

  // 카드 점수 롤링 (첫 렌더는 0 → 실제 점수, 이후 재렌더는 이전 값 → 새 값)
  grid.querySelectorAll('.cat-score').forEach(el => {
    const to = Number(el.dataset.score);
    const from = scoreMemo.has(el.dataset.cat) ? scoreMemo.get(el.dataset.cat) : 0;
    scoreMemo.set(el.dataset.cat, to);
    rollNumber(el, to, { from: from });
  });

  // 필터가 실제로 걸렸는지 한 줄로 보여 줍니다
  const status = document.getElementById('filter-status');
  if (status) {
    if (greensOnly) {
      const greensCount = getAllItems().filter(i => i.score >= GREEN_MIN).length;
      status.textContent = `${GREEN_MIN}점 이상 종목이 있는 자산군 ${cats.length}개 · 해당 종목 ${greensCount}개`;
      status.classList.remove('hidden');
    } else {
      status.classList.add('hidden');
    }
  }
}

function openCategory(catId) {
  if (!appData) return;
  selectedCatId = catId;
  drawerMode = { kind: 'cat', catId: catId };
  renderCategories();
  const cat = appData.categories.find(c => c.id === catId);
  if (!cat) return;
  renderDrawer();
  setDrawerOpen(true);
  document.getElementById('drawer-section').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  syncRadarBtn();
}

// ⚡ 이상 징후 레이더 제목 버튼: 현재 기간의 등락률 순위 전체를 서랍으로 엽니다
function openMoversDrawer() {
  if (!appData) return;
  selectedCatId = null;
  drawerMode = { kind: 'movers' };
  renderCategories();
  renderDrawer();
  setDrawerOpen(true);
  document.getElementById('drawer-section').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  syncRadarBtn();
}

// 서랍 열람 상태 (열림/닫힘 트랜지션 + 화면 .hidden 유지)
let drawerOpen = false;
function setDrawerOpen(open) {
  const el = document.getElementById('drawer-section');
  if (!el) return;
  drawerOpen = !!open;
  clearTimeout(el._drawerTimer);
  if (open) {
    if (!el.classList.contains('hidden') && el.classList.contains('is-open')) return;   // 이미 열려 있음
    el.classList.remove('hidden');
    const target = el.scrollHeight;
    el.style.maxHeight = '0px';
    requestAnimationFrame(function () {
      el.classList.add('is-open');
      requestAnimationFrame(function () { el.style.maxHeight = target + 'px'; });
    });
    el._drawerTimer = setTimeout(function () { el.style.maxHeight = 'none'; }, 520);
  } else {
    if (!el.classList.contains('is-open')) {
      el.classList.add('hidden');
      el.style.maxHeight = '';
      return;
    }
    el.style.maxHeight = el.scrollHeight + 'px';
    requestAnimationFrame(function () {
      el.classList.remove('is-open');
      el.style.maxHeight = '0px';
    });
    el._drawerTimer = setTimeout(function () {
      el.classList.add('hidden');
      el.style.maxHeight = '';
    }, 460);
  }
}

// 레이더 버튼의 aria-expanded 를 현재 서랍 상태와 맞춥니다
function syncRadarBtn() {
  const btn = document.getElementById('movers-btn');
  if (!btn) return;
  const open = !!(drawerMode && drawerMode.kind === 'movers' && drawerOpen);
  btn.setAttribute('aria-expanded', open ? 'true' : 'false');
}

// '지금 사요!'만 모아보기: 카테고리 카드까지 실제로 걸러내고, 다시 누르면 전체 보기로 복귀합니다.
function filterGreenOnly() {
  if (!appData) return;
  greensOnly = !greensOnly;
  selectedCatId = null;
  const btn = document.getElementById('filter-btn');
  if (btn) {
    btn.textContent = greensOnly ? '전체 자산 보기' : '지금 사요만 보기';
    btn.setAttribute('aria-pressed', greensOnly ? 'true' : 'false');
    btn.classList.toggle('is-on', greensOnly);
  }
  renderCategories();
  if (greensOnly) {
    drawerMode = { kind: 'greens' };
    renderDrawer();
    setDrawerOpen(true);
    document.getElementById('drawer-section').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } else {
    drawerMode = null;
    setDrawerOpen(false);
  }
  syncRadarBtn();
}

// 서랍은 drawerMode + currentPeriod 를 읽어서 그립니다 (기간 토글 시 같이 갱신됨)
function renderDrawer() {
  if (!drawerMode || !appData) return;
  const periodBadge = `<span class="ml-1.5 align-middle text-[10px] font-extrabold px-1.5 py-0.5 rounded bg-sky-500/20 text-sky-300 border border-sky-500/40">${currentPeriod}</span>`;
  let items = [];
  let title = '';
  if (drawerMode.kind === 'greens') {
    items = getAllItems().filter(i => i.score >= GREEN_MIN).sort((a, b) => b.score - a.score);
    title = `전 자산 '지금 사요' (${GREEN_MIN}점 이상) ${items.length}종목`;
  } else if (drawerMode.kind === 'movers') {
    const key = currentPeriod === '1D' ? 'chg1d' : 'chg1w';
    items = getAllItems().sort((a, b) => b[key] - a[key]);
    const word = currentPeriod === '1D' ? '오늘' : '이번 주';
    title = `${word} 등락률 전체 ${items.length}종목`;
  } else {
    const cat = appData.categories.find(c => c.id === drawerMode.catId);
    if (!cat) return;
    // 카테고리 서랍도 전역/그린 목록과 같은 기준(점수 내림차순)으로 정렬하고,
    // 행 라벨(크립토 '야후 기준')을 위해 카테고리 정보를 함께 싣습니다.
    items = [...cat.items]
      .sort((a, b) => b.score - a.score)
      .map(it => Object.assign({}, it, { catId: cat.id, catName: cat.name, catIcon: cat.icon }));
    title = `${cat.name} 세부 종목`;
  }
  document.getElementById('drawer-title').innerHTML = esc(title) + ' ' + periodBadge;
  const note = document.getElementById('drawer-note');
  if (note) {
    const word = currentPeriod === '1D' ? '오늘' : '이번 주';
    note.innerHTML = drawerMode.kind === 'movers'
      ? `<span class="font-bold text-slate-300">${word}(${currentPeriod}) 등락률 순위</span>(점수와 별개) · 종목을 누르면 100점 만점 채점 근거가 뜨고, 행의 날짜는 등락률을 잡은 가격의 종가입니다.`
      : `종목을 한 번 더 누르면 100점 만점 채점 근거가 뜹니다 · 등락률은 <span class="font-bold text-slate-300">${word}(${currentPeriod})</span> 기준`;
  }
  document.getElementById('drawer-list').innerHTML = drawerItemsHtml(items, drawerMode.kind === 'movers');
}

function drawerItemsHtml(items, withRank) {
  const key = currentPeriod === '1D' ? 'chg1d' : 'chg1w';
  let html = '';
  items.forEach((it, idx) => {
    const sig = getSignalInfo(it.score, it);
    const chg = Number(it[key]);
    const chgColor = chg < 0 ? 'text-sky-400' : (chg > 0 ? 'text-rose-400' : 'text-slate-400');
    const rank = withRank ? `<span class="dr-rank text-[10px] font-bold text-slate-500 mr-1">${idx + 1}.</span>` : '';
    html += `
      <button type="button" data-ticker="${escAttr(it.ticker)}" data-tone="${sig.tone}" class="w-full text-left cursor-pointer bg-slate-950/70 hover:bg-slate-800/80 border border-slate-800 rounded-xl px-3.5 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1.5 sm:gap-2 transition">
        <div class="min-w-0 sm:flex-1">
          <div class="flex flex-wrap items-center" style="gap:4px 6px">${rank}<span class="dr-ticker font-extrabold text-white text-sm">${esc(it.ticker)}</span><span class="dr-name text-xs text-slate-400">${esc(it.name)}</span>${it.trap ? '<span class="trap-chip text-[10px] font-bold text-amber-300 bg-amber-500/15 rounded-full px-1.5 py-0.5 whitespace-nowrap" title="장기 추세가 아래로 향하는 자산입니다. 과거 이 자산의 초록불은 다음 해 손실이었습니다(20년 백테스트).">⚠️ 추세 하락 · 신뢰도 낮음</span>' : ''}</div>
          <div class="dr-basis text-[10px] text-slate-500 mt-0.5">${priceBasisLabel(it)}<span class="text-slate-600"> · </span>등락 ${currentPeriod}</div>
        </div>
        <div class="flex items-center justify-between sm:justify-end gap-2 sm:gap-3 shrink-0 w-full sm:w-auto">
          <span class="dr-price text-xs text-slate-300 whitespace-nowrap">${esc(it.price)}</span>
          <span class="dr-chg text-xs font-bold ${chgColor} whitespace-nowrap">${esc(pct1(chg))}<span class="dr-period ml-1 text-[9px] font-extrabold px-1 py-0.5 rounded bg-slate-800 text-slate-400 align-middle">${currentPeriod}</span></span>
          <span class="dr-score text-sm font-extrabold ${sig.textCls} whitespace-nowrap">${esc(it.score)}점</span>
          <span class="dr-sig sig-label text-xs font-bold px-2.5 py-1 rounded-full border whitespace-nowrap ${sig.cls}">${sig.label}</span>
        </div>
      </button>
    `;
  });
  return html;
}

function closeDrawer() {
  selectedCatId = null;
  drawerMode = null;
  renderCategories();
  setDrawerOpen(false);
  syncRadarBtn();
}

const RATIO_TONE = {
  strong: { bar: 'bg-emerald-400', text: 'text-emerald-300', badge: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
  mid:    { bar: 'bg-sky-400',     text: 'text-sky-300',     badge: 'bg-sky-500/15 text-sky-300 border-sky-500/40' },
  weak:   { bar: 'bg-amber-400',   text: 'text-amber-300',   badge: 'bg-amber-500/15 text-amber-300 border-amber-500/40' },
  flat:   { bar: 'bg-slate-500',   text: 'text-slate-300',   badge: 'bg-slate-700/50 text-slate-300 border-slate-600' }
};

// 우위 강도 색 구분: 80%+ 진한 에메랄드 / 65~79 하늘색 / 55~64 호박색 / 그 미만 중립
function ratioTone(pct) {
  if (pct >= 80) return RATIO_TONE.strong;
  if (pct >= 65) return RATIO_TONE.mid;
  if (pct >= 55) return RATIO_TONE.weak;
  return RATIO_TONE.flat;
}

function renderRatios() {
  const list = document.getElementById('ratios-list');
  if (!list) return;
  if (!appData || !Array.isArray(appData.ratios) || !appData.ratios.length) {
    list.innerHTML = '<p class="text-xs text-slate-500">비교 데이터를 받지 못했습니다.</p>';
    return;
  }
  list.innerHTML = appData.ratios.map(r => {
    // pct 는 우위 퍼센트(50~100) — 문구와 막대가 같은 산식이 되도록 0~100 으로만 잘라 쓥니다
    const pct = Math.max(0, Math.min(100, num(r.pct, 50)));
    const tone = ratioTone(pct);
    const leftWins = r.winnerSide === 'left';
    // 중앙(50%)에서 우세 쪽으로 얼마나 쏠리는지: 우위 강도만큼 반쪽 트랙을 채움 (트랙 밖으로 넘지 않게)
    const fill = Math.max(4, Math.min(50, ((pct - 50) / 45) * 50)).toFixed(1);
    return `
      <div class="ratio-card spot">
        <div class="ratio-top">
          <span class="ratio-name ${leftWins ? 'is-win' : ''}">${esc(r.left)}</span>
          <span class="ratio-badge ${tone.badge}">${esc(r.winner)}</span>
          <span class="ratio-name is-right ${leftWins ? '' : 'is-win'}">${esc(r.right)}</span>
        </div>
        <div class="ratio-track">
          <div class="ratio-mid"></div>
          <div class="ratio-fill ${tone.bar}" data-fill="${fill}" style="${leftWins ? 'right:50%' : 'left:50%'};width:0%"></div>
        </div>
        <p class="ratio-desc" title="${escAttr(r.desc)}">${esc(r.desc)}</p>
      </div>
    `;
  }).join('');

  // 시소 게이지 막대를 중앙(0)에서 우세 폭으로 차오르게 — 카드마다 살짝 시차를 둡니다
  list.querySelectorAll('.ratio-fill').forEach(function (el, i) {
    el.style.transitionDelay = (i * 45) + 'ms';
    requestAnimationFrame(function () { el.style.width = el.dataset.fill + '%'; });
  });
}

/* ────────────────────────────────────────────────────────────────
   🏦 비트코인 현물 ETF 자금 흐름 (data.json · etfFlows)
   · 워크플로가 미국 거래일마다 Farside Investors 표를 읽어 최근 12거래일을 남깁니다
   · 수집이 실패한 회차는 직전 정상 스냅샷이 그대로 오고 etfFlows.stale=true 가 됩니다
     → 이때는 지어낸 값 없이 받은 값만 그리고 '직전값 유지'로 표시합니다
   ──────────────────────────────────────────────────────────────── */
const ETF_WEEKDAY = ['일', '월', '화', '수', '목', '금', '토'];

function etfFlowText(v) {
  if (v == null || v === '' || !isFinite(Number(v))) return '—';
  const n = Number(v);
  const sign = n > 0 ? '+' : (n < 0 ? '−' : '');
  const abs = Math.abs(n);
  const body = abs >= 1000
    ? abs.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
    : abs.toFixed(1);
  return sign + '$' + body + 'M';
}

function etfFlowClass(v) {
  if (v == null || v === '' || !isFinite(Number(v))) return 'is-zero';
  const n = Number(v);
  if (n > 0) return 'is-in';
  if (n < 0) return 'is-out';
  return 'is-zero';
}

// '2026-12-07' → { short: '12/07', label: '12/7 (월)' }
function etfDateParts(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
  if (!m) return { short: '—', label: '—' };
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return {
    short: Number(m[2]) + '/' + m[3],
    label: Number(m[2]) + '/' + Number(m[3]) + ' (' + (ETF_WEEKDAY[d.getDay()] || '') + ')'
  };
}

const ETF_KIND_ICON = { crypto: '🪙', us: '📈', metals: '🥇', bonds: '💵', commodities: '🛢️' };
const ETF_ASSET_STORE = 'sayo.etf.asset';
let etfAssetId = 'BTC';
let etfTabSignature = '';

function etfStoredAsset() {
  try {
    const v = window.localStorage.getItem(ETF_ASSET_STORE);
    return v ? String(v) : '';
  } catch (e) { return ''; }
}

function etfStoreAsset(id) {
  try { window.localStorage.setItem(ETF_ASSET_STORE, String(id)); } catch (e) { /* 저장 실패는 무시 */ }
}

// data.json 의 etfFlowsByAsset(자산별) → 없으면 예전 etfFlows(BTC) 하나로도 그립니다.
function etfAssetBuckets() {
  const byAsset = (appData && appData.etfFlowsByAsset) || null;
  const assets = byAsset && byAsset.assets && typeof byAsset.assets === 'object' ? byAsset.assets : null;
  if (assets && Object.keys(assets).length) {
    const order = Array.isArray(byAsset.order) && byAsset.order.length
      ? byAsset.order.filter(id => assets[id])
      : Object.keys(assets);
    return { order: order.length ? order : Object.keys(assets), assets: assets };
  }
  const legacy = appData && appData.etfFlows;
  if (legacy && Array.isArray(legacy.days) && legacy.days.length) {
    const snap = Object.assign({ id: 'BTC', nameKo: '비트코인', kind: 'crypto', unitLabel: '현물 ETF 12종 합계 · 발행사별' }, legacy);
    return { order: ['BTC'], assets: { BTC: snap } };
  }
  return { order: [], assets: {} };
}

function fmtUsdM(v) {
  const n = Number(v);
  if (!isFinite(n)) return '—';
  const abs = Math.abs(n);
  if (abs >= 1e6) return (n < 0 ? '−' : '') + '$' + (abs / 1e6).toFixed(2) + 'T';
  if (abs >= 1e3) return (n < 0 ? '−' : '') + '$' + (abs / 1e3).toFixed(1) + 'B';
  return (n < 0 ? '−' : '') + '$' + abs.toFixed(1) + 'M';
}

function renderEtfTabs(buckets) {
  const tabsEl = document.getElementById('etf-tabs');
  if (!tabsEl) return;
  const signature = buckets.order.map(id => {
    const snap = buckets.assets[id] || {};
    return id + ':' + (snap.asof || '') + (snap.stale ? 's' : '');
  }).join(',');
  if (signature !== etfTabSignature) {
    etfTabSignature = signature;
    tabsEl.innerHTML = buckets.order.map(function (id) {
      const snap = buckets.assets[id] || {};
      const asof = snap.asof ? etfDateParts(snap.asof).short : '—';
      const name = snap.nameKo || id;
      return '<button type="button" class="etf-tab" role="tab" id="etf-tab-' + escAttr(id) + '"'
        + ' data-asset="' + escAttr(id) + '" aria-selected="false" aria-controls="etf-panel"'
        + ' aria-label="' + escAttr(name + ' ETF 자금 흐름') + '" title="' + escAttr(name + ' · ' + id + ' · 기준 ' + asof) + '">'
        + '<span class="etf-tab-label">' + esc(name) + '</span>'
        + '<span class="etf-tab-ticker">' + esc(id + (asof !== '—' ? ' · ' + asof : '')) + '</span>'
        + '</button>';
    }).join('');
  }
  const buttons = tabsEl.querySelectorAll('.etf-tab');
  for (let i = 0; i < buttons.length; i++) {
    const btn = buttons[i];
    const on = btn.getAttribute('data-asset') === etfAssetId;
    btn.classList.toggle('is-active', on);
    btn.setAttribute('aria-selected', on ? 'true' : 'false');
    btn.setAttribute('tabindex', on ? '0' : '-1');
  }
}

function selectEtfAsset(id, opts) {
  if (!id) return;
  etfAssetId = String(id);
  etfStoreAsset(etfAssetId);
  renderEtfFlows(dataState === 'ready' ? 'ready' : dataState);
  const active = document.getElementById('etf-tab-' + etfAssetId);
  if (active && !(opts && opts.noScroll) && active.scrollIntoView) {
    active.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' });
  }
}

function renderEtfFlows(state) {
  const summaryEl = document.getElementById('etf-summary');
  const chartEl = document.getElementById('etf-chart');
  const chipsEl = document.getElementById('etf-chips');
  const noteEl = document.getElementById('etf-note');
  const liveEl = document.getElementById('etf-live');
  if (!summaryEl || !chartEl || !chipsEl || !noteEl || !liveEl) return;

  const buckets = etfAssetBuckets();
  if (!buckets.assets[etfAssetId]) etfAssetId = buckets.order[0] || 'BTC';
  renderEtfTabs(buckets);

  const f = buckets.assets[etfAssetId];
  const sourceName = (f && f.source) || 'Farside Investors';
  const sourceNote = '출처 ' + sourceName + ' · 단위 $M' + (f && f.unitLabel ? ' · ' + f.unitLabel : '');

  // 아직 데이터가 없거나(첫 배포 직후) data.json 자체를 받지 못한 경우
  if (!f || !Array.isArray(f.days) || !f.days.length) {
    summaryEl.innerHTML = state === 'error'
      ? '<span class="text-rose-300 font-bold">ETF 자금 흐름을 불러오지 못했습니다.</span>'
      : (state === 'ready'
        ? '<span class="text-amber-300 font-bold">ETF 자금 흐름 데이터가 아직 없습니다.</span> <span class="text-slate-400 font-normal">다음 자동 갱신 때 채워집니다.</span>'
        : '<span class="text-slate-400 font-normal">ETF 자금 흐름을 불러오는 중입니다…</span>');
    chartEl.innerHTML = '';
    chipsEl.innerHTML = '';
    noteEl.textContent = sourceNote;
    liveEl.textContent = state === 'error' ? '연결 실패' : (state === 'ready' ? '집계 대기' : '불러오는 중…');
    return;
  }

  const days = f.days.slice(-7);
  const latest = f.latest || {};
  const total = Number(latest.total);
  const dp = etfDateParts(latest.date || f.asof);
  const streak = f.streak || {};
  const toneCls = total > 0 ? 'text-emerald-400' : (total < 0 ? 'text-rose-300' : 'text-slate-300');
  const dirWord = total > 0 ? '순유입' : (total < 0 ? '순유출' : '변동 없음');

  let html = dp.label + ' 마감 <span class="' + toneCls + ' font-extrabold">' + etfFlowText(total) + '</span> ' + dirWord;
  if (Number(streak.days) >= 2 && streak.dir !== 'flat') {
    const sCls = streak.dir === 'in' ? 'is-in' : 'is-out';
    const sWord = streak.dir === 'in' ? '순유입' : '순유출';
    html += ' <span class="etf-chip ' + sCls + '" style="margin-left:4px;vertical-align:1px">' + Number(streak.days) + '일 연속 ' + sWord + '</span>';
  }

  const inDays = days.filter(d => Number(d.total) > 0).length;
  const outDays = days.filter(d => Number(d.total) < 0).length;
  const sum7 = (f.sum7 != null) ? Number(f.sum7) : null;
  const sum5 = (f.sum5 != null) ? Number(f.sum5) : null;
  const sumTxt = [];
  if (sum7 != null && isFinite(sum7)) sumTxt.push('최근 7거래일 누적 <span class="' + (sum7 > 0 ? 'text-emerald-300' : sum7 < 0 ? 'text-rose-300' : 'text-slate-300') + ' font-bold">' + etfFlowText(sum7) + '</span>');
  if (sum5 != null && isFinite(sum5)) sumTxt.push('5거래일 ' + etfFlowText(sum5));
  sumTxt.push('순유입 ' + inDays + '일 · 순유출 ' + outDays + '일');
  html += '<span class="block text-xs font-medium text-slate-400 mt-0.5">' + sumTxt.join(' · ') + '</span>';
  summaryEl.innerHTML = html;

  // 0선을 가운데 둔 상하 막대 — 칸 숫자는 화면 폭에 맞춰 소수 한 자리까지만
  const scale = Math.max.apply(null, days.map(d => Math.abs(Number(d.total) || 0)).concat([1]));
  chartEl.innerHTML = days.map(function (d, i) {
    const v = Number(d.total) || 0;
    const dd = etfDateParts(d.date);
    const valTxt = (v > 0 ? '+' : (v < 0 ? '−' : '')) + Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const h = Math.abs(v) < 0.05 ? 0 : Math.max(3, Math.min(46, (Math.abs(v) / scale) * 44));
    const bar = h ? '<div class="etf-bar ' + (v > 0 ? 'is-in' : 'is-out') + '" style="height:' + h.toFixed(1) + '%"></div>' : '';
    const aria = dd.label + ' ' + etfFlowText(v);
    return '<div class="etf-col' + (i === days.length - 1 ? ' is-latest' : '') + '" role="listitem" aria-label="' + escAttr(aria) + '" title="' + escAttr(aria) + '">'
      + '<span class="etf-col-val ' + etfFlowClass(v) + '">' + valTxt + '</span>'
      + '<div class="etf-track">' + bar + '</div>'
      + '<span class="etf-col-date">' + esc(dd.short) + '</span>'
      + '</div>';
  }).join('');

  // 칩: 크립토는 발행사별(IBIT·FBTC…) / SPDR 은 운용자산·NAV·발행주식수
  const main = latest.main || {};
  const tickers = Array.isArray(f.mainTickers) && f.mainTickers.length ? f.mainTickers : [];
  const chips = tickers.map(function (t) {
    return '<span class="etf-chip ' + etfFlowClass(main[t]) + '"><span class="etf-chip-name">' + esc(t) + '</span>' + etfFlowText(main[t]) + '</span>';
  });
  if (latest.others != null && isFinite(Number(latest.others))) {
    chips.push('<span class="etf-chip ' + etfFlowClass(latest.others) + '"><span class="etf-chip-name">그 외</span>' + etfFlowText(latest.others) + '</span>');
  }
  if (!tickers.length) {
    if (f.aum != null && isFinite(Number(f.aum))) {
      chips.push('<span class="etf-chip is-zero"><span class="etf-chip-name">운용자산</span>' + fmtUsdM(f.aum) + '</span>');
    }
    if (f.nav != null && isFinite(Number(f.nav))) {
      chips.push('<span class="etf-chip is-zero"><span class="etf-chip-name">NAV</span>$' + Number(f.nav).toFixed(2) + '</span>');
    }
    if (f.shares != null && isFinite(Number(f.shares))) {
      chips.push('<span class="etf-chip is-zero"><span class="etf-chip-name">발행주식수</span>' + (Number(f.shares) / 1e6).toFixed(1) + 'M주</span>');
    }
  }
  chipsEl.innerHTML = chips.join('');

  const notes = [sourceNote];
  if (f.partial) {
    const missing = Array.isArray(f.partialTickers) && f.partialTickers.length ? f.partialTickers.join(', ') : '일부 발행사';
    notes.push(missing + '는 아직 신고 전이라 잠정치');
  }
  if (f.splitGuard) notes.push('분할·이상치 의심일은 계산에서 제외');
  if (f.stale) notes.push('직전 정상값 유지' + (f.staleReason ? ' (' + f.staleReason + ')' : ''));
  noteEl.textContent = notes.join(' · ');

  liveEl.textContent = f.stale ? '직전값 유지' : dp.short + ' 마감';
  liveEl.title = sourceName + ' 기준 · 스냅샷 ' + (f.fetchedAt ? String(f.fetchedAt).replace('T', ' ').slice(0, 16) : '—');
}

/* ────────────────────────────────────────────────────────────────
   🧭 비트코인 MVRV Z-Score (data.json · mvrvZScore)
   · Explore21 무료 공개 API(키 불필요 · CC BY 4.0)에서 받은 값을 그대로 그립니다
   · 수집이 실패한 회차는 직전 정상 스냅샷이 그대로 오고 mvrvZScore.stale=true 가 됩니다
     → 지어낸 값 없이 받은 값만 그리고 '직전값 유지'로 표시합니다
   · 게이지 축: -1(저평가) ~ 7+ (0 = 평균 매입가, 2 = 적정 상한, 5 = 과열·극단 경계)
   ──────────────────────────────────────────────────────────────── */
const MVRV_AXIS_MIN = -1;
const MVRV_AXIS_MAX = 7;

// 값 → 구간(배지·색·초보자용 한 줄 해설). 임계값은 화면 범례와 같습니다.
function mvrvZone(v) {
  if (!isFinite(v)) {
    return {
      key: 'neutral',
      badge: '집계 대기',
      text: '값을 불러오는 중입니다…'
    };
  }
  if (v <= 0) {
    return {
      key: 'cheap',
      badge: '저평가(바닥권)',
      text: '사람들이 산 평균 가격(실현시가총액)보다 지금 시장 가격이 낮은, 역사적 저평가 구간이에요. 바닥권에서 자주 나오는 값입니다.'
    };
  }
  if (v < 2) {
    return {
      key: 'normal',
      badge: '적정',
      text: '과열 없이 적정 구간에서 움직이고 있어요. 역사적으로 이 구간에 가장 오래 머물렀습니다.'
    };
  }
  if (v < 5) {
    return {
      key: 'hot',
      badge: '과열',
      text: '과열 구간에 들어섰어요. 상승세가 강한 자리이니 분할 매도·익절을 함께 고민해 볼 만합니다.'
    };
  }
  return {
    key: 'extreme',
    badge: '극단 고평가',
    text: '역사적으로 드문 극단 고평가 구간이에요. 지난 사이클 고점 부근에서 나왔던 값입니다.'
  };
}

function renderMvrv(state) {
  const valueEl = document.getElementById('mvrv-value');
  const badgeEl = document.getElementById('mvrv-badge');
  const statusEl = document.getElementById('mvrv-status');
  const markerEl = document.getElementById('mvrv-marker');
  const gaugeEl = document.getElementById('mvrv-gauge');
  const liveEl = document.getElementById('mvrv-live');
  const priceEl = document.getElementById('mvrv-price');
  const noteEl = document.getElementById('mvrv-note');
  if (!valueEl || !badgeEl || !statusEl || !markerEl || !gaugeEl || !liveEl || !priceEl || !noteEl) return;

  const m = appData && appData.mvrvZScore;

  function paint(z) {
    valueEl.className = 'mv-value is-' + z.key;
    badgeEl.className = 'mv-badge is-' + z.key;
    statusEl.className = 'mv-status' + (z.key === 'neutral' ? '' : ' is-' + z.key);
  }

  if (!m || m.value == null || !isFinite(Number(m.value))) {
    const z = mvrvZone(NaN);
    paint(z);
    valueEl.textContent = '—';
    badgeEl.textContent = z.badge;
    markerEl.classList.add('is-off');
    priceEl.textContent = 'BTC —';
    noteEl.textContent = '';
    gaugeEl.setAttribute('aria-label', 'MVRV Z-Score 구간 게이지 — 아직 값이 없습니다');
    if (state === 'error') {
      statusEl.textContent = 'MVRV Z-Score 를 불러오지 못했습니다. 잠시 뒤 새로고침해 주세요.';
      liveEl.textContent = '연결 실패';
      liveEl.title = '';
    } else if (state === 'ready') {
      statusEl.textContent = 'MVRV Z-Score 데이터가 아직 없습니다. 다음 자동 갱신 때 채워집니다.';
      liveEl.textContent = '집계 대기';
      liveEl.title = '';
    } else {
      statusEl.textContent = '값을 불러오는 중입니다…';
      liveEl.textContent = '불러오는 중…';
      liveEl.title = '';
    }
    return;
  }

  const v = Number(m.value);
  const z = mvrvZone(v);
  paint(z);
  valueEl.textContent = v.toFixed(2);
  badgeEl.textContent = z.badge;
  statusEl.textContent = z.text;
  priceEl.textContent = (m.btcCloseUsd != null && isFinite(Number(m.btcCloseUsd)))
    ? 'BTC $' + Number(m.btcCloseUsd).toLocaleString('en-US', { maximumFractionDigits: 0 })
    : 'BTC —';

  const axisPos = (Math.min(Math.max(v, MVRV_AXIS_MIN), MVRV_AXIS_MAX) - MVRV_AXIS_MIN) / (MVRV_AXIS_MAX - MVRV_AXIS_MIN) * 100;
  markerEl.classList.remove('is-off');
  markerEl.style.left = Math.min(100, Math.max(0, axisPos)).toFixed(1) + '%';
  gaugeEl.setAttribute('aria-label', 'MVRV Z-Score 현재 ' + valueEl.textContent + ' — ' + z.badge + ' 구간');

  const dp = etfDateParts(m.date);
  liveEl.textContent = m.stale ? '직전값 유지' : dp.short + ' 기준';
  liveEl.title = 'Explore21 공개 데이터(CC BY 4.0) · 스냅샷 ' + (m.fetchedAt ? String(m.fetchedAt).replace('T', ' ').slice(0, 16) : '—');
  noteEl.textContent = m.stale
    ? ' · 직전 정상값 유지' + (m.staleReason ? ' (' + m.staleReason + ')' : '')
    : '';
}

function isModalOpen() {
  const el = document.getElementById('score-modal');
  return !!el && el.classList.contains('is-open');
}
function openModal(ticker) {
  modalTicker = ticker;
  const el = document.getElementById('score-modal');
  modalFocusBefore = document.activeElement;
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-modal', 'true');
  el.setAttribute('aria-labelledby', 'modal-name');
  el.classList.add('is-open');
  el.setAttribute('aria-hidden', 'false');
  el.scrollTop = 0;
  document.body.style.overflow = 'hidden';   // 배경 스크롤 잠금
  renderModal(ticker);
  const first = el.querySelector('button, [href], [tabindex]:not([tabindex="-1"])');
  if (first) first.focus({ preventScroll: true });
}

let modalFocusBefore = null;

// ─────────────────────────────────────────────────────────────
// #154 역량을 포개는 다각형 — 4축(200일선·고점할인·RSI·1년박스·공포심리) 다이아몬드 레이더
//   값은 각 지표의 배점 대비 비율(%), 점선 다이아몬드는 80% 기준선입니다.
//   크립토는 배점이 다른 4축(MVRV·반감기·200일선·가격 위치)을 쓰고, MVRV 가 없으면
//   3축으로 그립니다. 축은 data.json 의 item.axes 가 있으면 그것을 씁니다.
// ─────────────────────────────────────────────────────────────
const RADAR_AXES = [
  { key: 's1', max: 35, name: '200일선' },
  { key: 's2', max: 30, name: '고점할인·RSI' },
  { key: 's3', max: 20, name: '1년 박스' },
  { key: 's4', max: 15, name: '공포심리' }
];
const RADAR = { cx: 150, cy: 92, r: 64 };

// 아이템별 축 — 서버가 내려준 axes 를 먼저 쓰고, 없으면 기존 s1~s4 로 되돌아갑니다.
function radarAxesOf(it) {
  const ax = it && Array.isArray(it.axes) ? it.axes.filter(function (a) {
    return a && typeof a.name === 'string' && Number.isFinite(Number(a.max)) && Number(a.max) > 0;
  }) : null;
  if (ax && ax.length >= 3 && ax.length <= 5) return ax;
  return RADAR_AXES.map(function (a) {
    return { key: a.key, name: a.name, max: a.max, value: it ? Number(it[a.key]) : 0 };
  });
}

function radarXY(i, v, count) {
  const n = count || 4;
  const a = -Math.PI / 2 + i * (2 * Math.PI / n);
  return [RADAR.cx + Math.cos(a) * RADAR.r * v, RADAR.cy + Math.sin(a) * RADAR.r * v];
}

function radarPoints(vals) {
  return vals.map(function (v, i) {
    return radarXY(i, v, vals.length).map(function (n) { return n.toFixed(1); }).join(',');
  }).join(' ');
}

function radarTexts(vals, total, axes) {
  const n = axes.length;
  let out = '';
  axes.forEach(function (ax, i) {
    const a = -Math.PI / 2 + i * (2 * Math.PI / n);
    const p = radarXY(i, 1.16, n);
    const cos = Math.cos(a);
    const sin = Math.sin(a);
    const anchor = Math.abs(cos) < 0.3 ? 'middle' : (cos > 0 ? 'start' : 'end');
    const nameY = p[1] + (sin < -0.5 ? -2 : (sin > 0.5 ? 8 : 3));
    const valY = nameY + (sin > 0.5 ? 12 : 10);
    out += '<text x="' + p[0].toFixed(1) + '" y="' + nameY.toFixed(1) + '" text-anchor="' + anchor + '">' + esc(ax.name) + '</text>';
    out += '<text class="radar-val" x="' + p[0].toFixed(1) + '" y="' + valY.toFixed(1) + '" text-anchor="' + anchor + '">'
      + Math.round(vals[i] * 100) + '%</text>';
  });
  out += '<text class="radar-total" x="' + RADAR.cx + '" y="' + (RADAR.cy + 1) + '" text-anchor="middle">' + Math.round(total) + '</text>';
  out += '<text class="radar-total-label" x="' + RADAR.cx + '" y="' + (RADAR.cy + 14) + '" text-anchor="middle">총점</text>';
  return out;
}

// 다각형 꼭짓점을 현재 좌표에서 목표 좌표로 ease-out 보간 (#154 의 morph 방식)
function morphRadar(shape, vals, dur) {
  if (!shape) return;
  if (shape._af) { cancelAnimationFrame(shape._af); shape._af = 0; }
  const n = vals.length;
  const to = vals.map(function (v, i) { return radarXY(i, v, n); });
  const prev = (shape.getAttribute('points') || '').trim().split(/\s+/).map(function (p) {
    return p.split(',').map(Number);
  });
  const from = (prev.length === n && prev[0] && prev[0].length === 2) ? prev : vals.map(function () { return [RADAR.cx, RADAR.cy]; });
  const ms = prefersReducedMotion() ? 0 : (dur || 480);
  const t0 = performance.now();
  function tick(now) {
    let t = ms ? Math.min(1, Math.max(0, (now - t0) / ms)) : 1;
    t = 1 - Math.pow(1 - t, 3);
    shape.setAttribute('points', to.map(function (p, i) {
      return p.map(function (n2, j) { return (from[i][j] + (n2 - from[i][j]) * t).toFixed(1); }).join(',');
    }).join(' '));
    if (t < 1) shape._af = requestAnimationFrame(tick);
    else shape._af = 0;
  }
  tick(t0);
}

function drawRadar(it) {
  const svg = document.getElementById('m-radar');
  if (!svg) return;
  const axes = radarAxesOf(it);
  const vals = axes.map(function (ax) {
    const v = Number(ax.value);
    return isFinite(v) ? Math.max(0, Math.min(1, v / Number(ax.max))) : 0;
  });
  const ring = vals.map(function () { return 1; });
  let frame = '';
  [0.25, 0.5, 0.75, 1].forEach(function (v) {
    frame += '<polygon class="gridline' + (v === 1 ? ' is-outer' : '') + '" points="' + radarPoints(ring.map(function () { return v; })) + '" />';
  });
  axes.forEach(function (ax, i) {
    const p = radarXY(i, 1, axes.length);
    frame += '<line class="axis" x1="' + RADAR.cx + '" y1="' + RADAR.cy + '" x2="' + p[0].toFixed(1) + '" y2="' + p[1].toFixed(1) + '" />';
  });
  const dots = vals.map(function (v, i) {
    const p = radarXY(i, v, axes.length);
    return '<circle class="dot" cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="2.6" />';
  }).join('');
  svg.innerHTML =
    '<defs><linearGradient id="radarFill" x1="0" y1="0" x2="0" y2="1">' +
    '<stop offset="0%" stop-color="#00b3dd" stop-opacity=".38" />' +
    '<stop offset="100%" stop-color="#847dff" stop-opacity=".16" />' +
    '</linearGradient></defs>' +
    frame +
    '<polygon class="ref" points="' + radarPoints(ring.map(function () { return 0.8; })) + '" />' +
    '<polygon class="shape" id="m-radar-shape" points="' + radarPoints(ring.map(function () { return 0; })) + '" />' +
    '<g>' + dots + '</g>' +
    radarTexts(vals, it.score, axes);
  morphRadar(document.getElementById('m-radar-shape'), vals);
}

// 모달도 currentPeriod 를 반영합니다 (선택한 기간을 진하게 표시)
function renderModal(ticker) {
  const it = getAllItems().find(x => x.ticker === ticker);
  if (!it) return;
  const sig = getSignalInfo(it.score, it);
  const fmtChg = v => pct1(v);
  const dayCls = currentPeriod === '1D' ? 'text-slate-100 font-bold' : 'text-slate-500';
  const weekCls = currentPeriod === '1W' ? 'text-slate-100 font-bold' : 'text-slate-500';
  document.getElementById('modal-cat').textContent = it.catName;
  document.getElementById('modal-name').textContent = `${it.ticker} — ${it.name}`;
  document.getElementById('modal-price').innerHTML =
    `현재가: ${esc(it.price)} · <span class="${dayCls}">오늘 ${esc(fmtChg(it.chg1d))}</span> / <span class="${weekCls}">주간 ${esc(fmtChg(it.chg1w))}</span>`
    + `\n<span class="block text-slate-500">${esc(priceBasisLabel(it))} · 점수는 100점 만점 매수 매력도</span>`;
  document.getElementById('modal-score').className = `text-2xl font-extrabold ${sig.textCls}`;
  rollNumber(document.getElementById('modal-score'), it.score, { format: v => Math.round(v) + '점' });
  const modalSig = document.getElementById('modal-signal');
  modalSig.textContent = sig.label;
  modalSig.dataset.tone = sig.tone;
  modalSig.className = `text-xs font-extrabold px-3 py-1 rounded-full border ${sig.cls}`;
  document.getElementById('modal-badge-box').className = `p-3 rounded-xl border flex items-center justify-between bg-slate-950 border-slate-800`;
  document.getElementById('modal-comment').textContent = it.comment;

  // 가치함정 참고 라벨(§2) — 필터가 아니라 '신호 신뢰도 낮음' 안내입니다.
  const trapEl = document.getElementById('modal-trap');
  if (trapEl) {
    if (it.trap) {
      trapEl.classList.remove('hidden');
      const basis = it.trapBasis ? it.trapBasis + ' — ' : '';
      document.getElementById('modal-trap-basis').textContent =
        basis + '이 자산은 \'싸 보이는 것이 더 싸진\' 구간이었습니다.';
    } else {
      trapEl.classList.add('hidden');
    }
  }
  // MVRV 미수신 시 대체 산식 표시(§3.5)
  const fbEl = document.getElementById('modal-mvrv-fallback');
  if (fbEl) {
    if (it.mvrvFallback) {
      fbEl.textContent = '대체 산식 — MVRV 없이 계산';
      fbEl.classList.remove('hidden');
    } else {
      fbEl.classList.add('hidden');
    }
  }
  // SOL 은 상장 이후 한 사이클만 있어 표본이 1개입니다(참고용 표시).
  const noteEl = document.getElementById('modal-sample-note');
  if (noteEl) {
    if (it.sampleNote) {
      noteEl.textContent = it.sampleNote;
      noteEl.classList.remove('hidden');
    } else {
      noteEl.classList.add('hidden');
    }
  }

  // 채점표 — data.json 의 axes(크립토는 배점이 다름, MVRV 폴백이면 3줄)를 그대로 씁니다.
  const axes = radarAxesOf(it);
  // 크립토는 축 이름이 기존과 다릅니다(MVRV·반감기/낙폭·1년 수익률). 비크립토는 기존 문구를 유지합니다.
  const useAxesNames = !!(it.axes && it.axes[0] && String(it.axes[0].key).charAt(0) === 'a');
  const tableDefaults = ['1. 200일 장기 평균선 위치', '2. 고점 대비 할인율 & RSI', '3. 1년 박스권 위치', '4. 공포 심리 (자산군별)'];
  for (let i = 0; i < 4; i++) {
    const row = document.getElementById('m-row' + (i + 1));
    const ax = axes[i];
    if (row) row.classList.toggle('hidden', !ax);
    if (!ax) continue;
    const labelEl = document.getElementById('m-s' + (i + 1) + '-label');
    const valEl = document.getElementById('m-s' + (i + 1));
    if (labelEl) labelEl.textContent = useAxesNames ? (i + 1) + '. ' + ax.name : tableDefaults[i];
    if (valEl) valEl.textContent = ax.value + ' / ' + ax.max + '점';
  }
  const basisEl = document.getElementById('m-s4-basis');
  if (basisEl) {
    if (axes.length >= 4) {
      basisEl.textContent = it.s4Basis || '자산군에 맞는 공포 지표로 계산합니다.';
      basisEl.classList.remove('hidden');
    } else {
      basisEl.textContent = '';
      basisEl.classList.add('hidden');
    }
  }

  // #154 레이더 다각형 + 채점표 막대가 차오르기
  const radarTitle = document.getElementById('m-radar-title');
  if (radarTitle) radarTitle.textContent = '한눈에 보는 ' + axes.length + '개 지표';
  drawRadar(it);
  for (let i = 0; i < axes.length && i < 4; i++) {
    const el = document.getElementById('m-b' + (i + 1));
    if (!el) continue;
    const ratio = Number(axes[i].max) > 0 ? Number(axes[i].value) / Number(axes[i].max) : 0;
    const w = Math.max(0, Math.min(100, ratio * 100));
    el.style.transitionDelay = (i * 40) + 'ms';
    requestAnimationFrame(() => { el.style.width = w + '%'; });
  }
}

function closeModal() {
  const el = document.getElementById('score-modal');
  el.classList.remove('is-open');
  el.setAttribute('aria-hidden', 'true');
  modalTicker = null;
  document.body.style.overflow = '';
  // 모달을 연 버튼으로 초점을 돌려놓습니다 (키보드 사용자)
  if (modalFocusBefore && typeof modalFocusBefore.focus === 'function' && document.contains(modalFocusBefore)) {
    modalFocusBefore.focus({ preventScroll: true });
  }
  modalFocusBefore = null;
}

// 📊 20년 백테스트 근거 모달 — 숫자는 백테스트 결과값을 마크업에 고정해 두었습니다(JS 계산 없음)
let backtestFocusBefore = null;
function isBacktestOpen() {
  const el = document.getElementById('backtest-modal');
  return !!el && el.classList.contains('is-open');
}
function openBacktestModal() {
  const el = document.getElementById('backtest-modal');
  if (!el) return;
  backtestFocusBefore = document.activeElement;
  el.classList.add('is-open');
  el.setAttribute('aria-hidden', 'false');
  el.scrollTop = 0;
  document.body.style.overflow = 'hidden';
  const first = el.querySelector('button');
  if (first) first.focus({ preventScroll: true });
}
function closeBacktestModal() {
  const el = document.getElementById('backtest-modal');
  if (!el) return;
  el.classList.remove('is-open');
  el.setAttribute('aria-hidden', 'true');
  document.body.style.overflow = '';
  if (backtestFocusBefore && typeof backtestFocusBefore.focus === 'function' && document.contains(backtestFocusBefore)) {
    backtestFocusBefore.focus({ preventScroll: true });
  }
  backtestFocusBefore = null;
}

/* ── ☕ 크립토 후원 모달 (2027-01-02) ─────────────────────────────────
   후원 주소는 DONATE_ADDRESSES 한 곳에서만 관리하고, 주소 행은 textContent 로만
   그립니다(인라인 onclick 없음 → CSP script-src 'self' 준수, 외부 QR API 없음).
   복사는 공유 버튼과 같은 copyText() 를 쓰고, 실패하면 주소를 전체 표시해 선택해 줍니다. */
let donateFocusBefore = null;
let donateToastTimer = null;
const donateBtnTimers = {};
const DONATE_COPY_LABEL = '복사';

function donateValidAddresses() {
  return (Array.isArray(DONATE_ADDRESSES) ? DONATE_ADDRESSES : [])
    .filter(function (a) { return a && a.id && a.label && typeof a.address === 'string' && a.address.trim(); });
}

// 긴 주소(EVM 등)는 가운데를 줄여 한 줄에 잃지 않게 — 전체 주소는 복사·title·실패 시 선택에 그대로
function donateShortAddress(addr) {
  const s = String(addr || '').trim();
  if (s.length <= 20) return s;
  return s.slice(0, 10) + '…' + s.slice(-6);
}

function renderDonateList() {
  const list = document.getElementById('donate-list');
  if (!list || list.dataset.rendered === '1') return;
  const items = donateValidAddresses();
  list.textContent = '';
  items.forEach(function (a) {
    const row = document.createElement('div');
    row.className = 'donate-row';
    row.setAttribute('data-donate-id', a.id);

    const info = document.createElement('div');
    info.className = 'donate-info';
    const label = document.createElement('span');
    label.className = 'donate-label';
    label.textContent = a.label;
    const addr = document.createElement('code');
    addr.className = 'donate-addr';
    addr.id = 'donate-addr-' + a.id;
    addr.textContent = donateShortAddress(a.address);
    addr.title = a.address;
    info.appendChild(label);
    info.appendChild(addr);

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'donate-copy';
    btn.id = 'donate-copy-' + a.id;
    btn.setAttribute('data-donate-id', a.id);
    btn.setAttribute('aria-label', a.label + ' 주소 복사');
    btn.textContent = DONATE_COPY_LABEL;
    btn.addEventListener('click', onDonateCopy);

    row.appendChild(info);
    row.appendChild(btn);
    list.appendChild(row);
  });
  list.dataset.rendered = '1';
}

function showDonateToast(msg, ok) {
  const toast = document.getElementById('donate-toast');
  if (!toast) return;
  if (donateToastTimer) clearTimeout(donateToastTimer);
  toast.textContent = msg;
  toast.classList.toggle('is-fail', !ok);
  toast.classList.add('is-show');
  donateToastTimer = setTimeout(function () {
    toast.classList.remove('is-show');
    donateToastTimer = null;
  }, 2200);
}

// 복사가 막힌 환경: 주소를 전체로 펼쳐 보여 주고 텍스트를 선택해 둡니다(길게 눌러 복사 폴백)
function donateSelectFull(id) {
  const code = document.getElementById('donate-addr-' + id);
  const item = donateValidAddresses().filter(function (a) { return a.id === id; })[0];
  if (!code || !item) return;
  code.textContent = item.address;
  code.classList.add('is-full');
  try {
    const range = document.createRange();
    range.selectNodeContents(code);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  } catch (e) { /* 선택도 막힌 브라우저는 표시만 남깁니다 */ }
}

async function onDonateCopy(e) {
  const btn = e && e.currentTarget ? e.currentTarget : null;
  const id = btn ? btn.getAttribute('data-donate-id') : '';
  const item = donateValidAddresses().filter(function (a) { return a.id === id; })[0];
  if (!item) return;
  const live = document.getElementById('donate-live');
  const ok = await copyText(item.address);
  if (ok) {
    showDonateToast('✅ 주소 복사됨', true);
    if (live) live.textContent = item.label + ' 주소가 복사되었습니다. 지갑에 붙여넣어 주세요.';
    if (donateBtnTimers[id]) clearTimeout(donateBtnTimers[id]);
    btn.textContent = '✅ 복사됨';
    btn.classList.add('is-done');
    donateBtnTimers[id] = setTimeout(function () {
      btn.textContent = DONATE_COPY_LABEL;
      btn.classList.remove('is-done');
      donateBtnTimers[id] = null;
    }, 2200);
  } else {
    donateSelectFull(id);
    showDonateToast('복사 실패 — 주소를 길게 눌러 선택해 주세요', false);
    if (live) live.textContent = '복사하지 못했습니다. 표시된 주소를 길게 눌러 선택해 주세요.';
  }
}

function isDonateOpen() {
  const el = document.getElementById('donate-modal');
  return !!el && el.classList.contains('is-open');
}
function openDonateModal() {
  const el = document.getElementById('donate-modal');
  if (!el || !donateValidAddresses().length) return;
  renderDonateList();
  donateFocusBefore = document.activeElement;
  el.classList.add('is-open');
  el.setAttribute('aria-hidden', 'false');
  el.scrollTop = 0;
  document.body.style.overflow = 'hidden';   // 배경 스크롤 잠금
  const first = el.querySelector('button');
  if (first) first.focus({ preventScroll: true });
}
function closeDonateModal() {
  const el = document.getElementById('donate-modal');
  if (!el) return;
  el.classList.remove('is-open');
  el.setAttribute('aria-hidden', 'true');
  document.body.style.overflow = '';
  // 모달을 연 후원 버튼으로 초점을 돌려놓습니다 (키보드 사용자)
  if (donateFocusBefore && typeof donateFocusBefore.focus === 'function' && document.contains(donateFocusBefore)) {
    donateFocusBefore.focus({ preventScroll: true });
  }
  donateFocusBefore = null;
}

// 주소가 하나도 없으면 후원 버튼을 화면에서 감춥니다(마크업 기본값도 hidden)
function initDonateButton() {
  const btn = document.getElementById('donate-btn');
  if (!btn) return;
  btn.hidden = donateValidAddresses().length === 0;
}

// 외부 자동 업데이트 파일(data.json)을 받은 뒤에만 화면을 그립니다.
//   받기 전에는 스켈레톤만 보여 주고, 숫자는 절대 지어내지 않습니다.
const DATA_TIMEOUT_MS = 4000;          // 첫 시도는 짧게
const DATA_RETRY_TIMEOUT_MS = 6000;    // 재시도는 조금 길게 (기존 8초×2 → 4초+6초로 단축)

// 받은 data.json 을 화면이 기대는 모양으로 정리합니다.
//   종목이 깨져 있거나 score 가 없는 카테고리가 하나라도 있으면 renderAll 전체가 예외로 멈추던 문제를 막습니다.
function normalizeData(json) {
  const rawCats = Array.isArray(json && json.categories) ? json.categories : [];
  const cats = [];
  let droppedItems = 0;
  rawCats.forEach(function (c, ci) {
    if (!c || typeof c !== 'object') return;
    const rawItems = Array.isArray(c.items) ? c.items : [];
    const items = [];
    rawItems.forEach(function (it) {
      if (!it || typeof it !== 'object' || it.ticker == null) { droppedItems++; return; }
      const score = Number(it.score);
      if (!Number.isFinite(score)) { droppedItems++; return; }   // 점수 없는 종목은 'NaN점' 대신 제외
      items.push(Object.assign({}, it, {
        ticker: String(it.ticker),
        name: it.name == null ? String(it.ticker) : String(it.name),
        score: score,
        chg1d: num(it.chg1d, 0),
        chg1w: num(it.chg1w, 0)
      }));
    });
    if (!items.length) return;
    cats.push(Object.assign({}, c, {
      id: c.id == null ? 'cat-' + ci : String(c.id),
      name: c.name == null ? '이름 없는 카테고리' : String(c.name),
      icon: c.icon == null ? '' : String(c.icon),
      items: items
    }));
  });
  return Object.assign({}, json, { categories: cats, _droppedItems: droppedItems });
}

async function fetchDataOnce(timeoutMs) {
  const ctrl = new AbortController();
  const timer = setTimeout(function () { ctrl.abort(); }, timeoutMs || DATA_TIMEOUT_MS);
  try {
    const res = await fetch('./data.json', { signal: ctrl.signal, cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const json = normalizeData(await res.json());
    if (!json.categories.length) throw new Error('empty data');
    return json;
  } finally {
    clearTimeout(timer);
  }
}

// 8초 타임아웃 + 1회 재시도. 둘 다 실패하면 '다시 불러오기' 안내를 보입니다.
//   (예전에는 타임아웃이 없어 스켈레톤이 영원히 남을 수 있었습니다)
const DATA_STALE_MS = 15 * 60 * 1000;   // 탭을 되돌렸을 때 이 시간 넘게 지난 data.json 이면 다시 받습니다
let dataFetchedAt = null;               // data.json 을 마지막으로 성공해서 받은 시각
let dataReloading = false;

async function loadData() {
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      appData = await fetchDataOnce(attempt === 1 ? DATA_TIMEOUT_MS : DATA_RETRY_TIMEOUT_MS);
      dataState = 'ready';
      dataFetchedAt = Date.now();
      renderAll();
      return true;
    } catch (e) {
      if (attempt === 1) setText('update-time', '데이터 재요청 중…');
    }
  }
  renderLoadError();
  return false;
}

// 탭을 오래 열어 두었다가 돌아왔을 때: 받은 지 15분이 넘었으면 data.json 을 다시 받아
// 새 스냅샷이 올라왔는지 확인합니다. 실패하면 지금 화면·지금 스냅샷 시각을 그대로 둡니다.
async function reloadDataIfStale() {
  if (document.hidden || dataReloading || dataState !== 'ready') return;
  if (dataFetchedAt == null || Date.now() - dataFetchedAt < DATA_STALE_MS) return;
  dataReloading = true;
  try {
    const json = await fetchDataOnce();
    appData = json;
    dataFetchedAt = Date.now();
    renderAll();
    if (drawerMode) renderDrawer();
    if (modalTicker && isModalOpen()) renderModal(modalTicker);
  } catch (e) {
    /* 재로드 실패: 화면에 있던 값과 스냅샷 시각을 그대로 유지합니다 */
  } finally {
    dataReloading = false;
  }
}

function retryLoad() {
  // 이미 화면에 보고 있던 값이 있으면, 재시도 실패 시 그 화면을 유지합니다 (스켈레톤으로 돌아가지 않음)
  if (dataState === 'ready') {
    return fetchDataOnce(DATA_RETRY_TIMEOUT_MS).then(function (json) {
      appData = json;
      dataFetchedAt = Date.now();
      renderAll();
      if (drawerMode) renderDrawer();
      if (modalTicker && isModalOpen()) renderModal(modalTicker);
    }).catch(function () { /* 기존 화면·스냅샷 시각을 그대로 둡니다 */ });
  }
  renderLoading();
  return loadData();
}

// 방문자 수 카운터 (오늘 / 누적) — Supabase `record_visit` RPC (2026-12-09 countapi 의존 제거)
//  · 집계·조회를 Supabase SECURITY DEFINER 함수 한 곳에서 처리합니다(테이블 직접 접근은 RLS 로 막혀 있음).
//  · 같은 기기(브라우저)에서 하루에 한 번만 +1 되도록 localStorage에 KST 날짜를 기록하고, 이미 방문한 날은 조회만 합니다.
//  · 실패하면 저장값 → 통신 실패 시 '—' 유지(방문자 줄 숨김) 폴백은 예전과 같습니다.
const VISIT_RPC = 'https://rljiidgwvjwbxkfzhicx.supabase.co/rest/v1/rpc/record_visit';
const VISIT_ANON_KEY = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InJsamlpZGd3dmp3YnhrZnpoaWN4Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3OTY3MTUzNjIsImV4cCI6MjExMjI5MTM2Mn0.DR-iFYyvjDVU_BxxFDYaZTl4M9jfcKeTNAnXm6eIwV4'; // 공개 anon 키 (RLS 로 보호)
const VISIT_STAMP_KEY = 'sayo_visitor_date_v1';
const VISIT_CACHE_KEY = 'sayo_visitor_cache_v1';

// KST(Asia/Seoul, UTC+9) 기준 오늘 날짜 YYYYMMDD
function kstTodayString() {
  const kst = new Date(Date.now() + 9 * 60 * 60 * 1000);
  const y = kst.getUTCFullYear();
  const m = String(kst.getUTCMonth() + 1).padStart(2, '0');
  const d = String(kst.getUTCDate()).padStart(2, '0');
  return String(y) + m + d;
}

// countIt: true 면 오늘 카운트 +1, false 면 조회만. 성공 시 {today, total}, 실패·5초 초과 시 null
async function visitCount(countIt) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 5000);
  try {
    const res = await fetch(VISIT_RPC, {
      method: 'POST',
      headers: {
        apikey: VISIT_ANON_KEY,
        Authorization: 'Bearer ' + VISIT_ANON_KEY,
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({ p_count: !!countIt }),
      cache: 'no-store',
      signal: ctrl.signal
    });
    if (!res.ok) return null;
    const data = await res.json();
    const obj = Array.isArray(data) ? data[0] : data;
    if (!obj) return null;
    const today = Number(obj.today);
    const total = Number(obj.total);
    if (!Number.isFinite(today) || !Number.isFinite(total)) return null;
    return { today: today, total: total };
  } catch (e) {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

function paintVisitor(today, total) {
  const elToday = document.getElementById('visitor-today');
  const elTotal = document.getElementById('visitor-total');
  if (elToday && today != null) elToday.textContent = Number(today).toLocaleString();
  if (elTotal && total != null) elTotal.textContent = Number(total).toLocaleString();
}

function loadVisitorCache() {
  try {
    const raw = localStorage.getItem(VISIT_CACHE_KEY);
    if (!raw) return null;
    const c = JSON.parse(raw);
    return c && typeof c === 'object' ? c : null;
  } catch (e) { return null; }
}

async function updateVisitorCounter() {
  const elToday = document.getElementById('visitor-today');
  const elTotal = document.getElementById('visitor-total');
  if (!elToday || !elTotal) return;

  const todayKst = kstTodayString();
  // 1) 마지막 성공값을 먼저 칠합니다 — RPC가 느리거나 막혀도 '-'/'—'가 계속 남지 않게
  const cache = loadVisitorCache();
  if (cache) paintVisitor(cache.date === todayKst ? cache.today : null, cache.total);

  let seenDate = null;
  try { seenDate = localStorage.getItem(VISIT_STAMP_KEY); } catch (e) {}
  const isFirstVisitToday = seenDate !== todayKst;

  // 오늘 처음 여는 기기만 +1, 그 외에는 조회만 (같은 호출로 오늘·누적을 함께 받습니다)
  const result = await visitCount(isFirstVisitToday);
  const today = result ? result.today : null;
  const total = result ? result.total : null;

  // 오늘 첫 방문에서 +1에 성공했을 때만 날짜 도장을 찍는다 (실패하면 다음 새로고침에 재시도)
  if (isFirstVisitToday && result) {
    try { localStorage.setItem(VISIT_STAMP_KEY, todayKst); } catch (e) {}
  }

  paintVisitor(today, total);

  // 카운터 API 가 죽어 저장값도 없으면 '—' 를 남기지 않고 방문자 줄을 숨깁니다
  const stats = document.getElementById('visitor-stats');
  if (stats) {
    if (total === null && today === null && !cache) stats.classList.add('hidden');
    else stats.classList.remove('hidden');
  }

  // 2) 성공한 값만 저장하고, 총 네트워크 실패에서는 저장값을 그대로 유지합니다.
  if (total !== null || today !== null) {
    const prev = cache || {};
    const next = {
      total: total !== null ? total : (prev.total != null ? prev.total : null),
      today: today !== null ? today : (prev.date === todayKst && prev.today != null ? prev.today : null),
      date: today !== null ? todayKst : (prev.date || null),
      savedAt: Date.now()
    };
    try { localStorage.setItem(VISIT_CACHE_KEY, JSON.stringify(next)); } catch (e) {}
  }
}

updateVisitorCounter();

// ─────────────────────────────────────────────────────────────
// 시장 온도계: 김치 프리미엄(BTC) + 크립토 공포·탐욕 지수
//   전부 무료·키 불필요 공개 API. 실패 시 저장값 → data.json → 안내문 순서로 폴백.
// ─────────────────────────────────────────────────────────────
const MARKET_CACHE_KEY = 'sayo_market_v1';

const UPBIT_BTC = { name: 'Upbit', url: 'https://api.upbit.com/v1/ticker?markets=KRW-BTC', pick: d => parseFloat(d && d[0] && d[0].trade_price) };

// 해외 BTC/USD 무료 공개 시세 (바이낸스는 지역 차단이 잦아 마지막 순번)
const OVERSEAS_BTC = [
  { name: 'Coinbase', url: 'https://api.coinbase.com/v2/prices/BTC-USD/spot', pick: d => parseFloat(d && d.data && d.data.amount) },
  { name: 'CoinGecko', url: 'https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd', pick: d => parseFloat(d && d.bitcoin && d.bitcoin.usd) },
  { name: 'Kraken', url: 'https://api.kraken.com/0/public/Ticker?pair=XBTUSD', pick: d => parseFloat(d && d.result && d.result.XXBTZUSD && d.result.XXBTZUSD.c && d.result.XXBTZUSD.c[0]) },
  { name: 'OKX', url: 'https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT', pick: d => parseFloat(d && d.data && d.data[0] && d.data[0].last) },
  { name: 'Binance', url: 'https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT', pick: d => parseFloat(d && d.price) }
];

// 원/달러 환율 무료 공개 소스
const FX_SOURCES = [
  { name: 'open.er-api.com', url: 'https://open.er-api.com/v6/latest/USD', pick: d => parseFloat(d && d.rates && d.rates.KRW) },
  { name: 'frankfurter.dev', url: 'https://api.frankfurter.dev/v1/latest?base=USD&symbols=KRW', pick: d => parseFloat(d && d.rates && d.rates.KRW) },
  { name: 'jsdelivr', url: 'https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.json', pick: d => parseFloat(d && d.usd && d.usd.krw) }
];

const FNG_URL = 'https://api.alternative.me/fng/?limit=1';
let marketState = { kimchi: null, fng: null };
let marketRefreshedAt = null;      // 시장 온도계 fetch 가 마지막으로 '성공'한 시각 (둘 중 하나라도 받아왔을 때)
let kimchiRefreshedAt = null;      // 김프를 마지막으로 성공해서 받아온 시각
let fngRefreshedAt = null;         // 크립토 공탐을 마지막으로 성공해서 받아온 시각
let marketTried = false;
let marketTimer = null;
let marketInFlight = false;    // 겹친 회차가 늦게 도착해 새 값을 덮어쓰지 않게
let marketFailStreak = 0;      // 연속 실패 횟수 — 실패가 길어지면 5분씩 쉬며 외부 API를 두들기지 않도록
let marketLastTry = 0;

function jsonWithTimeout(url, ms) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms || 4000);
  return fetch(url, { signal: ctrl.signal, cache: 'no-store' })
    .then(res => { if (!res.ok) throw new Error('HTTP ' + res.status); return res.json(); })
    .finally(() => clearTimeout(timer));
}

async function firstOk(sources) {
  for (const s of sources) {
    try {
      const value = s.pick(await jsonWithTimeout(s.url));
      if (value && isFinite(value) && value > 0) return { value: value, name: s.name };
    } catch (e) { /* 다음 무료 소스로 넘어감 */ }
  }
  return null;
}

function loadMarketCache() {
  try {
    const raw = localStorage.getItem(MARKET_CACHE_KEY);
    if (!raw) return null;
    const c = JSON.parse(raw);
    if (!c || !c.savedAt || Date.now() - c.savedAt > 24 * 3600 * 1000) return null;
    return c;
  } catch (e) { return null; }
}

function saveMarketCache() {
  try {
    localStorage.setItem(MARKET_CACHE_KEY, JSON.stringify({ kimchi: marketState.kimchi, fng: marketState.fng, savedAt: Date.now() }));
  } catch (e) { /* 저장 불가 환경(사생활 보호 모드)에서는 그냥 생략 */ }
}

function kimchiTone(p) {
  if (p >= 2) return { badge: '김프 강함', cls: 'bg-rose-500/20 text-rose-300 border-rose-500/40', text: 'text-rose-400', marker: 'bg-rose-400' };
  if (p >= 0.2) return { badge: '김프', cls: 'bg-amber-500/20 text-amber-300 border-amber-500/40', text: 'text-amber-400', marker: 'bg-amber-400' };
  if (p > -2) return { badge: '김프 거의 없음', cls: 'bg-slate-700/50 text-slate-300 border-slate-600', text: 'text-slate-200', marker: 'bg-slate-300' };
  return { badge: '역프리미엄', cls: 'bg-sky-500/20 text-sky-300 border-sky-500/40', text: 'text-sky-400', marker: 'bg-sky-400' };
}

function fngTone(v) {
  if (v <= 24) return { label: '극단적 공포', cls: 'bg-rose-500/20 text-rose-300 border-rose-500/40', text: 'text-rose-400' };
  if (v <= 44) return { label: '공포', cls: 'bg-orange-500/20 text-orange-300 border-orange-500/40', text: 'text-orange-400' };
  if (v <= 55) return { label: '중립', cls: 'bg-slate-700/50 text-slate-300 border-slate-600', text: 'text-slate-200' };
  if (v <= 75) return { label: '탐욕', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40', text: 'text-emerald-400' };
  return { label: '극단적 탐욕', cls: 'bg-emerald-500/25 text-emerald-200 border-emerald-400/60', text: 'text-emerald-300' };
}

function fmtWon(n) { return Math.round(n).toLocaleString('ko-KR') + '원'; }
function fmtUsd(n) { return '$' + Number(n).toLocaleString('en-US', { maximumFractionDigits: 0 }); }

// ─────────────────────────────────────────────────────────────
// 시장 온도계 보조: 미장 CNN 공포·탐욕 / VIX / MOVE / 국장 변동성 / 풋·콜
//   하루 3회 GitHub Actions가 만들어 두는 data.json 값을 그립니다.
// ─────────────────────────────────────────────────────────────
const LEVEL_TONE = {
  calm:  { cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40', text: 'text-emerald-400' },
  ok:    { cls: 'bg-lime-500/20 text-lime-300 border-lime-500/40', text: 'text-lime-300' },
  mid:   { cls: 'bg-slate-700/50 text-slate-300 border-slate-600', text: 'text-slate-200' },
  warn:  { cls: 'bg-amber-500/20 text-amber-300 border-amber-500/40', text: 'text-amber-400' },
  fear:  { cls: 'bg-orange-500/20 text-orange-300 border-orange-500/40', text: 'text-orange-400' },
  panic: { cls: 'bg-rose-500/20 text-rose-300 border-rose-500/40', text: 'text-rose-400' }
};

const LEVEL_BANDS = {
  vix:  [[12, '극도의 안심', 'calm'], [16, '안정', 'calm'], [20, '보통', 'mid'], [25, '긴장', 'warn'], [30, '공포', 'fear'], [999, '극단적 공포', 'panic']],
  move: [[70, '안정', 'calm'], [90, '보통', 'mid'], [110, '긴장', 'warn'], [130, '불안', 'fear'], [999, '공포', 'panic']],
  kvol: [[12, '안정', 'calm'], [18, '보통', 'mid'], [25, '긴장', 'warn'], [999, '공포', 'panic']],
  pc:   [[0.65, '탐욕(콜 우세)', 'ok'], [0.85, '보통', 'mid'], [1.05, '공포(풋 우세)', 'fear'], [999, '극단적 공포', 'panic']]
};

function cnLevel(kind, v) {
  const bands = LEVEL_BANDS[kind] || LEVEL_BANDS.vix;
  for (const b of bands) if (v < b[0]) return { label: b[1], tone: LEVEL_TONE[b[2]] };
  const last = bands[bands.length - 1];
  return { label: last[1], tone: LEVEL_TONE[last[2]] };
}

function signedPct(n) {
  if (n == null || !isFinite(Number(n))) return '—';
  const v = Number(n);
  return (v > 0 ? '+' : '') + v.toFixed(2) + '%';
}

function fngBarColor(s) {
  if (s < 25) return 'bg-rose-500';
  if (s < 45) return 'bg-orange-400';
  if (s < 56) return 'bg-slate-400';
  if (s < 76) return 'bg-emerald-400';
  return 'bg-emerald-500';
}

function renderUsFng() {
  const m = (appData && appData.market) || {};
  const us = m.usFng;
  const valueEl = document.getElementById('us-fng-value');
  const badge = document.getElementById('us-fng-badge');
  const marker = document.getElementById('us-fng-marker');
  const live = document.getElementById('us-fng-live');
  const comps = document.getElementById('us-fng-components');
  const usMore = document.getElementById('us-fng-more');
  const usMoreSum = usMore ? usMore.querySelector('summary') : null;
  if (!valueEl) return;

  if (!us || us.value == null || !isFinite(Number(us.value))) {
    valueEl.textContent = '—';
    valueEl.className = 'text-4xl font-extrabold leading-none text-slate-400';
    badge.textContent = '집계 불가';
    badge.className = 'text-[11px] font-extrabold px-2 py-0.5 mb-1 rounded-full border border-slate-700 text-slate-400 ml-auto';
    marker.style.left = '50%';
    live.textContent = '대기 중';
    comps.innerHTML = '';
    if (usMore) usMore.hidden = true;
    return;
  }

  const v = Math.min(100, Math.max(0, Math.round(Number(us.value) * 10) / 10));
  const tone = fngTone(v);
  valueEl.className = 'text-4xl font-extrabold leading-none ' + tone.text;
  rollNumber(valueEl, v, { format: x => x.toFixed(1) });
  badge.textContent = us.labelKo || tone.label;
  badge.className = 'text-[11px] font-extrabold px-2 py-0.5 mb-1 rounded-full border ml-auto ' + tone.cls;
  marker.style.left = Math.min(99, Math.max(1, v)) + '%';
  live.textContent = us.timestamp ? '뉴욕 ' + asofLabel(String(us.timestamp).slice(0, 10), false) + ' 마감' : '자동 갱신';

  const list = us.components || [];
  if (usMoreSum) usMoreSum.textContent = '구성 지표 ' + list.length + '개';
  if (usMore) usMore.hidden = !list.length;
  comps.innerHTML = list.length
    ? list.map(c => {
        const s = Math.max(0, Math.min(100, Number(c.score)));
        const t = fngTone(s);
        return '<div class="flex items-center gap-2">'
          + '<span class="text-[11px] text-slate-400 w-[8.5rem] truncate">' + esc(c.name) + ' </span>'
          + '<div class="flex-1 bg-slate-800 h-1.5 rounded-full overflow-hidden"><div class="fill-bar h-full rounded-full ' + fngBarColor(s) + '" data-fill="' + s + '" style="width:0"></div></div>'
          + '<span class="text-[11px] font-bold ' + t.text + ' w-7 text-right">' + Math.round(s) + '</span>'
          + '</div>';
      }).join('')
    : '<p class="text-[11px] text-slate-500">구성 지표를 받지 못했습니다.</p>';
  comps.querySelectorAll('.fill-bar').forEach((el, i) => {
    el.style.transitionDelay = (80 + i * 40) + 'ms';
    requestAnimationFrame(() => { el.style.width = el.dataset.fill + '%'; });
  });
}

function renderLevelCard(key, obj, cfg) {
  const valEl = document.getElementById(key + '-value');
  const badge = document.getElementById(key + '-badge');
  const marker = document.getElementById(key + '-marker');
  const detail = document.getElementById(key + '-detail');
  const sumEl = document.getElementById(key + '-sum');
  const moreEl = document.getElementById(key + '-more');
  const live = document.getElementById(key + '-live');
  if (!valEl) return;

  const v = obj && obj.value != null ? Number(obj.value) : NaN;
  if (!isFinite(v)) {
    valEl.textContent = '—';
    valEl.className = 'text-3xl font-extrabold leading-none text-slate-400';
    badge.textContent = '집계 불가';
    badge.className = 'text-[11px] font-extrabold px-2 py-0.5 mb-0.5 rounded-full border border-slate-700 text-slate-400 ml-auto';
    marker.style.left = '50%';
    if (live) live.textContent = '데이터 없음';
    if (sumEl) sumEl.textContent = '';
    if (detail) detail.textContent = '';   // 어제 문장이 숫자 '—' 밑에 남지 않게
    if (moreEl) moreEl.hidden = true;
    return;
  }

  const lv = cfg.levelFn ? cfg.levelFn(obj, v) : cnLevel(cfg.kind, v);
  valEl.className = 'text-3xl font-extrabold leading-none ' + lv.tone.text;
  rollNumber(valEl, v, { format: x => x.toFixed(cfg.digits) });
  badge.textContent = lv.label;
  badge.className = 'text-[11px] font-extrabold px-2 py-0.5 mb-0.5 rounded-full border ml-auto ' + lv.tone.cls;
  marker.style.left = Math.min(99, Math.max(1, ((v - cfg.min) / (cfg.max - cfg.min)) * 100)) + '%';
  if (live) {
    // asof 는 '마감된 거래일의 확정 종가' 날짜입니다(미국 지수는 16:00 ET 마감 후에만 확정).
    const word = cfg.basisWord || '종가';
    live.textContent = obj.asof
      ? asofLabel(obj.asof, false) + ' ' + word + ' (' + (cfg.market || '뉴욕') + ')'
      : '자동 갱신';
    live.title = cfg.basisTitle || '일봉 종가는 해당 시장 마감(미국장 16:00 ET) 이후에만 확정값으로 표시합니다.';
  }
  // 카드에는 한 줄 요약만, 설명·산출 기준은 접이식(ⓘ)으로
  if (sumEl || detail || moreEl) {
    const raw = String(cfg.detail(obj) || '');
    const parts = raw.split('\n');
    const head = parts.shift() || '';
    const extra = String(cfg.more || '');
    if (sumEl) sumEl.innerHTML = head;
    if (detail) detail.innerHTML = parts.join('') + (extra ? '<span class="block">' + extra + '</span>' : '');
    if (moreEl) moreEl.hidden = !(detail && detail.textContent.trim());
  }
}

function renderLevelCards() {
  const m = (appData && appData.market) || {};

  renderLevelCard('vix', m.vix, {
    kind: 'vix', min: 10, max: 40, digits: 1, market: '뉴욕',
    detail: o => '전일 대비 ' + signedPct(o.chg1d),
    more: 'CBOE VIX — 시장이 앞으로 30일간 예상하는 S&amp;P500 변동성입니다. 20을 넘으면 긴장, 30을 넘으면 공포 구간으로 봅니다. 종가는 미국장 마감(16:00 ET) 뒤에 확정됩니다.'
  });

  renderLevelCard('move', m.move, {
    kind: 'move', min: 50, max: 150, digits: 1, market: '뉴욕',
    detail: o => '전일 대비 ' + signedPct(o.chg1d),
    more: 'ICE BofA MOVE — 미국 국채 옵션 가격에서 뽑은 채권시장 공포 지수입니다. 100을 넘으면 채권시장 스트레스가 큰 상태로 봅니다. 종가는 미국장 마감(16:00 ET) 뒤에 확정됩니다.'
  });

  renderLevelCard('kvol', m.kospiVol, {
    kind: 'kvol', min: 8, max: 50, digits: 1, market: '서울',
    detail: o => (o.kospi != null ? '코스피 ' + Number(o.kospi).toLocaleString('ko-KR') + ' · 전일 ' + signedPct(o.chg1d) : ''),
    more: 'VKOSPI 공식 지수는 무료 공개 API가 없어, 코스피 종가의 20거래일 실현변동성(연율)으로 계산합니다.'
  });

  const us = m.usFng || {};
  const pc = us.putCall
    ? Object.assign({ asof: us.timestamp ? String(us.timestamp).slice(0, 10) : null }, us.putCall)
    : null;
  renderLevelCard('pc', pc, {
    kind: 'pc', min: 0.4, max: 1.4, digits: 2, market: '뉴욕',
    // 풋/콜 비율은 '종가'가 아니라 CNN이 집계한 최신 값입니다.
    basisWord: 'CNN 집계', basisTitle: 'CNN이 집계한 최신 시점의 값입니다(종가가 아닙니다).',
    // 비율 자체보다 CNN이 1년 범위로 환산한 점수를 기준으로 등급을 보여 줍니다.
    levelFn: (o, raw) => (o.labelKo ? { label: o.labelKo, tone: fngTone(Number(o.score)) } : cnLevel('pc', raw)),
    detail: o => 'CNN 풋/콜 점수 ' + Number(o.score).toFixed(1) + '점',
    more: '1.00을 넘으면 하락 베팅(풋)이 우세합니다. 풋옵션 비중이 커질수록 대중이 하락을 두려워한다는 뜻으로, CNN이 1년 범위로 환산한 점수 기준입니다.'
  });
}

function renderMarket() {
  const cache = loadMarketCache();
  const dataMarket = (appData && appData.market) || {};
  const kimchi = marketState.kimchi
    || (cache && cache.kimchi)
    || (dataMarket.kimchi && dataMarket.kimchi.premium != null ? dataMarket.kimchi : null);
  const fng = marketState.fng
    || (cache && cache.fng)
    || (dataMarket.cryptoFng && dataMarket.cryptoFng.value != null ? dataMarket.cryptoFng : null);

  // 실시간 배지는 '이 브라우저가 시세를 마지막으로 성공해서 받아온 시각'입니다. (스냅샷 시각과 별개)
  const stampLive = kimchiRefreshedAt ? '김프 실시간 ' + hhmm(kimchiRefreshedAt) : '자동 갱신';
  const stampCache = cache ? '김프 저장값 ' + hhmm(cache.savedAt) : '자동 갱신';
  const stampFngLive = fngRefreshedAt ? '공탐 실시간 ' + hhmm(fngRefreshedAt) : '자동 갱신';
  const stampFngCache = cache ? '공탐 저장값 ' + hhmm(cache.savedAt) : '자동 갱신';
  const liveTitle = '이 브라우저가 김프·크립토 공탐 지수를 마지막으로 성공해서 다시 받아온 시각(KST)입니다. 위의 시세 스냅샷 시각과는 다른 값입니다.';

  // --- 김치 프리미엄 ---
  const kPct = document.getElementById('kimchi-pct');
  const kBadge = document.getElementById('kimchi-badge');
  const kMarker = document.getElementById('kimchi-marker');
  const kDetail = document.getElementById('kimchi-detail');
  const kSum = document.getElementById('kimchi-sum');
  const kMore = document.getElementById('kimchi-more');
  const kLive = document.getElementById('kimchi-live');

  if (kimchi && isFinite(Number(kimchi.premium))) {
    const p = Number(kimchi.premium);
    const tone = kimchiTone(p);
    kPct.className = 'text-3xl font-extrabold leading-none ' + tone.text;
    rollNumber(kPct, p, { format: x => (x > 0 ? '+' : '') + x.toFixed(2) + '%' });
    kBadge.textContent = tone.badge;
    kBadge.className = 'text-[11px] font-extrabold px-2 py-0.5 mb-0.5 rounded-full border ' + tone.cls;
    kMarker.className = 'absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-2.5 h-2.5 rounded-full ring-2 ring-slate-900 transition-all ' + tone.marker;
    kMarker.style.left = Math.min(98, Math.max(2, ((p + 10) / 20) * 100)) + '%';

    const meaning = p > 0.2
      ? '같은 비트코인이 국내(업비트)에서 ' + p.toFixed(1) + '% 더 비쌉니다.'
      : (p < -0.2 ? '국내가가 해외보다 ' + Math.abs(p).toFixed(1) + '% 쌉니다.' : '국내·해외 가격이 사실상 같습니다.');
    kDetail.innerHTML = '업비트 ' + fmtWon(kimchi.upbitKrw) + ' · 해외 ' + fmtUsd(kimchi.overseasUsd)
      + (kimchi.usdSource ? ' (' + kimchi.usdSource + ')' : '') + ' · 환율 ' + Number(kimchi.usdKrw).toFixed(2) + '원';
    if (kSum) kSum.textContent = meaning;
    if (kMore) kMore.hidden = false;
    kLive.textContent = kimchiRefreshedAt ? stampLive
      : (cache && cache.kimchi ? stampCache
      : (kimchi.stale
        ? '직전 값 유지' + (kimchi.asof ? ' · ' + asofLabel(kimchi.asof, false) : '')
        : '자동 갱신'));
    kLive.title = liveTitle;
    if (kimchi.stale && !kimchiRefreshedAt && !(cache && cache.kimchi)) {
      kLive.title = '소스 일부가 실패해 직전 값을 유지했습니다'
        + (kimchi.staleReason ? ' (' + kimchi.staleReason + ')' : '')
        + ' · 위의 시세 스냅샷 시각과 다를 수 있습니다.';
    }
  } else {
    kPct.textContent = '—';
    kPct.className = 'text-3xl font-extrabold leading-none text-slate-400';
    kBadge.textContent = marketTried ? '집계 불가' : '대조 중';
    kBadge.className = 'text-[11px] font-extrabold px-2 py-0.5 mb-0.5 rounded-full border border-slate-700 text-slate-400';
    kMarker.style.left = '50%';   // 어제 위치의 마커가 남지 않게 초기화
    kDetail.textContent = '';
    if (kSum) kSum.textContent = marketTried
      ? '시세를 불러오지 못했어요. 잠시 후 새로고침해 주세요.'
      : '업비트·해외 시세·환율을 대조하는 중입니다.';
    if (kMore) kMore.hidden = true;
    kLive.textContent = marketTried ? '연결 실패' : '불러오는 중…';
  }

  // --- 크립토 공포·탐욕 지수 ---
  const fValue = document.getElementById('fng-value');
  const fBadge = document.getElementById('fng-badge');
  const fMarker = document.getElementById('fng-marker');
  const fLive = document.getElementById('fng-live');

  if (fng && fng.value != null && isFinite(Number(fng.value))) {
    const v = Math.min(100, Math.max(0, Math.round(Number(fng.value))));
    const tone = fngTone(v);
    fValue.className = 'text-4xl font-extrabold leading-none ' + tone.text;
    rollNumber(fValue, v, { format: x => String(Math.round(x)) });
    fBadge.textContent = tone.label;
    fBadge.className = 'text-[11px] font-extrabold px-2 py-0.5 mb-1 rounded-full border ml-auto ' + tone.cls;
    fMarker.style.left = Math.min(99, Math.max(1, v)) + '%';
    fLive.textContent = fngRefreshedAt ? stampFngLive
      : (cache && cache.fng ? stampFngCache
      : (fng.stale
        ? '직전 값 유지' + (fng.asof ? ' · ' + asofLabel(fng.asof, false) : '')
        : '자동 갱신'));
    fLive.title = liveTitle;
    if (fng.stale && !fngRefreshedAt && !(cache && cache.fng)) {
      fLive.title = '대체 API 응답이 없어 직전 값을 유지했습니다 · 위의 시세 스냅샷 시각과 다를 수 있습니다.';
    }
  } else {
    fValue.textContent = '—';
    fValue.className = 'text-4xl font-extrabold leading-none text-slate-400';
    fBadge.textContent = marketTried ? '집계 불가' : '대조 중';
    fBadge.className = 'text-[11px] font-extrabold px-2 py-0.5 mb-1 rounded-full border border-slate-700 text-slate-400 ml-auto';
    fMarker.style.left = '50%';   // 어제 위치의 마커가 남지 않게 초기화
    fLive.textContent = marketTried ? '연결 실패' : '불러오는 중…';
  }
}

async function refreshMarket(force) {
  if (marketInFlight) return;   // 60초 폴링·탭 복귀가 겹쳐도 한 번만 돕니다
  if (!force && marketFailStreak >= 2 && Date.now() - marketLastTry < 5 * 60 * 1000) return;
  marketInFlight = true;
  marketLastTry = Date.now();
  try {
    await refreshMarketOnce();
  } finally {
    marketInFlight = false;
  }
}

async function refreshMarketOnce() {
  const [upbit, overseas, fx, fngRaw] = await Promise.all([
    firstOk([UPBIT_BTC]),
    firstOk(OVERSEAS_BTC),
    firstOk(FX_SOURCES),
    jsonWithTimeout(FNG_URL).catch(() => null)
  ]);

  let gotKimchi = false;
  let gotFng = false;

  if (upbit && overseas && fx) {
    const overseasKrw = overseas.value * fx.value;
    marketState.kimchi = {
      premium: Math.round(((upbit.value - overseasKrw) / overseasKrw) * 10000) / 100,
      upbitKrw: Math.round(upbit.value),
      overseasUsd: Math.round(overseas.value * 100) / 100,
      usdKrw: Math.round(fx.value * 100) / 100,
      usdSource: overseas.name,
      fxSource: fx.name
    };
    gotKimchi = true;
  }

  const row = fngRaw && fngRaw.data && fngRaw.data[0];
  if (row && row.value != null && isFinite(parseFloat(row.value))) {
    marketState.fng = { value: parseInt(row.value, 10), label: row.value_classification || '' };
    gotFng = true;
  }

  // '실시간' 시각은 실제로 새 값을 받아온 경우에만 갱신합니다 (실패한 fetch가 시각만 앞당기지 없게)
  if (gotKimchi) kimchiRefreshedAt = Date.now();
  if (gotFng) fngRefreshedAt = Date.now();
  if (gotKimchi || gotFng) marketRefreshedAt = Date.now();
  marketTried = true;
  if (marketState.kimchi || marketState.fng) saveMarketCache();
  marketFailStreak = (gotKimchi || gotFng) ? 0 : marketFailStreak + 1;
  renderMarket();
}

// 1분마다 자동 갱신 (탭이 다시 보일 때도 즉시 한 번)
refreshMarket(true);
marketTimer = setInterval(() => {
  if (document.hidden) return;
  refreshMarket(false);
  renderSnapshotAge();   // 탭을 열어 둔 사이에도 'N시간 전' 배지가 사실과 어긋나지 않게
}, 60000);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  refreshMarket(true);
  reloadDataIfStale();
  renderSnapshotAge();
});

// 첫 화면은 로딩 스켈레톤 → data.json 도착 후 실제 수치로 교체
renderLoading();
loadData();

// ── 위임 클릭 핸들러 ─────────────────────────────────────────────
//  종목 코드·카테고리 id 같은 데이터 문자열을 onclick 문자열로 보간하지 않고 data 속성으로 넘깁니다.
function onDelegatedClick(e) {
  const t = e.target.closest && e.target.closest('[data-ticker]');
  if (t) { openModal(t.dataset.ticker); return; }
  const c = e.target.closest && e.target.closest('[data-cat-id]');
  if (c) { openCategory(c.dataset.catId); return; }
  const r = e.target.closest && e.target.closest('[data-retry]');
  if (r) retryLoad();
}
['category-grid', 'mover-pills', 'drawer-list'].forEach(function (id) {
  const el = document.getElementById(id);
  if (el) el.addEventListener('click', onDelegatedClick);
});

// WAI-ARIA 탭: 방향키로 1D/1W 전환
const tablist = document.querySelector('.seg[role="tablist"]');
if (tablist) tablist.addEventListener('keydown', function (e) {
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
  e.preventDefault();
  setPeriod(currentPeriod === '1D' ? '1W' : '1D');
  const next = document.getElementById(currentPeriod === '1D' ? 'btn-1d' : 'btn-1w');
  if (next) next.focus();
});

// #039 알약 인디케이터 첫 위치/창 크기 변경 추적
movePeriodPill();
window.addEventListener('resize', movePeriodPill);
window.addEventListener('load', movePeriodPill);
if (document.fonts && document.fonts.ready) document.fonts.ready.then(movePeriodPill).catch(function () {});

// Esc 로 모달 닫기 + 모달 안에서 Tab 이 배경으로 빠지지 않게 (키보드 사용자)
// 점수 모달과 20년 백테스트 모달이 같은 규칙(닫기 · 초점 가둠)을 씁니다.
function trapModalTab(el, e) {
  if (e.key !== 'Tab' || !el) return;
  const focusables = Array.prototype.filter.call(
    el.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'),
    function (n) { return !n.disabled && n.getBoundingClientRect().width > 0; }
  );
  if (!focusables.length) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (!el.contains(document.activeElement)) { first.focus(); e.preventDefault(); return; }
  if (e.shiftKey && document.activeElement === first) { last.focus(); e.preventDefault(); }
  else if (!e.shiftKey && document.activeElement === last) { first.focus(); e.preventDefault(); }
}
document.addEventListener('keydown', function (e) {
  if (isBacktestOpen()) {
    if (e.key === 'Escape') { closeBacktestModal(); return; }
    trapModalTab(document.getElementById('backtest-modal'), e);
    return;
  }
  if (isDonateOpen()) {
    if (e.key === 'Escape') { closeDonateModal(); return; }
    trapModalTab(document.getElementById('donate-modal'), e);
    return;
  }
  if (!isModalOpen()) return;
  if (e.key === 'Escape') { closeModal(); return; }
  trapModalTab(document.getElementById('score-modal'), e);
});
  

/* ── 🔗 공유 버튼 (2026-12-08) ──────────────────────────────────────
   손가락으로 쓰는 모바일에서만 시스템 공유 시트(title·text·url)를 열고,
   마우스로 쓰는 PC(또는 navigator.share 가 없는 환경)에서는 링크 복사로 같은 목적을 이룹니다.
   사용자가 공유 시트를 그냥 닫은 AbortError 는 실패가 아니므로 아무 안내도 하지 않습니다. */
const SHARE_URL = 'https://sayo-radar.vercel.app/';
const SHARE_PAYLOAD = {
  title: 'SAYO (사요) — 그래서 지금 사요?',
  text: '6대 자산 바겐세일 신호등 — 지금 싼 자산이 뭔지 한눈에 보세요',
  url: SHARE_URL
};
const SHARE_LABEL = '공유';
let shareFeedbackTimer = null;

// clipboard API 가 막힌 환경(권한 거부·비보안 컨텍스트)을 위한 옛 방식 복사
function legacyCopyText(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.top = '0';
  ta.style.left = '-9999px';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  let ok = false;
  try {
    ta.select();
    ta.setSelectionRange(0, text.length);
    ok = document.execCommand('copy');
  } catch (e) {
    ok = false;
  }
  document.body.removeChild(ta);
  return ok;
}

// 공유 시트를 쓸지 판단 — 손가락(거친 포인터)·모바일 UA 에서만
// (마우스 쓰는 PC 의 Windows 공유 창은 환경에 따라 아무 일도 없이 닫히거나 실패해,
//  누르면 아무 반응이 없는 것처럼 보입니다. PC 는 링크 복사가 확실합니다.)
function prefersNativeShare() {
  if (typeof navigator.share !== 'function') return false;
  try {
    if (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) return true;
  } catch (e) { /* matchMedia 미지원 → UA 로 판단 */ }
  return /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '');
}

async function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (e) { /* 다음 방식으로 */ }
  }
  return legacyCopyText(text);
}

async function copyShareUrl() {
  return copyText(SHARE_URL);
}

/* ── 💬 매매 체크 카드 안 공유 버튼 (2026-12-08) ─────────────────────
   사용자가 남기려는 한마디(자산·선택·한 줄)를 그대로 담아 공유합니다.
   모바일은 공유 시트, PC 는 '문구+링크' 복사 — 카드 안에서 바로 끝납니다. */
function tcShareText() {
  const sel = document.getElementById('tc-asset');
  const assetText = sel && sel.value && sel.options[sel.selectedIndex]
    ? sel.options[sel.selectedIndex].text.replace(/\s+/g, ' ').trim()
    : '';
  const actionMap = { buy: '매수', hold: '관망', sell: '매도' };
  const actionText = actionMap[(typeof tcState !== 'undefined' && tcState.action) || ''] || '';
  const commentEl = document.getElementById('tc-comment');
  const comment = commentEl ? String(commentEl.value || '').trim() : '';
  const head = [assetText, actionText].filter(Boolean).join(' ');
  const body = [head, comment ? '"' + comment + '"' : ''].filter(Boolean).join(' — ');
  return body
    ? body + '\n사요레이더에서 남긴 오늘의 매매 체크'
    : '사요레이더 — 오늘의 매매 체크: 지금 내 선택을 한 줄로 남겨 보세요';
}

let tcShareTimer = null;
async function onTcShareClick() {
  const btn = document.getElementById('tc-share');
  if (!btn || btn.dataset.busy === '1') return;
  btn.dataset.busy = '1';
  const live = document.getElementById('tc-share-live');
  const url = 'https://sayo-radar.vercel.app/#community';
  const text = tcShareText();
  try {
    if (prefersNativeShare()) {
      try {
        await navigator.share({ title: 'SAYO (사요) — 오늘의 매매 체크', text: text, url: url });
        return;
      } catch (err) {
        if (err && err.name === 'AbortError') return;
      }
    }
    const ok = await copyText(text + '\n' + url);
    if (live) {
      live.textContent = ok
        ? '공유 문구를 복사했습니다. 붙여넣기로 공유하세요.'
        : '복사하지 못했습니다. 주소창의 주소를 복사해 주세요.';
    }
    if (tcShareTimer) clearTimeout(tcShareTimer);
    btn.textContent = ok ? '복사됨' : '복사 실패';
    btn.classList.toggle('is-done', ok);
    btn.classList.toggle('is-fail', !ok);
    tcShareTimer = setTimeout(function () {
      btn.textContent = '공유하기';
      btn.classList.remove('is-done');
      btn.classList.remove('is-fail');
      tcShareTimer = null;
    }, 2200);
  } finally {
    delete btn.dataset.busy;
  }
}

/* ── 📊💬🏦📰 하단 4탭바 (레이더 / 매매 체크 / 지표·ETF / 뉴스) ──────────
   · 패널을 숨기고 보이는 방식이라 각 화면 상태(서랍·폼·탭 선택)는 그대로 남습니다.
   · URL 해시(#radar · #community · #etf · #news)와 뒤로 가기가 자연스럽게 이어집니다. */
const SCREENS = [
  { id: 'radar', panel: 'panel-radar', btn: 'btab-radar' },
  { id: 'community', panel: 'panel-community', btn: 'btab-community' },
  { id: 'etf', panel: 'panel-metrics', btn: 'btab-etf' },
  { id: 'news', panel: 'panel-news', btn: 'btab-news' }
];
let activeScreen = 'radar';

function screenFromHash() {
  const raw = String((window.location.hash || '').replace(/^#/, '')).toLowerCase();
  return SCREENS.some(function (s) { return s.id === raw; }) ? raw : null;
}

function setScreen(id, opts) {
  const target = SCREENS.find(function (s) { return s.id === id; }) || SCREENS[0];
  const options = opts || {};
  activeScreen = target.id;
  SCREENS.forEach(function (sc) {
    const panel = document.getElementById(sc.panel);
    const btn = document.getElementById(sc.btn);
    const on = sc.id === target.id;
    if (panel) panel.hidden = !on;
    if (btn) {
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
      btn.setAttribute('tabindex', on ? '0' : '-1');
    }
  });
  if (!options.keepHash) {
    const next = '#' + target.id;
    if (window.location.hash !== next) {
      try {
        if (options.push) window.history.pushState(null, '', next);
        else window.history.replaceState(null, '', next);
      } catch (e) { window.location.hash = next; }
    }
  }
  if (options.scroll !== false) {
    let reduce = false;
    try { reduce = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches); } catch (e) { /* 무시 */ }
    window.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' });
  }
  if (options.closeModal !== false && modalTicker && isModalOpen()) closeModal();
  // 뉴스 탭을 처음 열었는데 아직 못 받아 왔으면 이때 한 번 더 시도합니다(가짜 기사는 없음).
  if (target.id === 'news' && !newsLoaded && !newsLoading) loadNews();
}

function bindScreenTabs() {
  const nav = document.getElementById('bottom-tabs');
  if (nav) {
    nav.addEventListener('click', function (e) {
      const btn = e.target.closest ? e.target.closest('.btab') : null;
      if (!btn) return;
      setScreen(btn.getAttribute('data-tab'), { push: true });
    });
    nav.addEventListener('keydown', function (e) {
      const keys = { ArrowLeft: -1, ArrowRight: 1 };
      if (!(e.key in keys)) return;
      const idx = SCREENS.findIndex(function (s) { return s.id === activeScreen; });
      const next = SCREENS[(idx + keys[e.key] + SCREENS.length) % SCREENS.length];
      e.preventDefault();
      setScreen(next.id, { push: true });
      const el = document.getElementById(next.btn);
      if (el) el.focus();
    });
  }
  window.addEventListener('hashchange', function () {
    const h = screenFromHash();
    if (h) setScreen(h, { keepHash: true });
  });
  window.addEventListener('popstate', function () {
    setScreen(screenFromHash() || 'radar', { keepHash: true });
  });

  // ETF 자산 탭 — 클릭/키보드로 전환
  const etfTabs = document.getElementById('etf-tabs');
  if (etfTabs) {
    etfTabs.addEventListener('click', function (e) {
      const btn = e.target.closest ? e.target.closest('.etf-tab') : null;
      if (!btn) return;
      const id = btn.getAttribute('data-asset');
      if (id && id !== etfAssetId) selectEtfAsset(id);
    });
    etfTabs.addEventListener('keydown', function (e) {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      const buttons = Array.prototype.slice.call(etfTabs.querySelectorAll('.etf-tab'));
      if (!buttons.length) return;
      let idx = buttons.findIndex(function (b) { return b.getAttribute('data-asset') === etfAssetId; });
      if (idx < 0) idx = 0;
      const step = e.key === 'ArrowRight' ? 1 : -1;
      const next = buttons[(idx + step + buttons.length) % buttons.length];
      e.preventDefault();
      selectEtfAsset(next.getAttribute('data-asset'), { noScroll: true });
      next.focus();
    });
  }

  // 첫 화면: 해시가 있으면 그 화면, 없으면 레이더 (스크롤은 건드리지 않음)
  setScreen(screenFromHash() || 'radar', { keepHash: true, scroll: false, closeModal: false });
}

/* ── 📰 자산군별 뉴스 탭 (2026-12-09) ────────────────────────────────
   news.json 은 news_fetch.py(Google News RSS, 무료·키 없음)가 만드는 파일입니다.
   · 기사 전문은 싣지 않고 제목·매체·링크·날짜·한 줄 연결(why)만 그립니다.
   · 파일이 없거나 비면 '뉴스 준비 중' 상태를 보입니다 — 더미 기사를 그리지 않습니다. */
const NEWS_META = {
  bond:      { icon: '💵', short: '채권·환율', acc: '56, 189, 248',  dataCat: 'bonds' },
  metal:     { icon: '🥈', short: '귀금속',   acc: '203, 213, 225', dataCat: 'metals' },
  reits:     { icon: '🏢', short: '리츠',     acc: '167, 139, 250', dataCat: 'reits' },
  commodity: { icon: '🛢️', short: '원자재',   acc: '251, 146, 60',  dataCat: 'commodities' },
  stock:     { icon: '📈', short: '주식',     acc: '52, 211, 153',  dataCat: 'stocks' },
  crypto:    { icon: '🪙', short: '크립토',   acc: '251, 191, 36',  dataCat: 'crypto' }
};
const NEWS_PREVIEW = 3;   // '전체' 보기에서 자산군마다 먼저 보여 주는 상위 기사 수
let newsLoaded = false;
let newsLoading = false;
let newsFilter = 'all';
let newsCats = [];
let newsOpen = {};        // 자산군별 '더 보기' 펼침 상태

// news.json 의 why 는 '정책 · …' 처럼 성격 키워드로 시작합니다 — 그 키워드만 화면에 남깁니다.
const ANGLE_WORDS = ['정책', '수급', '사건'];

function newsEl(id) { return document.getElementById(id); }
function newsMeta(id) {
  return NEWS_META[id] || { icon: '📰', short: '기타', acc: '148, 163, 184', dataCat: '' };
}

// '2026-12-02' → '12.02' (최근 기사라 연도는 메타에서 생략, 전체 날짜는 title 에)
function newsShortDate(raw) {
  const m = String(raw || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
  return m ? m[2] + '.' + m[3] : String(raw || '');
}

function newsShowEmpty(label) {
  const listEl = newsEl('news-list');
  if (listEl) { listEl.textContent = ''; listEl.classList.remove('is-single'); }
  const emptyEl = newsEl('news-empty');
  if (emptyEl) emptyEl.hidden = false;
  const upd = newsEl('news-updated');
  if (upd) upd.textContent = label || '갱신 대기';
  const bar = newsEl('news-filter');
  if (bar) bar.hidden = true;
  newsCats = [];
  newsOpen = {};
}

// 기사 한 건 — 위: 제목 / 아래: 성격 태그(있을 때만) · 매체 · 날짜 · 외 N곳
// 반복되는 [왜] 박스는 그리지 않고, 연결 문장은 성격 태그의 title(마우스 오버)로 남깁니다.
function newsCard(item) {
  const a = document.createElement('a');
  a.className = 'news-item';
  const url = String(item && item.url ? item.url : '');
  if (/^https?:\/\//i.test(url)) {
    a.href = url;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
  } else {
    a.setAttribute('aria-disabled', 'true');
  }

  const headline = String((item && item.title) || '');
  const source = String((item && item.source) || '출처 미상');
  const published = String((item && item.published) || '');
  const why = String((item && item.why) || '');

  const title = document.createElement('p');
  title.className = 'news-item-title';
  title.textContent = headline;

  const meta = document.createElement('div');
  meta.className = 'news-item-meta';

  // why 앞의 성격 키워드(정책 / 수급 / 사건)만 옅은 텍스트 태그로
  const angle = why.split(' · ')[0].trim();
  if (ANGLE_WORDS.indexOf(angle) >= 0) {
    const tag = document.createElement('span');
    tag.className = 'ni-angle';
    tag.textContent = angle;
    tag.title = why;
    meta.appendChild(tag);
  }

  const src = document.createElement('span');
  src.className = 'news-src';
  src.textContent = source;
  src.title = source;

  const date = document.createElement('time');
  date.className = 'news-date';
  if (/^\d{4}-\d{2}-\d{2}/.test(published)) date.dateTime = published;
  date.textContent = newsShortDate(published);

  meta.appendChild(src);
  meta.appendChild(date);

  const also = Number(item && item.also);
  if (isFinite(also) && also > 0) {
    const more = document.createElement('span');
    more.className = 'news-also';
    more.textContent = '외 ' + also + '곳';
    more.title = '같은 사안을 함께 다룬 다른 매체 수';
    meta.appendChild(more);
  }

  a.appendChild(title);
  a.appendChild(meta);
  a.setAttribute('aria-label', headline + ' — ' + source + ' ' + published + ' (원문 새 창)');
  return a;
}

// 자산군 섹션 — 헤더(아이콘·이름·건수·레이더 평균 점수/신호) + 기사 카드 묶음
function renderNews(data, cats) {
  const listEl = newsEl('news-list');
  if (!listEl) return;
  listEl.textContent = '';
  newsCats = cats;

  cats.forEach(function (cat) {
    const meta = newsMeta(cat.id);
    const sec = document.createElement('section');
    sec.className = 'news-cat';
    sec.dataset.nf = cat.id;
    sec.style.setProperty('--acc', meta.acc);
    sec.setAttribute('aria-labelledby', 'nc-' + cat.id);

    const head = document.createElement('header');
    head.className = 'news-cat-head';

    const ico = document.createElement('span');
    ico.className = 'nc-ico';
    ico.setAttribute('aria-hidden', 'true');
    ico.textContent = meta.icon;

    const name = document.createElement('h3');
    name.className = 'nc-name';
    name.id = 'nc-' + cat.id;
    name.textContent = cat.name || meta.short;

    const cnt = document.createElement('span');
    cnt.className = 'nc-count';
    cnt.textContent = cat.items.length + '건';

    const sig = document.createElement('span');
    sig.className = 'nc-sig';
    sig.hidden = true;
    sig.setAttribute('data-cat', meta.dataCat);

    head.appendChild(ico);
    head.appendChild(name);
    head.appendChild(cnt);
    head.appendChild(sig);

    const cards = document.createElement('div');
    cards.className = 'news-cards';
    cards.id = 'ncl-' + cat.id;
    cat.items.forEach(function (item, i) {
      const el = newsCard(item);
      // '전체' 보기에서는 상위 3건만 먼저 — 나머지는 '더 보기'로 펼칩니다
      if (i >= NEWS_PREVIEW) { el.dataset.extra = '1'; el.hidden = true; }
      cards.appendChild(el);
    });

    const rest = cat.items.length - NEWS_PREVIEW;
    if (rest > 0) {
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'news-more';
      more.setAttribute('aria-expanded', 'false');
      more.setAttribute('data-rest', String(rest));
      more.setAttribute('aria-controls', 'ncl-' + cat.id);
      more.textContent = '나머지 ' + rest + '건 더 보기';
      cards.appendChild(more);
    }

    sec.appendChild(head);
    sec.appendChild(cards);
    listEl.appendChild(sec);
  });

  // 필터 칩의 건수·표시 여부 — news.json 에 없는 자산군 칩은 숨깁니다
  const total = cats.reduce(function (s, c) { return s + c.items.length; }, 0);
  document.querySelectorAll('[data-nf-count]').forEach(function (el) {
    const id = el.getAttribute('data-nf-count');
    const cat = id === 'all' ? null : cats.find(function (c) { return c.id === id; });
    el.textContent = id === 'all' ? String(total) : (cat ? String(cat.items.length) : '');
  });
  document.querySelectorAll('.nf-chip').forEach(function (chip) {
    const id = chip.getAttribute('data-nf');
    const cat = id === 'all' ? null : cats.find(function (c) { return c.id === id; });
    const label = (chip.querySelector('.nf-label') || {}).textContent || newsMeta(id).short;
    chip.hidden = id !== 'all' && !cat;
    chip.setAttribute('aria-label', id === 'all'
      ? '전체 자산군 ' + total + '건'
      : label + ' ' + (cat ? cat.items.length : 0) + '건');
  });

  paintNewsScores();
  applyNewsFilter(newsFilter, { scroll: false });

  const bar = newsEl('news-filter');
  if (bar) bar.hidden = false;

  const upd = newsEl('news-updated');
  if (upd) upd.textContent = data && data.updatedAt ? '기준 ' + data.updatedAt : '기준 시각 없음';
  const notice = newsEl('news-notice');
  if (notice) {
    if (data && data.partial) {
      notice.hidden = false;
      notice.textContent = '일부 자산군은 새 기사를 충분히 받지 못해 직전 수집분을 보여 줍니다.';
    } else {
      notice.hidden = true;
      notice.textContent = '';
    }
  }
  const emptyEl = newsEl('news-empty');
  if (emptyEl) emptyEl.hidden = true;
}

// 뉴스의 자산군과 레이더 점수를 이어 줍니다 — 종목 점수 평균(레이더 카드와 같은 값)
function paintNewsScores() {
  const badges = document.querySelectorAll('.nc-sig');
  if (!badges.length) return;
  if (!appData || !Array.isArray(appData.categories)) return;
  badges.forEach(function (el) {
    const catId = el.getAttribute('data-cat');
    const cat = appData.categories.find(function (c) { return c.id === catId; });
    if (!cat || !cat.items.length) { el.hidden = true; return; }
    const avg = Math.round(cat.items.reduce(function (s, i) { return s + Number(i.score || 0); }, 0) / cat.items.length);
    const sig = getSignalInfo(avg, { catId: catId });
    el.textContent = '평균 ' + avg + '점 · ' + sig.label;
    el.className = 'nc-sig ' + (avg >= GREEN_MIN ? 'is-strong' : (avg >= 40 ? 'is-mid' : 'is-weak'));
    el.title = cat.name + ' 종목 점수 평균 ' + avg + '점 — 레이더 카드와 같은 값';
    el.hidden = false;
  });
}

function newsScrollTo(el) {
  if (!el) return;
  const hdr = document.querySelector('header');
  const bar = newsEl('news-filter');
  const hdrH = hdr ? hdr.getBoundingClientRect().height : 0;
  const barH = bar && !bar.hidden ? bar.getBoundingClientRect().height : 0;
  const offset = hdrH + barH + 8;
  const top = el.getBoundingClientRect().top;
  // 이미 헤더·필터 바 아래로 충분히 보이면 그대로 둡니다(필터를 눌러도 화면이 튀지 않게)
  if (top >= offset && top <= window.innerHeight - 160) return;
  const y = Math.max(0, Math.round(top + window.pageYOffset - offset));
  if (Math.abs(window.pageYOffset - y) < 4) return;
  let reduce = false;
  try { reduce = prefersReducedMotion(); } catch (e) { reduce = false; }
  window.scrollTo({ top: y, behavior: reduce ? 'auto' : 'smooth' });
}

// 필터 적용 — '전체'는 모든 섹션, 자산군을 고르면 그 섹션만 남기고 그 위치로 이동
function applyNewsFilter(id, opts) {
  const options = opts || {};
  newsFilter = id || 'all';
  const listEl = newsEl('news-list');
  const secs = listEl ? Array.prototype.slice.call(listEl.querySelectorAll('.news-cat')) : [];
  let visible = 0;
  secs.forEach(function (sec) {
    const on = newsFilter === 'all' || sec.dataset.nf === newsFilter;
    sec.hidden = !on;
    if (on) visible += 1;
  });
  if (listEl) listEl.classList.toggle('is-single', visible === 1);

  document.querySelectorAll('.nf-chip').forEach(function (chip) {
    const on = chip.getAttribute('data-nf') === newsFilter;
    chip.classList.toggle('is-active', on);
    chip.setAttribute('aria-pressed', on ? 'true' : 'false');
  });

  const status = newsEl('news-filter-status');
  if (status) {
    const cat = newsCats.find(function (c) { return c.id === newsFilter; });
    const total = newsCats.reduce(function (s, c) { return s + c.items.length; }, 0);
    status.textContent = newsFilter === 'all'
      ? '전체 자산군 ' + total + '건을 보는 중'
      : newsMeta(newsFilter).short + ' ' + (cat ? cat.items.length : 0) + '건만 보는 중';
  }

  applyNewsPreview();

  if (options.scroll !== false && secs.length) {
    const target = newsFilter === 'all'
      ? listEl
      : secs.find(function (s) { return s.dataset.nf === newsFilter; });
    newsScrollTo(target);
  }
}

// '전체' 보기 = 자산군마다 상위 3건 + '나머지 N건 더 보기', 자산군을 고르면 그 자산군 5건 전부
function applyNewsPreview() {
  const listEl = newsEl('news-list');
  if (!listEl) return;
  const allMode = newsFilter === 'all';
  Array.prototype.forEach.call(listEl.querySelectorAll('.news-cat'), function (sec) {
    const open = !!newsOpen[sec.dataset.nf];
    Array.prototype.forEach.call(sec.querySelectorAll('.news-item'), function (item) {
      item.hidden = !!(item.dataset.extra === '1' && allMode && !open);
    });
    const more = sec.querySelector('.news-more');
    if (!more) return;
    more.hidden = !allMode;
    if (!allMode) {
      more.setAttribute('aria-expanded', 'true');
      return;
    }
    more.setAttribute('aria-expanded', open ? 'true' : 'false');
    const rest = Number(more.getAttribute('data-rest')) || 0;
    more.textContent = open ? '접기' : '나머지 ' + rest + '건 더 보기';
  });
}

function bindNewsPreview() {
  const listEl = newsEl('news-list');
  if (!listEl) return;
  listEl.addEventListener('click', function (e) {
    const btn = e.target.closest ? e.target.closest('.news-more') : null;
    if (!btn) return;
    const sec = btn.closest('.news-cat');
    if (!sec) return;
    const id = sec.dataset.nf;
    newsOpen[id] = !newsOpen[id];
    applyNewsPreview();
    if (!newsOpen[id]) newsScrollTo(sec);
  });
}

function bindNewsFilter() {
  const bar = newsEl('news-filter');
  if (!bar) return;
  bar.addEventListener('click', function (e) {
    const chip = e.target.closest ? e.target.closest('.nf-chip') : null;
    if (!chip || chip.hidden) return;
    applyNewsFilter(chip.getAttribute('data-nf'));
  });
}

// Sticky 필터 바가 사이트 헤더 바로 아래에 붙도록 헤더 실제 높이를 CSS 변수로 넘깁니다
function syncHeaderHeight() {
  const hdr = document.querySelector('header');
  if (!hdr) return;
  const h = Math.round(hdr.getBoundingClientRect().height);
  if (h > 0) document.documentElement.style.setProperty('--hdr-h', h + 'px');
}

async function loadNews() {
  if (newsLoading) return;
  newsLoading = true;
  const loadingEl = newsEl('news-loading');
  try {
    const res = await fetch('./news.json', { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    const cats = (data && Array.isArray(data.categories) ? data.categories : [])
      .filter(function (c) { return c && Array.isArray(c.items) && c.items.length; });
    if (!cats.length) {
      newsShowEmpty();
    } else {
      renderNews(data, cats);
      newsLoaded = true;
    }
  } catch (e) {
    // 이미 그려 둔 목록이 있으면 그대로 두고, 없을 때만 준비 중 상태를 보입니다.
    if (!newsLoaded) newsShowEmpty();
  } finally {
    newsLoading = false;
    if (loadingEl) loadingEl.hidden = true;
  }
}

function showShareFeedback(ok) {
  const btn = document.getElementById('share-btn');
  const live = document.getElementById('share-live');
  const msg = ok
    ? '링크가 복사되었습니다. 붙여넣기로 공유하세요.'
    : '링크를 복사하지 못했습니다. 주소창의 주소를 복사해 주세요.';
  if (live) live.textContent = msg;
  if (!btn) return;
  if (shareFeedbackTimer) clearTimeout(shareFeedbackTimer);
  btn.textContent = ok ? '링크 복사됨' : '복사 실패';
  btn.classList.toggle('is-done', ok);
  btn.classList.toggle('is-fail', !ok);
  btn.title = msg;
  shareFeedbackTimer = setTimeout(function () {
    btn.textContent = SHARE_LABEL;
    btn.classList.remove('is-done');
    btn.classList.remove('is-fail');
    btn.title = '사요레이더 링크를 공유합니다 (모바일: 공유 시트 · PC: 링크 복사)';
    shareFeedbackTimer = null;
  }, 2200);
}

async function onShareClick() {
  const btn = document.getElementById('share-btn');
  if (btn && btn.dataset.busy === '1') return;   // 공유 시트가 떠 있는 동안 중복 호출 방지
  if (btn) btn.dataset.busy = '1';
  try {
    if (prefersNativeShare()) {
      try {
        await navigator.share(SHARE_PAYLOAD);
        return;                                   // 공유 시트로 넘겼습니다 — 별도 안내 없음
      } catch (err) {
        if (err && err.name === 'AbortError') return;  // 사용자가 닫음 — 조용히 무시
        // NotAllowedError·TypeError 등은 복사로 대체합니다
      }
    }
    const ok = await copyShareUrl();
    showShareFeedback(ok);
  } finally {
    if (btn) delete btn.dataset.busy;
  }
}

/* ── 정적 버튼 연결 (2026-12-02) ─────────────────────────────────────
   CSP 를 `script-src 'self'` 로 좁히기 위해 인라인 onclick 7곳을 옮겼습니다.
   버튼은 모두 정적 마크업이라 스크립트가 실행될 때(DOM 준비 후) 그대로 붙으면 됩니다. */
function bindStaticHandlers() {
  function on(id, fn) {
    const el = document.getElementById(id);
    if (el) el.addEventListener('click', fn);
  }
  on('filter-btn', function () { filterGreenOnly(); });
  on('share-btn', onShareClick);
  on('tc-share', onTcShareClick);
  bindScreenTabs();
  bindNewsFilter();          // 📰 자산군 필터 칩 (전체 · 6대 자산군)
  bindNewsPreview();         // 📰 자산군별 '나머지 N건 더 보기'
  syncHeaderHeight();        // Sticky 필터 바가 붙을 헤더 높이
  window.addEventListener('resize', syncHeaderHeight);
  try { new ResizeObserver(syncHeaderHeight).observe(document.querySelector('header')); } catch (e) { /* 구형 브라우저 */ }
  // 📰 뉴스 탭은 처음 열 때 news.json 을 받습니다(setScreen 안에서 loadNews 호출).
  //   첫 화면(레이더)에서는 뉴스 30건을 미리 만들지 않아 초기 렌더가 가볍습니다.
  etfAssetId = etfStoredAsset() || etfAssetId;
  on('movers-btn', function () { openMoversDrawer(); });
  on('btn-1d', function () { setPeriod('1D'); });
  on('btn-1w', function () { setPeriod('1W'); });
  on('drawer-close', function () { closeDrawer(); });
  on('score-modal-close', function () { closeModal(); });
  on('backtest-btn', openBacktestModal);
  on('backtest-modal-close', closeBacktestModal);
  // ☕ 크립토 후원 버튼 · 모달 (2027-01-02) — 주소가 없으면 버튼을 감춥니다
  initDonateButton();
  on('donate-btn', openDonateModal);
  on('donate-modal-close', closeDonateModal);
  const donate = document.getElementById('donate-modal');
  if (donate) {
    donate.addEventListener('click', function (e) {
      if (e.target === donate) closeDonateModal();
    });
  }
  const modal = document.getElementById('score-modal');
  if (modal) {
    modal.addEventListener('click', function (e) {
      if (e.target === modal) closeModal();
    });
  }
  const backtest = document.getElementById('backtest-modal');
  if (backtest) {
    backtest.addEventListener('click', function (e) {
      if (e.target === backtest) closeBacktestModal();
    });
  }
}
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', bindStaticHandlers);
} else {
  bindStaticHandlers();
}

/* ── 💬 오늘의 매매 체크 & 한마디 (2026-12-08) ──────────────────────────
   Supabase 무료 프로젝트(sayo-community · Northeast Asia Seoul)의 PostgREST 를
   순수 fetch 로 호출합니다 — CDN 스크립트 없이 동작해 CSP `script-src 'self'` 를 지킵니다.
   · anon 키는 공개용입니다. RLS 로 SELECT·INSERT 만 열려 있고 UPDATE·DELETE 는 서버가 막습니다.
   · 이 블록에서 난 어떤 오류도 이 섹션 안에서만 보이고, 나머지 대시보드는 건드리지 않습니다. */
const TC_ENDPOINT = 'https://rljiidgwvjwbxkfzhicx.supabase.co/rest/v1/trade_checks';
const TC_ANON_KEY = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InJsamlpZGd3dmp3YnhrZnpoaWN4Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3OTY3MTUzNjIsImV4cCI6MjExMjI5MTM2Mn0.DR-iFYyvjDVU_BxxFDYaZTl4M9jfcKeTNAnXm6eIwV4';
const TC_NICK_STORE = 'sayo.tc.nickname';        // 다음 방문에 자동 채움 (이 기기에만 저장)
const TC_COOLDOWN_STORE = 'sayo.tc.cooldown';    // 연속 도배 방지용 마지막 등록 시각
const TC_COOLDOWN_MS = 30000;
const TC_POLL_MS = 45000;                        // 보이는 탭에서만 45초마다 새 글 확인
const TC_TIMEOUT_MS = 8000;
const TC_LIMIT = 60;
const TC_URL_RE = /(https?:\/\/|www\.|t\.me\/|bit\.ly|\.com|\.kr|\.net|\.io)/i;
const TC_ACTION_LABEL = { buy: '매수', hold: '관망', sell: '매도' };
const TC_ACTION_EMOJI = { buy: '', hold: '', sell: '' };
const TC_HINT_READY = '등록할 준비 완료 — 누르면 바로 올라가요';

const tcState = { rows: [], status: 'idle', action: null, busy: false, hintLocked: false, pollId: null };

function tcEl(id) { return document.getElementById(id); }

function tcReadStore(key) {
  try { return window.localStorage.getItem(key); } catch (e) { return null; }
}
function tcWriteStore(key, value) {
  try { window.localStorage.setItem(key, value); } catch (e) { /* 저장이 막힌 브라우저는 그냥 넘어감 */ }
}

/* KST(UTC+9) 오늘 00:00 을 UTC ISO 문자열로 — 오늘의 집계 기준 */
function tcTodayStartIso() {
  const now = Date.now();
  const kst = new Date(now + 9 * 3600 * 1000);
  const midnightKst = Date.UTC(kst.getUTCFullYear(), kst.getUTCMonth(), kst.getUTCDate());
  return new Date(midnightKst - 9 * 3600 * 1000).toISOString();
}

/* 사람이 읽는 상대 시각 — 방금 전 / N분 전 / N시간 전 / 어제 / M월 D일 */
function tcAgoText(iso) {
  const ts = Date.parse(iso);
  if (!ts) return '';
  const diff = Math.max(0, Date.now() - ts);
  if (diff < 60000) return '방금 전';
  if (diff < 3600000) return Math.floor(diff / 60000) + '분 전';
  const nowK = new Date(Date.now() + 9 * 3600 * 1000);
  const thenK = new Date(ts + 9 * 3600 * 1000);
  const dayDiff = Math.floor(Date.UTC(nowK.getUTCFullYear(), nowK.getUTCMonth(), nowK.getUTCDate()) / 86400000)
    - Math.floor(Date.UTC(thenK.getUTCFullYear(), thenK.getUTCMonth(), thenK.getUTCDate()) / 86400000);
  if (dayDiff === 0) return Math.floor(diff / 3600000) + '시간 전';
  if (dayDiff === 1) return '어제';
  return (thenK.getUTCMonth() + 1) + '월 ' + thenK.getUTCDate() + '일';
}

function tcCooldownLeft() {
  const until = Number(tcReadStore(TC_COOLDOWN_STORE) || 0);
  return Math.max(0, until - Date.now());
}

function tcSetLive(text, tone) {
  const el = tcEl('tc-live');
  if (!el) return;
  el.textContent = text;
  el.classList.toggle('is-ok', tone === 'ok');
  el.classList.toggle('is-err', tone === 'err');
}

function tcSetHint(text, tone) {
  const el = tcEl('tc-hint');
  if (!el) return;
  el.textContent = text;
  el.classList.toggle('is-bad', tone === 'bad');
  el.classList.toggle('is-ok', tone === 'ok');
}

/* 입력 상태에 맞는 기본 안내 — 미선택 이유를 버튼 옆에서 바로 알려 줍니다 */
function tcHintDefault() {
  if (tcState.hintLocked) return;
  const asset = tcEl('tc-asset') ? tcEl('tc-asset').value : '';
  const action = tcState.action;
  const left = tcCooldownLeft();
  if (left > 0) { tcSetHint('조금 전에 등록했어요 · ' + Math.ceil(left / 1000) + '초 뒤에 다시 할 수 있어요', ''); return; }
  if (!asset && !action) tcSetHint('자산과 매수·관망·매도를 고르면 등록할 수 있어요', '');
  else if (!asset) tcSetHint('자산을 먼저 고르면 등록할 수 있어요', '');
  else if (!action) tcSetHint('매수·관망·매도 중 오늘의 선택을 골라 주세요', '');
  else tcSetHint(TC_HINT_READY, '');
}

function tcSyncSubmit() {
  const btn = tcEl('tc-submit');
  if (!btn) return;
  const asset = tcEl('tc-asset') ? tcEl('tc-asset').value : '';
  const commentEl = tcEl('tc-comment');
  const hasUrl = !!(commentEl && TC_URL_RE.test(commentEl.value));
  const left = tcCooldownLeft();
  const ready = !!(asset && tcState.action) && !hasUrl;
  btn.disabled = tcState.busy || left > 0 || !ready;
  btn.textContent = tcState.busy ? '등록 중…' : (left > 0 ? Math.ceil(left / 1000) + '초 뒤 등록' : '체크 등록');
}

function tcUpdateTimes() {
  const list = document.querySelectorAll('#tc-feed .tc-time[data-ts]');
  for (let i = 0; i < list.length; i++) {
    const el = list[i];
    el.textContent = tcAgoText(el.getAttribute('data-ts'));
  }
}

/* 오늘의 집계 — 오늘(KST) 글의 인원·비율 */
function tcRenderSummary() {
  const start = Date.parse(tcTodayStartIso());
  const today = tcState.rows.filter(function (r) { return Date.parse(r.created_at) >= start; });
  const total = today.length;
  let buy = 0, hold = 0, sell = 0;
  const nickSet = {};
  today.forEach(function (r) {
    nickSet[String(r.nickname || '').trim().toLowerCase()] = 1;
    if (r.action === 'buy') buy++;
    else if (r.action === 'hold') hold++;
    else if (r.action === 'sell') sell++;
  });
  const people = Object.keys(nickSet).length;

  const countEl = tcEl('tc-summary-count');
  const noteEl = tcEl('tc-summary-note');
  if (countEl) {
    if (total === 0) countEl.textContent = '아직 오늘의 체크가 없어요';
    else countEl.innerHTML = '오늘 <b>' + people + '</b>명 참여 · <b>' + total + '</b>건';
  }
  if (noteEl) noteEl.textContent = total === 0 ? '첫 번째로 남겨 보세요' : 'KST 오늘 기준';

  const pct = function (n) { return total ? Math.round((n / total) * 100) : 0; };
  const pBuy = pct(buy), pHold = pct(hold), pSell = total ? 100 - pBuy - pHold : 0;   // 합이 100%가 되도록 마지막을 보정
  const barBuy = tcEl('tc-bar-buy'), barHold = tcEl('tc-bar-hold'), barSell = tcEl('tc-bar-sell');
  if (barBuy) barBuy.style.width = (total ? pBuy : 0) + '%';
  if (barHold) barHold.style.width = (total ? pHold : 0) + '%';
  if (barSell) barSell.style.width = (total ? Math.max(0, pSell) : 0) + '%';
  const pb = tcEl('tc-pct-buy'), ph = tcEl('tc-pct-hold'), ps = tcEl('tc-pct-sell');
  if (pb) pb.textContent = total ? pBuy + '%' : '—';
  if (ph) ph.textContent = total ? pHold + '%' : '—';
  if (ps) ps.textContent = total ? Math.max(0, pSell) + '%' : '—';
}

/* 피드 — 모든 값은 textContent 로만 넣습니다(사용자 입력 XSS 차단) */
function tcRenderFeed() {
  const list = tcEl('tc-feed');
  const empty = tcEl('tc-empty');
  if (!list) return;
  list.textContent = '';
  const rows = tcState.rows.slice(0, TC_LIMIT);
  if (!rows.length) {
    if (empty) empty.hidden = false;
    tcState.shownIds = {};
    return;
  }
  if (empty) empty.hidden = true;
  const seen = tcState.shownIds || {};
  const nextSeen = {};
  const frag = document.createDocumentFragment();
  rows.forEach(function (r) {
    const li = document.createElement('li');
    nextSeen[r.id] = 1;
    li.className = 'tc-item' + (seen[r.id] ? ' is-still' : '');   // 45초 자동 갱신에 이미 보던 글이 다시 떠오르지 않게

    const top = document.createElement('div');
    top.className = 'tc-item-top';

    const nick = document.createElement('span');
    nick.className = 'tc-nick';
    nick.textContent = r.nickname || '익명';
    nick.title = r.nickname || '익명';

    const badge = document.createElement('span');
    const action = r.action === 'buy' || r.action === 'sell' ? r.action : 'hold';
    badge.className = 'tc-badge is-' + action;
    badge.textContent = (TC_ACTION_EMOJI[action] ? TC_ACTION_EMOJI[action] + ' ' : '') + (r.asset || '—') + ' ' + TC_ACTION_LABEL[action];

    const time = document.createElement('time');
    time.className = 'tc-time';
    time.setAttribute('data-ts', r.created_at || '');
    time.setAttribute('datetime', r.created_at || '');
    time.textContent = tcAgoText(r.created_at);

    top.appendChild(nick);
    top.appendChild(badge);
    top.appendChild(time);
    li.appendChild(top);

    if (r.comment && String(r.comment).trim()) {
      const msg = document.createElement('p');
      msg.className = 'tc-msg';
      msg.textContent = String(r.comment).trim();
      li.appendChild(msg);
    }
    frag.appendChild(li);
  });
  list.appendChild(frag);
  tcState.shownIds = nextSeen;
}

function tcRenderAll() {
  try { tcRenderSummary(); } catch (e) { /* 집계 실패가 피드까지 막지 않게 */ }
  try { tcRenderFeed(); } catch (e) { /* 피드 실패가 대시보드까지 막지 않게 */ }
  tcSyncSubmit();
}

function tcRenderSkeleton() {
  const list = tcEl('tc-feed');
  const empty = tcEl('tc-empty');
  if (!list) return;
  if (empty) empty.hidden = true;
  list.textContent = '';
  for (let i = 0; i < 3; i++) {
    const li = document.createElement('li');
    li.className = 'tc-skel';
    li.setAttribute('aria-hidden', 'true');
    list.appendChild(li);
  }
}

function tcNotifyError(message) {
  tcSetLive('연결이 지연돼요', 'err');
  tcState.hintLocked = true;
  tcSetHint(message, 'bad');
}

async function tcLoad(options) {
  const opts = options || {};
  const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = ctrl ? setTimeout(function () { ctrl.abort(); }, TC_TIMEOUT_MS) : null;
  try {
    const res = await fetch(
      TC_ENDPOINT + '?select=id,nickname,asset,action,comment,created_at&order=created_at.desc&limit=' + TC_LIMIT,
      {
        headers: { apikey: TC_ANON_KEY, Authorization: 'Bearer ' + TC_ANON_KEY },
        cache: 'no-store',
        signal: ctrl ? ctrl.signal : undefined
      }
    );
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const rows = await res.json();
    tcState.rows = Array.isArray(rows) ? rows : [];
    tcState.status = 'ok';
    tcRenderAll();
    tcSetLive(tcState.rows.length ? '실시간 · ' + tcState.rows.length + '건' : '실시간 연결됨', 'ok');
    if (tcState.hintLocked && !opts.keepHint) {
      tcState.hintLocked = false;
      tcHintDefault();
    }
    return true;
  } catch (e) {
    tcState.status = 'error';
    if (!tcState.rows.length) {
      const list = tcEl('tc-feed');
      if (list) list.textContent = '';
      const empty = tcEl('tc-empty');
      if (empty) empty.hidden = false;
      const countEl = tcEl('tc-summary-count');
      if (countEl) countEl.textContent = '오늘의 체크를 불러오지 못했어요';
      const noteEl = tcEl('tc-summary-note');
      if (noteEl) noteEl.textContent = '잠시 뒤 새로고침해 주세요';
    }
    tcSetLive('연결 안 됨', 'err');
    return false;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

function tcValidate(nickname, asset, action, comment) {
  if (!nickname) return { field: 'tc-nickname', message: '닉네임을 1~12자로 적어 주세요' };
  if (nickname.length > 12) return { field: 'tc-nickname', message: '닉네임은 12자까지 쓸 수 있어요' };
  if (!asset) return { field: 'tc-asset', message: '자산을 골라 주세요' };
  if (!action) return { field: null, message: '매수·관망·매도 중 하나를 골라 주세요' };
  if (comment.length > 60) return { field: 'tc-comment', message: '한마디는 60자까지 쓸 수 있어요' };
  if (TC_URL_RE.test(comment)) return { field: 'tc-comment', message: '링크(주소)는 올릴 수 없어요 — 종목 이름이나 짧은 의견만 적어 주세요' };
  return null;
}

function tcMarkBad(fieldId) {
  const el = fieldId ? tcEl(fieldId) : null;
  if (!el) return;
  el.classList.add('is-bad');
  setTimeout(function () { el.classList.remove('is-bad'); }, 2200);
}

async function tcSubmit(ev) {
  if (ev) ev.preventDefault();
  if (tcState.busy) return;
  const nickInput = tcEl('tc-nickname');
  const assetSel = tcEl('tc-asset');
  const commentInput = tcEl('tc-comment');
  if (!nickInput || !assetSel || !commentInput) return;

  const nickname = nickInput.value.trim().replace(/\s+/g, ' ');
  const asset = assetSel.value;
  const action = tcState.action;
  const comment = commentInput.value.trim();

  if (tcCooldownLeft() > 0) {
    tcState.hintLocked = true;
    tcSetHint('조금 전에 등록했어요 · ' + Math.ceil(tcCooldownLeft() / 1000) + '초 뒤에 다시 할 수 있어요', 'bad');
    return;
  }
  const bad = tcValidate(nickname, asset, action, comment);
  if (bad) {
    tcState.hintLocked = true;
    tcSetHint(bad.message, 'bad');
    tcMarkBad(bad.field);
    if (bad.field) { const f = tcEl(bad.field); if (f && f.focus) f.focus({ preventScroll: false }); }
    return;
  }

  tcState.busy = true;
  tcState.hintLocked = true;
  tcSyncSubmit();
  tcSetHint('등록하는 중…', '');

  const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = ctrl ? setTimeout(function () { ctrl.abort(); }, TC_TIMEOUT_MS) : null;
  try {
    const res = await fetch(TC_ENDPOINT, {
      method: 'POST',
      headers: {
        apikey: TC_ANON_KEY,
        Authorization: 'Bearer ' + TC_ANON_KEY,
        'Content-Type': 'application/json',
        Prefer: 'return=representation'
      },
      body: JSON.stringify({ nickname: nickname, asset: asset, action: action, comment: comment }),
      signal: ctrl ? ctrl.signal : undefined
    });
    if (!res.ok) {
      let detail = '';
      try { const body = await res.json(); detail = (body && (body.message || body.hint)) || ''; } catch (e) { /* 본문 없음 */ }
      throw new Error(detail || ('HTTP ' + res.status));
    }
    const saved = await res.json();
    const row = Array.isArray(saved) ? saved[0] : saved;
    if (row) tcState.rows = [row].concat(tcState.rows).slice(0, TC_LIMIT);
    tcWriteStore(TC_NICK_STORE, nickname);
    tcWriteStore(TC_COOLDOWN_STORE, String(Date.now() + TC_COOLDOWN_MS));
    commentInput.value = '';
    const countEl = tcEl('tc-count');
    if (countEl) countEl.textContent = '0/60';
    tcRenderAll();
    tcSetLive('실시간 · ' + tcState.rows.length + '건', 'ok');
    tcSetHint('등록됐어요! 오늘의 집계와 피드에 바로 반영했습니다', 'ok');
    setTimeout(function () { tcState.hintLocked = false; tcSyncSubmit(); tcHintDefault(); }, 4000);
  } catch (e) {
    const msg = String((e && e.message) || '');
    // 서버(Supabase 트리거)가 돌려주는 코드 — 사유별로 한국어 안내를 다르게 보여 줍니다 (2026-12-09)
    //  · 서버가 규칙으로 거절한 경우는 연결 문제가 아니므로 실시간 상태(초록)를 그대로 둡니다
    const ruleReject = /rate_limit_nickname|rate_limit_global|banned_word|blank_comment|invalid_nickname|invalid_comment|check constraint|violates check/i.test(msg);
    if (/rate_limit_nickname/.test(msg)) {
      tcWriteStore(TC_COOLDOWN_STORE, String(Date.now() + TC_COOLDOWN_MS));
      tcSetHint('같은 닉네임으로 방금 등록했어요 — 30초 뒤에 다시 해 주세요', 'bad');
      tcMarkBad('tc-nickname');
    } else if (/rate_limit_global/.test(msg)) {
      tcSetHint('지금 등록이 몰리고 있어요 — 잠시(5초) 뒤 다시 시도해 주세요', 'bad');
    } else if (/banned_word/.test(msg)) {
      tcSetHint('욕설·광고로 보이는 표현이 들어 있어 등록되지 않았어요', 'bad');
      tcMarkBad('tc-comment');
    } else if (/blank_comment/.test(msg)) {
      tcSetHint('한마디가 공백뿐이에요 — 내용을 적거나 비워 주세요', 'bad');
      tcMarkBad('tc-comment');
    } else if (/invalid_nickname/.test(msg)) {
      tcSetHint('닉네임을 1~12자로 적어 주세요', 'bad');
      tcMarkBad('tc-nickname');
    } else if (/invalid_comment/.test(msg)) {
      tcSetHint('한마디는 60자까지 쓸 수 있어요', 'bad');
      tcMarkBad('tc-comment');
    } else if (/check constraint|violates check/i.test(msg)) {
      tcSetHint('링크나 쓸 수 없는 글자(금지어·길이 초과)가 들어 있어 등록되지 않았어요', 'bad');
    } else if (/abort/i.test(msg)) {
      tcSetHint('응답이 늦어 등록을 확인하지 못했어요 — 잠시 뒤 새로고침해 주세요', 'bad');
    } else {
      tcSetHint('지금은 등록이 안 돼요 — 잠시 뒤 다시 시도해 주세요', 'bad');
    }
    if (ruleReject) tcSetLive(tcState.rows.length ? '실시간 · ' + tcState.rows.length + '건' : '실시간 연결됨', 'ok');
    else tcSetLive('연결이 지연돼요', 'err');
  } finally {
    if (timer) clearTimeout(timer);
    tcState.busy = false;
    tcSyncSubmit();
  }
}

function tcSetAction(action) {
  tcState.action = action;
  const list = document.querySelectorAll('.tc-actions .tc-action');
  for (let i = 0; i < list.length; i++) {
    const btn = list[i];
    const on = btn.getAttribute('data-action') === action;
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  }
  tcState.hintLocked = false;
  tcHintDefault();
  tcSyncSubmit();
}

function tcBind() {
  const section = tcEl('trade-check-section');
  if (!section) return;

  const form = tcEl('tc-form');
  if (form) form.addEventListener('submit', tcSubmit);

  const actions = document.querySelectorAll('.tc-actions .tc-action');
  for (let i = 0; i < actions.length; i++) {
    (function (btn) {
      btn.addEventListener('click', function () { tcSetAction(btn.getAttribute('data-action')); });
    })(actions[i]);
  }

  const assetSel = tcEl('tc-asset');
  if (assetSel) assetSel.addEventListener('change', function () {
    tcState.hintLocked = false; tcHintDefault(); tcSyncSubmit();
  });

  const nick = tcEl('tc-nickname');
  if (nick) {
    const saved = tcReadStore(TC_NICK_STORE);
    if (saved) nick.value = saved.slice(0, 12);
    nick.addEventListener('input', function () { tcState.hintLocked = false; tcHintDefault(); });
    nick.addEventListener('change', function () {
      const v = nick.value.trim().replace(/\s+/g, ' ');
      if (v) tcWriteStore(TC_NICK_STORE, v);
    });
  }

  const comment = tcEl('tc-comment');
  const countEl = tcEl('tc-count');
  if (comment) {
    comment.addEventListener('input', function () {
      if (countEl) countEl.textContent = comment.value.length + '/60';
      tcState.hintLocked = false;
      if (TC_URL_RE.test(comment.value)) {
        tcState.hintLocked = true;
        tcSetHint('링크(주소)는 올릴 수 없어요 — 지우고 다시 적어 주세요', 'bad');
        comment.classList.add('is-bad');
      } else {
        comment.classList.remove('is-bad');
        tcHintDefault();
      }
      tcSyncSubmit();
    });
  }

  const refresh = tcEl('tc-refresh');
  if (refresh) refresh.addEventListener('click', function () {
    refresh.disabled = true;
    tcSetLive('새 글 확인 중…', '');
    tcLoad().then(function (ok) {
      refresh.disabled = false;
      if (ok) tcSetHint(tcState.rows.length ? TC_HINT_READY : '첫 번째 체크를 남겨 보세요', '');
    });
  });

  document.addEventListener('visibilitychange', function () {
    if (!document.hidden && tcState.status !== 'error') tcLoad();
  });

  if (tcState.pollId) clearInterval(tcState.pollId);
  tcState.pollId = setInterval(function () {
    if (document.hidden) return;
    tcLoad();
    tcUpdateTimes();
  }, TC_POLL_MS);

  setInterval(function () {
    if (tcCooldownLeft() > 0) { tcSyncSubmit(); if (!tcState.hintLocked) tcHintDefault(); }
    else tcSyncSubmit();
  }, 1000);

  tcRenderSkeleton();
  tcHintDefault();
  tcSyncSubmit();
  tcLoad();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', tcBind);
} else {
  tcBind();
}
