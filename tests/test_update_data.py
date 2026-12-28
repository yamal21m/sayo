"""update_data.py 스키마·실패 분기 단위 검증.

  실행: python3 tests/test_update_data.py
  (네트워크가 필요 없는 검증만 담았습니다. 실제 수집은 update_data.py 실행으로 확인)

  1) data.json 스키마 — status / cryptoFng·kimchi asof·stale / VIX 등 asof 확정 /
     SGOV 코멘트 / s1~s4 합계 == score / NaN 0건
  2) 미국장 마감(16:00 ET) 확정 종가 판정 함수
  3) 주요 소스 전부 실패 → status.degraded True + sys.exit(1)
"""
import json
import math
import os
import shutil
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone, timedelta

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import update_data as u  # noqa: E402

KST = timezone(timedelta(hours=9))
FAILS = []


def check(name, cond, detail=""):
  print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" — {detail}"))
  if not cond:
    FAILS.append(name)


def has_numeric(v):
  return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_us_close_date(label, obj, now_et=None):
  """미국 지수 asof 가 '장 마감 전 당일 일봉'을 종가로 쓰고 있지 않은지 확인."""
  if not isinstance(obj, dict) or not obj.get("asof"):
    check(f"{label} asof 존재", False, obj)
    return
  y, m, d = [int(x) for x in str(obj["asof"]).split("-")]
  check(
      f"{label} asof {obj['asof']} 확정 종가",
      u.us_daily_bar_confirmed(datetime(y, m, d).date(), now_et),
      "미국장 마감 전 당일 일봉이 종가로 쓰였습니다",
  )


def validate_schema(path):
  with open(path, encoding="utf-8") as f:
    raw = f.read()
  data = json.loads(raw)
  check("data.json NaN 문자열 0건", "NaN" not in raw)
  check("NaN 값 0건", "NaN" not in json.dumps(data))

  for key in ("updatedAt", "updatedAtTs", "updatedAtISO", "categories", "ratios", "market", "status"):
    check(f"data.json 키 {key}", key in data, list(data.keys()))

  st = data.get("status") or {}
  check("status.degraded 는 bool", isinstance(st.get("degraded"), bool), st.get("degraded"))
  check("status.failed 는 list", isinstance(st.get("failed"), list), type(st.get("failed")))
  src = st.get("sources") or {}
  check("status.sources.total > 0", has_numeric(src.get("total")) and src.get("total") > 0, src)
  check(
      "status.sources.failed == len(status.failed)",
      src.get("failed") == len(st.get("failed") or []),
      src,
  )

  market = data.get("market") or {}
  for key in ("cryptoFng", "kimchi"):
    obj = market.get(key) or {}
    check(f"{key}.asof 존재", bool(obj.get("asof")), obj)
    check(f"{key}.stale 는 bool", isinstance(obj.get("stale"), bool), obj.get("stale"))

  for key in ("vix", "move", "gvz", "ovx"):
    obj = market.get(key) or {}
    check_us_close_date(key, obj)
    check(f"{key}.closeConfirmed", obj.get("closeConfirmed") is True, obj)

  total = 0
  for cat in data.get("categories") or []:
    for it in cat.get("items") or []:
      total += 1
      label = f"{cat.get('id')}/{it.get('ticker')}"
      parts = [it.get(k) for k in ("s1", "s2", "s3", "s4")]
      check(
          f"[{label}] s1~s4 합계 == score",
          all(has_numeric(p) for p in parts) and round(sum(parts)) == round(it.get("score", -1)),
          f"{parts} vs {it.get('score')}",
      )
      check(f"[{label}] asof 존재", bool(it.get("asof")), it.get("asof"))
  check("종목 20개", total >= 20, total)

  sgov = next(
      (it for cat in data["categories"] for it in cat["items"] if it.get("ticker") == "SGOV"),
      None,
  )
  comment = (sgov or {}).get("comment", "")
  check(
      "SGOV 코멘트에 '추격 매수' 없음",
      sgov is not None and "추격 매수" not in comment,
      comment,
  )
  check("SGOV 코멘트에 파킹 안내", "파킹" in comment, comment)

  # 비트코인 현물 ETF 자금 흐름 — 실측 표에서 받은 값만 담기는지
  etf = data.get("etfFlows")
  check("etfFlows 존재", isinstance(etf, dict), type(etf).__name__)
  if isinstance(etf, dict):
    asof = str(etf.get("asof") or "")
    asof_parts = asof.split("-")
    check(
        "etfFlows.asof 는 YYYY-MM-DD",
        len(asof_parts) == 3 and all(p.isdigit() for p in asof_parts),
        asof,
    )
    check("etfFlows.unit == '$M'", etf.get("unit") == "$M", etf.get("unit"))
    check("etfFlows.source", bool(etf.get("source")), etf.get("source"))
    days = etf.get("days") or []
    check("etfFlows.days 7~12거래일", isinstance(days, list) and 7 <= len(days) <= 12, len(days))
    check(
        "etfFlows.days 정렬·total 숫자",
        all(
            isinstance(d, dict) and has_numeric(d.get("total")) and isinstance(d.get("date"), str)
            for d in days
        )
        and [d["date"] for d in days] == sorted(d["date"] for d in days),
        [d.get("date") for d in days if not isinstance(d, dict)],
    )
    latest = etf.get("latest") or {}
    check(
        "etfFlows.latest == days 마지막 행",
        bool(days) and latest.get("date") == days[-1].get("date") and latest.get("total") == days[-1].get("total"),
        latest,
    )
    main = latest.get("main") or {}
    check(
        "etfFlows 주요 종목 5개 키",
        all(t in main for t in ("IBIT", "FBTC", "BITB", "TBIT", "GBTC")),
        sorted(main.keys()),
    )
    streak = etf.get("streak") or {}
    check("etfFlows.streak.dir", streak.get("dir") in ("in", "out", "flat"), streak)
    check("etfFlows.streak.days 숫자", has_numeric(streak.get("days")), streak)
    check("etfFlows.stale 는 bool", isinstance(etf.get("stale"), bool), etf.get("stale"))

  # 글로벌 ETF 자금 흐름 — 자산별(etfFlowsByAsset) 스키마·하위 호환
  etf_map = data.get("etfFlowsByAsset")
  check("etfFlowsByAsset 존재", isinstance(etf_map, dict), type(etf_map).__name__)
  if isinstance(etf_map, dict):
    order = etf_map.get("order") or []
    assets = etf_map.get("assets") or {}
    check("etfFlowsByAsset.order 10자산", len(order) == 10, order)
    check(
        "etfFlowsByAsset 자산 키 == order",
        set(assets.keys()) == set(order),
        sorted(assets.keys()),
    )
    for aid in order:
      snap = assets.get(aid) or {}
      days_a = snap.get("days") or []
      check(f"[ETF {aid}] days 7~12거래일", isinstance(days_a, list) and 7 <= len(days_a) <= 12, len(days_a))
      check(
          f"[ETF {aid}] days 정렬·total 숫자",
          all(
              isinstance(d, dict) and has_numeric(d.get("total")) and isinstance(d.get("date"), str)
              for d in days_a
          )
          and [d["date"] for d in days_a] == sorted(d["date"] for d in days_a),
          [d.get("date") for d in days_a],
      )
      latest_a = snap.get("latest") or {}
      check(
          f"[ETF {aid}] latest == 마지막 행",
          bool(days_a) and latest_a.get("date") == days_a[-1].get("date")
          and latest_a.get("total") == days_a[-1].get("total"),
          latest_a,
      )
      check(f"[ETF {aid}] unit $M", snap.get("unit") == "$M", snap.get("unit"))
      check(f"[ETF {aid}] source", bool(snap.get("source")), snap.get("source"))
      check(f"[ETF {aid}] asof == latest.date", snap.get("asof") == latest_a.get("date"), snap.get("asof"))
      check(f"[ETF {aid}] stale 는 bool", isinstance(snap.get("stale"), bool), snap.get("stale"))
      check(
          f"[ETF {aid}] streak.dir",
          (snap.get("streak") or {}).get("dir") in ("in", "out", "flat"),
          snap.get("streak"),
      )
      if aid in ("BTC", "ETH", "SOL"):
        check(f"[ETF {aid}] 출처 Farside", snap.get("source") == "Farside Investors", snap.get("source"))
        check(
            f"[ETF {aid}] 발행사 칩 키 존재",
            all(t in (snap.get("latest") or {}).get("main", {}) for t in (snap.get("mainTickers") or [])),
            snap.get("mainTickers"),
        )
      else:
        check(f"[ETF {aid}] 출처 State Street", snap.get("source") == "State Street SPDR", snap.get("source"))
        check(f"[ETF {aid}] 운용자산(aum) 숫자", has_numeric(snap.get("aum")), snap.get("aum"))
        check(f"[ETF {aid}] NAV 숫자", has_numeric(snap.get("nav")), snap.get("nav"))
    check(
        "etfFlows 는 etfFlowsByAsset.BTC 와 같은 값(하위 호환)",
        isinstance(etf, dict) and assets.get("BTC", {}).get("asof") == etf.get("asof"),
        (assets.get("BTC", {}).get("asof"), etf.get("asof") if isinstance(etf, dict) else None),
    )

  # 비트코인 MVRV Z-Score — Explore21 공개 데이터에서 받은 값만 담기는지
  mvrv = data.get("mvrvZScore")
  check("mvrvZScore 존재", isinstance(mvrv, dict), type(mvrv).__name__)
  if isinstance(mvrv, dict):
    date = str(mvrv.get("date") or "")
    date_parts = date.split("-")
    check(
        "mvrvZScore.date 는 YYYY-MM-DD",
        len(date_parts) == 3 and all(p.isdigit() for p in date_parts),
        date,
    )
    check("mvrvZScore.value 숫자", has_numeric(mvrv.get("value")), mvrv.get("value"))
    check(
        "mvrvZScore.value 범위(-1~10)",
        has_numeric(mvrv.get("value")) and -1 <= mvrv["value"] <= 10,
        mvrv.get("value"),
    )
    check("mvrvZScore.source", bool(mvrv.get("source")), mvrv.get("source"))
    check(
        "mvrvZScore.chartUrl 출처 링크",
        str(mvrv.get("chartUrl") or "").startswith("https://charts.explore21.com/"),
        mvrv.get("chartUrl"),
    )
    check("mvrvZScore.license CC BY 4.0", mvrv.get("license") == "CC BY 4.0", mvrv.get("license"))
    check("mvrvZScore.stale 는 bool", isinstance(mvrv.get("stale"), bool), mvrv.get("stale"))


