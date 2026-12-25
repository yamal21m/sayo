# sayo
Sayo-Radar — 6대 자산 바겐세일 신호등 (https://sayo-radar.vercel.app)

## 구성
- `index.html` — 화면 뼈대(정적 HTML). 스크립트는 아래 두 파일로 분리했습니다(2026-12-02).
- `app.js` — 화면 로직 전체. CSP `script-src 'self'` 를 쓰기 위해 인라인 스크립트·`onclick` 을 모두 이 파일로 옮겼습니다.
- `sw-register.js` — 서비스 워커 등록·업데이트 배너.
- `style.css` — **빌드해 둔 Tailwind CSS**. CDN 스크립트(`cdn.tailwindcss.com`, 약 400KB JS)를 쓰지 않아 첫 페인트가 빠릅니다.
- `update_data.py` — GitHub Actions 가 하루 3회(07·16·23 KST) 실행해 `data.json` 을 갱신합니다.
- `news_fetch.py` — 📰 뉴스 탭용 `news.json`(6대 자산군별 주요 기사 3~5건)을 **Google News RSS**(무료·키 없음)에서 모아 만듭니다. 기사 전문은 저장하지 않고 제목·매체·링크·날짜·한 줄 연결(`why`)만 담습니다.

## 2026-12-26 ♿ 전면 업그레이드 — 가독성·접근성·뉴스 오매칭 방어
- **문구 통일**: 40점 미만 빨강불 라벨을 범례·모달과 같은 `적립 유지`로 통일(구 `적립은 계속`). 크립토 빨강은 의미가 달라 `고점권 · 신규 자제` 유지. `getSignalInfo` (`app.js`).
- **Origin 다크 가독성**: 뮤트 글자색 `--fog`를 `#6a6b6b`(3.3~3.6:1)에서 `#8e8f91`(5.4~5.9:1)로 올리고, 헤더 보조문·구분점·서랍 기준·뉴스 각도 태그의 낮은 대비 제거. 작은 메타 라벨(헤더 시각·범례·카드 상태·뉴스 메타·탭바)을 0.5~1px씩 키움. 신호등 3색(초록·노랑·빨강) 의미와 색감은 그대로.
- **접근성**: 점수 모달에 `role="dialog" aria-modal="true" aria-labelledby`를 정적 마크업에도 선언하고, 20년 백테스트 모달에도 Tab 초점 가둠을 추가(공용 `trapModalTab`).
- **성능**: 뉴스 탭은 처음 열 때 `news.json`을 받도룩 해 지연 로딩 — 첫 화면(레이더)에서 뉴스 30건을 미리 만들지 않는다.
- **뉴스 오매칭 2중 방어·감시**: `NOISE_COMPOUNDS`에 메리츠·리츠칼튼·유가족·유가공·자유가·주유가 등을 추가하고, `title_matches_category`·`audit_news`로 저장 전 한 번 더 점검(오매칭 1건이라도 있으면 `news.json`을 쓰지 않고 exit 1). `python3 news_fetch.py --check news.json`으로 점검만 돌릴 수 있다. 테스트 320 → 337개 통과(오매칭 필터·카테고리 방어·실제 news.json 감사 추가).
- **캐시**: `sw.js` `sayo-shell-v28` — `activate`에서 구 캐시 삭제 → `client.navigate` + `sw-register.js`의 `controllerchange` 리로드 가드(기존 구조 유지).

## 2026-12-11 🎨 모던 미니멀 재정비 (+ 📰 뉴스 탭 가독성 개편)
- **뉴스 탭**: 반복 `[왜]` 박스 제거(`why` 데이터는 유지, 성격 키워드 `정책/수급/사건`만 옅은 태그로), 기사 카드 → 1px 구분선 에디토리얼 리스트(제목 14.5~15px·line-height 1.5, 아래 메타 `매체 · 날짜 · 외 N곳` 1줄), `01` 순번·`↗`·매체 알약 제거. `전체` 보기는 자산군마다 상위 3건 + `나머지 N건 더 보기`, 자산군 칩을 고르면 5건 전부 표시.
- **전체 톤**: 무채색 근검정 표면(`#08090c`/`#0c0e13`) + `rgba(255,255,255,.06)` 헤어라인, 장식 이모지·컬러 알약·그라데이션 글로우·스포트라이트 제거. 카드 안은 `제목 + 핵심 숫자(tabular-nums) + 상태 한 줄`만 남기고 패딩·여백을 넓혔습니다.
- **보조 정보 낮추기**: `12.11 09:14 갱신`·`오늘/누적 방문`·범례·`20년 백테스트 근거`는 작은 회색 텍스트·툴팁·접힘으로 이동. 헤더는 한 줄(모바일 2줄), 탭바·자산군 칩은 글자 중심.
- **불변**: `data.json`·`news.json`·산식·80/40 커트라인·6대 자산 최상단·44px 터치 타깃.
- **캐시**: `sw.js` `sayo-shell-v25`.

## 2026-12-09 📰 자산군별 뉴스 탭 (4번째 탭)
- **화면**: 하단 탭바가 4열(📊 레이더 / 💬 매매 체크 / 🏦 지표·ETF / 📰 뉴스)이 되고, 1280px 이상 좌측 세로 레일에도 4번째 항목이 들어갑니다. 뉴스 화면은 자산군 6개 섹션 × 기사 3~5건 — 카드를 누르면 원문이 새 창(`target="_blank" rel="noopener noreferrer"`)으로 열립니다. 상단에 `기준 YYYY.MM.DD HH:MM KST` 와 "뉴스는 참고 자료이며 투자 권유가 아닙니다"를 표시합니다.
- **가시성 개편 (12/9 2차)**: ① 사이트 헤더 바로 아래에 붙는 **Sticky Liquid Glass 자산군 필터 바**(전체 + 6대 자산군, 칩 44px 이상, 모바일 가로 스크롤·오른쪽 페이드) ② 자산군마다 **독립 섹션 카드**(아이콘·이름·기사 수 + `data.json` 종목 점수 평균과 신호등 배지 — 레이더 카드와 같은 값) ③ 기사 카드는 섹션보다 한 단계 밝은 표면에 1px 링·8px 간격으로 분리하고, 위에는 `01` 순번·매체 배지·날짜·`외 N곳`·`↗`, 가운데는 `15~16px` 굵은 제목, 아래는 구분선 + `왜` 배지. 넓은 화면은 자산군 2열, 한 자산군만 고르면 카드가 2열로 펼쳐집니다.
- **데이터**: `news_fetch.py` 가 카테고리별 검색어(`국채 금리`·`원달러 환율`·`한국은행 기준금리` · `국제 금값`·`은값` · `미국 리츠`·`국내 리츠 배당` · `유가`·`구리 가격` · `코스피`·`S&P500`·`나스닥` · `비트코인`·`이더리움`·`가상자산 규제`)로 Google News RSS(`when:7d`, `hl=ko&gl=KR&ceid=KR:ko`)를 읽습니다. 최근 7일 기사만 남기고 제목에 주제어가 없는 무관 기사는 버립니다.
- **'큰 이슈' 선별**: ① 제목 정규화 후 유사도(문자 2-gram Jaccard·포함률·8자 이상 공통 구절)로 같은 사안 병합 ② 같은 사안을 다룬 매체 수가 많을수록 가점 ③ 연합뉴스·한국경제·매일경제·서울경제·조선비즈·로이터·블룸버그 등 주요 매체 가중 ④ 정책·수급·사건 단어 가중, `마감`·`시황` 같은 단순 리캡과 연예·광고·부고 기사는 감점·제외. 검색어마다 1건씩 먼저 잡아 주제가 한쪽으로 몰리지 않게 합니다.
- **실패 처리**: 카테고리가 3건 미만이면 직전 `news.json` 의 그 카테고리를 그대로 쓰고 `partial: true` 로 표시합니다(화면에 "일부 자산군은 직전 수집분" 안내). 절반 이상 실패하면 파일을 쓰지 않고 종료 코드 1 — 더미 기사는 만들지 않습니다. `news.json` 이 없거나 비면 화면은 "뉴스 준비 중" 상태이고 필터 바는 숨깁니다.
- **캐시**: `sw.js` `sayo-shell-v25`, `news.json` 은 `data.json` 과 같이 network-first(오프라인이면 캐시). Tailwind 클래스는 새로 쓰지 않아 `style.css` 재빌드는 필요 없습니다(새 클래스는 `index.html` 인라인 스타일에 있음).
- **자동 갱신 준비**: `.github/workflows/schedule.yml` 은 권한이 없어 손대지 않았습니다. 자동 갱신하려면 `Run data collector` 단계 뒤에 `python news_fetch.py` 와 `git add data.json news.json` 로 바꾸는 한 줄이 필요합니다.

## 2026-12-08 🏦 글로벌 ETF 자금 흐름(10자산) · 하단 3탭바 · 모바일 컴팩트
- **자산 확장**: `🏦 비트코인 현물 ETF 자금 흐름` → **`🏦 글로벌 ETF 자금 흐름`**. 카드 위에 자산 탭을 두고 탭마다 최근 7거래일 막대·최근 거래일 순유입/유출($M)·5·7거래일 누적·기준일·출처를 부드럽게 바꿔 그립니다.
  - **크립토 3종** — `BTC`·`ETH`·`SOL`: [Farside Investors](https://farside.co.uk/btc/) 표를 직접 읽습니다(발행사별 값까지). 표의 **티커 행**을 먼저 검증하고(없으면 발행사 로고 `alt` 순서), 순서가 다르면 수치를 붙이지 않고 실패 처리합니다.
  - **SPDR 7종** — `SPY`(S&P 500)·`GLD`(금)·`SPTL`(미국 장기 국채)·`XSD`(미국 반도체)·`SDY`(미국 배당)·`XME`(금속·광업)·`XLE`(에너지): State Street 공식 일별 엑셀 `navhist-us-en-{ticker}.xlsx`(키·가입 불필요)을 읽어 **`(Shares_t − Shares_{t−1}) × NAV_t / 1e6` = 순유입·순유출($M)** 을 계산합니다. 티커가 다른 파일·NAV 결측 행은 건너뛰고, 하루 발행주식수가 50% 넘게 뛰거나(분할) 유출입이 운용자산의 35%를 넘으면 그날은 계산에서 제외합니다(`splitGuard`).
  - **넣지 않은 자산과 이유**: `QQQ`(Invesco)·`SLV/TLT/SOXX`(iShares)·`SMH`(VanEck)·`SCHD`(Schwab)·`COPX`(Global X)·`USO`(USCF) — 공식 일별 발행주식수·NAV 파일이 SPA·403·429 로 막히거나 공개 파일이 없어, **추정치를 만들지 않고 제외**했습니다(대신 같은 자산군을 SPDR 로 커버: 반도체 `XSD`, 장기채 `SPTL`, 배당 `SDY`, 광업 `XME`, 에너지 `XLE`). 야후 파이낸스도 ETF 발행주식수 이력을 주지 않습니다.
- **`data.json` 스키마**: 최상위 **`etfFlowsByAsset = { order: [10자산], assets: { BTC: {...}, ... } }`** 를 새로 두고, 기존 **`etfFlows`(BTC)** 는 하위 호환으로 그대로 유지합니다(값 동일). 자산 스냅샷은 `asof·unit·source·sourceUrl·unitLabel·days[{date,total,…}]·latest·streak·sum5·sum7·partial·stale·staleReason·fetchedAt` 이고 SPDR 자산은 `aum·nav·shares·splitGuard` 가 더해집니다.
- **실패 처리**: 자산마다 3회 재시도(지수 백오프) · 실패하면 **직전 정상 스냅샷 유지 + `stale`** · `status.degraded` 기록(소스 44개 중 실패 수). 추정치·가짜 행은 만들지 않습니다.
- **UI**: 하단 고정 **3탭바(📊 레이더 / 💬 매매 체크 / 🏦 지표·ETF)** — Liquid Glass(반투명+블러)·`env(safe-area-inset-bottom)`·터치 48px·URL 해시(`#radar`·`#community`·`#etf`)·뒤로 가기 대응, 패널이 바뀌면 맨 위로 부드럽게 이동. 본문 아래 패딩 104px 로 탭바에 가리지 않습니다.
- **모바일 컴팩트**: 헤더를 2줄(로고·갱신 시각·공유 / 부제·방문자)로 줄이고, `⚡ 이상 징후 레이더` 제목은 한 줄 고정 + 세일 속보·상승 상위를 **각각 가로 스크롤 한 줄**로 바꿔 375×812 첫 화면에서 6대 자산 카드가 바로 보입니다.
- **💬 매매 체크 카드 공유**: 카드 헤더 우측 `🔗 공유하기` — 자산·선택·한마디를 담아 `navigator.share`(모바일) / `문구+링크` 복사(PC). 헤더의 🔗 공유 버튼은 그대로.
- `sw.js` 캐시 **`sayo-shell-v14`**. `tests/test_update_data.py` 에 Farside ETH 파싱·SPDR 엑셀(결측·분할 가드·티커 검증)·직전값 유지·자산별 스키마 검증을 추가(255개 검사 통과).

## 2026-12-02 수정
- **코스피 보조 소스(네이버 금융)** — 야후 `^KS11` 이 캐시·지연 응답으로 **이미 반영된 날짜보다 과거**(12-02 00:57·08:38 실행에서 11-30)를 돌려주면 코스피 지수·변동성이 하루 종일 직전 값으로 고정되고 실패 배너가 떴습니다. 이제는 같은 실행 안에서 **네이버 금융 지수 일봉**(`api.stock.naver.com/.../index/KOSPI/day`, 키·가입 불필요)으로 한 번 더 받아 계산합니다.
  - 기존 역행 가드는 그대로입니다: 보조 소스도 직전 스냅샷보다 과거면 쓰지 않고 직전값을 유지합니다.
  - 한국장 마감(15:30 KST) 전 당일 일봉은 확정 종가로 쓰지 않습니다(`kr_daily_bar_confirmed`, 미국장 `us_daily_bar_confirmed` 와 같은 기준).
  - 보조 소스로 계산한 값에는 `"source": "naver"` 를 남깁니다. `tests/test_update_data.py` 통과.
- **preload 경고 제거** — `<link rel="preload" as="fetch">` 가 스크립트의 `fetch()` 와 mode/credentials 가 맞지 않아 쓰이지 않으면서 콘솔 경고만 남겨, preload 를 걷어냈습니다(화면 스크립트가 바로 받음).
- **CSP `script-src 'self'`** — 인라인 스크립트 2개를 `app.js`·`sw-register.js` 로, 인라인 `onclick` 7곳을 `addEventListener` 로 옮기고 `script-src` 에서 `'unsafe-inline'` 을 뺐습니다(style 은 그대로). `sw.js` 캐시 `v5`.

## 점수 기준 (2026-11-26 개편)
- 신호등: **80점 이상 🟢 지금 사요 / 40~79점 🟡 나눠 사요 / 40점 미만 🔴 적립 유지** (크립토 빨강은 `고점권 · 신규 자제` — 20년 백테스트 기반 별도 산식) (`index.html` 의 `GREEN_MIN = 80`, `app.js` 의 `getSignalInfo`).
- 100점 = `s1` 35(200일선 대비) + `s2` 30(고점 대비 할인율·RSI) + `s3` 20(1년 박스권 위치) + `s4` 15(공포 심리).
- `s4` 는 자산군별 기준: 크립토=크립토 공포탐욕(+마이너스 펀딩비), 미장 주식·리츠=CNN 공포탐욕, 국장=코스피 20일 실현변동성, 채권·환율·귀금속·원자재=중립 고정(5점). 아이템마다 `s4Label`·`s4Basis` 로 근거를 남기고 모달에 표시합니다.
- 채점 원지표(`maDiff`, `mddPct`, `rsi`, `boxPos`)도 `data.json` 에 저장해, 시세 조회가 실패해 직전 스냅샷을 유지할 때도 같은 산식으로 다시 채점합니다.

## 2026-12-08 공유 버튼
- 헤더 방문자 줄 오른쪽에 **🔗 공유** 버튼을 추가했습니다.
  - 손가락(거친 포인터)·모바일 UA: `navigator.share` 시스템 공유 시트(`title`·`text`·`url: https://sayo-radar.vercel.app/`). 사용자가 닫은 `AbortError` 는 조용히 무시.
  - 마우스 PC·`navigator.share` 미지원: `navigator.clipboard.writeText()` 로 링크 복사 → 버튼이 2.2초간 `✅ 링크 복사됨` 으로 바뀌고 `.vh` 라이브 리전으로도 안내. 클립보드 API 실패 시 `execCommand('copy')` 폴백.
  - 시각 높이 28px, `::after` 로 누를 수 있는 영역을 44px 까지 넓혀 모바일 터치 기준을 맞췄습니다. `sw.js` 캐시 `v9`.

## 2026-12-08 비트코인 현물 ETF 자금 흐름
- 6대 자산 신호등 아래에 **🏦 비트코인 현물 ETF 자금 흐름** 카드를 추가했습니다(미국 거래일마다 방문할 이유).
- **데이터 소스**: [Farside Investors BTC ETF Flow](https://farside.co.uk/btc/) 표를 `update_data.py` 의 `get_btc_etf_flows()` 가 브라우저와 같은 헤더로 직접 읽습니다(키·가입 불필요, 별도 의존성 없음, 3회 재시도).
  - 열 순서를 티커 행으로 먼저 검증하고, 티커 표기가 바뀌면(예: 2026-12-14 ARKB → TBIT 개명) 발행사 로고 `alt` 순서로 확인합니다. 둘 다 어긋나는 표 구조 변경이면 숫자를 티커에 붙이지 않고 실패 처리합니다.
  - `(45.2)` → `-45.2`, `-` → 미집계(`None`). 발행사 신고가 모두 빈 마지막 행은 거래일로 세지 않습니다.
  - 실패·역행 응답이면 **직전 정상 스냅샷 유지 + `status.degraded`**(`stale`, `staleReason`) — 지어낸 값은 쓰지 않습니다.
- **`data.json` 스키마**: 최상위 `etfFlows`
  - `asof`(최신 미국 거래일) · `unit`(`$M`) · `source`/`sourceUrl` · `mainTickers`
  - `days[]`(최근 12거래일): `date` · `total` · `IBIT` · `FBTC` · `BITB` · `TBIT` · `GBTC`
  - `latest`(최신일 `total`·발행사별 `main`·`others`) · `streak`(연속 순유입/순유출 일수) · `sum5`/`sum7` · `partial`/`partialTickers` · `stale`
- **화면**: 한 줄 요약(최신 거래일 금액·연속 일수·최근 7거래일 누적) + 0선 기준 상하 막대 차트(7거래일, 모바일 375px까지 넘침 없음) + 최신일 발행사 칩(IBIT·FBTC·BITB·TBIT·GBTC·그 외) + 출처·지연 안내. `sw.js` 캐시 `v10`.
- `.github/workflows/schedule.yml` 은 건드리지 않았습니다(기존 3회 실행이 `requirements.txt` 범위 안에서 수집).

## 2026-12-08 💬 오늘의 매매 체크 & 한마디 (실시간 커뮤니티)
- ETF 자금 흐름 카드 아래에 **💬 오늘의 매매 체크 & 한마디** 섹션을 추가했습니다. 방문자가 닉네임·자산·선택(🟢 매수 / 🟡 관망 / 🔴 매도)·한 줄 코멘트를 남기면 모두가 바로 봅니다.
- **DB**: Supabase 무료 프로젝트 `sayo-community`(Northeast Asia · Seoul, `ap-northeast-2`)의 `public.trade_checks` 테이블.
  - 컬럼: `id`(identity PK) · `nickname`(1~12자) · `asset`(1~30자) · `action`(`buy`/`hold`/`sell`) · `comment`(0~60자) · `created_at`.
  - CHECK 제약: 닉네임·자산 길이, `action` 화이트리스트, 한마디 60자, **URL 스팸 차단**(`https?://` · `www.` · `t.me/` · `bit.ly` · `.com` · `.kr` · `.net` · `.io`).
  - **RLS 켜짐**: `anon` 은 `SELECT`·`INSERT` 만. `UPDATE`·`DELETE` 는 grant 자체가 없어 서버가 거부합니다(실측 401).
  - 프론트에는 **anon(public) 키만** 넣었습니다. `service_role` 키는 코드·문서 어디에도 없습니다.
- **호출 방식**: Supabase JS CDN 을 쓰지 않고 `fetch` 로 PostgREST(`/rest/v1/trade_checks`)를 직접 호출합니다 — CSP `script-src 'self'` 유지, `vercel.json` 의 `connect-src` 에 프로젝트 URL 만 추가.
- **화면**: 오늘(KST) 집계 바(`총 N명 참여 · 🟢 매수 X% · 🟡 관망 Y% · 🔴 매도 Z%`) → 입력 폼(닉네임 `localStorage` 자동 채움 · 자산 20종목 · 알약형 선택 3개 · 한마디 60자 카운터) → 피드(`닉네임 · [🟢 BTC 매수] · 방금 전` + 한 줄 코멘트).
  - 자산·선택 중 하나라도 비면 **등록 버튼이 비활성**되고, 왜 막혔는지 힌트 문구가 버튼 옆에 표시됩니다.
  - 연속 도배 방지: 등록 후 **30초 쿨다운**(`localStorage` 로 새로고침해도 유지), 링크가 들어간 한마디는 입력 즉시 경고하고 서버 CHECK 가 한 번 더 막습니다.
  - 실패·오프라인에서는 이 섹션 안에서만 "연결이 지연돼요"로 표시되고 나머지 대시보드는 그대로 동작합니다.
- 모바일 터치 타겟 44px 이상 · 4/8px 배수 간격 · 명도 대비 4.5:1 이상 기준을 적용했습니다. `sw.js` 캐시 `v11`.

## 2026-12-08 🏦 ETF 자금 흐름 카드를 페이지 맨 아래로 이동
- `🏦 비트코인 현물 ETF 자금 흐름` 섹션을 6대 자산 신호등 바로 아래(3.5단)에서 **`🌡️ 시장 온도계` 다음, 푸터 바로 위**로 옮겼습니다. 마크업·클래스·id·차트 로직은 그대로라 화면 안에서 위치만 바뀝니다.
- 새 순서: ⚡ 이상 징후 레이더 → 🚦 6대 자산 신호등(→ 세부 종목 서랍) → 💬 오늘의 매매 체크 & 한마디 → ⚖️ 상대 가성비 → 🌡️ 시장 온도계 → 🏦 ETF 자금 흐름 → 푸터.
- `.github/workflows/schedule.yml`·Supabase 스키마·스타일은 건드리지 않았습니다. `sw.js` 캐시 `v12`.

## 2026-12-08 🧭 비트코인 MVRV Z-Score 카드
- `🏦 ETF 자금 흐름` 카드 아래에 **🧭 비트코인 MVRV Z-Score** 카드를 추가했습니다(온체인 고평가·저평가).
- **데이터 소스**: [Explore21](https://charts.explore21.com/bitcoin-mvrv-z-score) 무료 공개 API(`/v1/metrics/bitcoin-mvrv-z-score/latest`, 키·가입 불필요, 분당 30회, **CC BY 4.0** — 화면에 출처 링크를 표기). `update_data.py` 의 `get_btc_mvrv_zscore()` 가 3회 재시도 후, 응답의 `metric.id` 로 다른 지표가 아닌지 먼저 검증합니다.
- **`data.json` 스키마**: 최상위 `mvrvZScore` — `date` · `value` · `btcCloseUsd` · `asOfBlock` · `source` · `chartUrl` · `license` · `attribution` · `fetchedAt` · `stale`/`staleReason`. 실패·역행 응답이면 **직전 정상 스냅샷 유지 + `status.degraded`**(추정치 생성 금지).
- **화면(모르는 사람 기준으로 설명)**: 현재 값 + 구간 배지(0 이하 저평가(바닥권) / 0~2 적정 / 2~5 과열 / 5+ 극단 고평가) → `-1 ~ 7+` 수평 게이지(마커 = 현재 값, 0·2·5 눈금) → 같은 색의 구간 범례 → **현재 값에 따른 한 줄 해석** → 쉬운 설명("사람들이 산 평균 가격과 지금 가격의 차이를 표준편차로…") → 출처 링크.
- 375px·1280px 모두 가로 넘침 없음·콘솔 오류 0건. `sw.js` 캐시 `v13`. `tests/test_update_data.py` 에 파서·스키마·전면 실패 시 직전값 유지 검증을 추가했습니다.

## style.css 다시 만들기
`index.html` 에 클래스를 추가/변경한 뒤에는 아래 명령으로 다시 컴파일해 커밋하세요.

```sh
npx tailwindcss -c tailwind.config.js -i tw-input.css -o style.css --minify
```

(npm 이 없으면 Tailwind standalone CLI 사용: `tailwindcss-linux-x64 -c tailwind.config.js -i tw-input.css -o style.css --minify`)

## 푸시 규칙
커밋 작성자·커미터는 `yamal21m <yamal21m@users.noreply.github.com>` 로 맞춥니다(다른 작성자면 Vercel 배포가 막힘).
