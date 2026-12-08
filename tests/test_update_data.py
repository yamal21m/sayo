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
        all(t in main for t in ("IBIT", "FBTC", "BITB", "ARKB", "GBTC")),
        sorted(main.keys()),
    )
    streak = etf.get("streak") or {}
    check("etfFlows.streak.dir", streak.get("dir") in ("in", "out", "flat"), streak)
    check("etfFlows.streak.days 숫자", has_numeric(streak.get("days")), streak)
    check("etfFlows.stale 는 bool", isinstance(etf.get("stale"), bool), etf.get("stale"))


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


if __name__ == "__main__":
  print("── 1. data.json 스키마 ──")
  validate_schema(os.path.join(ROOT, "data.json"))
  print("── 2. 미국장 마감 확정 종가 판정 ──")
  test_us_close_guard()
  print("── 2-1. ETF 자금 흐름 표 파싱 ──")
  test_etf_flow_parser()
  print("── 3. exit 코드 분기 ──")
  test_exit_code_branch()
  print("── 4. 전면 실패 시뮬레이션 ──")
  test_total_failure()
  print()
  if FAILS:
    print(f"실패 {len(FAILS)}건: {', '.join(FAILS)}")
    sys.exit(1)
  print("모든 검증 통과")