def test_us_close_guard():
  et = u.US_EASTERN
  cases = [
      ("09:00 ET 당일", datetime(2026, 12, 1, 9, 0, tzinfo=et), (2026, 12, 1), False),
      ("15:59 ET 당일", datetime(2026, 12, 1, 15, 59, tzinfo=et), (2026, 12, 1), False),
      ("16:05 ET 당일", datetime(2026, 12, 1, 16, 5, tzinfo=et), (2026, 12, 1), True),
      ("23:00 ET 당일", datetime(2026, 12, 1, 23, 0, tzinfo=et), (2026, 12, 1), True),
      ("전일 bar", datetime(2026, 12, 1, 9, 0, tzinfo=et), (2026, 11, 28), True),
      ("미래 bar", datetime(2026, 12, 1, 9, 0, tzinfo=et), (2026, 12, 2), False),
  ]
  for name, now_et, date_parts, want in cases:
    got = u.us_daily_bar_confirmed(datetime(*date_parts).date(), now_et)
    check(f"확정 종가 판정 — {name}", got is want, f"{got} != {want}")


def test_news_topic_filter():
  """뉴스 주제어 오매칭 — 주제어가 다른 낱말 안에 들어간 기사는 버립니다(네트워크 불필요)."""
  import news_fetch as nf
  cases = [
      ("생모리츠 호텔 기사 → 리츠 아님",
       "Wes Anderson, Kulm Hotel 생모리츠에 기발한 영화 속 세계를 구현하다", [["리츠", "REIT"]], False),
      ("구리시 지자체 기사 → 구리 아님",
       "구리시, 2027년 1월 1일부터 종량제 봉투 등 판매가격 인상", [["구리", "전기동", "LME"]], False),
      ("한화리츠 금리 기사 → 리츠 맞음",
       "美 금리인상에 부동산株 뒷걸음…한화리츠 5%↓", [["리츠", "REIT"]], True),
      ("구리 가격 기사 → 구리 맞음",
       "구리 가격 사상 최고…LME 재고 급감", [["구리", "전기동", "LME"]], True),
      ("유가증권 → 유가 아님",
       "유가증권시장 상장 규정 개정", [["유가", "원유", "WTI", "브렌트"]], False),
      ("메리츠증권 기사 → 리츠 아님",
       "메리츠증권, 4분기 실적 시장 전망치 상회", [["리츠", "REIT"]], False),
      ("리츠칼튼 호텔 기사 → 리츠 아님",
       "리츠칼튼 서울, 크리스마스 시즌 뷔페 선보여", [["리츠", "REIT"]], False),
      ("유가족 기사 → 유가 아님",
       "이태원 참사 유가족 간담회 열려", [["유가", "원유", "WTI", "브렌트"]], False),
      ("유가공 기사 → 유가 아님",
       "국산 유가공품 수출 10% 증가", [["유가", "원유", "WTI", "브렌트"]], False),
      ("국제유가 기사 → 유가 맞음",
       "국제유가, 중동 긴장 완화 속 혼조", [["유가", "원유", "WTI", "브렌트"]], True),
  ]
  for name, title, must, want in cases:
    got = nf.matches_must(title, must)
    check(f"뉴스 주제어 필터 — {name}", got is want, f"{got} != {want}")

  # 카테고리 2중 방어 + 오매칭 감시 — 자산군과 맞지 않는 기사를 찾아냅니다
  reits_cat = next(c for c in nf.CATEGORIES if c["id"] == "reits")
  check("뉴스 카테고리 방어 — 한화리츠는 리츠", nf.title_matches_category("美 금리인상에 한화리츠 5%↓", reits_cat) is True)
  check("뉴스 카테고리 방어 — 메리츠증권은 리츠 아님",
        nf.title_matches_category("메리츠증권, 자사주 매입 결정", reits_cat) is False)
  fake = {"categories": [{"id": "reits", "items": [
      {"title": "한화리츠, 배당 확대"},
      {"title": "메리츠화재, 실적 발표"},
  ]}]}
  bad = nf.audit_news(fake)
  check("뉴스 오매칭 감시 — 어긋난 기사만 찾음", len(bad) == 1 and "메리츠" in bad[0]["title"], str(bad))

  # 자산군 간 중복 — 한 기사가 두 자산군 조건(bond '국채', stock 'S&P')을 모두 만족해도 한 곳에만
  dup_title = "S&P500 선물, 트럼프 대중 반도체 수출 규제법 수용에 하락…美 국채금리↓"
  dup = {"categories": [
      {"id": "bond", "items": [{"title": dup_title}]},
      {"id": "stock", "items": [{"title": dup_title}]},
  ]}
  check("뉴스 자산군 간 중복 감시 — 같은 기사 잡음", len(nf.cross_category_dups(dup)) == 1,
        str(nf.cross_category_dups(dup)))
  ok = {"categories": [
      {"id": "bond", "items": [{"title": dup_title}]},
      {"id": "stock", "items": [{"title": "코스피, 외국인 순매도에 하락 마감"}]},
  ]}
  check("뉴스 자산군 간 중복 감시 — 다르면 0건", len(nf.cross_category_dups(ok)) == 0)
  now = nf.now_kst()

  def mk(title, q):
    item = {"title": title, "source": "테스트", "url": "https://example.com/" + q,
            "published": now.strftime("%Y-%m-%d"), "why": "w", "_query": q}
    item["_dt"] = now
    item["_key"] = nf.norm_text(title)
    item["_base"] = nf.base_score(item)
    return item

  stock_cat = next(c for c in nf.CATEGORIES if c["id"] == "stock")
  per_query = {
      "코스피": [mk("코스피, 외국인 순매도에 하락 마감", "코스피")],
      "S&P500": [mk(dup_title, "S&P500")],
      "나스닥": [mk("나스닥, 기술주 강세에 사상 최고", "나스닥")],
  }
  picked_no_ex = nf.pick_for_category(stock_cat, per_query)
  picked_ex = nf.pick_for_category(stock_cat, per_query, exclude_titles=[dup_title])
  titles_no_ex = [c["rep"]["title"] for c in picked_no_ex]
  titles_ex = [c["rep"]["title"] for c in picked_ex]
  check("뉴스 자산군 간 중복 — 제외 없이는 중복 기사 선택", dup_title in titles_no_ex, str(titles_no_ex))
  check("뉴스 자산군 간 중복 — 앞 자산군 기사는 제외", dup_title not in titles_ex and len(titles_ex) == 2,
        str(titles_ex))
  check("뉴스 자산군 간 중복 — news_fetch 저장 전 감시", len(nf.cross_category_dups({"categories": [
      {"id": "bond", "items": [{"title": dup_title}]},
      {"id": "stock", "items": [{"title": dup_title}]},
  ]})) == 1)

  # 실제 news.json — 6개 자산군 · 오매칭 0건 · 자산군 사이 중복 기사 0건
  news_path = os.path.join(ROOT, "news.json")
  if os.path.exists(news_path):
    with open(news_path, "r", encoding="utf-8") as f:
      news = json.load(f)
    cats = news.get("categories") or []
    check("news.json — 자산군 6개", len(cats) == 6, str([c.get("id") for c in cats]))
    for c in cats:
      check(f"news.json — {c.get('id')} 기사 3건 이상", len(c.get("items") or []) >= nf.MIN_PER_CATEGORY,
            str(len(c.get("items") or [])))
    mism = nf.audit_news(news)
    check("news.json — 주제어 오매칭 0건", len(mism) == 0, str(mism[:3]))
    seen_titles = {}
    for c in cats:
      for it in c.get("items") or []:
        key = nf.norm_text(str(it.get("title") or ""))[:50]
        if key:
          seen_titles.setdefault(key, set()).add(c.get("id"))
    cross = [k for k, v in seen_titles.items() if len(v) > 1]
    check("news.json — 자산군 간 중복 기사 0건", len(cross) == 0, str(cross[:3]))


