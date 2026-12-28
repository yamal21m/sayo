#!/usr/bin/env python3
"""사요레이더 📰 뉴스 수집기 — 6대 자산군별 '판단 근거' 기사 3~5건.

무료·키 없음 원칙: Google News RSS 검색(news.google.com/rss/search)만 씁니다.
  · 기사 전문은 저장하지 않습니다. 제목·매체·링크·날짜·한 줄 연결(why)만 news.json 에 담습니다.
  · 최근 7일 기사만 남기고, 제목 유사도로 같은 사안을 묶어 여러 매체가 함께 다룬 기사를
    '큰 이슈'로 위로 올립니다.
  · 실패하면 이전 news.json 을 그대로 두고 종료 코드 1 로 알립니다(더미 기사 금지).

실행:  python3 news_fetch.py            # news.json 갱신
       python3 news_fetch.py --out x.json
"""

import argparse
import datetime as dt
import email.utils as eut
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

KST = dt.timezone(dt.timedelta(hours=9))
RECENT_DAYS = 3                 # 최근 3일(72시간) 기사 우선
WINDOW_DAYS = 7                 # 최근 3일 기사 부족 시에만 최대 7일 이내 보충
MAX_PER_CATEGORY = 5
MIN_PER_CATEGORY = 3
UA = "Mozilla/5.0 (compatible; SayoRadar/1.0; +https://sayo-radar.vercel.app)"

# ── 카테고리와 검색어 ────────────────────────────────────────────────
# rationale = 그 검색 주제가 사이트의 어느 신호에 어떻게 닿는지(구조적 사실). 기사 본문에 대한 추측은 넣지 않습니다.
CATEGORIES = [
    {
        "id": "bond", "name": "채권 · 환율",
        "queries": [
            {"q": "국채 금리", "why": "국채 금리는 채권 가격의 직접 입력값",
             "must": [["국채"]]},
            {"q": "원달러 환율", "why": "원달러 환율은 환율 자산 신호의 직접 입력값",
             "must": [["환율", "원·달러", "원달러"]]},
            {"q": "한국은행 기준금리", "why": "기준금리는 채권·환율·리츠 신호에 함께 파급",
             "must": [["기준금리", "한은", "한국은행"]]},
        ],
    },
    {
        "id": "metal", "name": "귀금속 (금·은)",
        "queries": [
            {"q": "국제 금값", "why": "국제 금값은 GLD 가성비 신호의 직접 입력값",
             "must": [["금값", "금 가격", "금 시세", "금 1온스", "금 선물"]]},
            {"q": "은값", "why": "은값은 SLV 가성비 신호의 직접 입력값",
             "must": [["은값", "은 가격", "은 시세", "은 선물"]]},
        ],
    },
    {
        "id": "reits", "name": "부동산 리츠",
        "queries": [
            {"q": "미국 리츠", "why": "미국 리츠는 금리·배당 민감도로 리츠 신호에 직결",
             "must": [["리츠", "REIT"]]},
            {"q": "국내 리츠 배당", "why": "국내 리츠 배당·공실 이슈는 리츠 신호의 근거",
             "must": [["리츠", "REIT"]]},
        ],
    },
    {
        "id": "commodity", "name": "원자재 (유가·구리)",
        "queries": [
            {"q": "유가", "why": "유가는 원자재(원유) 신호의 직접 입력값",
             "must": [["유가", "원유", "WTI", "브렌트"]]},
            {"q": "구리 가격", "why": "구리 가격은 경기 민감 원자재 신호의 입력값",
             "must": [["구리", "전기동", "LME"]]},
        ],
    },
    {
        "id": "stock", "name": "주식 (미·한)",
        "queries": [
            {"q": "코스피", "why": "코스피는 국내 주식 신호의 직접 입력값",
             "must": [["코스피", "KOSPI"]]},
            {"q": "S&P500", "why": "S&P500은 미장 주식 신호의 직접 입력값",
             "must": [["S&P", "스탠더드"]]},
            {"q": "나스닥", "why": "나스닥은 미장 성장주 신호의 입력값",
             "must": [["나스닥", "NASDAQ"]]},
        ],
    },
    {
        "id": "crypto", "name": "크립토 (코인)",
        "queries": [
            {"q": "비트코인", "why": "비트코인은 크립토 신호의 직접 입력값",
             "must": [["비트코인", "BTC"]]},
            {"q": "이더리움", "why": "이더리움은 크립토 신호의 입력값",
             "must": [["이더리움", "ETH"]]},
            {"q": "가상자산 규제", "why": "가상자산 규제는 크립토 수급·변동성의 배경",
             "must": [["가상자산", "디지털자산", "가상화폐", "코인"],
                      ["규제", "법", "보호", "감독", "금감원", "국회", "정책", "제도"]]},
        ],
    },
]