def test_etf_flow_parser():
  """Farside 표 파싱 — 괄호 음수·'-' 미집계·열 순서 검증(네트워크 불필요)."""
  names = [name for name, _ in u.ETF_FLOW_ISSUERS]
  head = "<tr>" + "<th>&nbsp;</th>" + "".join(
      f'<th><img alt="{n}"></th>' for n in names
  ) + "<th>&nbsp;</th></tr>"

  def row(date, vals, total):
    cells = "".join(f"<td>{v}</td>" for v in vals)
    return f"<tr><td>{date}</td>{cells}<td>{total}</td></tr>"

  zeros = ["0.0"] * (len(names) - 2)
  html = (
      '<table class="etf">' + head
      + row("07 Dec 2026", ["(119.6)", "340.4"] + zeros, "214.0")
      + row("04 Dec 2026", ["(528.4)", "-"] + zeros, "(535.7)")
      + "<tr><td>Total</td>" + "<td>1</td>" * (len(names) + 1) + "</tr>"
      + "</table>"
  )
  days = u._parse_etf_flow_table(html)
  day_names = [d["date"] for d in days]
  check("ETF 파싱 — 거래일 2행(Total 행 제외)", len(days) == 2, len(days))
  check("ETF 파싱 — 날짜 오름차순 정렬", day_names == sorted(day_names), day_names)
  check("ETF 파싱 — 괄호는 음수", days[0]["total"] == -535.7, days[0]["total"])
  check("ETF 파싱 — IBIT 값", days[1]["flows"]["IBIT"] == -119.6, days[1]["flows"]["IBIT"])
  check("ETF 파싱 — '-'는 미집계(None)", days[0]["flows"]["FBTC"] is None,
        days[0]["flows"]["FBTC"])
  check("ETF 파싱 — 미집계 티커 기록", days[0]["missing"] == ["FBTC"], days[0]["missing"])

  broken = html.replace('alt="Fidelity"', 'alt="Other"', 1)
  try:
    u._parse_etf_flow_table(broken)
    check("ETF 파싱 — 열 순서가 다르면 거부", False, "거부하지 않음")
  except Exception:
    check("ETF 파싱 — 열 순서가 다르면 거부", True)


def test_farside_multi_asset_parser():
  """Farside ETH·SOL 표 파싱 — 티커 행 우선 검증·발행사 alt 중복·미집계 처리."""
  eth_tickers = ["ETHA", "ETHB", "FETH"]
  eth_alts = ["Blackrock", "Blackrock", "Fidelity"]

  def table(tickers, alts, rows):
    head = "<tr>" + "<th>&nbsp;</th>" + "".join(
        '<th><img alt="%s"></th>' % a for a in alts
    ) + "<th>&nbsp;</th></tr>"
    tick = "<tr>" + "<td>&nbsp;</td>" + "".join(
        "<td>%s</td>" % t for t in tickers
    ) + "<td>&nbsp;</td></tr>"
    body = ""
    for date, vals, total in rows:
      body += "<tr><td>%s</td>%s<td>%s</td></tr>" % (
          date, "".join("<td>%s</td>" % v for v in vals), total
      )
    return '<table class="etf">' + head + tick + body + "</table>"

  html = table(eth_tickers, eth_alts, [
      ("07 Dec 2026", ["27.7", "(30.8)", "(11.2)"], "(33.6)"),
      ("04 Dec 2026", ["(63.7)", "-", "0.0"], "(70.0)"),
  ])
  days = u._parse_etf_flow_table(html, eth_tickers, eth_alts)
  check("ETH 파싱 — 거래일 2행", len(days) == 2, len(days))
  check("ETH 파싱 — 합계 음수(괄호)", days[0]["total"] == -70.0, days[0]["total"])
  check("ETH 파싱 — ETHA 값", days[1]["flows"]["ETHA"] == 27.7, days[1]["flows"])
  check("ETH 파싱 — '-' 미집계", days[0]["flows"]["ETHB"] is None, days[0]["flows"])
  check("ETH 파싱 — 미집계 티커 기록", days[0]["missing"] == ["ETHB"], days[0]["missing"])

  # 발행사 로고 alt 가 중복(Blackrock 2개)이어도 티커 행이 있으면 그대로 읽습니다
  check("ETH 파싱 — alt 중복 허용", days[1]["flows"]["ETHB"] == -30.8, days[1]["flows"])

  # 티커 표기만 바뀌고(펀드 이름 변경) 발행사 열 순서가 그대로면 같은 열로 읽습니다
  #   — 2026-12-14 ARKB → TBIT 개명 때 Farside 표가 이렇게 바뀌었습니다.
  renamed = table(["XXXX", "ETHB", "ETHA"], eth_alts, [
      ("07 Dec 2026", ["1", "2", "3"], "6"),
  ])
  days_r = u._parse_etf_flow_table(renamed, eth_tickers, eth_alts)
  check("ETH 파싱 — 티커 개명은 alt 순서로 허용", days_r[0]["flows"]["ETHA"] == 1,
        days_r[0]["flows"])

  # 티커 순서도 발행사 순서도 바뀌면 수치를 붙이지 않고 거부합니다
  broken = table(["FETH", "ETHB", "ETHA"], ["Fidelity", "Blackrock", "Blackrock"], [
      ("07 Dec 2026", ["1", "2", "3"], "6"),
  ])
  try:
    u._parse_etf_flow_table(broken, eth_tickers, eth_alts)
    check("ETH 파싱 — 열 순서가 다르면 거부", False, "거부하지 않음")
  except Exception:
    check("ETH 파싱 — 열 순서가 다르면 거부", True)

  # 실제 설정값이 자산별로 준비돼 있는지(오타·빈 목록 방지)
  by_id = {m["id"]: m for m in u.ETF_ASSETS}
  check("ETF 자산 10종 등록", len(u.ETF_ASSETS) == 10, list(by_id))
  for aid in ("BTC", "ETH", "SOL"):
    check(f"{aid} 티커/발행사 목록 존재", len(by_id[aid]["tickers"]) == len(by_id[aid]["alts"]), aid)
  check("ETH 주요 발행사", by_id["ETH"]["main"] == ["ETHA", "FETH", "ETHE", "ETHW"], by_id["ETH"]["main"])


def test_ssga_parser():
  """SPDR 엑셀 파싱 — 순유입 계산·결측 행 건너뜀·분할 가드·티커 검증(네트워크 불필요)."""
  import io
  import openpyxl

  def build(rows, ticker="SPY"):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Fund Name:", "Test SPDR Fund"])
    ws.append(["Ticker Symbol:", ticker])
    ws.append([])
    ws.append(["Date", "NAV", "Shares Outstanding", "Total Net Assets"])
    for r in rows:
      ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

  # 1,000,000주씩 늘고 NAV 100 → 매일 +100.0 $M
  base = [("19-Nov-2026", 100.0, 5_000_000), ("20-Nov-2026", 100.0, 6_000_000),
          ("23-Nov-2026", 100.0, 7_000_000), ("24-Nov-2026", 100.0, 8_000_000),
          ("25-Nov-2026", 100.0, 9_000_000), ("27-Nov-2026", 100.0, 10_000_000),
          ("30-Nov-2026", 100.0, 11_000_000), ("01-Dec-2026", 100.0, 12_000_000),
          ("02-Dec-2026", 100.0, 13_000_000), ("03-Dec-2026", 100.0, 14_000_000),
          ("04-Dec-2026", 100.0, 15_000_000), ("07-Dec-2026", 100.0, 16_000_000)]
  days, guarded = u._parse_ssga_nav_history(build(base), expect_ticker="SPY")
  check("SPDR 파싱 — 첫날 제외 11일", len(days) == 11, len(days))
  check("SPDR 파싱 — 순유입 100.0 $M", days[-1]["total"] == 100.0, days[-1])
  check("SPDR 파싱 — 날짜 오름차순", [d["date"] for d in days] == sorted(d["date"] for d in days), days)
  check("SPDR 파싱 — 가드 없음", guarded is False, guarded)

  # NAV 가 빈 행(휴장·미확정)은 그날을 건너뜁니다
  with_gap = [r for r in base if r[0] != "04-Dec-2026"] + [("04-Dec-2026", None, 15_500_000)]
  days_gap, _ = u._parse_ssga_nav_history(build(with_gap), expect_ticker="SPY")
  check("SPDR 파싱 — NAV 결측일 제외", all(d["date"] != "2026-12-04" for d in days_gap), [d["date"] for d in days_gap])

  # 하루에 발행주식수가 2배로 뛰면(액면분할) 그날은 계산하지 않고 가드 표시
  split = base + [("08-Dec-2026", 50.0, 32_000_000)]
  days_split, guarded_split = u._parse_ssga_nav_history(build(split), expect_ticker="SPY")
  check("SPDR 파싱 — 분할일 가드", guarded_split is True, guarded_split)
  check("SPDR 파싱 — 분할일 미계산", all(d["date"] != "2026-12-08" for d in days_split), [d["date"] for d in days_split])

  # 다른 펀드 파일이면 거부
  try:
    u._parse_ssga_nav_history(build(base, ticker="GLD"), expect_ticker="SPY")
    check("SPDR 파싱 — 다른 티커 파일 거부", False, "거부하지 않음")
  except Exception:
    check("SPDR 파싱 — 다른 티커 파일 거부", True)

  # 열 이름이 없는 엑셀이면 거부
  wb = openpyxl.Workbook()
  ws = wb.active
  ws.append(["Fund Name:", "Broken"])
  buf = io.BytesIO()
  wb.save(buf)
  try:
    u._parse_ssga_nav_history(buf.getvalue())
    check("SPDR 파싱 — 헤더 없는 파일 거부", False, "거부하지 않음")
  except Exception:
    check("SPDR 파싱 — 헤더 없는 파일 거부", True)