# ── '큰 이슈' 가중치 ─────────────────────────────────────────────────
MAJOR_OUTLETS = {
    "연합뉴스", "연합인포맥스", "한국경제", "매일경제", "서울경제", "조선비즈", "조선일보",
    "중앙일보", "한겨레", "경향신문", "머니투데이", "이데일리", "뉴스1", "뉴시스", "뉴스핌",
    "헤럴드경제", "파이낸셜뉴스", "아시아경제", "SBS", "KBS", "MBC 뉴스", "YTN", "JTBC",
    "로이터", "블룸버그", "Reuters", "Bloomberg", "CNBC", "WSJ", "Wall Street Journal",
    "Financial Times", "AP", "AP통신", "BBC",
}
POLICY_WORDS = ("기준금리", "금리 인상", "금리 인하", "연준", "한은", "한국은행", "정부", "규제",
                "관세", "제재", "법안", "의회", "정책", "개입", "국채 매입", "양적완화", "긴축",
                "완화", "금감원", "공정위", "국회")
SUPPLY_WORDS = ("수급", "외국인", "기관", "순매수", "순매도", "자금", "유입", "유출", "매수세",
                "매도세", "ETF", "설정액", "환매")
EVENT_WORDS = ("급등", "급락", "폭등", "폭락", "사상 최대", "사상 최고", "사상 최저", "위기",
               "파산", "디폴트", "셧다운", "전쟁", "파업", "긴급", "경고", "사고", "중단",
               "최대", "최저", "돌파", "붕괴")
RECAP_WORDS = ("마감", "개장", "출발", "리캡", "시황", "오전장", "오후장", "장중", "한줄", "브리핑")
JUNK_WORDS = ("연예", "아이돌", "드라마", "예능", "광고", "프로모션", "부고", "인사", "운세",
              "날씨", "맛집", "여행", "이벤트", "경품", "추첨")

# 주제어가 다른 낱말 안에 들어가 오매칭되는 경우 — must 검사 전에 지웁니다.
#   모리츠 → 생모리츠(스위스 휴양지·호텔 기사)가 '리츠'로 잡혔음 (12-13 뉴스)
#   구리시 → 구리시(경기 지자체)가 '구리'(전기동)로 잡혔음 (12-13 뉴스)
#   2026-12-26 추가: 메리츠증권·메리츠화재(리츠), 리츠칼튼 호텔(리츠), 유가증권·유가족·유가공·'자유가'·'주유가'("유가)
NOISE_COMPOUNDS = (
    "모리츠", "메리츠", "리츠칼튼",
    "구리시",
    "유가증권", "유가족", "유가공", "유가총", "자유가", "주유가",
)

# why 한 줄 앞에 붙일 각도(제목에 드러난 성격만)
ANGLE_POLICY = "정책"
ANGLE_SUPPLY = "수급"
ANGLE_EVENT = "사건"


def now_kst():
    return dt.datetime.now(KST)