def test_flow_keep_previous():
  """수집 실패 시 직전 스냅샷 유지 — 추정치를 만들지 않는지."""
  prev = {"asof": "2026-12-05", "days": [{"date": "2026-12-05", "total": 1.0}]}
  kept = u._keep_previous(prev, "HTTP 503")
  check("실패 시 직전값 유지", kept is not None and kept["stale"] is True, kept)
  check("실패 사유 기록", kept["staleReason"] == "HTTP 503", kept)
  check("직전값 없으면 None", u._keep_previous(None, "HTTP 503") is None)


def test_mvrv_parser():
  """Explore21 MVRV 응답 파싱 — 지표 id 검증·결측 거부·음수 허용(네트워크 불필요)."""
  payload = {
      "metric": {"id": "bitcoin-mvrv-z-score"},
      "as_of_block": 979271,
      "license": "CC BY 4.0",
      "data": [{"date": "2026-12-07", "mvrv_z_score": -0.13474, "btc_close_usd": 47408.34}],
  }
  parsed = u._parse_mvrv_payload(payload)
  check("MVRV 파싱 — 날짜", parsed["date"] == "2026-12-07", parsed["date"])
  check("MVRV 파싱 — 음수 값 유지", parsed["value"] == -0.13474, parsed["value"])
  check("MVRV 파싱 — BTC 종가", parsed["btcCloseUsd"] == 47408.34, parsed["btcCloseUsd"])
  check("MVRV 파싱 — as_of_block", parsed["asOfBlock"] == 979271, parsed["asOfBlock"])

  # 여러 행이 오면 마지막 유효 행을 쓴니다 (latest 응답은 보통 1행)
  multi = dict(payload, data=payload["data"] + [
      {"date": "2026-12-08", "mvrv_z_score": None, "btc_close_usd": None},
  ])
  check("MVRV 파싱 — 결측 행은 건너뜀", u._parse_mvrv_payload(multi)["date"] == "2026-12-07",
        u._parse_mvrv_payload(multi)["date"])

  bad_metric = dict(payload, metric={"id": "bitcoin-price"})
  try:
    u._parse_mvrv_payload(bad_metric)
    check("MVRV 파싱 — 다른 지표 id 거부", False, "거부하지 않음")
  except Exception:
    check("MVRV 파싱 — 다른 지표 id 거부", True)

  try:
    u._parse_mvrv_payload({"metric": {"id": "bitcoin-mvrv-z-score"}, "data": []})
    check("MVRV 파싱 — 빈 응답 거부", False, "거부하지 않음")
  except Exception:
    check("MVRV 파싱 — 빈 응답 거부", True)


def test_trend_trap():
  """가치함정 라벨 3케이스 — 5년 이력 없음 / TLT형(추세 하락) / SPY형(정상)."""
  # 1) 5년 이력이 없으면 라벨 없음(추정 금지)
  tiger = {"ticker": "TIGER리츠", "maDiff": -8.77, "ret1y": -10.0, "ret5y": None,
           "mddPct": 20.22, "rsi": 45.5, "boxPos": 0.063}
  it = u.apply_score(dict(tiger), "kr", {})
  check("가치함정 — 5년 이력 없음 → 라벨 없음", it["trap"] is False and it["trapBasis"] is None, it)

  # 2) TLT형 — 5년 -35%, 200일선 아래, 1년 마이너스 → 라벨
  tlt = {"ticker": "TLT", "maDiff": -1.98, "ret1y": -5.0, "ret5y": -35.2,
         "mddPct": 8.0, "rsi": 58.4, "boxPos": 0.359}
  it = u.apply_score(dict(tlt), "bonds", {})
  check("가치함정 — TLT형 → 라벨 있음", it["trap"] is True, it)
  check("가치함정 — 근거 문자열", str(it["trapBasis"]).startswith("5년 -35.2%"), it["trapBasis"])

  # 3) SPY형 — 5년 플러스·1년 플러스 → 라벨 없음
  spy = {"ticker": "SPY", "maDiff": -1.28, "ret1y": 12.0, "ret5y": 80.0,
         "mddPct": 7.14, "rsi": 46.4, "boxPos": 0.63}
  it = u.apply_score(dict(spy), "us", {})
  check("가치함정 — SPY형 → 라벨 없음", it["trap"] is False, it)

  # 4) 크립토·파킹 ETF는 라벨 대상 제외
  btc = {"ticker": "BTC", "maDiff": -32.0, "ret1y": -47.0, "ret5y": -20.0,
         "mddPct": 50.6, "rsi": 25.0, "boxPos": 0.09}
  it = u.apply_score(dict(btc), "crypto", {"mvrv_z": {"date": "2026-12-07", "value": -0.13, "stale": False}})
  check("가치함정 — 크립토 제외", it["trap"] is False, it)
  sgov = {"ticker": "SGOV", "maDiff": 1.17, "ret1y": 4.0, "ret5y": 10.0,
          "mddPct": 0.22, "rsi": 40.4, "boxPos": 0.938}
  it = u.apply_score(dict(sgov), "bonds", {})
  check("가치함정 — 파킹 ETF 제외", it["trap"] is False, it)


def test_crypto_score():
  """크립토 새 산식 — BTC 96점·ETH 89·SOL 95(2026-12-08 값), 4축 배점 확인."""
  # '오늘'을 고정합니다 — 실제 날짜로 두면 MVRV 3일 신선도(MVRV_STALE_DAYS)를 넘겨
  # 다음 주부터 이 테스트가 시간이 지나며 깨집니다(12-14 확인: 4건 실패).
  ctx = {"mvrv_z": {"date": "2026-12-07", "value": -0.13474, "stale": False},
         "today": datetime(2026, 12, 8).date()}
  btc = {"ticker": "BTC", "asof": "2026-12-08", "maDiff": -32.01, "mddPct": 50.61,
         "rsi": 25.0, "boxPos": 0.09, "ret1y": -47.2, "ret5y": None}
  it = u.apply_score(dict(btc), "crypto", ctx)
  check("크립토 — BTC 96점", it["score"] == 96, it["score"])
  check("크립토 — BTC 배점 40/20/15/21", [it["s1"], it["s2"], it["s3"], it["s4"]] == [40, 20, 15, 21],
        [it["s1"], it["s2"], it["s3"], it["s4"]])
  check("크립토 — BTC 4축 이름", [a["name"] for a in it["axes"]] == ["MVRV Z", "반감기 사이클", "200일선", "가격 위치"], it["axes"])
  check("크립토 — 반감기 경과 개월 기록", isinstance(it.get("halvingMonths"), (int, float)), it.get("halvingMonths"))
  check("크립토 — 코멘트에 MVRV 인용", "MVRV Z" in it["comment"], it["comment"])

  eth = {"ticker": "ETH", "asof": "2026-12-08", "maDiff": -29.5, "mddPct": 56.47,
         "rsi": 27.2, "boxPos": 0.065, "ret1y": -53.3}
  it = u.apply_score(dict(eth), "crypto", ctx)
  check("크립토 — ETH 89점", it["score"] == 89, it["score"])
  check("크립토 — ETH 배점 24/20/25/20", [it["s1"], it["s2"], it["s3"], it["s4"]] == [24, 20, 25, 20],
        [it["s1"], it["s2"], it["s3"], it["s4"]])

  sol = {"ticker": "SOL", "asof": "2026-12-08", "maDiff": -30.24, "mddPct": 58.86,
         "rsi": 33.0, "boxPos": 0.042, "ret1y": -54.7}
  it = u.apply_score(dict(sol), "crypto", ctx)
  check("크립토 — SOL 95점", it["score"] == 95, it["score"])
  check("크립토 — SOL 표본 안내", it.get("sampleNote") == "표본 1사이클 — 참고용", it.get("sampleNote"))

  # MVRV 결측 시 대체 산식(재정규화) — 나머지 60점을 100점으로
  stale = u.apply_score(dict(btc), "crypto", {"mvrv_z": {"date": "2026-12-01", "value": -0.13, "stale": False}})
  check("크립토 — MVRV 결측 폴백 플래그", stale["mvrvFallback"] is True, stale.get("mvrvFallback"))
  check("크립토 — 폴백 점수 93(56/60 재정규화)", stale["score"] == 93, stale["score"])
  check("크립토 — 폴백 s1~s4 합계 == score", sum([stale["s1"], stale["s2"], stale["s3"], stale["s4"]]) == stale["score"],
        [stale["s1"], stale["s2"], stale["s3"], stale["s4"]])
  check("크립토 — 폴백 3축", len(stale["axes"]) == 3, stale["axes"])
  check("크립토 — 폴백 코멘트 표시", stale["comment"].startswith("(MVRV 미수신)"), stale["comment"])

  # MVRV 자체가 없어도 예외 없이 대체 산식
  none_ctx = u.apply_score(dict(btc), "crypto", {})
  check("크립토 — MVRV 없음 → 폴백", none_ctx["mvrvFallback"] is True and none_ctx["score"] == 93, none_ctx["score"])


def test_exit_code_branch():
  s = u.CollectStatus()
  for i in range(4):
    s.ok(f"ok{i}")
  s.fail("bad1")
  s.fail("bad2")
  check("절반 미만 실패(2/6) → exit 0", u.exit_code_for(s) == 0, s.as_dict())
  half = u.CollectStatus()
  for i in range(3):
    half.ok(f"ok{i}")
  for i in range(3):
    half.fail(f"bad{i}")
  check("절반 실패(3/6) → exit 1", u.exit_code_for(half) == 1, half.as_dict())


def test_crypto_unclosed_bar_guard():
  """크립토 미마감 일봉(UTC 00:00 마감) 제외 — 가짜 시계로 검증(네트워크 불필요).

  진행 중 봉을 종가로 쓰면 maDiff 등이 배점 경계를 넘나들어 점수가 흔들리므로,
  마지막 완료 봉만 남는지 확인합니다.
  """
  utc = timezone.utc
  cases = [
      # (설명, 지금 UTC, 봉 날짜, 완료 여부)
      ("UTC 23:59 — 당일 봉 진행 중", datetime(2026, 12, 8, 23, 59, tzinfo=utc), (2026, 12, 8), False),
      ("UTC 00:00 — 마감 직후", datetime(2026, 12, 9, 0, 0, tzinfo=utc), (2026, 12, 8), False),
      ("UTC 00:04 — 확정 여유 전", datetime(2026, 12, 9, 0, 4, tzinfo=utc), (2026, 12, 8), False),
      ("UTC 00:06 — 확정", datetime(2026, 12, 9, 0, 6, tzinfo=utc), (2026, 12, 8), True),
      ("KST 08:21(=UTC 23:21) — 당일 봉 진행 중", datetime(2026, 12, 8, 23, 21, tzinfo=utc), (2026, 12, 8), False),
      ("KST 08:21(=UTC 23:21) — 전일 봉은 완료", datetime(2026, 12, 8, 23, 21, tzinfo=utc), (2026, 12, 7), True),
      ("미래 날짜 봉", datetime(2026, 12, 9, 8, 21, tzinfo=utc), (2026, 12, 9), False),
  ]
  for name, now_utc, date_parts, want in cases:
    got = u.crypto_daily_bar_complete(datetime(*date_parts).date(), now_utc)
    check(f"크립토 완료 봉 판정 — {name}", got is want, f"{got} != {want}")

  # 진행 중 봉 1개만 잘리고, 그 봉의 값이 지표에 섞이지 않는지
  idx = pd.DatetimeIndex(
      ["2026-12-06", "2026-12-07", "2026-12-08"], tz="UTC"
  )
  series = pd.Series([100.0, 200.0, 250.0], index=idx)
  now_utc = datetime(2026, 12, 8, 23, 21, tzinfo=utc)  # 12-08 봉은 아직 마감 전
  kept = u._drop_unclosed_crypto_bars(series, "ETH", now_utc)
  check("크립토 — 진행 중 봉 1개 제외", len(kept) == 2, len(kept))
  check(
      "크립토 — 마지막 종가가 직전 완료 봉(12-07) 종가",
      kept.index[-1].date().isoformat() == "2026-12-07" and float(kept.iloc[-1]) == 200.0,
      (str(kept.index[-1]), float(kept.iloc[-1])),
  )
  # 봉 2개짜리에서 1개만 남기는 경우(최소 1개는 남김)
  short = series.iloc[1:]
  check(
      "크립토 — 봉이 하나뿐이어도 예외 없이 남김",
      len(u._drop_unclosed_crypto_bars(short, "ETH", now_utc)) == 1,
      short,
  )