def fetch_rss(query, days=RECENT_DAYS, timeout=20, retries=2):
    """Google News RSS 검색 결과를 돌려준다. 실패하면 None."""
    q = query + " when:%dd" % days
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(q) +
           "&hl=ko&gl=KR&ceid=KR:ko")
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                       "Accept": "application/rss+xml, application/xml;q=0.9,*/*;q=0.8"})
            with urllib.request.urlopen(req, timeout=timeout) as res:
                body = res.read()
            return ET.fromstring(body)
        except Exception as exc:  # 네트워크·XML 오류 모두 다음 시도
            last = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    print("  ! RSS 실패 [%s]: %s" % (query, last), file=sys.stderr)
    return None


def strip_source_suffix(title, source):
    """Google News 제목 끝의 ' - 매체명' 을 떼어 낸다."""
    t = (title or "").strip()
    if source:
        for sep in (" - ", " – ", " — "):
            tail = sep + source
            if t.endswith(tail):
                return t[:-len(tail)].strip()
    m = re.search(r"\s[-–—]\s([^-–—]{2,30})$", t)
    if m and source and m.group(1).strip() == source:
        return t[:m.start()].strip()
    return t


def clean_title(title):
    t = (title or "").strip()
    t = re.sub(r"[\s|·,、\-–—]+$", "", t)   # 끝에 붙은 구분자 제거
    t = re.sub(r"\s{2,}", " ", t)
    return t


def matches_must(title, must):
    """검색 결과에 주제와 무관한 기사가 섞여 오므로, 제목에 주제어가 있어야 통과시킨다."""
    if not must:
        return True
    # '유가증권'·'메리츠'처럼 주제어가 다른 낱말 안에 들어간 경우를 지운 뒤 검사합니다.
    check_title = title
    for word in NOISE_COMPOUNDS:
        check_title = check_title.replace(word, "")
    for group in must:
        if not any(word in check_title for word in group):
            return False
    return True


def title_matches_category(title, category):
    """기사 제목이 그 자산군 검색 주제 중 하나의 주제어 조건을 만족하는지(2중 방어).

    수집 단계(matches_must)를 통과했더라도, 카테고리 전체 조건으로 한 번 더 확인합니다.
    """
    rules = [q.get("must") for q in category.get("queries", []) if q.get("must")]
    if not rules:
        return True
    return any(matches_must(title, rule) for rule in rules)


def audit_news(data):
    """뉴스 목록에서 자산군과 맞지 않는 기사(오매칭)를 찾아 돌려준다 — 저장 전·점검용 감시."""
    bad = []
    by_id = {c["id"]: c for c in CATEGORIES}
    for cat in (data or {}).get("categories", []):
        rule_cat = by_id.get(cat.get("id"))
        if not rule_cat:
            continue
        for it in cat.get("items") or []:
            title = str(it.get("title") or "")
            if not title_matches_category(title, rule_cat):
                bad.append({"category": cat.get("id"), "title": title})
    return bad


def cross_category_dups(data):
    """서로 다른 자산군에 같은 기사(정규화 제목이 같은 기사)가 중복 수록됐는지 찾는다.

    예: 'S&P500 선물 … 美 국채금리↓' 는 bond('국채')와 stock('S&P') 조건을 모두 만족해
    자산군별로 따로 고르면 양쪽에 들어갈 수 있다.
    """
    seen = {}
    for cat in (data or {}).get("categories", []):
        cid = cat.get("id")
        for it in cat.get("items") or []:
            key = norm_text(str(it.get("title") or ""))[:50]
            if key:
                seen.setdefault(key, []).append((cid, str(it.get("title") or "")))
    return [
        {"key": k, "categories": sorted({c for c, _ in v}), "title": v[0][1]}
        for k, v in seen.items() if len({c for c, _ in v}) > 1
    ]