def test_kr_fx_close_guard():
  """한국장(15:30 KST)·환율(UTC 00:00) 미마감 일봉 제외 — 가짜 시계 검증."""
  kst = u.KST
  # 1) 한국장 확정 판정 (12-16 11:57 KST 장중 5,001 → 확정 5,040 사례)
  cases = [
      ("11:57 KST 당일 — 장중", datetime(2026, 12, 16, 11, 57, tzinfo=kst), (2026, 12, 16), False),
      ("15:34 KST 당일 — 확정 여유 전", datetime(2026, 12, 16, 15, 34, tzinfo=kst), (2026, 12, 16), False),
      ("15:36 KST 당일 — 확정", datetime(2026, 12, 16, 15, 36, tzinfo=kst), (2026, 12, 16), True),
      ("전일 봉", datetime(2026, 12, 16, 9, 0, tzinfo=kst), (2026, 12, 15), True),
      ("미래 봉", datetime(2026, 12, 16, 9, 0, tzinfo=kst), (2026, 12, 17), False),
  ]
  for name, now_kst, date_parts, want in cases:
    got = u.kr_daily_bar_confirmed(datetime(*date_parts).date(), now_kst)
    check(f"한국장 확정 판정 — {name}", got is want, f"{got} != {want}")

  idx = pd.DatetimeIndex(["2026-12-14", "2026-12-15", "2026-12-16"], tz="Asia/Seoul")
  series = pd.Series([4900.0, 5010.0, 5001.0], index=idx)
  now_kst = datetime(2026, 12, 16, 11, 57, tzinfo=kst)
  kept = u._drop_unclosed_kr_bars(series, "KOSPI", now_kst)
  check("한국장 — 장중 당일 봉 1개 제외", len(kept) == 2, len(kept))
  check(
      "한국장 — 마지막 종가가 직전 확정 봉(12-15) 종가",
      kept.index[-1].date().isoformat() == "2026-12-15" and float(kept.iloc[-1]) == 5010.0,
      (str(kept.index[-1]), float(kept.iloc[-1])),
  )

  # 2) 환율 확정 판정 (12-15 봉이 06:30 KST 에는 진행 중, 09:00 KST 뒤 확정)
  utc = timezone.utc
  fxcases = [
      ("UTC 21:20 당일 봉 — 진행 중", datetime(2026, 12, 16, 21, 20, tzinfo=utc), (2026, 12, 16), False),
      ("UTC 21:20 전일 봉 — 완료", datetime(2026, 12, 16, 21, 20, tzinfo=utc), (2026, 12, 15), True),
      ("UTC 00:04 — 확정 여유 전", datetime(2026, 12, 17, 0, 4, tzinfo=utc), (2026, 12, 16), False),
      ("UTC 00:06 — 확정", datetime(2026, 12, 17, 0, 6, tzinfo=utc), (2026, 12, 16), True),
  ]
  for name, now_utc, date_parts, want in fxcases:
    got = u.fx_daily_bar_complete(datetime(*date_parts).date(), now_utc)
    check(f"환율 확정 판정 — {name}", got is want, f"{got} != {want}")

  idx_fx = pd.DatetimeIndex(["2026-12-14", "2026-12-15", "2026-12-16"], tz="Europe/London")
  series_fx = pd.Series([1323.32, 1323.24, 1355.19], index=idx_fx)
  now_utc = datetime(2026, 12, 16, 21, 20, tzinfo=utc)
  kept_fx = u._drop_unclosed_fx_bars(series_fx, "USD/KRW", now_utc)
  check("환율 — 진행 중 당일 봉 1개 제외", len(kept_fx) == 2, len(kept_fx))
  check(
      "환율 — 마지막 종가가 직전 완료 봉(12-15) 종가",
      kept_fx.index[-1].date().isoformat() == "2026-12-15" and float(kept_fx.iloc[-1]) == 1323.24,
      (str(kept_fx.index[-1]), float(kept_fx.iloc[-1])),
  )
  # 여름 런던 표기(00:00+01:00)도 라벨 날짜를 그대로 써야 한다(UTC 변환 시 하루 밀림)
  got = u._fx_bar_date(pd.Timestamp("2026-06-01 00:00", tz="Europe/London")).isoformat()
  check("환율 — 여름 인덱스 라벨 날짜 유지", got == "2026-06-01", got)


def test_withdrawn_bar_correction():
  """야후가 이력에서 철회한 봉(2026-12-19 토요일 봉)으로 직전 스냅샷이 남은 경우 교정 허용."""
  bars = ["2026-12-17", "2026-12-18", "2026-12-20"]
  check(
      "철회된 봉 — 직전 스냅샷 12-19 가 이력에 없음",
      u._prior_bar_withdrawn("2026-12-19", bars) is True,
  )
  check(
      "철회 아님 — 직전 스냅샷 12-18 이 이력에 있음",
      u._prior_bar_withdrawn("2026-12-18", bars) is False,
  )
  check("철회 판정 — 직전 스냅샷 없음", u._prior_bar_withdrawn(None, bars) is False)
  check(
      "철회 판정 — 날짜 비교(type 무관)",
      u._prior_bar_withdrawn("2026-12-19", [pd.Timestamp("2026-12-18").date()]) is True,
  )


def test_crypto_spot_price():
  """크립토 카드 현재가(스팟) 교체 — 점수·지표는 완료 봉 그대로(네트워크 불필요)."""
  idx = pd.DatetimeIndex(
      pd.date_range(end="2026-12-07", periods=400, freq="D", tz="UTC")
  )
  series = pd.Series([1000 + i for i in range(400)], index=idx, dtype="float")
  base = u._build_item(series, "ETH", "이더리움 (Ethereum)", "$", "")
  last_close = float(base["raw_price"])

  it = u._apply_crypto_spot(
      base, {"price": 1500.0, "source": "Coinbase", "asof": "2026-12-09T08:32:00+09:00"}, series
  )
  check("스팟 — 현재가 교체(1000 이상 소수 없음)", it["price"] == "$1,500", it["price"])
  check(
      "스팟 — chg1d = 스팟/마지막 완료 봉 종가",
      it["chg1d"] == round((1500.0 / last_close - 1) * 100, 1),
      (it["chg1d"], last_close),
  )
  check(
      "스팟 — chg1w = 스팟/6봉 전 종가",
      it["chg1w"] == round((1500.0 / series.iloc[-6] - 1) * 100, 1),
      (it["chg1w"], float(series.iloc[-6])),
  )
  check("스팟 — priceSpot·출처·시각 기록",
        it.get("priceSpot") is True and it.get("priceSource") == "Coinbase" and bool(it.get("priceAsOf")),
        (it.get("priceSpot"), it.get("priceSource"), it.get("priceAsOf")))
  check(
      "스팟 — 채점 지표(maDiff·mddPct·boxPos·rsi·ret1y·asof) 불변",
      [it[k] for k in ("maDiff", "mddPct", "boxPos", "rsi", "ret1y", "asof")]
      == [base[k] for k in ("maDiff", "mddPct", "boxPos", "rsi", "ret1y", "asof")],
      (it["maDiff"], base["maDiff"]),
  )
  check(
      "스팟 — 1000 미만은 소수 1자리",
      u._apply_crypto_spot(dict(base), {"price": 950.5, "source": "Coinbase"}, series)["price"] == "$950.5",
      u._apply_crypto_spot(dict(base), {"price": 950.5, "source": "Coinbase"}, series)["price"],
  )

  # 폴백: 스팟 없음·0·이상값이면 완료 봉 종가 그대로(표기 형식 유지)
  for label, spot in (
      ("스팟 없음", None),
      ("가격 0", {"price": 0, "source": "Coinbase"}),
      ("필드 누락", {"source": "Coinbase"}),
      ("40% 초과 이상값", {"price": last_close * 3, "source": "Coinbase"}),
  ):
    out = u._apply_crypto_spot(dict(base), spot, series)
    check(
        f"스팟 폴백 — {label} → 완료 봉 종가 유지",
        out["price"] == base["price"] and not out.get("priceSpot"),
        out["price"],
    )


def test_total_failure():
  """모든 외부 요청이 실패할 때: 직전 값 유지 + degraded + exit 1."""
  tmp = tempfile.mkdtemp(prefix="sayo-fail-")
  shutil.copy(os.path.join(ROOT, "data.json"), os.path.join(tmp, "data.json"))

  orig_ticker = u.yf.Ticker
  orig_urlopen = urllib.request.urlopen

  def boom(*args, **kwargs):
    raise OSError("simulated network failure")

  u.yf.Ticker = boom
  urllib.request.urlopen = boom
  cwd = os.getcwd()
  os.chdir(tmp)
  code = 0
  try:
    try:
      u.main()
    except SystemExit as e:
      code = e.code if isinstance(e.code, int) else 1
    with open(os.path.join(tmp, "data.json"), encoding="utf-8") as f:
      data = json.load(f)
  finally:
    os.chdir(cwd)
    u.yf.Ticker = orig_ticker
    urllib.request.urlopen = orig_urlopen

  st = data.get("status") or {}
  src = st.get("sources") or {}
  check("전면 실패 → exit 1", code == 1, code)
  check("전면 실패 → degraded True", st.get("degraded") is True, st)
  check(
      "전면 실패 → 과반 실패 기록",
      src.get("total", 0) and src.get("failed", 0) * 2 >= src.get("total", 0),
      src,
  )
  items = [it for cat in data.get("categories") or [] for it in cat.get("items") or []]
  check("전면 실패 → 종목 20개 유지", len(items) == 20, len(items))
  check(
      "전면 실패 → 점수 유지(직전값)",
      all(has_numeric(it.get("score")) for it in items),
      [it.get("ticker") for it in items if not has_numeric(it.get("score"))],
  )
  check("전면 실패 → cryptoFng stale", (data["market"].get("cryptoFng") or {}).get("stale") is True, data["market"].get("cryptoFng"))
  check("전면 실패 → kimchi stale", (data["market"].get("kimchi") or {}).get("stale") is True, data["market"].get("kimchi"))
  etf = data.get("etfFlows") or {}
  check("전면 실패 → etfFlows 직전값 유지(stale)", etf.get("stale") is True, etf.get("stale"))
  check("전면 실패 → etfFlows asof 유지", bool(etf.get("asof")), etf.get("asof"))
  mvrv = data.get("mvrvZScore") or {}
  check("전면 실패 → mvrvZScore 직전값 유지(stale)", mvrv.get("stale") is True, mvrv.get("stale"))
  check("전면 실패 → mvrvZScore 날짜 유지", bool(mvrv.get("date")), mvrv.get("date"))


if __name__ == "__main__":
  print("── 1. data.json 스키마 ──")
  validate_schema(os.path.join(ROOT, "data.json"))
  print("── 2. 미국장 마감 확정 종가 판정 ──")
  test_us_close_guard()
  print("── 2-0. 크립토 미마감 일봉 제외(UTC 00:00 마감) ──")
  test_crypto_unclosed_bar_guard()
  print("── 2-0-1. 크립토 현재가(스팟) 교체·폴백 ──")
  test_crypto_spot_price()
  print("── 2-0-2. 한국장·환율 미마감 일봉 제외 ──")
  test_kr_fx_close_guard()
  print("── 2-0-3. 철회된 봉 보정 ──")
  test_withdrawn_bar_correction()
  print("── 2-1. ETF 자금 흐름 표 파싱 ──")
  test_etf_flow_parser()
  test_farside_multi_asset_parser()
  test_ssga_parser()
  test_flow_keep_previous()
  print("── 2-1-1. 뉴스 주제어 오매칭 필터 ──")
  test_news_topic_filter()
  print("── 2-2. MVRV Z-Score 응답 파싱 ──")
  test_mvrv_parser()
  print("── 2-3. 가치함정 라벨·크립토 산식 ──")
  test_trend_trap()
  test_crypto_score()
  print("── 3. exit 코드 분기 ──")
  test_exit_code_branch()
  print("── 4. 전면 실패 시뮬레이션 ──")
  test_total_failure()
  print()
  if FAILS:
    print(f"실패 {len(FAILS)}건: {', '.join(FAILS)}")
    sys.exit(1)
  print("모든 검증 통과")