def parse_items(root, query, why, must=None, days=RECENT_DAYS):
    """RSS item → 기사 dict 목록(최근 days일만 · 제목에 주제어 포함)."""
    out = []
    if root is None:
        return out
    channel = root.find("channel")
    if channel is None:
        return out
    cutoff = now_kst() - dt.timedelta(days=days)
    horizon = now_kst() + dt.timedelta(hours=6)   # 서버 시계 오차 여유
    for it in channel.findall("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        if not title or not link:
            continue
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None else ""
        pub_raw = (it.findtext("pubDate") or "").strip()
        try:
            published = eut.parsedate_to_datetime(pub_raw)
            if published.tzinfo is None:
                published = published.replace(tzinfo=dt.timezone.utc)
        except Exception:
            continue
        published_kst = published.astimezone(KST)
        if published_kst < cutoff or published_kst > horizon:
            continue
        title = clean_title(strip_source_suffix(title, source))
        if not matches_must(title, must):
            continue
        if not source:
            m = re.search(r"\s[-–—]\s([^-–—]{2,30})$", (it.findtext("title") or "").strip())
            source = m.group(1).strip() if m else "구글뉴스"
        item = {
            "title": title,
            "source": source,
            "url": link,
            "published": published_kst.strftime("%Y-%m-%d"),
            "why": why,
            "_query": query,
            "_dt": published_kst,
            "_key": norm_text(title),
        }
        if any(w in title for w in JUNK_WORDS):
            continue
        item["_base"] = base_score(item)
        out.append(item)
    return out


def norm_text(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[^0-9a-z가-힣]+", "", s)
    return s


def shingles(s):
    s = cmp_text(s)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def cmp_text(s):
    """유사도 비교용 — 숫자를 빼서 '같은 날 다른 시세' 기사가 한 사안으로 뭉치지 않게 한다."""
    return re.sub(r"[0-9]+", "", norm_text(s))


def similar(a, b):
    A, B = shingles(a), shingles(b)
    if not A or not B:
        return False
    inter = len(A & B)
    union = len(A | B)
    jac = inter / union if union else 0
    cont = inter / min(len(A), len(B))
    if jac >= 0.5 or cont >= 0.66:
        return True
    # 같은 사안을 다른 표현으로 쓴 경우(예: '김치프리미엄 연중 최고') 긴 공통 구절로도 묶는다
    return lcs_len(cmp_text(a), cmp_text(b)) >= 8


def lcs_len(a, b):
    """두 문자열의 가장 긴 공통 부분 문자열 길이."""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def keyword_hits(text, words):
    return [w for w in words if w in text]


def base_score(item):
    title = item["title"]
    score = 0.0
    if item["source"] in MAJOR_OUTLETS:
        score += 2.0
    pol = keyword_hits(title, POLICY_WORDS)
    score += min(1.2 * len(pol), 2.4)
    ev = keyword_hits(title, EVENT_WORDS)
    score += min(1.0 * len(ev), 2.0)
    sup = keyword_hits(title, SUPPLY_WORDS)
    score += min(0.8 * len(sup), 1.6)
    rec = keyword_hits(title, RECAP_WORDS)
    score -= min(0.8 * len(rec), 1.6)
    # 최신성 강화 — 오늘/어제 기사가 며칠 전 기사에 밀리지 않도록
    age_days = max(0, (now_kst().date() - item["_dt"].date()).days)
    if age_days == 0:
        score += 3.0
    elif age_days == 1:
        score += 2.0
    elif age_days == 2:
        score += 0.8
    else:
        score -= 1.0 * (age_days - 2)
    return score


def angle_of(title):
    if keyword_hits(title, POLICY_WORDS):
        return ANGLE_POLICY
    if keyword_hits(title, EVENT_WORDS):
        return ANGLE_EVENT
    if keyword_hits(title, SUPPLY_WORDS):
        return ANGLE_SUPPLY
    return ""


def cluster_items(items):
    """제목이 비슷한 기사를 같은 사안으로 묶는다(최신 → 과거 순으로 대표 선정)."""
    clusters = []
    for item in sorted(items, key=lambda x: x["_dt"], reverse=True):
        placed = False
        for cl in clusters:
            if similar(cl["rep"]["title"], item["title"]):
                cl["items"].append(item)
                placed = True
                break
        if not placed:
            clusters.append({"rep": item, "items": [item]})
    return clusters


def score_clusters(clusters):
    """대표 기사에 매체 수·반복 보도 보너스를 더해 클러스터 점수를 확정한다."""
    ranked = []
    for cl in clusters:
        items = cl["items"]
        rep = max(items, key=lambda x: x["_base"])
        outlets = {i["source"] for i in items}
        score = rep["_base"] + min(0.6 * (len(outlets) - 1), 1.8) + min(0.2 * (len(items) - 1), 0.6)
        cl["rep"] = rep
        cl["score"] = score
        cl["outlets"] = len(outlets)
        cl["also"] = len(outlets) - 1
        ranked.append(cl)
    ranked.sort(key=lambda c: (c["score"], c["rep"]["_dt"]), reverse=True)
    return ranked


def pick_for_category(category, per_query_items, max_n=MAX_PER_CATEGORY, exclude_titles=None):
    """검색 주제마다 대표 1건 → 점수순으로 채워 3~5건.

    exclude_titles: 앞선 자산군이 이미 고른 기사 제목들 — 같은 기사가 자산군 사이에
    겹쳐 들어가지 않도록 건너뜁니다.
    """
    all_items = []
    for q in category["queries"]:
        all_items.extend(per_query_items.get(q["q"], []))
    # 카테고리 조건으로 한 번 더 거릅니다(주제어가 다른 낱말 안에 든 기사 방어).
    all_items = [it for it in all_items if title_matches_category(it["title"], category)]
    if not all_items:
        return []
    ranked = score_clusters(cluster_items(all_items))
    chosen = []
    used = set()
    exclude = [str(t or "") for t in (exclude_titles or []) if str(t or "").strip()]
    exclude_keys = {norm_text(t)[:50] for t in exclude}

    def take(cl):
        chosen.append(cl)
        used.add(id(cl))

    def too_close(cl):
        """이미 고른 기사(또는 앞선 자산군이 고른 기사)와 제목이 거의 같으면 건너뛰다."""
        title = cl["rep"]["title"]
        t = cmp_text(title)
        if any(lcs_len(t, cmp_text(c["rep"]["title"])) >= 7 for c in chosen):
            return True
        if norm_text(title)[:50] in exclude_keys:
            return True
        return any(similar(title, ex) for ex in exclude)

    # 1) 검색 주제별 최고 기사 1건씩(주제 편중 방지)
    for q in category["queries"]:
        if len(chosen) >= max_n:
            break
        best = None
        for cl in ranked:
            if id(cl) in used or too_close(cl):
                continue
            if any(i["_query"] == q["q"] for i in cl["items"]):
                best = cl
                break
        if best:
            take(best)
    # 2) 남은 자리는 점수순
    for cl in ranked:
        if len(chosen) >= max_n:
            break
        if id(cl) in used or too_close(cl):
            continue
        take(cl)
    return chosen


def asset_rationale(title, cat_id):
    """제목에 드러난 자산을 기준으로 '이 기사가 어느 신호에 닿는지'를 고른다(추측 없이 구조만)."""
    t = title
    if cat_id == "bond":
        if "환율" in t or "원·달러" in t or "원달러" in t:
            return "원달러 환율은 환율 자산 신호의 직접 입력값"
        if "기준금리" in t or "한은" in t or "한국은행" in t:
            return "기준금리는 채권·환율·리츠 신호에 함께 파급"
        return "국채 금리는 채권 가격의 직접 입력값"
    if cat_id == "metal":
        if "은값" in t or "은 가격" in t or "은 시세" in t:
            return "은값은 SLV 가성비 신호의 직접 입력값"
        return "국제 금값은 GLD 가성비 신호의 직접 입력값"
    if cat_id == "reits":
        if "배당" in t:
            return "리츠 배당은 리츠 신호의 직접 근거"
        return "리츠는 금리·배당에 민감해 리츠 신호의 근거"
    if cat_id == "commodity":
        if "구리" in t or "전기동" in t or "LME" in t:
            return "구리 가격은 경기 민감 원자재 신호의 입력값"
        return "유가는 원자재(원유) 신호의 직접 입력값"
    if cat_id == "stock":
        if "코스피" in t or "KOSPI" in t:
            return "코스피는 국내 주식 신호의 직접 입력값"
        if "나스닥" in t or "NASDAQ" in t:
            return "나스닥은 미장 성장주 신호의 입력값"
        if "S&P" in t or "스탠더드" in t:
            return "S&P500은 미장 주식 신호의 직접 입력값"
        return "주식 신호의 배경 기사"
    if cat_id == "crypto":
        if "이더리움" in t:
            return "이더리움은 크립토 신호의 입력값"
        if "비트코인" in t or "BTC" in t:
            return "비트코인은 크립토 신호의 직접 입력값"
        if "가상자산" in t or "디지털자산" in t or "규제" in t:
            return "가상자산 규제는 크립토 수급·변동성의 배경"
        return "크립토 신호의 배경 기사"
    return "해당 자산군 신호의 배경 기사"


def compose_why(title, cat_id):
    angle = angle_of(title)
    rationale = asset_rationale(title, cat_id)
    return ("%s · %s" % (angle, rationale)) if angle else rationale


def build(previous):
    categories = []
    succeeded = 0
    fallbacks = []
    used_titles = []   # 앞선 자산군이 이미 고른 기사 제목 — 자산군 간 중복 방지
    for cat in CATEGORIES:
        per_query = {}
        for qc in cat["queries"]:
            root = fetch_rss(qc["q"], days=RECENT_DAYS)
            items = parse_items(root, qc["q"], qc["why"], qc.get("must"), days=RECENT_DAYS)
            per_query[qc["q"]] = items
            print("  · %s / %s (3d) → %d건" % (cat["name"], qc["q"], len(items)), file=sys.stderr)
        picked = pick_for_category(cat, per_query, exclude_titles=used_titles)
        if len(picked) < MIN_PER_CATEGORY:
            for qc in cat["queries"]:
                root = fetch_rss(qc["q"], days=WINDOW_DAYS)
                items = parse_items(root, qc["q"], qc["why"], qc.get("must"), days=WINDOW_DAYS)
                per_query[qc["q"]] = items
                print("  · %s / %s (7d 보충) → %d건" % (cat["name"], qc["q"], len(items)), file=sys.stderr)
            picked = pick_for_category(cat, per_query, exclude_titles=used_titles)
        # 최종 표시 순서는 최신 날짜(published) 우선, 같은 날 안에서는 점수순
        picked.sort(key=lambda c: (c["rep"]["published"], c["score"], c["rep"]["_dt"]), reverse=True)
        entries = []
        for cl in picked:
            rep = cl["rep"]
            if not title_matches_category(rep["title"], cat):
                print("  ! %s: 주제어 불일치 기사 제외 — %s" % (cat["name"], rep["title"][:60]), file=sys.stderr)
                continue
            why = compose_why(rep["title"], cat["id"])
            entries.append({
                "title": rep["title"],
                "source": rep["source"],
                "url": rep["url"],
                "published": rep["published"],
                "why": why,
                "also": cl["also"],
            })
        if len(entries) >= MIN_PER_CATEGORY:
            succeeded += 1
            categories.append({"id": cat["id"], "name": cat["name"], "items": entries})
            used_titles.extend(e["title"] for e in entries)
        else:
            old = None
            if previous:
                old = next((c for c in previous.get("categories", []) if c.get("id") == cat["id"]), None)
            if old and len(old.get("items") or []) >= MIN_PER_CATEGORY:
                fallbacks.append(cat["id"])
                categories.append({"id": cat["id"], "name": cat["name"],
                                   "items": old["items"], "fallback": True})
                used_titles.extend(str(it.get("title") or "") for it in old["items"])
                print("  ! %s: 새 기사 부족(%d건) — 직전 수집분 유지" % (cat["name"], len(entries)),
                      file=sys.stderr)
            else:
                categories.append({"id": cat["id"], "name": cat["name"], "items": entries})
                used_titles.extend(e["title"] for e in entries)
                print("  ! %s: 새 기사 부족(%d건)" % (cat["name"], len(entries)), file=sys.stderr)
    return {
        "updatedAt": now_kst().strftime("%Y.%m.%d %H:%M KST"),
        "partial": bool(fallbacks),
        "categories": categories,
    }


def load_previous(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description="사요레이더 뉴스 수집기 (Google News RSS)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "news.json"))
    ap.add_argument("--check", metavar="FILE", help="뉴스를 새로 받지 않고 이 파일의 주제어 오매칭만 점검합니다")
    args = ap.parse_args()

    if args.check:
        data = load_previous(args.check)
        if not data:
            print("!! 뉴스 파일을 읽지 못했습니다: %s" % args.check, file=sys.stderr)
            return 1
        bad = audit_news(data)
        if bad:
            print("!! 주제어 오매칭 의심 기사 %d건" % len(bad), file=sys.stderr)
            for b in bad:
                print("  · [%s] %s" % (b["category"], b["title"][:80]), file=sys.stderr)
            return 1
        dups = cross_category_dups(data)
        if dups:
            print("!! 자산군 간 중복 기사 %d건" % len(dups), file=sys.stderr)
            for d in dups:
                print("  · [%s] %s" % (",".join(d["categories"]), d["title"][:80]), file=sys.stderr)
            return 1
        total = sum(len(c.get("items") or []) for c in data.get("categories", []))
        print("뉴스 주제어 점검 통과 — %s (기사 %d건, 오매칭 0건, 자산군 간 중복 0건)" % (args.check, total), file=sys.stderr)
        return 0

    previous = load_previous(args.out)
    print("뉴스 수집 시작 — 최근 %d일, Google News RSS" % WINDOW_DAYS, file=sys.stderr)
    data = build(previous)

    total = sum(len(c.get("items") or []) for c in data["categories"])
    # '새로 받은' 카테고리만 센다 — 직전 수집분을 그대로 쓴 카테고리(fallback)는 성공이 아니다.
    fresh_cats = sum(1 for c in data["categories"]
                     if len(c.get("items") or []) >= MIN_PER_CATEGORY and not c.get("fallback"))
    if fresh_cats < 3:
        print("!! 수집 실패 — 새로 받은 카테고리 %d/6, 기사 %d건. 이전 news.json 을 그대로 둡니다." % (fresh_cats, total),
              file=sys.stderr)
        return 1

    # 저장 전 오매칭 감시 — 한 건이라도 자산군 주제어와 맞지 않으면 파일을 쓰지 않는다.
    mismatches = audit_news(data)
    if mismatches:
        print("!! 주제어 오매칭 기사 %d건 — news.json 을 그대로 둡니다." % len(mismatches), file=sys.stderr)
        for b in mismatches:
            print("  · [%s] %s" % (b["category"], b["title"][:80]), file=sys.stderr)
        return 1

    # 저장 전 자산군 간 중복 감시 — 다른 자산군에 이미 들어간 기사가 또 있으면 파일을 쓰지 않는다.
    dups = cross_category_dups(data)
    if dups:
        print("!! 자산군 간 중복 기사 %d건 — news.json 을 그대로 둡니다." % len(dups), file=sys.stderr)
        for d in dups:
            print("  · [%s] %s" % (",".join(d["categories"]), d["title"][:80]), file=sys.stderr)
        return 1

    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, args.out)
    print("저장 완료 — %s (새로 받은 카테고리 %d/6, 기사 %d건)" % (args.out, fresh_cats, total), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
