import io
import json
import math
import os
import re
import sys
import time
import urllib.request
from html import unescape as html_unescape
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import yfinance as yf
import pandas as pd

# 한국 시간(KST) 표시용
KST = timezone(timedelta(hours=9))
# 미국 동부 시간(ET) — 미국장 마감(16:00 ET) 기준을 볼 때 사용합니다.
US_EASTERN = ZoneInfo("America/New_York")


class CollectStatus:
  """소스별 수집 성공/실패를 모아 data.json 의 status 로 남깁니다.

  일부 소스가 실패하면 직전 스냅샷으로 조용히 메꿔지기만 하던 것을, 화면과
  워크플로 로그에서 알아볼 수 있게 하는 장치입니다(조용한 열화 방지).
  """

  def __init__(self):
    self.checks = {}

  def clear(self):
    self.checks = {}

  def ok(self, name):
    self.checks[name] = None

  def fail(self, name, reason=""):
    self.checks[name] = reason or "실패"

  @property
  def total(self):
    return len(self.checks)

  @property
  def failed(self):
    """실패한 소스 목록 [{source, reason}]"""
    return [
        {"source": k, "reason": v}
        for k, v in self.checks.items()
        if v is not None
    ]

  def as_dict(self):
    failed = self.failed
    return {
        "degraded": len(failed) > 0,
        "failed": [f["source"] for f in failed],
        "failedDetail": failed,
        "sources": {"total": self.total, "failed": len(failed)},
    }


STATUS = CollectStatus()


def exit_code_for(status=None):
  """주요 소스가 절반 이상 실패했으면 1(워크플로 실패 처리), 아니면 0."""
  status = status or STATUS
  total = status.total
  failed = len(status.failed)
  if total and failed * 2 >= total:
    return 1
  return 0


now_str = datetime.now(KST).strftime("%Y.%m.%d %H:%M KST 업데이트")


def load_previous_state():
  """이전 data.json이 존재하면 읽어서 직전 F&G 및 종목 데이터를 복구용으로 로드합니다."""
  empty = {
      "fng": 50,
      "fng_label": "Neutral",
      "items": {},
      "ratios": {},
      "cryptoFng": None,
      "kimchi": None,
      "usFng": None,
      "vix": None,
      "move": None,
      "gvz": None,
      "ovx": None,
      "kospiVol": None,
      "fxVol": None,
      "etfFlows": None,
      "etfFlowsByAsset": None,
      "mvrvZScore": None,
  }
  if not os.path.exists("data.json"):
    return empty
  try:
    with open("data.json", "r", encoding="utf-8") as f:
      data = json.load(f)

    prev_market = data.get("market") or {}
    prev_crypto_fng = prev_market.get("cryptoFng") or {}

    prev_fng = prev_crypto_fng.get("value")
    prev_fng_label = prev_crypto_fng.get("label") or "Neutral"
    if not isinstance(prev_fng, (int, float)):
      prev_fng = 50
      for r in data.get("ratios", []):
        if "공포" in r.get("title", ""):
          m = re.search(r"(\d+)점", r.get("desc", ""))
          if m:
            prev_fng = int(m.group(1))

    prev_items = {}
    for cat in data.get("categories", []):
      for it in cat.get("items", []):
        prev_items[it["ticker"]] = it

    # 상대 가성비 비교는 시세가 없을 때 직전 값을 그대로 유지합니다.
    prev_ratios = {}
    for r in data.get("ratios", []):
      if isinstance(r, dict) and r.get("title"):
        prev_ratios[r["title"]] = r

    return {
        "fng": int(prev_fng),
        "fng_label": prev_fng_label,
        "cryptoFng": prev_crypto_fng,
        "items": prev_items,
        "ratios": prev_ratios,
        "kimchi": prev_market.get("kimchi"),
        "usFng": prev_market.get("usFng"),
        "vix": prev_market.get("vix"),
        "move": prev_market.get("move"),
        "gvz": prev_market.get("gvz"),
        "ovx": prev_market.get("ovx"),
        "kospiVol": prev_market.get("kospiVol"),
        "fxVol": prev_market.get("fxVol"),
        "etfFlows": data.get("etfFlows"),
        "etfFlowsByAsset": data.get("etfFlowsByAsset"),
        "mvrvZScore": data.get("mvrvZScore"),
    }
  except Exception as e:
    print(f"Warning: could not read previous data.json: {e}")
    return empty


# 1. trade.xyz / Hyperliquid 무료 펀딩비 가져오기 (키 불필요, 3회 재시도)
def get_hl_funding(max_retries=3):
  url = "https://api.hyperliquid.xyz/info"
  payload = json.dumps({"type": "metaAndAssetCtxs"}).encode("utf-8")
  headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}

  for attempt in range(1, max_retries + 1):
    try:
      req = urllib.request.Request(url, data=payload, headers=headers)
      with urllib.request.urlopen(req, timeout=10) as res:
        data = json.loads(res.read().decode("utf-8"))
        universe = data[0]["universe"]
        ctxs = data[1]
        funding_map = {}
        for i, asset in enumerate(universe):
          funding_map[asset["name"]] = float(ctxs[i].get("funding", 0.0))
        STATUS.ok("Hyperliquid 펀딩비")
        return funding_map
    except Exception as e:
      print(
          f"Hyperliquid funding fetch attempt {attempt}/{max_retries} failed:"
          f" {e}"
      )
      if attempt < max_retries:
        time.sleep(1.5 * attempt)

  print("Warning: All Hyperliquid attempts failed. Using empty funding map.")
  STATUS.fail("Hyperliquid 펀딩비", "실패 → 마이너스 펀딩 가산점 없음")
  return {}


# 2. 크립토 공포탐욕지수 무료 조회 (키 불필요, 3회 재시도 및 직전값 보존)
FNG_LABELS_KO = {
    "Extreme Fear": "극단적 공포",
    "Fear": "공포",
    "Neutral": "중립",
    "Greed": "탐욕",
    "Extreme Greed": "극단적 탐욕",
}


def _fng_asof(ts):
  """alternative.me 의 timestamp(초) → 'YYYY-MM-DD'. 값이 이상하면 None."""
  try:
    v = float(ts)
  except (TypeError, ValueError):
    return None
  if not math.isfinite(v) or v <= 0:
    return None
  return datetime.fromtimestamp(v, KST).strftime("%Y-%m-%d")


def get_crypto_fear_greed(
    fallback_val=50, fallback_label="Neutral", prev=None, max_retries=3
):
  url = "https://api.alternative.me/fng/?limit=1"
  headers = {"User-Agent": "Mozilla/5.0"}
  prev = prev or {}

  for attempt in range(1, max_retries + 1):
    try:
      req = urllib.request.Request(url, headers=headers)
      with urllib.request.urlopen(req, timeout=10) as res:
        data = json.loads(res.read().decode("utf-8"))
        row = data["data"][0]
        label = row.get("value_classification") or "Neutral"
        STATUS.ok("cryptoFng")
        return {
            "value": int(row["value"]),
            "label": label,
            "labelKo": FNG_LABELS_KO.get(label, label),
            # 관측 시점(일 단위)과, 실패로 직전값을 그대로 유지했는지 여부
            "asof": _fng_asof(row.get("timestamp")),
            "stale": False,
        }
    except Exception as e:
      print(f"Fear & Greed fetch attempt {attempt}/{max_retries} failed: {e}")
      if attempt < max_retries:
        time.sleep(1.5 * attempt)

  print(f"Warning: Fear & Greed API failed. Falling back to: {fallback_val}")
  STATUS.fail("cryptoFng", "alternative.me 응답 실패 → 직전값 유지")
  return {
      "value": int(fallback_val),
      "label": fallback_label,
      "labelKo": FNG_LABELS_KO.get(fallback_label, fallback_label),
      "asof": prev.get("asof"),
      "stale": True,
  }


# 2-1. 무료 공개 API 단건 JSON 호출 helper (키·가입 불필요)
def _http_json(url, timeout=10):
  req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
  with urllib.request.urlopen(req, timeout=timeout) as res:
    return json.loads(res.read().decode("utf-8"))


# 2-2. 김치 프리미엄(BTC) : 업비트 KRW 시세 vs 해외 USD 시세 * 원/달러 환율
# 해외 시세는 무료 공개 API를 순서대로 시도합니다(바이낸스는 지역 차단이 잦아 뒤로 배치).
OVERSEAS_BTC_SOURCES = [
    (
        "Coinbase",
        "https://api.coinbase.com/v2/prices/BTC-USD/spot",
        lambda d: float(d["data"]["amount"]),
    ),
    (
        "CoinGecko",
        "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd",
        lambda d: float(d["bitcoin"]["usd"]),
    ),
    (
        "Kraken",
        "https://api.kraken.com/0/public/Ticker?pair=XBTUSD",
        lambda d: float(d["result"]["XXBTZUSD"]["c"][0]),
    ),
    (
        "OKX",
        "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT",
        lambda d: float(d["data"][0]["last"]),
    ),
    (
        "Binance",
        "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT",
        lambda d: float(d["price"]),
    ),
]

FX_SOURCES = [
    (
        "open.er-api.com",
        "https://open.er-api.com/v6/latest/USD",
        lambda d: float(d["rates"]["KRW"]),
    ),
    (
        "frankfurter.dev",
        "https://api.frankfurter.dev/v1/latest?base=USD&symbols=KRW",
        lambda d: float(d["rates"]["KRW"]),
    ),
    (
        "jsdelivr/currency-api",
        "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.json",
        lambda d: float(d["usd"]["krw"]),
    ),
]


def get_kimchi_premium(prev=None):
  """김프(%) = ((업비트 KRW - 해외 USD * 환율) / (해외 USD * 환율)) * 100"""
  prev = prev or {}

  upbit_krw = None
  try:
    upbit_krw = float(
        _http_json("https://api.upbit.com/v1/ticker?markets=KRW-BTC")[0][
            "trade_price"
        ]
    )
    STATUS.ok("업비트 KRW-BTC")
  except Exception as e:
    print(f"Warning: Upbit BTC price fetch failed: {e}")
    STATUS.fail("업비트 KRW-BTC", "업비트 BTC 시세 실패")

  overseas_usd, usd_source = None, None
  for name, url, pick in OVERSEAS_BTC_SOURCES:
    try:
      price = pick(_http_json(url))
      if price and price > 0:
        overseas_usd, usd_source = price, name
        break
    except Exception as e:
      print(f"Warning: overseas BTC price from {name} failed: {e}")
  if overseas_usd is None:
    STATUS.fail("김프 해외 BTC", "해외 BTC 시세 실패")
  else:
    STATUS.ok("김프 해외 BTC")

  usd_krw, fx_source = None, None
  for name, url, pick in FX_SOURCES:
    try:
      rate = pick(_http_json(url))
      if rate and rate > 0:
        usd_krw, fx_source = rate, name
        break
    except Exception as e:
      print(f"Warning: USD/KRW from {name} failed: {e}")
  if usd_krw is None:
    STATUS.fail("김프 원/달러 환율", "원/달러 환율 실패")
  else:
    STATUS.ok("김프 원/달러 환율")

  # 일부 소스만 실패하면 직전 정상값으로 메꿔서 김프를 계속 계산
  filled_from_prev = []
  if upbit_krw is None:
    upbit_krw = prev.get("upbitKrw")
    filled_from_prev.append("업비트")
  if overseas_usd is None:
    overseas_usd = prev.get("overseasUsd")
    usd_source = prev.get("usdSource")
    filled_from_prev.append("해외 시세")
  if usd_krw is None:
    usd_krw = prev.get("usdKrw")
    fx_source = prev.get("fxSource")
    filled_from_prev.append("환율")

  if not (upbit_krw and overseas_usd and usd_krw):
    print("Warning: kimchi premium unavailable, keeping previous snapshot.")
    if not prev:
      return None
    kept = dict(prev)
    kept["stale"] = True
    return kept

  overseas_krw = float(overseas_usd) * float(usd_krw)
  premium = round((float(upbit_krw) - overseas_krw) / overseas_krw * 100, 2)

  return {
      "premium": premium,
      "upbitKrw": round(float(upbit_krw)),
      "overseasUsd": round(float(overseas_usd), 2),
      "usdKrw": round(float(usd_krw), 2),
      "usdSource": usd_source,
      "fxSource": fx_source,
      # 관측 시점(KST)과, 일부 소스를 직전값으로 메웠는지 여부
      "asof": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
      "stale": bool(filled_from_prev),
      "staleReason": (
          ", ".join(filled_from_prev) + " 직전값 사용" if filled_from_prev else None
      ),
  }


# ── 크립토 스팟 시세 (카드 '현재가' 표시 전용) ──────────────────
# 24시간 시장의 점수는 진행 중 봉을 쓰지 않고 '완료 일봉'(UTC 00:00 마감) 종가로만
# 계산합니다(2026-12-09). 그렇게 하면 종가 기준일이 하루 전이 되므로, 화면에 보이는
# 현재가만 최근 스팟 시세로 보여 줍니다. 스팟은 김프에 이미 쓰는 무료 공개 API
# (Coinbase → CoinGecko)를 재사용하며, 못 받으면 완료 봉 종가로 표시합니다.
# 점수·신호·maDiff·mddPct·boxPos·rsi·ret1y 는 스팟과 무관하게 완료 봉 기준입니다.
CRYPTO_SPOT_MAX_DEVIATION = 0.4  # 완료 봉 종가 대비 40% 넘게 차이나면 이상값으로 보고 버립니다
CRYPTO_SPOT_IDS = {
    "BTC": ("BTC", "bitcoin"),
    "ETH": ("ETH", "ethereum"),
    "SOL": ("SOL", "solana"),
}


def _coinbase_spot_usd(symbol):
  data = _http_json(
      f"https://api.coinbase.com/v2/prices/{symbol}-USD/spot", timeout=8
  )
  return float(data["data"]["amount"])


def _coingecko_spot_usd(coin_id):
  data = _http_json(
      "https://api.coingecko.com/api/v3/simple/price"
      f"?ids={coin_id}&vs_currencies=usd",
      timeout=8,
  )
  return float(data[coin_id]["usd"])


def get_crypto_spot_prices():
  """크립토 3종 스팟(USD) — {'BTC': {'price','source','asof'}, ...}

  실패한 종목은 키를 비우고 STATUS.fail 로 남깁니다(그 종목은 완료 봉 종가 표시).
  """
  now_kst = datetime.now(KST)
  out = {}
  for ticker, (symbol, coin_id) in CRYPTO_SPOT_IDS.items():
    price, source = None, None
    for name, fetch in (
        ("Coinbase", lambda: _coinbase_spot_usd(symbol)),
        ("CoinGecko", lambda: _coingecko_spot_usd(coin_id)),
    ):
      try:
        value = fetch()
        if value and value > 0:
          price, source = value, name
          break
      except Exception as e:
        print(f"Warning: {ticker} 스팟({name}) 실패: {e}")
    if price:
      STATUS.ok(f"스팟 {ticker}")
      out[ticker] = {
          "price": price,
          "source": source,
          "asof": now_kst.isoformat(timespec="seconds"),
      }
    else:
      STATUS.fail(f"스팟 {ticker}", "스팟 실패 → 완료 봉 종가로 표시")
  return out


# 2-3. 미국 주식 공포·탐욕 지수(CNN Fear & Greed) — 무료 공개 JSON, 키·가입 불필요
#   CNN 데이터 허브(production.dataviz.cnn.io)가 브라우저 User-Agent 로 응답합니다.
#   점수는 0~100 (0 = 극단적 공포, 100 = 극단적 탐색). 실패하면 직전값 유지
CNN_FNG_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
CNN_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://edition.cnn.com/markets/fear-and-greed",
}

CNN_RATINGS_KO = {
    "extreme fear": "극단적 공포",
    "fear": "공포",
    "neutral": "중립",
    "greed": "탐욕",
    "extreme greed": "극단적 탐욕",
}

# CNN이 공개하는 7개 구성 지표 (한국어 표기)
CNN_COMPONENTS = [
    ("market_momentum_sp500", "S&P500 모멘텀"),
    ("stock_price_strength", "주가 강도(52주 신고가)"),
    ("stock_price_breadth", "시장 폭(상승 종목)"),
    ("put_call_options", "풋/콜 옵션"),
    ("market_volatility_vix", "VIX 변동성"),
    ("junk_bond_demand", "정크본드 수요"),
    ("safe_haven_demand", "안전자산 선호"),
]


def _num(value):
  """숫자로 쓸 수 있는 값만 float 로 돌려줍니다(문자열·None 방어)."""
  try:
    f = float(value)
    return f if math.isfinite(f) else None
  except (TypeError, ValueError):
    return None


def get_cnn_fear_greed(prev=None, max_retries=3):
  """미국 주식 CNN 공포·탐욕 지수와 구성 지표 7종을 가져옵니다."""
  for attempt in range(1, max_retries + 1):
    try:
      req = urllib.request.Request(CNN_FNG_URL, headers=CNN_HEADERS)
      with urllib.request.urlopen(req, timeout=15) as res:
        data = json.loads(res.read().decode("utf-8"))

      block = data.get("fear_and_greed") or {}
      score = _num(block.get("score"))
      if score is None:
        raise ValueError("fear_and_greed.score missing")

      rating = str(block.get("rating") or "").strip().lower()

      components = []
      for key, name in CNN_COMPONENTS:
        part = data.get(key) or {}
        c_score = _num(part.get("score"))
        if c_score is None:
          continue
        c_rating = str(part.get("rating") or "").strip().lower()
        components.append({
            "key": key,
            "name": name,
            "score": round(c_score, 1),
            "rating": c_rating,
            "labelKo": CNN_RATINGS_KO.get(c_rating, c_rating),
        })

      # 풋/콜 옵션 최신 관측치 (CNN 집계값)
      put_call = None
      pc_part = data.get("put_call_options") or {}
      pc_points = pc_part.get("data") or []
      if pc_points:
        pc_value = _num(pc_points[-1].get("y"))
        if pc_value is not None:
          pc_rating = str(pc_part.get("rating") or "").strip().lower()
          put_call = {
              "value": round(pc_value, 2),
              "score": round(_num(pc_part.get("score")) or 0, 1),
              "rating": pc_rating,
              "labelKo": CNN_RATINGS_KO.get(pc_rating, pc_rating),
          }

      def _round(key):
        v = _num(block.get(key))
        return round(v, 1) if v is not None else None

      STATUS.ok("미장 CNN 공탐")
      return {
          "value": round(score, 1),
          "label": block.get("rating") or "",
          "labelKo": CNN_RATINGS_KO.get(rating, block.get("rating") or ""),
          "timestamp": block.get("timestamp"),
          "previousClose": _round("previous_close"),
          "previous1Week": _round("previous_1_week"),
          "previous1Month": _round("previous_1_month"),
          "previous1Year": _round("previous_1_year"),
          "components": components,
          "putCall": put_call,
          "source": "CNN Fear & Greed",
      }
    except Exception as e:
      print(
          f"CNN Fear & Greed fetch attempt {attempt}/{max_retries} failed: {e}"
      )
      if attempt < max_retries:
        time.sleep(2 * attempt)

  if prev:
    print("Warning: CNN Fear & Greed failed. Retaining previous value.")
  else:
    print("Warning: CNN Fear & Greed failed and no previous value exists.")
  STATUS.fail("미장 CNN 공탐", "CNN 응답 실패 → 직전값 유지")
  return prev


# 2-4. 변동성·채권 심리 지수 (yfinance 무료 시세)
#   ^VIX = CBOE S&P500 변동성, ^MOVE = ICE BofA 미국 국채 변동성(MOVE)
VIX_LEVELS = [
    (12, "극도의 안심"),
    (16, "안정"),
    (20, "보통"),
    (25, "긴장"),
    (30, "공포"),
    (999, "극단적 공포"),
]
MOVE_LEVELS = [
    (70, "안정"),
    (90, "보통"),
    (110, "긴장"),
    (130, "불안"),
    (999, "공포"),
]
KOSPI_VOL_LEVELS = [
    (12, "안정"),
    (18, "보통"),
    (25, "긴장"),
    (999, "공포"),
]
#   ^GVZ = CBOE 금 변동성 지수, ^OVX = CBOE 원유 변동성 지수
GVZ_LEVELS = [
    (15, "안정"),
    (20, "보통"),
    (28, "긴장"),
    (38, "공포"),
    (999, "극단적 공포"),
]
OVX_LEVELS = [
    (28, "안정"),
    (38, "보통"),
    (50, "긴장"),
    (65, "공포"),
    (999, "극단적 공포"),
]


def _level_label(value, levels):
  for limit, label in levels:
    if value < limit:
      return label
  return levels[-1][1]


def _last_close(hist):
  """실제 종가가 있는 마지막 거래일만 남긴 시계열을 돌려줍니다.

  야후 응답의 마지막 행은 아직 종가가 비어 있는 경우(NaN)가 있어, 그대로
  hist.index[-1] 을 쓰면 날짜와 값이 어긋납니다. 종가가 있는 행만 남겨
  날짜와 값을 같은 기준으로 맞춥니다.
  """
  closes = hist["Close"].dropna()
  if closes.empty:
    raise ValueError("no close price in history")
  return closes


US_CLOSE_HOUR = 16
US_CLOSE_CONFIRM_MIN = 5


def us_session_closed(now_et=None):
  """지금이 미국장 마감(16:00 ET) 이후인지. 확정에 5분 여유를 둡니다."""
  now_et = now_et or datetime.now(US_EASTERN)
  return (now_et.hour, now_et.minute) >= (US_CLOSE_HOUR, US_CLOSE_CONFIRM_MIN)


def _us_bar_date(ts):
  """야후 일봉 인덱스를 미국 동부(ET) 기준 날짜로 바꿉니다.

  yfinance 버전에 따라 인덱스 시간대가 America/Chicago 등으로 올 수 있어,
  날짜 경계가 어메나지 않도록 ET 로 맞춰 읽습니다.
  """
  try:
    if getattr(ts, "tzinfo", None) is not None:
      ts = ts.tz_convert(US_EASTERN)
  except Exception:
    pass
  return ts.date()


def us_daily_bar_confirmed(bar_date, now_et=None):
  """미국 지수의 일봉을 '확정 종가'로 인정할 수 있는지 판정합니다.

  같은 날(ET) 일봉은 16:00 ET 장 마감 전까지는 장중 중간값이라 종가로 쓰지
  않습니다. 예를 들어 23:00 KST(= 09:00 ET) 실행에서 ^VIX 당일 bar 가 미확정
  값으로 먼저 생겨 그것이 '오늘 종가'로 표기되던 문제를 막습니다.
  """
  now_et = now_et or datetime.now(US_EASTERN)
  if bar_date < now_et.date():
    return True
  if bar_date > now_et.date():
    return False
  return us_session_closed(now_et)


def _is_us_listed(yf_ticker):
  """미국 정규장 상장 자산인지 판정합니다(한국·환율·지수·크립토는 제외).

  마감 시각이 자산군마다 달라(한국 15:30 KST · FX 17:00 ET · 크립토 UTC 00:00)
  미국장 16:00 ET 가드는 미국 상장 ETF·주식에만 적용합니다.
  """
  t = str(yf_ticker)
  if t.startswith("^") or "=" in t or t.endswith(("-USD", ".KS", ".KQ")):
    return False
  return True


def _is_kr_listed(yf_ticker):
  """한국 정규장(09:00~15:30 KST) 상장 자산인지 판정합니다."""
  t = str(yf_ticker)
  return t == "^KS11" or t.endswith((".KS", ".KQ"))


def _is_fx_ticker(yf_ticker):
  """환율(=X) 시리즈인지 판정합니다."""
  return "=" in str(yf_ticker)


def _asof_regressed(new_asof, prev):
  """새 응답 날짜가 직전 스냅샷 날짜보다 과거면 True(역행 응답 방어).

  야후가 캐시·지연 응답으로 이미 반영된 날짜보다 과거 시세를 돌려주면
  최신 스냅샷을 과거 값으로 덮어쓰지 않기 위해 사용합니다.
  """
  if not new_asof or not isinstance(prev, dict):
    return False
  prev_asof = prev.get("asof")
  if not prev_asof:
    return False
  return str(new_asof) < str(prev_asof)


def _prior_bar_withdrawn(prev_asof, bar_dates):
  """직전 스냅샷이 쓴 봉 날짜가 이번 응답 이력에 아예 없으면 True.

  야후 환율 일봉은 주말 날짜 봉을 잠깐 보여 줬다가 이력에서 빼는 경우가 있습니다
  (2026-12-19 토요일 봉: 12-20 10:00 KST 스냅샷에 12-19 로 들어갔다가, 12-20
  17:01 KST 재조회에서는 이력에서 사라져 마지막 확정 봉이 12-18 로 돌아감).
  이때 날짜가 과거로 가는 것은 역행 응답이 아니라 철회된 봉에 대한 교정이므로
  역행 방어에서 예외로 둡니다.
  """
  if not prev_asof:
    return False
  return str(prev_asof) not in {str(d) for d in bar_dates}


# ── 크립토 일봉 마감 가드 (UTC 00:00) ─────────────────────────────
# 크립토는 24시간 거래라 야후 일봉의 마지막 행이 '지금 진행 중인 봉'입니다.
# 그 봉을 종가로 쓰면 하루 안에 점수가 흔들립니다 — 예: ETH maDiff 가 −30%
# 배점 경계를 미완료 봉 가격에 따라 넘나들어 89 ↔ 95 로 오갔습니다.
# 일봉은 UTC 00:00 에 마감되므로, 아직 마감되지 않은 UTC 일자는 쓰지 않고
# 직전 완료 봉을 마지막 종가로 삼습니다(미국장 16:00 ET 가드와 같은 원칙).
CRYPTO_BAR_CLOSE_CONFIRM = timedelta(minutes=5)


def _crypto_bar_date(ts):
  """크립토 일봉 인덱스를 UTC 기준 날짜로 바꿉니다(봉 라벨 = 마감 전날 UTC)."""
  try:
    if getattr(ts, "tzinfo", None) is not None:
      ts = ts.tz_convert("UTC")
    else:
      ts = ts.tz_localize("UTC")
  except Exception:
    pass
  return ts.date()


def crypto_daily_bar_complete(bar_date, now_utc=None):
  """크립토 일봉(UTC 00:00 마감)이 확정 종가인지 판정합니다.

  같은 UTC 일자 봉은 00:00 이 지나야 마감되므로, 지금 시각 기준 아직
  마감되지 않은 UTC 일자(진행 중 봉)는 False 입니다. 확정에 5분 여유를 둡니다.
  """
  now_utc = now_utc or datetime.now(timezone.utc)
  if getattr(now_utc, "tzinfo", None) is None:
    now_utc = now_utc.replace(tzinfo=timezone.utc)
  return bar_date < (now_utc - CRYPTO_BAR_CLOSE_CONFIRM).date()


def _drop_unclosed_crypto_bars(closes_series, display_ticker="", now_utc=None):
  """아직 마감되지 않은 크립토 일봉을 시계열 끝에서 잘라냅니다.

  종가가 NaN 인 행은 `_last_close` 가 이미 빼 두었고, 여기서는 24시간 시장의
  '진행 중 봉'(값이 있지만 마감 전)을 뺍니다. 자르고 나면 모든 지표
  (ret1y·maDiff·mddPct·boxPos·RSI·1년 고점)가 같은 완료 봉 기준으로 계산됩니다.
  """
  now_utc = now_utc or datetime.now(timezone.utc)  # 테스트에서 가짜 시계를 넣을 수 있습니다.
  dropped = []
  while len(closes_series) > 1 and not crypto_daily_bar_complete(
      _crypto_bar_date(closes_series.index[-1]), now_utc
  ):
    dropped.append(str(_crypto_bar_date(closes_series.index[-1])))
    closes_series = closes_series.iloc[:-1]
  if dropped and display_ticker:
    print(
        f"Warning: {display_ticker} 당일 일봉 {dropped[0]} 은 UTC 00:00 마감 전"
        " 진행 중인 봉이라 확정 종가에서 제외합니다."
    )
  # 봉 라벨·1년 구간 계산이 모두 UTC 날짜 기준이 되도록 인덱스를 UTC 로 맞춥니다
  # (yfinance 버전에 따라 인덱스 시간대가 다를 수 있음).
  tz = getattr(closes_series.index, "tz", None)
  if tz is not None and str(tz) != "UTC":
    closes_series = closes_series.copy()
    closes_series.index = closes_series.index.tz_convert("UTC")
  return closes_series


# ── 환율 일봉 확정 가드 (UTC 00:00 마감) ─────────────────────────────
# 야후 환율(=X) 일봉은 UTC 날짜로 묶여 00:00 UTC 에 마감됩니다. 2026-12-16
# 06:30 KST 회차는 12-15 봉이 아직 진행 중이었는데 그 값을 종가로 읽어
# USD/KRW 1,339.84원(점수 59)으로 계산했고, 마감 후 1,323.24원(점수 64)으로
# 수정됐습니다. 그날 11:57·15:59·18:51 KST 회차의 USD/KRW 도 장중 값에 따라
# 56→58→56 으로 흔들렸습니다(크립토와 같은 원인). 크립토와 같이 아직
# 마감되지 않은 UTC 일봉을 빼고 직전 확정 종가로 계산합니다.
def _fx_bar_date(ts):
  """환율 일봉 라벨 날짜(야후 인덱스의 표기 날짜)를 그대로 돌려줍니다."""
  try:
    if getattr(ts, "tzinfo", None) is not None:
      ts = ts.tz_localize(None)
  except Exception:
    pass
  return ts.date()


def fx_daily_bar_complete(bar_date, now_utc=None):
  """환율 일봉(UTC 00:00 마감)이 확정 종가인지 판정합니다."""
  now_utc = now_utc or datetime.now(timezone.utc)
  if getattr(now_utc, "tzinfo", None) is None:
    now_utc = now_utc.replace(tzinfo=timezone.utc)
  return bar_date < (now_utc - CRYPTO_BAR_CLOSE_CONFIRM).date()


def _drop_unclosed_fx_bars(closes_series, display_ticker="", now_utc=None):
  """환율 일봉에서 아직 마감되지 않은 UTC 당일 봉을 잘라냅니다."""
  now_utc = now_utc or datetime.now(timezone.utc)
  dropped = []
  while len(closes_series) > 1 and not fx_daily_bar_complete(
      _fx_bar_date(closes_series.index[-1]), now_utc
  ):
    dropped.append(str(_fx_bar_date(closes_series.index[-1])))
    closes_series = closes_series.iloc[:-1]
  if dropped and display_ticker:
    print(
        f"Warning: {display_ticker} 당일 일봉 {dropped[0]} 은 UTC 00:00 마감 전"
        " 진행 중인 봉이라 확정 종가에서 제외합니다."
    )
  return closes_series


# ── 코스피 보조 소스 (네이버 금융 지수 일봉) ─────────────────────────
# 2026-12-02 00:57·08:38 KST 실행에서 야후 ^KS11 이 직전 스냅샷(12-01)보다 과거인
# 11-30 일봉을 돌려줘 코스피 지수·변동성이 하루 종일 12-01 값으로 고정됐습니다.
# 역행 가드는 의도대로 동작했지만, 무료 보조 소스가 있으면 바로 복구할 수 있어
# 네이버 금융 지수 일봉(키·가입 불필요)을 폴백으로 둡니다. 기존 역행 가드는
# 그대로 적용합니다(보조 소스가 더 과거면 쓰지 않음).
NAVER_KOSPI_DAILY_URL = (
    "https://api.stock.naver.com/chart/domestic/index/KOSPI/day"
    "?startDateTime={start}0000&endDateTime={end}2359"
)
# 한국 정규장 마감 15:30 KST — 당일 일봉은 그 뒤에만 '확정 종가'로 씁니다.
KR_CLOSE_CONFIRM_MIN = 35


def kr_session_closed(now_kst=None):
  """지금이 한국 정규장 마감(15:30 KST) 이후인지. 확정에 5분 여유를 둡니다."""
  now_kst = now_kst or datetime.now(KST)
  return (now_kst.hour, now_kst.minute) >= (15, KR_CLOSE_CONFIRM_MIN)


def kr_daily_bar_confirmed(bar_date, now_kst=None):
  """한국 지수 일봉을 '확정 종가'로 인정할 수 있는지 판정합니다.

  같은 날 일봉은 15:30 KST 장 마감 전까지 장중 값이라 종가로 쓰지 않습니다
  (미국장 `us_daily_bar_confirmed` 와 같은 기준).
  """
  now_kst = now_kst or datetime.now(KST)
  if bar_date < now_kst.date():
    return True
  if bar_date > now_kst.date():
    return False
  return kr_session_closed(now_kst)


def _kr_bar_date(ts):
  """한국 일봉 인덱스를 KST 기준 날짜로 바꿉니다."""
  try:
    if getattr(ts, "tzinfo", None) is not None:
      ts = ts.tz_convert(KST)
    else:
      ts = ts.tz_localize(KST)
  except Exception:
    pass
  return ts.date()


def _drop_unclosed_kr_bars(closes_series, display_ticker="", now_kst=None):
  """한국 정규장(15:30 KST) 전 당일 일봉(^KS11·.KS·.KQ)을 잘라냅니다.

  네이버 폴백만 이 가드를 쓰고 야후 ^KS11·.KS 경로에는 없어서, 2026-12-16
  11:57 KST 회차가 코스피 장중 값 5,001(80점/green)을 종가로 올렸고
  15:59 KST 확정 5,040(78점/yellow)으로 색이 하루 안에 뒤집혔습니다.
  """
  now_kst = now_kst or datetime.now(KST)
  dropped = []
  while len(closes_series) > 1 and not kr_daily_bar_confirmed(
      _kr_bar_date(closes_series.index[-1]), now_kst
  ):
    dropped.append(str(_kr_bar_date(closes_series.index[-1])))
    closes_series = closes_series.iloc[:-1]
  if dropped and display_ticker:
    print(
        f"Warning: {display_ticker} 당일 일봉 {dropped[0]} 은 한국장 마감"
        "(15:30 KST) 전이라 확정 종가에서 제외합니다."
    )
  return closes_series


def naver_kospi_daily(days=420):
  """네이버 금융 코스피 일봉 [{date, close}] (오래된 날짜 → 최신)."""
  now = datetime.now(KST)
  start = (now - timedelta(days=days)).strftime("%Y%m%d")
  end = now.strftime("%Y%m%d")
  rows = _http_json(NAVER_KOSPI_DAILY_URL.format(start=start, end=end), timeout=15)
  series = []
  for row in rows or []:
    try:
      raw_date = str(row.get("localDate") or "")
      close = float(row.get("closePrice"))
    except (AttributeError, TypeError, ValueError):
      continue
    if len(raw_date) != 8 or not raw_date.isdigit() or not math.isfinite(close):
      continue
    if close <= 0:
      continue
    series.append(
        {"date": f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}", "close": close}
    )
  series.sort(key=lambda r: r["date"])
  return series


def naver_kospi_closes(days=420):
  """네이버 일봉을 (종가 Series, 장중이라 뺀 날짜 목록) 로 만듭니다."""
  rows = naver_kospi_daily(days=days)
  dropped = []
  while len(rows) > 1 and not kr_daily_bar_confirmed(
      datetime.strptime(rows[-1]["date"], "%Y-%m-%d").date()
  ):
    dropped.append(rows[-1]["date"])
    rows = rows[:-1]
  if dropped:
    print(
        f"Warning: 네이버 코스피 당일 일봉 {dropped[0]} 은 장 마감(15:30 KST)"
        " 전이라 확정 종가에서 제외합니다."
    )
  if len(rows) < 30:
    raise ValueError("naver kospi history too short")
  index = pd.to_datetime([r["date"] for r in rows])
  return pd.Series([r["close"] for r in rows], index=index), dropped


def kospi_fallback_closes():
  """야후 ^KS11 실패·역행 시 쓰는 네이버 보조 시계열. 실패하면 None."""
  try:
    series, _ = naver_kospi_closes()
    return series
  except Exception as e:
    print(f"Warning: 네이버 금융 코스피 보조 소스 실패: {e}")
    return None


def get_index_snapshot(yf_ticker, prev=None, max_retries=2):
  """지수 최근 종가·전일 대비·주간 대비를 가져옵니다(실패 시 직전값 유지)."""
  for attempt in range(1, max_retries + 1):
    try:
      hist = yf.Ticker(yf_ticker).history(period="2mo")
      closes_series = _last_close(hist)
      raw_dates = [str(_us_bar_date(ts)) for ts in closes_series.index]
      # 미국장 마감(16:00 ET) 전에 만들어진 당일 일봉은 아직 확정 종가가 아니므로
      # 그 bar 를 빼고 직전 확정 일봉을 기준으로 계산합니다.
      now_et = datetime.now(US_EASTERN)
      dropped_asofs = []
      while len(closes_series) > 1 and not us_daily_bar_confirmed(
          _us_bar_date(closes_series.index[-1]), now_et
      ):
        dropped_asofs.append(str(_us_bar_date(closes_series.index[-1])))
        closes_series = closes_series.iloc[:-1]
      if dropped_asofs:
        print(
            f"Warning: {yf_ticker} 당일 일봉 {dropped_asofs[0]} 은 미국장 마감"
            "(16:00 ET) 전이라 확정 종가에서 제외합니다."
        )
      closes = closes_series.tolist()
      if len(closes) < 2:
        raise ValueError("history too short")
      asof = str(_us_bar_date(closes_series.index[-1]))
      prev_asof = str((prev or {}).get("asof") or "")
      # 직전 스냅샷이 바로 그 미확정 당일 bar 였다면 날짜가 하루 뒤로 가는 것은
      # 정상적인 교정이므로 역행 응답 방어에서 예외로 둡니다. 직전 스냅샷이 쓴
      # 봉이 이력에서 철회된 경우도 같은 교정이라 예외로 둡니다.
      if (
          _asof_regressed(asof, prev)
          and prev_asof not in dropped_asofs
          and not _prior_bar_withdrawn(prev_asof, raw_dates)
      ):
        print(
            f"Warning: {yf_ticker} 응답 날짜 {asof} 가 직전"
            f" {prev.get('asof')} 보다 과거라 갱신을 건너뜁니다."
        )
        STATUS.fail(
            yf_ticker, f"응답 날짜 {asof} 가 직전 {prev.get('asof')} 보다 과거"
        )
        return prev
      curr = float(closes[-1])
      prev_1d = float(closes[-2])
      prev_1w = float(closes[-6]) if len(closes) >= 6 else float(closes[0])
      STATUS.ok(yf_ticker)
      return {
          "value": round(curr, 2),
          "chg1d": round((curr - prev_1d) / prev_1d * 100, 2),
          "chg1w": round((curr - prev_1w) / prev_1w * 100, 2),
          "asof": asof,
          # 이 값이 '마감된 세션의 확정 종가'임을 남깁니다(장중 중간값 아님).
          "closeConfirmed": True,
      }
    except Exception as e:
      print(
          f"Index snapshot {yf_ticker} attempt {attempt}/{max_retries} failed:"
          f" {e}"
      )
      if attempt < max_retries:
        time.sleep(1.5 * attempt)
  STATUS.fail(yf_ticker, "시세 조회 실패 → 직전값 유지")
  return prev


FX_PAIRS = [("KRW=X", "USD/KRW"), ("JPYKRW=X", "JPY/KRW")]


def get_fx_realized_vol(yf_ticker, label, prev=None, max_retries=2):
  """환율 20거래일 실현변동성(연율 %).

  변동성 지수(VIX·MOVE·GVZ·OVX)는 주식·채권·금·원유에만 있고 환율에는
  무료 지수가 없어, 각 환율 자체의 최근 20거래일 일간 로그수익률
  표준편차를 연율화(×√252)한 값을 같은 의미의 수치로 씁니다(추정값 아님).
  """
  for attempt in range(1, max_retries + 1):
    try:
      hist = yf.Ticker(yf_ticker).history(period="3mo")
      closes_series = _last_close(hist)
      raw_dates = [str(_fx_bar_date(ts)) for ts in closes_series.index]
      raw_asof = raw_dates[-1]
      closes_series = _drop_unclosed_fx_bars(closes_series, label)
      closes = [float(c) for c in closes_series.tolist()]
      if len(closes) < 22:
        raise ValueError("history too short")
      asof = str(_fx_bar_date(closes_series.index[-1]))
      # 직전 스냅샷이 그 진행 중이던 UTC 당일 봉(예: 12-16)을 썼다면, 가드로
      # 하루 앞선 확정 봉(12-15)으로 돌아가는 것은 정상적인 교정이므로 역행
      # 방어에서 예외로 둡니다(미국 지수 스냅샷과 같은 규칙). 직전 스냅샷이 쓴
      # 봉이 야후 이력에서 철회된 경우(주말 봉)도 같은 교정이라 예외로 둡니다.
      prev_asof = (prev or {}).get("asof") if isinstance(prev, dict) else None
      if (
          _asof_regressed(asof, prev)
          and str(prev_asof) != raw_asof
          and not _prior_bar_withdrawn(prev_asof, raw_dates)
      ):
        print(
            f"Warning: {label} 응답 날짜 {asof} 가 직전"
            f" {prev.get('asof')} 보다 과거라 갱신을 건너뜁니다."
        )
        STATUS.fail(f"{label} 변동성", f"응답 날짜 {asof} 가 직전 {prev.get('asof')} 보다 과거")
        return prev
      rets = [
          math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))
      ][-20:]
      mean = sum(rets) / len(rets)
      var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
      vol = math.sqrt(var * 252) * 100
      STATUS.ok(f"{label} 변동성")
      return {
          "value": round(vol, 2),
          "chg1d": round((closes[-1] - closes[-2]) / closes[-2] * 100, 2),
          "asof": asof,
      }
    except Exception as e:
      print(
          f"FX realized vol {label} attempt {attempt}/{max_retries} failed: {e}"
      )
      if attempt < max_retries:
        time.sleep(1.5 * attempt)
  STATUS.fail(f"{label} 변동성", "환율 변동성 계산 실패 → 직전값 유지")
  return prev


def get_fx_vol_map(prev=None):
  """환율쌍별 20일 실현변동성을 모아 {표시 티커: 스냅샷} 으로 돌려줍니다."""
  prev = prev or {}
  out = {}
  for yf_t, label in FX_PAIRS:
    snap = get_fx_realized_vol(yf_t, label, prev.get(label))
    if isinstance(snap, dict) and isinstance(snap.get("value"), (int, float)):
      out[label] = snap
  return out


def _realized_vol_payload(closes_series):
  """종가 시계열로 20거래일 실현변동성(연율 %) 카드를 만듭니다."""
  closes = [float(c) for c in closes_series.tolist()]
  if len(closes) < 22:
    raise ValueError("history too short")
  rets = [
      math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))
  ][-20:]
  mean = sum(rets) / len(rets)
  var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
  vol = math.sqrt(var * 252) * 100
  return {
      "value": round(vol, 2),
      "chg1d": round((closes[-1] - closes[-2]) / closes[-2] * 100, 2),
      "kospi": round(closes[-1], 2),
      "asof": str(closes_series.index[-1].date()),
  }


def _kospi_vol_from_naver(prev, floor_asof):
  """야후 ^KS11 실패·역행 시 네이버 금융 종가로 변동성을 계산합니다(실패 시 None)."""
  closes_series = kospi_fallback_closes()
  if closes_series is None:
    return None
  alt_asof = str(closes_series.index[-1].date())
  if _asof_regressed(alt_asof, {"asof": floor_asof}):
    print(
        f"Warning: 네이버 코스피 종가 {alt_asof} 도 직전 {floor_asof} 보다"
        " 과거라 보조 소스를 쓰지 않습니다."
    )
    return None
  try:
    payload = _realized_vol_payload(closes_series)
  except Exception as e:
    print(f"Warning: 네이버 코스피 변동성 계산 실패: {e}")
    return None
  payload["source"] = "naver"
  STATUS.ok("KOSPI 변동성")
  print(
      f"Warning: KOSPI 변동성 — 야후 ^KS11 대신 네이버 금융 종가({alt_asof})로"
      " 계산했습니다."
  )
  return payload


def get_kospi_realized_vol(prev=None, min_asof=None, max_retries=2):
  """국장 변동성: 코스피 일간 종가 20거래일 실현변동성(연율 %).

  VKOSPI(코스피200 변동성지수)는 무료 공개 API가 없어, 같은 의미의
  변동성 수치를 실제 코스피 종가로 계산합니다(추정값 아님).
  야후 ^KS11 이 실패하거나 과거 날짜를 돌려주면 네이버 금융 일봉으로 한 번 더
  시도합니다(2026-12-02 보강).
  """
  floor_asof = min_asof or (prev or {}).get("asof")
  for attempt in range(1, max_retries + 1):
    try:
      hist = yf.Ticker("^KS11").history(period="3mo")
      closes_series = _last_close(hist)
      closes_series = _drop_unclosed_kr_bars(closes_series, "KOSPI 변동성")
      asof = str(_kr_bar_date(closes_series.index[-1]))
      # 역행 가드: 이미 반영된 날짜보다 과거 응답이면 최신 스냅샷을 유지합니다.
      if _asof_regressed(asof, {"asof": floor_asof}):
        print(
            f"Warning: ^KS11 응답 날짜 {asof} 가 직전 코스피 스냅샷"
            f" {floor_asof} 보다 과거라 갱신을 건너뜁니다."
        )
        fallback = _kospi_vol_from_naver(prev, floor_asof)
        if fallback:
          return fallback
        STATUS.fail("KOSPI 변동성", f"응답 날짜 {asof} 가 직전 {floor_asof} 보다 과거")
        return prev
      payload = _realized_vol_payload(closes_series)
      STATUS.ok("KOSPI 변동성")
      return payload
    except Exception as e:
      print(
          f"KOSPI realized vol attempt {attempt}/{max_retries} failed: {e}"
      )
      if attempt < max_retries:
        time.sleep(1.5 * attempt)
  # 모든 재시도 실패 — 네이버 금융 보조 소스로 한 번 더
  fallback = _kospi_vol_from_naver(prev, floor_asof)
  if fallback:
    return fallback
  STATUS.fail("KOSPI 변동성", "변동성 계산 실패 → 직전값 유지")
  return prev


# 3. RSI(14) 계산 함수
def calc_rsi(closes, period=14):
  if len(closes) < period + 1:
    return 50.0
  deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
  gains = [d if d > 0 else 0 for d in deltas[-period:]]
  losses = [-d if d < 0 else 0 for d in deltas[-period:]]
  avg_gain = sum(gains) / period
  avg_loss = sum(losses) / period
  if avg_loss == 0:
    return 100.0
  rs = avg_gain / avg_loss
  return 100.0 - (100.0 / (1.0 + rs))


# 4. 점수 산식 (100점 = s1 35 + s2 30 + s3 20 + s4 15)
#
#   [채점 1] 200일 평균선 대비 위치 — 평균선 부근(0%)은 17점. 아래로 갈수록 완만하게
#            (-0.55점/%), 위로 갈수록 빠르게(-1.2점/%) 깎입니다. 만점(35)은
#            -33% 이하의 큰 할인 구간에서만 나옵니다.
#   [채점 2] 1년 고점 대비 할인율 + RSI 과매도 (30점)
#   [채점 3] 1년 가격 박스권 위치 (20점)
#   [채점 4] 공포 심리 — 자산군마다 기준 지표가 다릅니다(아래 S4_*).
#
# [채점 4] 공포 심리 기준 (자산군별 분리)
#   · 크립토        : 크립토 공포·탐욕 지수(alternative.me) + Hyperliquid 마이너스 펀딩비
#   · 미장 주식·리츠 : 미국 CNN 공포·탐욕 지수 (미수신 시 중립 50)
#   · 국장 주식·리츠 : 무료 공식 한국 공탐 지수가 없어 코스피 20거래일 실현변동성의
#                     공포 구간에만 가산 (변동성이 낮으면 가산 없음)
#   · 채권          : ICE BofA MOVE 지수(^MOVE, 미국 국채 변동성)
#   · 귀금속        : CBOE 금 변동성 지수(^GVZ)
#   · 원자재        : CBOE 원유 변동성 지수(^OVX)
#   · 환율          : 각 환율 자체의 20거래일 실현변동성(연율 %, ×√252)
#   변동성 지수는 '평온 → 3점, 공포 이상 → 15점' 선형 스케일로 3~15점을 매깁니다.
S4_NEUTRAL = 5
# 파킹 성격 종목(초단기 국채 ETF): 가격이 거의 움직이지 않아 '급등·매수 자제'
# 같은 코멘트가 사실과 맞지 않습니다. 전용 안내 문구를 쓰기 위한 목록입니다.
PARKING_TICKERS = {"SGOV"}
# 크립토(24시간 거래) — 1년을 달력 365일로 계산합니다(§3·검수 지침).
CRYPTO_TICKERS = {"BTC", "ETH", "SOL"}

# 신호등 커트라인 — 화면(app.js)의 GREEN_MIN 과 같은 값입니다. 컷은 유지(80/40)하고
# 3색의 의미만 카피로 다시 정의합니다(20년 백테스트: 0~40점 구간 수익률이 평평).
GREEN_MIN = 80
RED_MIN = 40

# BTC 반감기 날짜(다음 반감기는 2028-04 예정) — 사이클 위치를 '경과 개월'로 계산합니다.
HALVING_DATES = ("2012-11-28", "2016-07-09", "2020-05-11", "2024-04-20", "2028-04-15")
# MVRV Z 스냅샷이 오늘(KST) 기준 이 일수를 넘기면 결측으로 보고 대체 산식(재정규화)을 씁니다.
MVRV_STALE_DAYS = 3
S4_LABEL = {
    "crypto": "크립토 공탐",
    "us": "미장 CNN 공탐",
    "kr": "국장 변동성",
    "bonds": "채권 MOVE 지수",
    "metals": "금 변동성(GVZ)",
    "commodities": "원유 변동성(OVX)",
    "fx": "환율 20일 변동성",
    "neutral": "자산 중립(공탐 제외)",
}


def vol_fear_score(value, calm, panic):
  """변동성 지수값 → 공포 가산점(3~15).

  calm 이하면 3점, panic 이상이면 15점, 그 사이는 선형입니다.
  값이 없으면 None 을 돌려 호출한 쪽이 중립으로 처리하게 합니다.
  """
  if not isinstance(value, (int, float)) or isinstance(value, bool):
    return None
  ratio = (float(value) - calm) / float(panic - calm) if panic > calm else 0.0
  ratio = max(0.0, min(1.0, ratio))
  return int(round(3 + 12 * ratio))


def kospi_vol_fear_score(vol):
  """코스피 20일 실현변동성 → 공포 가산점(4~15). 낮은 변동성은 가산하지 않습니다."""
  if not isinstance(vol, (int, float)):
    return 7
  if vol < 12:
    return 4
  if vol < 18:
    return 6
  if vol < 25:
    return 9
  if vol < 35:
    return 12
  return 15


def _months_since(asof, start):
  """asof(YYYY-MM-DD) 기준 start 까지의 경과 개월(소수). 30.4375일/월."""
  try:
    a = datetime.strptime(str(asof)[:10], "%Y-%m-%d").date()
    b = datetime.strptime(str(start), "%Y-%m-%d").date()
  except ValueError:
    return None
  return (a - b).days / 30.4375


def _mvrv_points(z):
  """MVRV Z-Score 배점(40점) — 20년 백테스트의 Z 구간별 중앙값·승률 기준."""
  if z <= 0:
    return 40
  if z <= 1:
    return 32
  if z <= 2:
    return 22
  if z <= 3:
    return 12
  if z <= 5:
    return 5
  return 0


def _halving_points(months):
  """반감기 사이클 위치 배점(20점). 고점은 경과 12~18개월, 바닥은 24~32개월에 몰려 있었습니다."""
  if months is None:
    return 6
  if months < 6:
    return 8
  if months < 12:
    return 6
  if months < 18:
    return 2
  if months < 24:
    return 6
  if months < 32:
    return 20
  if months < 40:
    return 16
  if months < 48:
    return 10
  return 6


def _ma_points(diff):
  """크립토 200일선 이격 배점(15점, BTC)."""
  if diff <= -30:
    return 15
  if diff <= -15:
    return 12
  if diff <= 0:
    return 9
  if diff <= 10:
    return 5
  return 2


def _drop_points(mdd):
  """1년 고점 대비 낙폭 배점(BTC 10점 / ETH·SOL 25점)."""
  if mdd >= 70:
    return 10
  if mdd >= 55:
    return 8
  if mdd >= 40:
    return 6
  if mdd >= 25:
    return 4
  return 2


def _box_points(box, crypto_big=False):
  """1년 박스권 위치 배점(BTC 15점 / ETH·SOL 25점)."""
  if box < 0.2:
    return 25 if crypto_big else 15
  if box < 0.4:
    return 19 if crypto_big else 11
  if box < 0.6:
    return 12 if crypto_big else 7
  if box < 0.8:
    return 7 if crypto_big else 4
  return 3 if crypto_big else 1


def _crypto_ma_points(diff):
  """ETH·SOL 200일선 이격 배점(30점)."""
  if diff <= -30:
    return 30
  if diff <= -15:
    return 24
  if diff <= 0:
    return 18
  if diff <= 10:
    return 10
  return 4


def _crypto_mdd_points(mdd):
  """ETH·SOL 1년 고점 대비 낙폭 배점(25점)."""
  if mdd >= 70:
    return 25
  if mdd >= 55:
    return 20
  if mdd >= 40:
    return 15
  if mdd >= 25:
    return 10
  return 5


def _ret1y_points(ret):
  """ETH·SOL 1년 수익률 배점(20점) — 오르는 자산일수록 저점, 떨어진 자산일수록 고점."""
  if ret <= -50:
    return 20
  if ret <= -20:
    return 16
  if ret <= 0:
    return 12
  if ret <= 50:
    return 8
  return 4


def _mvrv_fresh(mvrv, today=None):
  """MVRV Z 스냅샷이 3일 안의 값인지 확인합니다(§3.5)."""
  if not isinstance(mvrv, dict) or mvrv.get("stale"):
    return False
  value = mvrv.get("value")
  if isinstance(value, bool) or not isinstance(value, (int, float)):
    return False
  date_str = str(mvrv.get("date") or "")
  if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
    return False
  today = today or datetime.now(KST).date()
  try:
    mvrv_date = datetime.strptime(date_str, "%Y-%m-%d").date()
  except ValueError:
    return False
  return abs((today - mvrv_date).days) <= MVRV_STALE_DAYS


def _apply_crypto_score(item, ctx):
  """크립토 전용 산식(§3).

  기존 역발상 산식(200일선·고점할인·박스·공탐)은 크립토에서 방향이 반대였습니다
  (20년 백테스트: 기존 초록불이 2018·2022 하락장 전체를 통과했습니다).
  그래서 커트라인은 그대로 두고 산식만 바꿉니다.
    · BTC  : MVRV Z(40) + 반감기 사이클(20) + 200일선(15) + 가격 위치(25)
    · ETH·SOL: 200일선(30) + 고점 대비 낙폭(25) + 1년 박스(25) + 1년 수익률(20)
  MVRV 가 3일 넘게 오래되면 BTC는 나머지 60점을 100점으로 재정규화합니다(추정치 생성 없음).
  """
  ma_diff = float(item["maDiff"])
  mdd = float(item["mddPct"])
  box = float(item["boxPos"])
  ret1y = item.get("ret1y")
  ret1y = float(ret1y) if isinstance(ret1y, (int, float)) else None
  ticker = str(item["ticker"])
  asof = str(item.get("asof") or "")

  # 반감기 경과 개월 — 구간 판정은 내림, 표시는 반올림(사이클 표와 같은 방식).
  passed = [d for d in HALVING_DATES if d <= asof] if asof else list(HALVING_DATES)
  halving = max(passed) if passed else HALVING_DATES[0]
  months = _months_since(asof, halving) if asof else None
  item["halvingMonths"] = round(months, 1) if months is not None else None

  if ticker == "BTC":
    mvrv = ctx.get("mvrv_z") or {}
    fresh = _mvrv_fresh(mvrv, ctx.get("today"))
    z = float(mvrv["value"]) if fresh else None
    a2 = _halving_points(months)
    a3 = _ma_points(ma_diff)
    price = _drop_points(mdd) + _box_points(box)
    if fresh:
      a1 = _mvrv_points(z)
      score = a1 + a2 + a3 + price
      s_vals = [a1, a2, a3, price]
      axes = [
          {"key": "a1", "name": "MVRV Z", "max": 40, "value": a1},
          {"key": "a2", "name": "반감기 사이클", "max": 20, "value": a2},
          {"key": "a3", "name": "200일선", "max": 15, "value": a3},
          {"key": "a4", "name": "가격 위치", "max": 25, "value": price},
      ]
      item["mvrvFallback"] = False
      item["s4Basis"] = f"가격 위치 — 고점 대비 -{mdd:.1f}% · 박스권 {box:.2f}"
    else:
      # 재정규화(A안): 나머지 60점을 100점 만점으로 환산합니다.
      raw = a2 + a3 + price
      score = int(round(raw * 100 / 60))
      vals = [int(round(v * 100 / 60)) for v in (a2, a3, price)]
      vals[vals.index(max(vals))] += score - sum(vals)  # 반올림 오차 흡수
      a1 = 0
      s_vals = [0, vals[0], vals[1], vals[2]]
      axes = [
          {"key": "a2", "name": "반감기 사이클 (MVRV 없음)", "max": int(round(20 * 100 / 60)), "value": vals[0]},
          {"key": "a3", "name": "200일선 (MVRV 없음)", "max": int(round(15 * 100 / 60)), "value": vals[1]},
          {"key": "a4", "name": "가격 위치 (MVRV 없음)", "max": int(round(25 * 100 / 60)), "value": vals[2]},
      ]
      item["mvrvFallback"] = True
      item["s4Basis"] = (
          "MVRV 없이 반감기·200일선·가격 위치로 재정규화")
    cycle_txt = f"반감기 {months:.0f}개월 경과" if months is not None else "반감기 위치 미상"
    if fresh:
      if score >= GREEN_MIN:
        comment = (
            f"사이클 바닥권입니다. MVRV Z {z:+.2f} · {cycle_txt} — 장기 적립을 시작할"
            " 자리로 봅니다.")
      elif score >= RED_MIN:
        comment = (
            f"사이클 중간 구간입니다. MVRV Z {z:+.2f} · {cycle_txt} — 비중은 그대로 두고"
            " 분할 적립을 이어가세요.")
      else:
        comment = (
            f"고점권입니다. MVRV Z {z:+.2f} · {cycle_txt} — 신규 매수는 미루고"
            " 비중 조절 자리로 봅니다.")
    else:
      if score >= GREEN_MIN:
        comment = (
            f"(MVRV 미수신) {cycle_txt} · 200일선 대비 {ma_diff:+.1f}% — 장기 적립을"
            " 시작할 자리로 봅니다.")
      elif score >= RED_MIN:
        comment = (
            f"(MVRV 미수신) {cycle_txt} · 200일선 대비 {ma_diff:+.1f}% — 분할 적립을"
            " 이어갈 자리로 봅니다.")
      else:
        comment = (
            f"(MVRV 미수신) {cycle_txt} · 200일선 대비 {ma_diff:+.1f}% — 신규 매수는"
            " 미루고 비중 조절 자리로 봅니다.")
    item["s4Label"] = "사이클·가격 위치"
  else:
    a1 = _crypto_ma_points(ma_diff)
    a2 = _crypto_mdd_points(mdd)
    a3 = _box_points(box, crypto_big=True)
    a4 = _ret1y_points(ret1y) if ret1y is not None else 12
    score = a1 + a2 + a3 + a4
    s_vals = [a1, a2, a3, a4]
    axes = [
        {"key": "a1", "name": "200일선", "max": 30, "value": a1},
        {"key": "a2", "name": "고점 대비 낙폭", "max": 25, "value": a2},
        {"key": "a3", "name": "1년 박스", "max": 25, "value": a3},
        {"key": "a4", "name": "1년 수익률", "max": 20, "value": a4},
    ]
    item["mvrvFallback"] = False
    item["s4Label"] = "1년 수익률"
    item["s4Basis"] = (
        f"1년 수익률 {ret1y:+.0f}%" if ret1y is not None else "1년 이력 부족 → 중립 12점")
    ret_txt = f"1년 수익률 {ret1y:+.0f}%" if ret1y is not None else "1년 이력 부족"
    if score >= GREEN_MIN:
      comment = (
          f"사이클 바닥권입니다. {ret_txt} · 200일선 대비 {ma_diff:+.1f}% — 장기 적립을"
          " 시작할 자리로 봅니다.")
    elif score >= RED_MIN:
      comment = (
          f"추세 중간 구간입니다. {ret_txt} · 200일선 대비 {ma_diff:+.1f}% — 비중은"
          " 그대로 두고 분할 적립을 이어가세요.")
    else:
      comment = (
          f"고점권입니다. {ret_txt} · 200일선 대비 {ma_diff:+.1f}% — 신규 매수는 미루고"
          " 비중 조절 자리로 봅니다.")
    if ticker == "SOL":
      # SOL은 상장(2021-04) 이후 한 사이클만 있어 표본이 1개입니다.
      item["sampleNote"] = "표본 1사이클 — 참고용"

  item["score"] = score
  item["s1"], item["s2"], item["s3"], item["s4"] = s_vals
  item["axes"] = axes
  item["comment"] = comment
  item["trap"] = False
  item["trapBasis"] = None
  return item


def _trend_trap(item, basis):
  """가치함정 참고 라벨(§2) — 필터가 아니라 화면 표시입니다.

  조건: (5년 수익률 < 0) AND (종가 < 200일선) AND (1년 수익률 < 0).
  20년 백테스트에서 TLT 초록불의 74.7%·IEF 100%를 잡았고 SPY·QQQ·GLD는 0%였습니다.
  라벨이 붙은 초록불이 더 좋았던 자산(KOSPI·CPER·VNQ)도 있어 매수 제외 규칙으로 쓰지 않습니다.
  크립토는 §3 전용 산식이 사이클을 판정하므로 제외하고, 파킹 ETF·5년 이력 없는 자산도 제외합니다.
  """
  if basis == "crypto" or str(item["ticker"]) in PARKING_TICKERS:
    return False, None
  ret5 = item.get("ret5y")
  ret1 = item.get("ret1y")
  if not isinstance(ret5, (int, float)) or not isinstance(ret1, (int, float)):
    return False, None
  ma_diff = float(item["maDiff"])
  if ret5 < 0 and ma_diff < 0 and ret1 < 0:
    return True, f"5년 {ret5:+.1f}% · 200일선 {ma_diff:+.1f}% · 1년 {ret1:+.1f}%"
  return False, None


def apply_score(item, basis, ctx):
  """수집한 원 지표(item)로 s1~s4·총점·코멘트를 다시 계산해 item에 채웁니다."""
  if basis == "crypto":
    return _apply_crypto_score(item, ctx)
  ma_diff = float(item["maDiff"])
  mdd = float(item["mddPct"])
  rsi = float(item["rsi"])
  box = float(item["boxPos"])

  # [채점 1] 200일 평균선 대비 (35점 만점: 평균선보다 낮을수록 고득점)
  slope = 1.2 if ma_diff > 0 else 0.55
  s1 = int(max(5, min(35, round(17 - ma_diff * slope))))

  # [채점 2] 1년 고점 대비 할인율(MDD) + RSI 과매도 (30점 만점)
  rsi_score = max(0, min(15, round((70 - rsi) * 0.3)))
  mdd_score = max(0, min(15, round(mdd * 0.5)))
  s2 = int(max(4, min(30, rsi_score + mdd_score)))

  # [채점 3] 1년 가격 박스권 위치 매력도 (20점 만점: 박스권 하단일수록 고득점)
  s3 = int(max(4, min(20, round((1.0 - box) * 20))))

  # [채점 4] 자산군별 공포 심리 (15점 만점)
  if basis == "crypto":
    fng_info = ctx.get("crypto_fng") or {}
    fng_val = fng_info.get("value", 50)
    s4 = int(max(3, min(15, round((100 - fng_val) * 0.15))))
    s4_basis = f"크립토 공포탐욕 {fng_val} ({fng_info.get('labelKo', '중립')})"
    coin_key = str(item["ticker"]).replace("/KRW", "")
    funding = ctx.get("hl_funding") or {}
    if coin_key in funding and funding[coin_key] < 0:
      s4 = min(15, s4 + 3)  # 숏 과열(마이너스 펀딩비) 시 역발상 가산점
      s4_basis += " · 마이너스 펀딩비 +3"
  elif basis == "us":
    us_fng = ctx.get("us_fng") or {}
    us_val = us_fng.get("value")
    if isinstance(us_val, (int, float)):
      s4 = int(max(3, min(15, round((100 - us_val) * 0.15))))
      s4_basis = f"미장 CNN 공포탐욕 {us_val}"
      if us_fng.get("labelKo"):
        s4_basis += f" ({us_fng['labelKo']})"
    else:
      s4 = int(max(3, min(15, round((100 - 50) * 0.15))))
      s4_basis = "미장 CNN 공탐 미수신 → 중립 50으로 계산"
  elif basis == "kr":
    vol_info = ctx.get("kospi_vol") or {}
    vol = vol_info.get("value")
    s4 = kospi_vol_fear_score(vol)
    if isinstance(vol, (int, float)):
      s4_basis = f"코스피 20일 변동성 {vol}%"
      if vol_info.get("labelKo"):
        s4_basis += f" ({vol_info['labelKo']})"
    else:
      s4_basis = "코스피 변동성 미수신 → 중립 가산"
  elif basis == "bonds":
    # ICE BofA MOVE: 평온 55~75 · 보통 80~100 · 공포 110~140+
    val = (ctx.get("move") or {}).get("value")
    s4 = vol_fear_score(val, 55, 140)
    if s4 is None:
      s4 = S4_NEUTRAL
      s4_basis = "채권 MOVE 미수신 → 중립 5점"
    else:
      s4_basis = f"채권 변동성 MOVE {val:.1f}"
  elif basis == "metals":
    # CBOE Gold VIX(GVZ): 평온 12~16 · 보통 18~24 · 공포 30~40+
    val = (ctx.get("gvz") or {}).get("value")
    s4 = vol_fear_score(val, 12, 38)
    if s4 is None:
      s4 = S4_NEUTRAL
      s4_basis = "금 변동성 GVZ 미수신 → 중립 5점"
    else:
      s4_basis = f"CBOE 금 변동성 GVZ {val:.1f}"
  elif basis == "commodities":
    # CBOE Oil VIX(OVX): 평온 20~30 · 보통 32~45 · 공포 55~70+
    val = (ctx.get("ovx") or {}).get("value")
    s4 = vol_fear_score(val, 20, 65)
    if s4 is None:
      s4 = S4_NEUTRAL
      s4_basis = "원유 변동성 OVX 미수신 → 중립 5점"
    else:
      s4_basis = f"CBOE 원유 변동성 OVX {val:.1f}"
  elif basis == "fx":
    # 환율 20일 실현변동성: 평온 5% 이하 · 보통 7~10% · 고변동성 14~18%+
    val = ((ctx.get("fx_vol") or {}).get(str(item["ticker"])) or {}).get("value")
    s4 = vol_fear_score(val, 4, 16)
    if s4 is None:
      s4 = S4_NEUTRAL
      s4_basis = "환율 변동성 미수신 → 중립 5점"
    else:
      s4_basis = f"환율 20일 실현변동성 {val:.1f}%"
  else:
    s4 = S4_NEUTRAL
    s4_basis = "이 자산군은 공탐 지수를 쓰지 않습니다(중립 5점 고정)"

  total_score = s1 + s2 + s3 + s4

  # 자동 코멘트 생성 (신호등 커트라인 GREEN_MIN / RED_MIN 과 같은 기준)
  #   20년 백테스트에서 빨강불 다음 1년(+12.0%)은 전체 평균(+12.4%)과 같았습니다.
  #   "과열·매수 자제"는 데이터와 반대여서 "추세 상승 · 적립 유지"로 바꿨습니다.
  if total_score >= GREEN_MIN:
    comment = (
        f"200일 평균선 대비 {ma_diff:+.1f}%, 1년 고점 대비 -{mdd:.1f}% — 위기 구간의"
        " 바닥권입니다. 장기 적립 비중을 늘릴 자리로 봅니다."
    )
  elif total_score >= RED_MIN:
    comment = (
        f"장기 추세선 부근의 적정 가치 구간(RSI {rsi:.0f})입니다. 정해진"
        " 날짜에 평소대로 분할 적립을 유지하세요."
    )
  else:
    comment = (
        f"200일 평균선 대비 {ma_diff:+.1f}% — 추세가 살아 있는 구간입니다. 정기"
        " 적립은 그대로 두고, 추가 매수만 나눠서 하세요."
    )

  # 대기 자금을 잠시 넣어 두는 파킹 ETF(SGOV 등)는 가격이 하루 몇 센트 안에서만
  # 움직여 '단기 급등·매수 자제' 라는 코멘트가 사실과 다릅니다.
  if str(item["ticker"]) in PARKING_TICKERS:
    comment = (
        "미국 초단기 국채(0~3개월) 파킹 ETF입니다. 주가가 거의 움직이지 않아"
        " 급등·과열을 따질 자산이 아닙니다. 대기 자금을 잠시 넣어 두는 자리로"
        f" 보고, 200일 평균선 대비 {ma_diff:+.1f}% 위치만 참고하세요."
    )

  item["score"] = total_score
  item["s1"] = s1
  item["s2"] = s2
  item["s3"] = s3
  item["s4"] = s4
  item["s4Label"] = S4_LABEL.get(basis, S4_LABEL["neutral"])
  item["s4Basis"] = s4_basis
  item["comment"] = comment
  # 모달 4축 레이더용 — 비크립토는 기존 s1~s4 를 같은 배점 그대로 옮겨 적습니다(모양 불변).
  item["axes"] = [
      {"key": "s1", "name": "200일선", "max": 35, "value": s1},
      {"key": "s2", "name": "고점할인·RSI", "max": 30, "value": s2},
      {"key": "s3", "name": "1년 박스", "max": 20, "value": s3},
      {"key": "s4", "name": "공포심리", "max": 15, "value": s4},
  ]
  trap, trap_basis = _trend_trap(item, basis)
  item["trap"] = trap
  item["trapBasis"] = trap_basis
  # 크립토 전용 필드 — 20종 모두 같은 키를 갖도록 비크립토는 null/false 로 남깁니다(스키마 단순화).
  item.setdefault("halvingMonths", None)
  item.setdefault("mvrvFallback", False)
  return item


def _close_near(closes_series, target, tol_days=7):
  """target 날짜와 가장 가까운(±tol_days) 종가. 없으면 None."""
  idx = closes_series.index
  if len(idx) == 0:
    return None
  pos = idx.searchsorted(target, side="left")
  best = None
  for k in (pos - 1, pos):
    if 0 <= k < len(idx):
      gap = abs((idx[k] - target).days)
      if gap <= tol_days and (best is None or gap < best[0]):
        best = (gap, k)
  return float(closes_series.iloc[best[1]]) if best else None


def _return_pct(closes_series, display_ticker):
  """1년·n년 수익률(%).

  · 1년: 크립토는 달력 365일(24시간 거래라 행수=일수), 그 외는 252거래일 전 종가.
    백테스트 스크립트가 크립토에 252행(≈8.3개월)을 쓴 것은 오류로 확정됐습니다.
  · 5년: 거래일 1,260일 전(크립토는 달력 1,825일). 이력이 모자라면 None(추정 금지).
  """
  curr = float(closes_series.iloc[-1])
  n = len(closes_series)
  is_crypto = display_ticker in CRYPTO_TICKERS
  if is_crypto:
    base1 = _close_near(closes_series, closes_series.index[-1] - pd.Timedelta(days=365))
    base5 = _close_near(closes_series, closes_series.index[-1] - pd.Timedelta(days=1825))
  else:
    base1 = float(closes_series.iloc[-253]) if n >= 253 else None
    base5 = float(closes_series.iloc[-1261]) if n >= 1261 else None
  ret1 = round((curr / base1 - 1) * 100, 1) if base1 else None
  ret5 = round((curr / base5 - 1) * 100, 1) if base5 else None
  return ret1, ret5


def _build_item(closes_series, display_ticker, name, unit_prefix, unit_suffix):
  """종가 시계열로 카드 지표(가격·등락·이동평균·1년 고점·RSI·박스 위치)를 만듭니다.

  야후 응답과 네이버 보조 응답이 같은 산식을 쓰도록 여기로 모았습니다.
  시세 조회 기간을 5~6년으로 늘렸기 때문에, 1년 지표(고점·저점·MA200·RSI·박스)는
  반드시 마지막 365일 구간으로 잘라 계산합니다. 전체 시계열로 계산하면 s2·s3가 달라집니다.
  5년 수익률(ret5y)만 전체 시계열에서 계산합니다.
  """
  idx = closes_series.index
  last_ts = idx[-1]
  one_year = closes_series[idx > last_ts - pd.Timedelta(days=365)]
  if len(one_year) < 30:
    one_year = closes_series
  closes = one_year.tolist()
  asof = str(last_ts.date())
  curr = closes[-1]
  prev_1d = closes[-2] if len(closes) >= 2 else curr
  prev_1w = closes[-6] if len(closes) >= 6 else closes[0]

  chg1d = round(((curr - prev_1d) / prev_1d) * 100, 1)
  chg1w = round(((curr - prev_1w) / prev_1w) * 100, 1)

  ma200 = (
      sum(closes[-200:]) / len(closes[-200:])
      if len(closes) >= 200
      else sum(closes) / len(closes)
  )
  high_1y = max(closes)
  low_1y = min(closes)
  # 1년 고점이 언제였는지(문구에 날짜를 병기해 기준 시점을 분명히 함)
  high_date = str(
      one_year.index[max(range(len(closes)), key=lambda i: closes[i])].date()
  )
  rsi = calc_rsi(closes)

  ret1y, ret5y = _return_pct(closes_series, display_ticker)

  # 채점에 쓰는 원 지표를 그대로 담아 둡니다. 점수(s1~s4)는 main()에서 자산군별
  # 기준을 붙여 매기므로, 시세 조회가 실패해 직전 스냅샷을 유지할 때도 같은
  # 산식으로 다시 채점할 수 있습니다.
  ma_diff_pct = ((curr - ma200) / ma200) * 100
  mdd_pct = ((high_1y - curr) / high_1y) * 100
  box_pos = (
      (curr - low_1y) / (high_1y - low_1y) if high_1y != low_1y else 0.5
  )

  # 가격 포맷팅
  if unit_suffix == "원":
    price_val = curr * 100 if display_ticker == "JPY/KRW" else curr
    price_str = f"{price_val:,.0f}원"
  else:
    price_str = (
        f"{unit_prefix}{curr:,.1f}"
        if curr < 1000
        else f"{unit_prefix}{curr:,.0f}"
    )

  return {
      "ticker": display_ticker,
      "name": name,
      "price": price_str,
      "chg1d": chg1d,
      "chg1w": chg1w,
      "asof": asof,
      "raw_price": curr,
      # 1년 고점 대비 할인율: '국장 vs 미장' 상대 비교에 쓴 뒤 저장 전 제거합니다.
      "raw_mdd": round(mdd_pct, 2),
      "raw_high_date": high_date,
      # 점수 재계산용 원 지표(모달 설명·검증에도 그대로 쓸 수 있습니다)
      "maDiff": round(ma_diff_pct, 2),
      "mddPct": round(mdd_pct, 2),
      "rsi": round(rsi, 1),
      "boxPos": round(box_pos, 3),
      # 가치함정 라벨(§2)용 — 1년/5년 수익률. 이력이 모자라면 null(추정 금지).
      "ret1y": ret1y,
      "ret5y": ret5y,
  }


def _apply_crypto_spot(item, spot, closes_series):
  """카드 '현재가'만 최신 스팟으로 바꿉니다(점수·지표는 완료 봉 기준 그대로).

  채점에 쓰는 maDiff·mddPct·boxPos·rsi·ret1y 는 `_build_item` 이 완료 봉으로 계산해
  둔 값을 손대지 않고, 화면 가격과 그 가격의 등락률(chg1d·chg1w)만 스팟 기준으로
  맞춥니다(그래야 보이는 가격과 퍼센트가 서로 맞아떨어짐).
  스팟이 없거나 값이 이상하면 아무것도 바꾸지 않아 완료 봉 종가 표시로 폴백합니다.
  """
  try:
    price = float((spot or {}).get("price"))
    last_close = float(item.get("raw_price"))
  except (TypeError, ValueError, AttributeError):
    return item
  if price <= 0 or last_close <= 0:
    return item
  # 크립토는 모두 USD($) 표기 — 다른 통화 표기가 들어오면 건드리지 않습니다.
  if not str(item.get("price", "")).startswith("$"):
    return item
  if abs(price / last_close - 1) > CRYPTO_SPOT_MAX_DEVIATION:
    print(
        f"Warning: {item.get('ticker')} 스팟 {price:,.2f} 가 완료 봉 종가"
        f" {last_close:,.2f} 와 {CRYPTO_SPOT_MAX_DEVIATION:.0%} 넘게 차이나"
        " 스팟을 쓰지 않습니다."
    )
    return item

  idx = closes_series.index
  one_year = closes_series[idx > idx[-1] - pd.Timedelta(days=365)]
  if len(one_year) < 30:
    one_year = closes_series
  closes = one_year.tolist()
  base_1w = closes[-6] if len(closes) >= 6 else closes[0]

  out = dict(item)
  out["price"] = (
      f"${price:,.1f}" if price < 1000 else f"${price:,.0f}"
  )
  out["raw_price"] = price
  out["chg1d"] = round((price / last_close - 1) * 100, 1)
  out["chg1w"] = round((price / base_1w - 1) * 100, 1)
  out["priceSpot"] = True
  out["priceSource"] = spot.get("source")
  out["priceAsOf"] = spot.get("asof")
  return out


def _kospi_item_from_naver(display_ticker, name, unit_prefix, unit_suffix, prev_item, min_asof):
  """야후 ^KS11 이 과거 응답·실패일 때 네이버 금융 일봉으로 카드를 만듭니다."""
  closes_series = kospi_fallback_closes()
  if closes_series is None:
    return None
  alt_asof = str(closes_series.index[-1].date())
  if _asof_regressed(alt_asof, {"asof": min_asof}):
    print(
        f"Warning: 네이버 코스피 종가 {alt_asof} 도 직전 {min_asof} 보다 과거라"
        " 보조 소스를 쓰지 않습니다."
    )
    return None
  try:
    item = _build_item(closes_series, display_ticker, name, unit_prefix, unit_suffix)
  except Exception as e:
    print(f"Warning: 네이버 코스피 지표 계산 실패: {e}")
    return None
  item["source"] = "naver"
  STATUS.ok(display_ticker)
  print(
      f"Warning: {display_ticker} — 야후 ^KS11 대신 네이버 금융 종가({alt_asof})로"
      " 계산했습니다."
  )
  return item


def analyze_ticker(
    yf_ticker,
    display_ticker,
    name,
    unit_prefix,
    unit_suffix,
    prev_item=None,
    min_asof=None,
    max_retries=2,
    spot=None,
):
  for attempt in range(1, max_retries + 1):
    try:
      hist = yf.Ticker(yf_ticker).history(period="6y")
      if hist.empty or len(hist) < 30:
        raise ValueError("Data insufficient or empty history")

      closes_series = _last_close(hist)
      # 미국 상장 ETF·주식도 장 마감(16:00 ET) 전 당일 일봉은 확정 종가가 아니므로
      # 그 bar 를 빼고 직전 확정 일봉으로 계산합니다(지수·크립토와 같은 원칙).
      # 이 가드가 없으면 23:55 KST 복구 실행처럼 미국장 중간에 도는 회차가 장중
      # 가격을 그날 종가로 표기해 신호등 색이 하루 안에 뒤집혔습니다
      # (2026-12-16 01:02 KST 회차: TLT 라이브 42/yellow vs 확정 종가 39/red).
      dropped_asofs = []
      if _is_us_listed(yf_ticker) and display_ticker not in CRYPTO_TICKERS:
        now_et = datetime.now(US_EASTERN)
        while len(closes_series) > 1 and not us_daily_bar_confirmed(
            _us_bar_date(closes_series.index[-1]), now_et
        ):
          dropped_asofs.append(str(_us_bar_date(closes_series.index[-1])))
          closes_series = closes_series.iloc[:-1]
        if dropped_asofs:
          print(
              f"Warning: {display_ticker} 당일 일봉 {dropped_asofs[0]} 은 미국장 마감"
              "(16:00 ET) 전이라 확정 종가에서 제외합니다."
          )
        if len(closes_series) < 30:
          raise ValueError("confirmed daily bars insufficient")
      if _is_kr_listed(yf_ticker) and display_ticker not in CRYPTO_TICKERS:
        # 한국 정규장(15:30 KST) 전 당일 봉은 장중 값이라 확정 종가에서 제외합니다.
        closes_series = _drop_unclosed_kr_bars(closes_series, display_ticker)
        if len(closes_series) < 30:
          raise ValueError("confirmed daily bars insufficient")
      if _is_fx_ticker(yf_ticker) and display_ticker not in CRYPTO_TICKERS:
        # 환율(=X) 일봉은 UTC 00:00 에 마감 — 진행 중 봉을 빼고 직전 확정 봉을 씁니다.
        closes_series = _drop_unclosed_fx_bars(closes_series, display_ticker)
        if len(closes_series) < 30:
          raise ValueError("confirmed daily bars insufficient")
      if display_ticker in CRYPTO_TICKERS:
        # 24시간 시장의 진행 중 봉은 종가가 아니므로 마지막 완료 봉만 씁니다.
        closes_series = _drop_unclosed_crypto_bars(closes_series, display_ticker)
        if len(closes_series) < 30:
          raise ValueError(
              "completed crypto daily bars insufficient"
          )
      asof = str(closes_series.index[-1].date())
      # 역행 가드: 이미 반영된 날짜보다 과거 응답이면 직전 정상값을 유지합니다.
      if _asof_regressed(asof, {"asof": min_asof}):
        print(
            f"Warning: {display_ticker} 응답 날짜 {asof} 가 직전"
            f" {min_asof} 보다 과거라 갱신을 건너뜁니다."
        )
        # 코스피는 네이버 금융 일봉으로 한 번 더 확인합니다(보조 소스도 역행이면 실패).
        if yf_ticker == "^KS11":
          fallback = _kospi_item_from_naver(
              display_ticker, name, unit_prefix, unit_suffix, prev_item, min_asof
          )
          if fallback:
            return fallback
        STATUS.fail(
            display_ticker, f"응답 날짜 {asof} 가 직전 {min_asof} 보다 과거"
        )
        return dict(prev_item) if prev_item else None
      item = _build_item(closes_series, display_ticker, name, unit_prefix, unit_suffix)
      if spot and display_ticker in CRYPTO_TICKERS:
        # 종가 기준일이 하루 전이라, 화면 현재가만 스팟으로 보여 줍니다(지표는 그대로).
        item = _apply_crypto_spot(item, spot, closes_series)
      STATUS.ok(display_ticker)
      return item
    except Exception as e:
      print(f"Error on {display_ticker} (attempt {attempt}/{max_retries}): {e}")
      if attempt < max_retries:
        time.sleep(1.5 * attempt)

  # 모든 재시도 실패 — 코스피는 네이버 금융 보조 소스로 한 번 더 시도합니다.
  if yf_ticker == "^KS11":
    fallback = _kospi_item_from_naver(
        display_ticker, name, unit_prefix, unit_suffix, prev_item, min_asof
    )
    if fallback:
      return fallback

  # 모든 재시도 실패 시 직전 정상 데이터가 있으면 유지 (종목 누락 방지)
  STATUS.fail(display_ticker, "시세 조회 실패 → 직전값 유지")
  if prev_item:
    print(
        f"Warning: Retaining previous snapshot for {display_ticker} due to"
        " fetch error."
    )
    fallback_item = dict(prev_item)
    return fallback_item

  return None


# ── 글로벌 ETF 자금 흐름 (Farside Investors · State Street SPDR) ───────
#   미국 거래일마다 'ETF 로 들어온 돈(+)/나간 돈(−)'을 백만 달러($M)로 봅니다.
#     · 크립토(BTC·ETH·SOL) : Farside Investors 가 발행사별 일별 순유입·순유출을
#                             표로 공개합니다. 표의 열 순서가 바뀌면 엉뚱한 티커에
#                             숫자가 붙으므로 먼저 티커 행(없으면 발행사 로고 alt)을
#                             검증하고, 검증에 실패하면 수치를 쓰지 않습니다.
#     · 주식·채권·금(SPY·GLD·SPTL·XSD·SDY·XME·XLE) : State Street(SPDR) 공식
#                             'NAV·발행주식수 일별 이력' 엑셀을 받아
#                             (Shares_t − Shares_{t−1}) × NAV_t / 1e6 으로 계산합니다.
#   어떤 자산이든 수집이 실패하면 추정치를 만들지 않고 직전 정상 스냅샷을 그대로
#   유지하며(status.degraded · stale=true), 쓸 수 있는 직전값도 없으면 비웁니다.
ETF_FLOW_URL = "https://farside.co.uk/btc/"
ETF_FLOW_SOURCE = "Farside Investors"
ETF_FLOW_LABEL = "비트코인 ETF 자금 흐름"
# BTC 표의 발행사 열 순서(헤더 로고 alt) → 표시 티커. 마지막 칸은 전 종목 합계입니다.
ETF_FLOW_ISSUERS = [
    ("Blackrock", "IBIT"),
    ("Fidelity", "FBTC"),
    ("Bitwise", "BITB"),
    # ARK 21Shares Bitcoin ETF 는 2026-12-14 부터 이름·티커를 바꿨습니다(ARKB → TBIT,
    # 21Shares Bitcoin ETF). Farside 도 새 티커로 표기하며 발행사 로고는 그대로 Ark 입니다.
    ("Ark", "TBIT"),
    ("Invesco", "BTCO"),
    ("Franklin", "EZBC"),
    ("Valkyrie", "BRRR"),
    ("VanEck", "HODL"),
    ("WTree", "BTCW"),
    ("MS", "MSBT"),
    ("Grayscale", "GBTC"),
    ("Grayscale", "BTC"),
]
# 화면에 칩으로 보여 줄 주요 발행사
ETF_FLOW_MAIN = ["IBIT", "FBTC", "BITB", "TBIT", "GBTC"]
ETF_FLOW_DAYS = 12  # data.json 에 남길 최근 거래일 수(표에는 약 3주치가 있습니다)
ETF_FLOW_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://farside.co.uk/",
}

# State Street(SPDR) 공식 일별 이력 엑셀 — 키 없이 열리는 공개 파일입니다.
#   열: Date · NAV · Shares Outstanding · Total Net Assets
SSGA_SOURCE = "State Street SPDR"
SSGA_BASE = (
    "https://www.ssga.com/library-content/products/fund-data/etfs/us/"
    "navhist-us-en-{file}.xlsx"
)
SSGA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,"
        "application/octet-stream,*/*"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.ssga.com/",
}

# 화면 탭 순서 = 이 목록 순서. 한 자산이 실패해도 나머지는 그대로 그립니다.
ETF_ASSETS = [
    {
        "id": "BTC",
        "provider": "farside",
        "nameKo": "비트코인",
        "nameEn": "Bitcoin spot ETF",
        "kind": "crypto",
        "unitLabel": "현물 ETF 12종 합계 · 발행사별",
        "label": ETF_FLOW_LABEL,
        "url": ETF_FLOW_URL,
        "tickers": [ticker for _, ticker in ETF_FLOW_ISSUERS],
        "alts": [name for name, _ in ETF_FLOW_ISSUERS],
        "main": ETF_FLOW_MAIN,
    },
    {
        "id": "ETH",
        "provider": "farside",
        "nameKo": "이더리움",
        "nameEn": "Ethereum spot ETF",
        "kind": "crypto",
        "unitLabel": "현물 ETF 11종 합계 · 발행사별",
        "label": "이더리움 ETF 자금 흐름",
        "url": "https://farside.co.uk/eth/",
        "tickers": [
            "ETHA", "ETHB", "FETH", "ETHW", "TETH", "ETHV",
            "QETH", "EZET", "MSSE", "ETHE", "ETH",
        ],
        "alts": [
            "Blackrock", "Blackrock", "Fidelity", "Bitwise", "21Shares", "VanEck",
            "Invesco", "Franklin", "ms", "Grayscale", "Grayscale",
        ],
        "main": ["ETHA", "FETH", "ETHE", "ETHW"],
    },
    {
        "id": "SOL",
        "provider": "farside",
        "nameKo": "솔라나",
        "nameEn": "Solana spot ETF",
        "kind": "crypto",
        "unitLabel": "현물 ETF 7종 합계 · 발행사별",
        "label": "솔라나 ETF 자금 흐름",
        "url": "https://farside.co.uk/sol/",
        "tickers": ["BSOL", "VSOL", "FSOL", "TSOL", "SOEZ", "MSOL", "GSOL"],
        "alts": ["Bitwise", "VanEck", "VanEck", "VanEck", "Franklin", "ms", "Grayscale"],
        "main": ["BSOL", "FSOL", "GSOL"],
    },
    {
        "id": "SPY",
        "provider": "ssga",
        "nameKo": "S&P 500",
        "nameEn": "SPDR S&P 500 ETF Trust",
        "kind": "us",
        "unitLabel": "SPDR S&P 500(SPY) · 발행주식수 × NAV",
        "label": "S&P 500 ETF 자금 흐름",
        "url": "https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy",
        "file": "spy",
        "tickerCheck": "SPY",
        "main": [],
    },
    {
        "id": "GLD",
        "provider": "ssga",
        "nameKo": "금",
        "nameEn": "SPDR Gold Shares",
        "kind": "metals",
        "unitLabel": "SPDR 금(GLD) · 발행주식수 × NAV",
        "label": "금 ETF 자금 흐름",
        "url": "https://www.ssga.com/us/en/intermediary/etfs/spdr-gold-shares-gld",
        "file": "gld",
        "tickerCheck": "GLD",
        "main": [],
    },
    {
        "id": "SPTL",
        "provider": "ssga",
        "nameKo": "미국 장기 국채",
        "nameEn": "SPDR Portfolio Long Term Treasury ETF",
        "kind": "bonds",
        "unitLabel": "SPDR 장기국채(SPTL) · 발행주식수 × NAV",
        "label": "미국 장기 국채 ETF 자금 흐름",
        "url": "https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-portfolio-long-term-treasury-index-etf-sptl",
        "file": "sptl",
        "tickerCheck": "SPTL",
        "main": [],
    },
    {
        "id": "XSD",
        "provider": "ssga",
        "nameKo": "미국 반도체",
        "nameEn": "SPDR S&P Semiconductor ETF",
        "kind": "us",
        "unitLabel": "SPDR 반도체(XSD) · 발행주식수 × NAV",
        "label": "미국 반도체 ETF 자금 흐름",
        "url": "https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-semiconductor-etf-xsd",
        "file": "xsd",
        "tickerCheck": "XSD",
        "main": [],
    },
    {
        "id": "SDY",
        "provider": "ssga",
        "nameKo": "미국 배당",
        "nameEn": "SPDR S&P Dividend ETF",
        "kind": "us",
        "unitLabel": "SPDR 배당(SDY) · 발행주식수 × NAV",
        "label": "미국 배당 ETF 자금 흐름",
        "url": "https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-dividend-etf-sdy",
        "file": "sdy",
        "tickerCheck": "SDY",
        "main": [],
    },
    {
        "id": "XME",
        "provider": "ssga",
        "nameKo": "금속·광업",
        "nameEn": "SPDR S&P Metals & Mining ETF",
        "kind": "commodities",
        "unitLabel": "SPDR 금속·광업(XME) · 발행주식수 × NAV",
        "label": "금속·광업 ETF 자금 흐름",
        "url": "https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-metals-mining-etf-xme",
        "file": "xme",
        "tickerCheck": "XME",
        "main": [],
    },
    {
        "id": "XLE",
        "provider": "ssga",
        "nameKo": "에너지",
        "nameEn": "Energy Select Sector SPDR Fund",
        "kind": "commodities",
        "unitLabel": "SPDR 에너지(XLE) · 발행주식수 × NAV",
        "label": "에너지 ETF 자금 흐름",
        "url": "https://www.ssga.com/us/en/intermediary/etfs/state-street-energy-select-sector-spdr-etf-xle",
        "file": "xle",
        "tickerCheck": "XLE",
        "main": [],
    },
]


def _etf_http_get(url, max_retries=3):
  """Farside 표 HTML 을 브라우저와 같은 헤더로 받아옵니다(3회 재시도)."""
  return _flow_http_get(url, ETF_FLOW_HEADERS, max_retries=max_retries).decode(
      "utf-8", errors="replace"
  )


def _flow_http_get(url, headers, max_retries=3, timeout=25):
  """공개 데이터 파일을 받아옵니다 — 지수 백오프로 최대 max_retries 회."""
  last_err = None
  for attempt in range(max_retries):
    try:
      req = urllib.request.Request(url, headers=headers)
      with urllib.request.urlopen(req, timeout=timeout) as res:
        if res.status != 200:
          raise RuntimeError(f"HTTP {res.status}")
        return res.read()
    except Exception as e:  # noqa: BLE001 — 소스별 실패는 상태로만 남깁니다
      last_err = e
      if attempt < max_retries - 1:
        time.sleep(1.5 * (attempt + 1))
  raise RuntimeError(f"응답 실패: {last_err}")


def _etf_cell_text(cell):
  """표 칸의 태그를 걷어내고 공백·특수문자를 정리합니다."""
  text = re.sub(r"<[^>]*>", " ", cell or "")
  return html_unescape(text).replace("\xa0", " ").strip()


def _etf_value(text):
  """'1,234.5'→1234.5 · '(45.2)'→-45.2 · '-'·''→None (미집계)."""
  token = (text or "").strip().replace(",", "")
  if not token or token in {"-", "–", "—", "n/a", "N/A"}:
    return None
  negative = token.startswith("(") and token.endswith(")")
  if negative:
    token = token[1:-1].strip()
  try:
    value = float(token)
  except ValueError:
    return None
  return round(-value if negative else value, 1)


def _etf_cell_alt(cell):
  m = re.search(r'alt="([^"]*)"', cell or "", re.I)
  return m.group(1).strip() if m else ""


def _parse_etf_flow_table(page, tickers=None, alts=None, max_days=ETF_FLOW_DAYS):
  """Farside 의 ETF 표에서 최근 일별 순유입/순유출을 뽑습니다.

  tickers/alts 를 주지 않으면 비트코인 표 기준입니다. 열 순서 검증은
  티커 행(IBIT·FBTC…)을 먼저 보고, 없으면 발행사 로고 alt 순서로 확인합니다.
  어느 쪽도 맞지 않으면 수치를 티커에 붙이지 않고 예외를 냅니다.
  """
  tickers = list(tickers or [t for _, t in ETF_FLOW_ISSUERS])
  alts = list(alts or [n for n, _ in ETF_FLOW_ISSUERS])

  tables = re.findall(r"<table[^>]*\betf\b[^>]*>([\s\S]*?)</table>", page, re.I)
  if not tables:
    raise RuntimeError("ETF 자금 흐름 표를 찾지 못했습니다")
  rows = re.findall(r"<tr[\s\S]*?</tr>", tables[0], re.I)
  if not rows:
    raise RuntimeError("ETF 표에 행이 없습니다")
  rows_cells = [re.findall(r"<t[hd][\s\S]*?</t[hd]>", row, re.I) for row in rows]

  # 1) 헤더 검증 — 티커 행이 가장 확실하고, 없거나 표기만 바뀌었으면 발행사 alt 순서로 확인합니다.
  #    티커 행이 우리 목록과 같은 순서면 그대로 쓰고, 다르면 alt 순서가 정확히 맞을 때만
  #    같은 열로 인정합니다(펀드 이름·티커 변경은 열 순서를 바꾸지 않습니다).
  #    alt 순서마저 다르면 수치를 티커에 붙이지 않고 거부합니다
  #    (열 순서가 바뀐 표에 우리 순서로 숫자를 붙이는 사고 방지).
  ticker_inner, ticker_width = None, None
  for cells in rows_cells:
    texts = [_etf_cell_text(c) for c in cells]
    inner = texts[1:-1]
    if len(inner) >= 2 and all(re.fullmatch(r"[A-Z]{2,6}", t or "") for t in inner):
      ticker_inner, ticker_width = inner, len(texts)
      break
  alt_width = None
  for cells in rows_cells:
    row_alts = [_etf_cell_alt(c) for c in cells]
    if len(row_alts) >= len(alts) + 2 and row_alts[1:len(alts) + 1] == alts:
      alt_width = len(row_alts)
      break
  width = None
  if ticker_inner is not None and ticker_inner == tickers:
    width = ticker_width
  elif alt_width is not None:
    width = alt_width
    if ticker_inner is not None:
      print(
          "Warning: ETF 표 티커 표기가 달라 발행사 로고 순서로 열을 확인했습니다 — "
          + ",".join(ticker_inner)
      )
  if width is None:
    if ticker_inner is not None:
      raise RuntimeError(
          "ETF 표 티커 열 순서가 예상과 다릅니다: " + ",".join(ticker_inner)
      )
    raise RuntimeError("ETF 표 헤더(티커·발행사 순서)를 확인하지 못했습니다")

  # 2) 날짜 행만 골라 수치를 읽습니다. (헤더·수수료·Total/Average 행은 제외)
  days = []
  for cells in rows_cells:
    if len(cells) != width:
      continue
    label = _etf_cell_text(cells[0])
    if not re.fullmatch(r"\d{1,2} [A-Z][a-z]{2} \d{4}", label):
      continue
    try:
      day = datetime.strptime(label, "%d %b %Y").date()
    except ValueError:
      continue
    total = _etf_value(_etf_cell_text(cells[-1]))
    if total is None:
      continue
    flows = {}
    missing = []
    for idx, ticker in enumerate(tickers):
      value = _etf_value(_etf_cell_text(cells[idx + 1]))
      flows[ticker] = value
      if value is None:
        missing.append(ticker)
    days.append(
        {"date": day.isoformat(), "total": total, "flows": flows, "missing": missing}
    )

  days.sort(key=lambda d: d["date"])
  # 발행사 신고가 하나도 없는 '아직 채워지지 않은' 마지막 행은 거래일로 세지 않습니다.
  while days and all(v is None for v in days[-1]["flows"].values()):
    days.pop()
  if not days:
    raise RuntimeError("ETF 표에서 일별 수치를 읽지 못했습니다")
  return days[-max_days:]


def _etf_streak(days):
  """연속 순유입/순유출 일수 — 0(변동 없음)은 연속을 끊습니다."""
  dir_word, count = "flat", 0
  for day in reversed(days):
    value = day.get("total")
    if value is None or value == 0:
      break
    side = "in" if value > 0 else "out"
    if dir_word == "flat":
      dir_word, count = side, 1
    elif dir_word == side:
      count += 1
    else:
      break
  return {"dir": dir_word, "days": count}


def _build_flow_snapshot(days, meta, extra=None):
  """자산 공통 스냅샷(최근 거래일·연속·5/7거래일 누적)을 만듭니다."""
  latest = days[-1]
  main_tickers = list(meta.get("main") or [])
  main_flows = {t: latest["flows"].get(t) for t in main_tickers}
  main_complete = bool(main_tickers) and all(v is not None for v in main_flows.values())
  others = (
      round(latest["total"] - sum(main_flows.values()), 1)
      if main_complete
      else None
  )

  def _sum(last_n):
    part = [d["total"] for d in days[-last_n:]]
    return round(sum(part), 1) if len(part) == last_n else None

  out_days = []
  for day in days:
    row = {"date": day["date"], "total": day["total"]}
    for ticker in main_tickers:
      row[ticker] = day["flows"].get(ticker)
    out_days.append(row)

  snapshot = {
      "id": meta["id"],
      "nameKo": meta["nameKo"],
      "nameEn": meta.get("nameEn"),
      "kind": meta.get("kind"),
      "unitLabel": meta.get("unitLabel"),
      "asof": latest["date"],
      "unit": "$M",
      "source": meta["source"],
      "sourceUrl": meta["url"],
      "mainTickers": main_tickers,
      "days": out_days,
      "latest": {
          "date": latest["date"],
          "total": latest["total"],
          "main": main_flows,
          "others": others,
      },
      "streak": _etf_streak(days),
      "sum5": _sum(5),
      "sum7": _sum(7),
      "partial": bool(latest.get("missing")),
      "partialTickers": list(latest.get("missing") or []),
      "fetchedAt": datetime.now(KST).isoformat(timespec="seconds"),
      "stale": False,
      "staleReason": None,
  }
  if extra:
    snapshot.update(extra)
    snapshot["stale"] = False
    snapshot["staleReason"] = None
  return snapshot


def _keep_previous(prev, reason):
  """수집 실패 시 직전 정상 스냅샷 유지(추정치 생성 금지)."""
  if prev and prev.get("days"):
    keep = dict(prev)
    keep["stale"] = True
    keep["staleReason"] = reason
    return keep
  return None


def get_farside_asset_flows(meta, prev=None, max_retries=3):
  """Farside 표 기반 자산(크립토) 일별 자금 흐름."""
  prev = prev if isinstance(prev, dict) else None
  try:
    page = _etf_http_get(meta["url"], max_retries=max_retries)
    days = _parse_etf_flow_table(page, meta["tickers"], meta["alts"])
    latest = days[-1]
    if _asof_regressed(latest["date"], prev):
      raise RuntimeError(
          f"직전 스냅샷({prev.get('asof')})보다 과거 응답({latest['date']})"
      )
    snapshot = _build_flow_snapshot(days, dict(meta, source=ETF_FLOW_SOURCE))
    STATUS.ok(meta["label"])
    return snapshot
  except Exception as e:  # noqa: BLE001 — 실패는 status 와 직전값 유지로 처리
    reason = str(e)[:200] or "실패"
    STATUS.fail(meta["label"], reason)
    print(f"Warning: {meta['label']} 수집 실패 — {reason}")
    return _keep_previous(prev, reason)


# ── State Street(SPDR) 일별 NAV·발행주식수 엑셀 ────────────────────────
#   순유입·순유출 = (Shares_t − Shares_{t−1}) × NAV_t / 1e6 ($M)
#   · 액면분할·주식수 재기재처럼 하루 사이 발행주식수가 50% 넘게 뛰면 그날은
#     계산하지 않고 건너뜁니다(가짜 플로우 방지).
#   · NAV·발행주식수가 비어 있는 행(휴장·미확정)은 건너뜁니다.
SSGA_SPLIT_GUARD = 0.5      # 하루 발행주식수 변화 50% 초과 → 분할로 보고 제외
SSGA_FLOW_GUARD = 0.35      # 하루 순유입/유출이 운용자산의 35% 초과 → 이상치로 보고 제외
SSGA_MIN_DAYS = 7           # 7거래일 막대를 그릴 수 있어야 채택


def _ssga_num(value):
  if isinstance(value, bool) or value is None:
    return None
  if isinstance(value, (int, float)):
    return float(value) if math.isfinite(float(value)) else None
  token = str(value).strip().replace(",", "").replace("$", "")
  if not token or token in {"-", "–", "—", "n/a", "N/A", "NaN"}:
    return None
  try:
    out = float(token)
  except ValueError:
    return None
  return out if math.isfinite(out) else None


def _ssga_date(value):
  if isinstance(value, datetime):
    return value.date()
  if hasattr(value, "year") and hasattr(value, "month") and hasattr(value, "day"):
    try:
      return datetime(value.year, value.month, value.day).date()
    except Exception:  # noqa: BLE001
      return None
  token = str(value or "").strip()
  for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"):
    try:
      return datetime.strptime(token, fmt).date()
    except ValueError:
      continue
  return None


def _parse_ssga_nav_history(blob, expect_ticker=None, max_days=ETF_FLOW_DAYS):
  """SPDR 엑셀에서 일별 순유입·순유출($M)을 계산합니다(네트워크 불필요)."""
  try:
    import openpyxl
  except ImportError as e:  # noqa: BLE001
    raise RuntimeError("openpyxl 미설치 — requirements.txt 를 확인하세요") from e

  try:
    workbook = openpyxl.load_workbook(
        io.BytesIO(blob), read_only=True, data_only=True
    )
  except Exception as e:  # noqa: BLE001
    raise RuntimeError(f"엑셀 파일을 열지 못했습니다: {e}") from e
  sheet = workbook[workbook.sheetnames[0]]
  rows = [row for row in sheet.iter_rows(values_only=True)]
  workbook.close()

  # 1) 파일이 맞는지(티커) · 열 위치(Date·NAV·Shares Outstanding) 확인
  ticker_seen = None
  columns = None
  for row in rows:
    if not row:
      continue
    head = str(row[0] or "").strip().lower()
    if head.startswith("ticker symbol"):
      ticker_seen = str(row[1] or "").strip()
      continue
    if head == "date":
      names = {}
      for idx, cell in enumerate(row):
        if cell is None:
          continue
        names[str(cell).strip().lower()] = idx
      if "nav" in names and "shares outstanding" in names:
        columns = (names["date"], names["nav"], names["shares outstanding"])
        break
  if expect_ticker and ticker_seen and expect_ticker.upper() not in ticker_seen.upper():
    raise RuntimeError(f"다른 펀드 파일입니다(티커 {ticker_seen})")
  if columns is None:
    raise RuntimeError("NAV·발행주식수 열을 찾지 못했습니다")

  date_idx, nav_idx, shares_idx = columns
  records = []
  for row in rows:
    if not row or len(row) <= shares_idx:
      continue
    day = _ssga_date(row[date_idx])
    if day is None:
      continue
    nav = _ssga_num(row[nav_idx])
    shares = _ssga_num(row[shares_idx])
    if nav is None or shares is None or nav <= 0 or shares <= 0:
      continue
    records.append({"date": day.isoformat(), "nav": nav, "shares": shares})

  # 같은 날짜가 여러 번 나오면 마지막 값을 씁니다(정정 공시 대응)
  by_date = {}
  for rec in records:
    by_date[rec["date"]] = rec
  records = [by_date[d] for d in sorted(by_date)]
  if len(records) < SSGA_MIN_DAYS + 1:
    raise RuntimeError(f"일별 이력이 부족합니다({len(records)}행)")
  # 2000년대 초 설정(seed) 구간의 급증까지 분할로 오인하지 않도록 화면에 쓰는 구간만 봅니다.
  records = records[-(max_days + 3):]

  guarded = False
  flows = []
  for i, rec in enumerate(records):
    if i == 0:
      continue
    prev = records[i - 1]
    delta = rec["shares"] - prev["shares"]
    aum = rec["shares"] * rec["nav"] / 1e6
    skip = False
    if prev["shares"] > 0 and abs(delta) > SSGA_SPLIT_GUARD * prev["shares"]:
      skip = True
    if aum > 0 and abs(delta * rec["nav"] / 1e6) > SSGA_FLOW_GUARD * aum:
      skip = True
    if skip:
      guarded = True
      continue
    flows.append(
        {
            "date": rec["date"],
            "total": round(delta * rec["nav"] / 1e6, 1),
            "flows": {},
            "missing": [],
            "_nav": rec["nav"],
            "_shares": rec["shares"],
        }
    )
  if len(flows) < SSGA_MIN_DAYS:
    raise RuntimeError(f"계산 가능한 거래일이 부족합니다({len(flows)}일)")

  return flows[-max_days:], guarded


def get_ssga_asset_flows(meta, prev=None, max_retries=3):
  """SPDR 공식 엑셀 기반 자산 일별 자금 흐름."""
  prev = prev if isinstance(prev, dict) else None
  url = SSGA_BASE.format(file=meta["file"])
  try:
    blob = _flow_http_get(url, SSGA_HEADERS, max_retries=max_retries, timeout=30)
    days, guarded = _parse_ssga_nav_history(
        blob, expect_ticker=meta.get("tickerCheck")
    )
    if _asof_regressed(days[-1]["date"], prev):
      raise RuntimeError(
          f"직전 스냅샷({prev.get('asof')})보다 과거 응답({days[-1]['date']})"
      )
    newest = days[-1]
    extra = {
        "nav": round(newest["_nav"], 2),
        "shares": int(newest["_shares"]),
        "aum": round(newest["_shares"] * newest["_nav"] / 1e6, 1),
        "splitGuard": guarded,
    }
    snapshot = _build_flow_snapshot(days, dict(meta, source=SSGA_SOURCE), extra)
    STATUS.ok(meta["label"])
    return snapshot
  except Exception as e:  # noqa: BLE001 — 실패는 status 와 직전값 유지로 처리
    reason = str(e)[:200] or "실패"
    STATUS.fail(meta["label"], reason)
    print(f"Warning: {meta['label']} 수집 실패 — {reason}")
    return _keep_previous(prev, reason)


def get_etf_flows_all(prev_map=None):
  """모든 ETF 자산을 차례로 수집해 {order, assets} 로 묶습니다.

  prev_map 은 data.json 의 etfFlowsByAsset(또는 자산 id→스냅샷 dict)입니다.
  한 자산이 실패해도 나머지는 그대로 담고, 실패한 자산은 직전 스냅샷을 유지합니다.
  """
  prev_map = prev_map if isinstance(prev_map, dict) else {}
  prev_assets = prev_map.get("assets") if isinstance(prev_map.get("assets"), dict) else prev_map
  prev_assets = prev_assets if isinstance(prev_assets, dict) else {}

  order = [meta["id"] for meta in ETF_ASSETS]
  assets = {}
  for meta in ETF_ASSETS:
    prev = prev_assets.get(meta["id"])
    if meta["provider"] == "farside":
      snapshot = get_farside_asset_flows(meta, prev)
    else:
      snapshot = get_ssga_asset_flows(meta, prev)
    if snapshot:
      assets[meta["id"]] = snapshot
  return {"order": order, "assets": assets}


def get_btc_etf_flows(prev=None, max_retries=3):
  """[하위 호환] 비트코인 현물 ETF 일별 자금 흐름만 수집합니다."""
  meta = next(m for m in ETF_ASSETS if m["id"] == "BTC")
  return get_farside_asset_flows(meta, prev, max_retries=max_retries)




# ── 비트코인 MVRV Z-Score (Explore21 · CC BY 4.0) ─────────────────────
#   시가총액과 실현시가총액(사람들이 산 평균 가격 기준)의 차이를 표준편차
#   (Z-score)로 나타낸 온체인 지표입니다. 무료·무키 공개 API(분당 30회)이고
#   화면에 출처 링크(Explore21 · CC BY 4.0)를 표기하면 됩니다.
#   응답의 metric.id 를 먼저 검증해 다른 지표가 오면 수치를 쓰지 않고, 수집이
#   실패하면 직전 정상 스냅샷을 유지합니다(추정치 생성 금지).
MVRV_Z_URL = "https://data.explore21.com/v1/metrics/bitcoin-mvrv-z-score/latest"
MVRV_Z_METRIC_ID = "bitcoin-mvrv-z-score"
MVRV_Z_SOURCE = "Explore21"
MVRV_Z_CHART_URL = "https://charts.explore21.com/bitcoin-mvrv-z-score"
MVRV_Z_LICENSE = "CC BY 4.0"
MVRV_Z_LABEL = "비트코인 MVRV Z-Score"
MVRV_Z_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


def _mvrv_http_get(url, max_retries=3):
  """MVRV JSON 을 받아옵니다(3회 재시도)."""
  last_err = None
  for attempt in range(max_retries):
    try:
      req = urllib.request.Request(url, headers=MVRV_Z_HEADERS)
      with urllib.request.urlopen(req, timeout=20) as res:
        if res.status != 200:
          raise RuntimeError(f"HTTP {res.status}")
        return res.read().decode("utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001 — 소스별 실패는 상태로만 남깁니다
      last_err = e
      if attempt < max_retries - 1:
        time.sleep(1.5 * (attempt + 1))
  raise RuntimeError(f"{MVRV_Z_SOURCE} 응답 실패: {last_err}")


def _parse_mvrv_payload(payload):
  """Explore21 latest 응답에서 날짜·Z-score·BTC 종가를 뽑습니다."""
  if not isinstance(payload, dict):
    raise RuntimeError("MVRV 응답 형식이 다릅니다")
  metric = payload.get("metric") or {}
  if metric.get("id") != MVRV_Z_METRIC_ID:
    raise RuntimeError(f"MVRV 지표 id 가 다릅니다({metric.get('id')})")
  rows = payload.get("data") or []
  picked = None
  for row in rows:
    if not isinstance(row, dict):
      continue
    date = str(row.get("date") or "")
    value = row.get("mvrv_z_score")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
      continue
    if isinstance(value, bool) or not isinstance(value, (int, float)):
      continue
    if not math.isfinite(value):
      continue
    picked = (date, float(value), row.get("btc_close_usd"))
  if picked is None:
    raise RuntimeError("MVRV 수치를 읽지 못했습니다")

  date, value, close = picked
  close_value = None
  if isinstance(close, (int, float)) and not isinstance(close, bool) and math.isfinite(close):
    close_value = round(float(close), 2)
  block = payload.get("as_of_block")
  return {
      "date": date,
      "value": round(value, 5),
      "btcCloseUsd": close_value,
      "asOfBlock": block if isinstance(block, int) and not isinstance(block, bool) else None,
  }


def get_btc_mvrv_zscore(prev=None, max_retries=3):
  """비트코인 MVRV Z-Score — 실패하면 직전 정상 스냅샷을 유지합니다."""
  prev = prev if isinstance(prev, dict) else None
  try:
    payload = json.loads(_mvrv_http_get(MVRV_Z_URL, max_retries=max_retries))
    parsed = _parse_mvrv_payload(payload)
    prev_date = prev.get("date") if prev else None
    if prev_date and str(parsed["date"]) < str(prev_date):
      raise RuntimeError(f"직전 스냅샷({prev_date})보다 과거 응답({parsed['date']})")
    STATUS.ok(MVRV_Z_LABEL)
    return {
        **parsed,
        "source": MVRV_Z_SOURCE,
        "chartUrl": MVRV_Z_CHART_URL,
        "license": MVRV_Z_LICENSE,
        "attribution": f"Data: {MVRV_Z_SOURCE} ({MVRV_Z_CHART_URL}), {MVRV_Z_LICENSE}",
        "fetchedAt": datetime.now(KST).isoformat(timespec="seconds"),
        "stale": False,
        "staleReason": None,
    }
  except Exception as e:  # noqa: BLE001 — 실패는 status 와 직전값 유지로 처리
    reason = str(e)[:200] or "실패"
    STATUS.fail(MVRV_Z_LABEL, reason)
    print(f"Warning: {MVRV_Z_LABEL} 수집 실패 — {reason}")
    if prev and prev.get("value") is not None:
      keep = dict(prev)
      keep["stale"] = True
      keep["staleReason"] = reason
      return keep
    return None


def main():
  STATUS.clear()
  prev_state = load_previous_state()
  prev_fng = prev_state.get("fng", 50)
  prev_items = prev_state.get("items", {})
  # 이미 반영된 코스피 종가 날짜(역행 응답 가드용)
  prev_kospi_asof = (prev_items.get("KOSPI") or {}).get("asof") or (
      prev_state.get("kospiVol") or {}
  ).get("asof")

  fng_info = get_crypto_fear_greed(
      fallback_val=prev_fng,
      fallback_label=prev_state.get("fng_label", "Neutral"),
      prev=prev_state.get("cryptoFng"),
  )
  fng = fng_info["value"]
  kimchi = get_kimchi_premium(prev_state.get("kimchi"))
  hl_funding = get_hl_funding()
  # 비트코인 MVRV Z-Score — BTC 채점(40점)에 쓰므로 카테고리 채점 전에 받아 둡니다.
  mvrv_z = get_btc_mvrv_zscore(prev_state.get("mvrvZScore"))

  # 시장 온도계: 미장 CNN 공포·탐욕 + VIX + 채권 MOVE + 국장 변동성
  us_fng = get_cnn_fear_greed(prev_state.get("usFng"))

  vix = get_index_snapshot("^VIX", prev_state.get("vix"))
  if vix and "value" in vix:
    vix["labelKo"] = _level_label(vix["value"], VIX_LEVELS)

  move = get_index_snapshot("^MOVE", prev_state.get("move"))
  if move and "value" in move:
    move["labelKo"] = _level_label(move["value"], MOVE_LEVELS)

  # 귀금속·원자재 변동성 지수 (채권 MOVE와 같은 무료 야후 시세)
  gvz = get_index_snapshot("^GVZ", prev_state.get("gvz"))
  if gvz and "value" in gvz:
    gvz["labelKo"] = _level_label(gvz["value"], GVZ_LEVELS)

  ovx = get_index_snapshot("^OVX", prev_state.get("ovx"))
  if ovx and "value" in ovx:
    ovx["labelKo"] = _level_label(ovx["value"], OVX_LEVELS)

  # 환율은 지수가 없어 각 환율 자체 20일 실현변동성으로 본다
  fx_vol = get_fx_vol_map(prev_state.get("fxVol"))

  kospi_vol = get_kospi_realized_vol(
      prev_state.get("kospiVol"), min_asof=prev_kospi_asof
  )
  if kospi_vol and "value" in kospi_vol:
    kospi_vol["labelKo"] = _level_label(kospi_vol["value"], KOSPI_VOL_LEVELS)

  # 크립토 스팟 시세 — 카드 '현재가' 표시용(점수는 아래에서 완료 일봉 기준으로 채점)
  crypto_spot = get_crypto_spot_prices()
  if crypto_spot:
    print(
        "크립토 스팟(현재가 표시용): "
        + " · ".join(
            f"{t} ${s['price']:,.2f}({s['source']})"
            for t, s in crypto_spot.items()
        )
    )

  # 자산군 아이디(cid) · 아이콘 · 이름 · [(야후 심볼, 표시 티커, 이름, 단위 접두, 단위, [채점4] 기준)]
  #   [채점4] 기준: crypto(크립토 공탐) / us(미장 CNN 공탐) / kr(코스피 변동성)
  #             / bonds(MOVE) / fx(환율 실현변동성) / metals(GVZ) / commodities(OVX)
  config = [
      (
          "bonds",
          "💵",
          "채권 · 환율",
          [
              ("TLT", "TLT", "미국 20년+ 장기채", "$", "", "bonds"),
              ("IEF", "IEF", "미국 7-10년 중기채", "$", "", "bonds"),
              ("JPYKRW=X", "JPY/KRW", "엔화 환율 (100엔)", "", "원", "fx"),
              ("SGOV", "SGOV", "미국 초단기채(파킹)", "$", "", "bonds"),
              ("KRW=X", "USD/KRW", "달러 환율", "", "원", "fx"),
          ],
      ),
      (
          "metals",
          "🥈",
          "귀금속 (금·은)",
          [
              ("SLV", "SLV", "은 ETF (Silver)", "$", "", "metals"),
              ("GLD", "GLD", "금 ETF (Gold)", "$", "", "metals"),
          ],
      ),
      (
          "reits",
          "🏢",
          "부동산 리츠",
          [
              ("O", "O", "리얼티 인컴 (월배당)", "$", "", "us"),
              ("VNQ", "VNQ", "미국 부동산 리츠", "$", "", "us"),
              ("476800.KS", "TIGER리츠", "한국 리츠 인프라", "", "원", "kr"),
          ],
      ),
      (
          "commodities",
          "🛢️",
          "원자재 (유가·구리)",
          [
              ("USO", "USO", "WTI 원유 ETF", "$", "", "commodities"),
              ("CPER", "CPER", "구리 ETF (닥터코퍼)", "$", "", "commodities"),
          ],
      ),
      (
          "stocks",
          "📈",
          "주식 (미·한)",
          [
              ("SCHD", "SCHD", "미국 배당다우존스", "$", "", "us"),
              ("SOXX", "SOXX", "미국 반도체 ETF", "$", "", "us"),
              ("^KS11", "KOSPI", "한국 코스피 지수", "", "", "kr"),
              ("SPY", "SPY", "미국 S&P 500", "$", "", "us"),
              ("QQQ", "QQQ", "미국 나스닥 100", "$", "", "us"),
          ],
      ),
      (
          "crypto",
          "🪙",
          "크립토 (코인)",
          [
              ("ETH-USD", "ETH", "이더리움 (Ethereum)", "$", "", "crypto"),
              ("BTC-USD", "BTC", "비트코인 (Bitcoin)", "$", "", "crypto"),
              ("SOL-USD", "SOL", "솔라나 (Solana)", "$", "", "crypto"),
          ],
      ),
  ]

  categories = []
  raw_map = {}
  mdd_map = {}
  high_date_map = {}
  score_ctx = {
      "crypto_fng": fng_info,
      "us_fng": us_fng,
      "kospi_vol": kospi_vol,
      "hl_funding": hl_funding,
      "move": move,
      "gvz": gvz,
      "ovx": ovx,
      "fx_vol": fx_vol,
      "mvrv_z": mvrv_z,
      "today": datetime.now(KST).date(),
  }

  for cid, icon, cname, tickers in config:
    items = []
    for yf_t, disp_t, tname, pre, suf, basis in tickers:
      p_item = prev_items.get(disp_t)
      res = analyze_ticker(
          yf_t,
          disp_t,
          tname,
          pre,
          suf,
          prev_item=p_item,
          min_asof=prev_kospi_asof if yf_t == "^KS11" else None,
          max_retries=2,
          spot=crypto_spot.get(disp_t),
      )
      if res:
        raw_price = res.pop("raw_price", None)
        raw_mdd = res.pop("raw_mdd", None)
        raw_high_date = res.pop("raw_high_date", None)
        if raw_price is not None:
          raw_map[disp_t] = raw_price
        if raw_mdd is not None:
          mdd_map[disp_t] = raw_mdd
        if raw_high_date:
          high_date_map[disp_t] = raw_high_date
        # 시세 조회가 실패해 직전 스냅샷을 유지한 종목도 같은 산식으로 다시 채점합니다.
        if "maDiff" in res:
          apply_score(res, basis, score_ctx)
        items.append(res)
    if items:
      categories.append(
          {"id": cid, "icon": icon, "name": cname, "items": items}
      )


  # ─────────────────────────────────────────────────────────────
  # 상대 가성비 6종 — 모두 'A vs B' 양방향 비교
  #   각 항목: left / right / winnerSide / winner / pct(우위 강도 50~95) / title / desc
  #   · pct 50 = 거의 균형, 95 = 한쪽이 확실히 눌림 (막대가 그만큼 쏠립니다)
  #   · 실제 수집 시세만 사용합니다. 비교에 필요한 값이 없으면 지어내지 않고
  #     직전 data.json 의 같은 카드를 그대로 유지합니다.
  # ─────────────────────────────────────────────────────────────
  prev_ratios = prev_state.get("ratios", {})
  ratios = []

  def _dominance(value, pivot, span):
    """기준(pivot)에서 벗어난 정도를 50~95% 우위 강도로 환산합니다."""
    if not span:
      return 50
    ratio = min(1.0, abs(value - pivot) / span)
    return int(round(50 + 45 * ratio))

  def _ratio(title, left, right, left_wins, pct, desc):
    pct = max(50, min(95, int(pct)))
    side = "left" if left_wins else "right"
    winner = (
        f"{left if left_wins else right} {pct}% 우세"
        if pct >= 55
        else "거의 균형"
    )
    return {
        "title": title,
        "left": left,
        "right": right,
        "winnerSide": side,
        "winner": winner,
        "pct": pct,
        "desc": desc,
    }

  def _add_ratio(title, payload):
    if payload is not None:
      ratios.append(payload)
      return
    prev_r = prev_ratios.get(title)
    if prev_r:
      print(f"Warning: {title} 비교 시세가 없어 직전 값을 유지합니다.")
      ratios.append(prev_r)
    else:
      print(f"Warning: {title} 비교 시세가 없어 이번 갱신에서는 제외합니다.")

  # 1) 금 vs 은 — 금 1온스에 은 몇 온스인지(금/은 비율). 높을수록 은이 눌림.
  payload = None
  gld_p, slv_p = raw_map.get("GLD"), raw_map.get("SLV")
  if gld_p and slv_p:
    gs_ratio = round((gld_p * 10) / slv_p, 1)
    silver_cheap = gs_ratio >= 70.0
    payload = _ratio(
        "금 vs 은",
        "금",
        "은",
        not silver_cheap,
        _dominance(gs_ratio, 70.0, 20.0),
        (
            f"은 쪽이 금보다 상대적으로 많이 눌려 있어요 (금/은 {gs_ratio}배)"
            if silver_cheap
            else f"금 쪽이 은보다 상대적으로 많이 눌려 있어요 (금/은 {gs_ratio}배)"
        ),
    )
  _add_ratio("금 vs 은", payload)

  # 2) 국장 vs 미장 — 코스피와 나스닥(QQQ)의 1년 고점 대비 할인율(실현 낙폭) 비교.
  #    지수 레벨은 서로 비교할 수 없어, '고점에서 얼마나 눌렸는지'를 기준으로 봅니다.
  payload = None
  kospi_mdd, qqq_mdd = mdd_map.get("KOSPI"), mdd_map.get("QQQ")
  kospi_high, qqq_high = high_date_map.get("KOSPI"), high_date_map.get("QQQ")

  def _md(date_str):
    """'2026-06-22' → '6/22' (고점 날짜를 짧게)"""
    try:
      _, m, d = str(date_str).split("-")
      return f"{int(m)}/{int(d)}"
    except Exception:
      return str(date_str)

  if kospi_mdd is not None and qqq_mdd is not None:
    kospi_cheap = kospi_mdd >= qqq_mdd
    kospi_high_txt = f"({_md(kospi_high)})" if kospi_high else ""
    qqq_high_txt = f"({_md(qqq_high)})" if qqq_high else ""
    payload = _ratio(
        "국장 vs 미장",
        "코스피",
        "나스닥",
        kospi_cheap,
        _dominance(kospi_mdd - qqq_mdd, 0.0, 15.0),
        (
            f"코스피 쪽이 더 눌려 있어요 (1년 고점{kospi_high_txt} 대비 -{kospi_mdd:.1f}%"
            f" vs 나스닥 고점{qqq_high_txt} 대비 -{qqq_mdd:.1f}%)"
            if kospi_cheap
            else f"나스닥 쪽이 더 눌려 있어요 (1년 고점{qqq_high_txt} 대비 -{qqq_mdd:.1f}%"
            f" vs 코스피 고점{kospi_high_txt} 대비 -{kospi_mdd:.1f}%)"
        ),
    )
  _add_ratio("국장 vs 미장", payload)

  # 3) 이더 vs 비트 — ETH/BTC 비율. 낮을수록 이더가 눌림.
  payload = None
  eth_p, btc_p = raw_map.get("ETH"), raw_map.get("BTC")
  if eth_p and btc_p:
    eth_btc_ratio = round(eth_p / btc_p, 4)
    eth_cheap = eth_btc_ratio <= 0.050
    payload = _ratio(
        "이더 vs 비트",
        "이더",
        "비트",
        eth_cheap,
        _dominance(eth_btc_ratio, 0.050, 0.025),
        (
            f"이더 쪽이 비트보다 상대적으로 싸요 (ETH/BTC {eth_btc_ratio:.4f})"
            if eth_cheap
            else f"비트 쪽이 이더보다 상대적으로 싸요 (ETH/BTC {eth_btc_ratio:.4f})"
        ),
    )
  _add_ratio("이더 vs 비트", payload)

  # 4) 장기채 vs 단기채 — TLT/SGOV 비율. 낮을수록 장기채가 눌린 상태.
  payload = None
  tlt_p, sgov_p = raw_map.get("TLT"), raw_map.get("SGOV")
  if tlt_p and sgov_p:
    tlt_sgov_ratio = round(tlt_p / sgov_p, 2)
    long_cheap = tlt_sgov_ratio <= 0.90
    payload = _ratio(
        "장기채 vs 단기채",
        "장기채",
        "단기채",
        long_cheap,
        _dominance(tlt_sgov_ratio, 0.90, 0.18),
        (
            "장기채가 더 눌려 있어 반등 여지가 커요"
            f" (TLT/SGOV {tlt_sgov_ratio:.2f})"
            if long_cheap
            else "장기채가 비싸 단기채 파킹이 유리해요"
            f" (TLT/SGOV {tlt_sgov_ratio:.2f})"
        ),
    )
  _add_ratio("장기채 vs 단기채", payload)

  # 5) 성장주 vs 배당주 — QQQ/SCHD 비율. 높을수록 배당주가 눌림.
  payload = None
  qqq_p, schd_p = raw_map.get("QQQ"), raw_map.get("SCHD")
  if qqq_p and schd_p:
    qs_ratio = round(qqq_p / schd_p, 1)
    dividend_cheap = qs_ratio >= 16.0
    payload = _ratio(
        "성장주 vs 배당주",
        "성장주",
        "배당주",
        not dividend_cheap,
        _dominance(qs_ratio, 16.0, 5.0),
        (
            f"배당주 쪽이 성장주보다 상대적으로 싸요 (QQQ/SCHD {qs_ratio:.1f})"
            if dividend_cheap
            else f"성장주 쪽이 배당주보다 상대적으로 싸요 (QQQ/SCHD {qs_ratio:.1f})"
        ),
    )
  _add_ratio("성장주 vs 배당주", payload)

  # 6) 구리 vs 금 — CPER/GLD 환산 비율. 낮을수록 구리가 눌림(경기 회복 시 여지).
  payload = None
  cper_p = raw_map.get("CPER")
  if cper_p and gld_p:
    cg_ratio = round((cper_p * 10) / gld_p, 2)
    copper_cheap = cg_ratio <= 1.25
    payload = _ratio(
        "구리 vs 금",
        "구리",
        "금",
        copper_cheap,
        _dominance(cg_ratio, 1.25, 0.35),
        (
            f"구리 쪽이 금보다 상대적으로 싸요 (CPER/GLD {cg_ratio:.2f})"
            if copper_cheap
            else f"금 쪽이 구리보다 상대적으로 싸요 (CPER/GLD {cg_ratio:.2f})"
        ),
    )
  _add_ratio("구리 vs 금", payload)

  # 글로벌 ETF 자금 흐름(BTC·ETH·SOL·SPY·GLD·SPTL·XSD·SDY·XME·XLE)
  #   실패한 자산은 직전 정상 스냅샷을 유지하고 status 에 남깁니다(추정치 생성 금지).
  prev_etf_map = prev_state.get("etfFlowsByAsset")
  if not isinstance(prev_etf_map, dict) or not prev_etf_map.get("assets"):
    prev_etf_map = {"assets": {"BTC": prev_state.get("etfFlows")}}
  elif prev_etf_map.get("assets", {}).get("BTC") is None and prev_state.get("etfFlows"):
    # 예전 스키마(data.json 의 etfFlows 만 있던 시점)에서 넘어올 때 BTC 직전값을 이어받습니다.
    prev_etf_map = dict(prev_etf_map)
    prev_etf_map["assets"] = dict(prev_etf_map["assets"])
    prev_etf_map["assets"]["BTC"] = prev_state.get("etfFlows")
  etf_flows_by_asset = get_etf_flows_all(prev_etf_map)
  etf_flows = (etf_flows_by_asset.get("assets") or {}).get("BTC")

  # 비트코인 MVRV Z-Score 는 위에서 이미 받았습니다(카테고리 채점에 사용).

  market = {
      "kimchi": kimchi,
      "cryptoFng": fng_info,
      "usFng": us_fng,
      "vix": vix,
      "move": move,
      "gvz": gvz,
      "ovx": ovx,
      "kospiVol": kospi_vol,
      "fxVol": fx_vol,
  }

  output = {
      "updatedAt": now_str,
      # 클라이언트가 기기 시계·문자열 포맷에 덜 의존하도록 epoch(ms)·ISO 도 같이 남깁니다.
      "updatedAtTs": int(datetime.now(KST).timestamp() * 1000),
      "updatedAtISO": datetime.now(KST).isoformat(timespec="seconds"),
      "categories": categories,
      "ratios": ratios,
      "market": market,
      # 미국 거래일마다 갱신되는 ETF 자금 흐름(자산별 최근 12거래일)
      #   etfFlows 는 하위 호환(비트코인) — 화면은 etfFlowsByAsset 을 먼저 봅니다.
      "etfFlows": etf_flows,
      "etfFlowsByAsset": etf_flows_by_asset,
      # 비트코인 MVRV Z-Score(온체인 고평가·저평가) — Explore21 무료 공개 API, CC BY 4.0
      "mvrvZScore": mvrv_z,
      # 조용한 열화 방지: 소스별 성공/실패를 남깁니다(화면은 degraded 일 때 경고 배너).
      "status": STATUS.as_dict(),
  }

  # 원자적 파일 쓰기 (작성 도중단 방지)
  tmp_file = "data.json.tmp"
  with open(tmp_file, "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)
  os.replace(tmp_file, "data.json")
  print(
      f"[{now_str}] Successfully updated data.json with {len(categories)}"
      " categories."
  )
  if kimchi:
    print(
        "Kimchi premium (BTC):"
        f" {kimchi['premium']}% / upbit {kimchi['upbitKrw']:,} KRW vs"
        f" {kimchi['overseasUsd']} USD ({kimchi['usdSource']}) *"
        f" {kimchi['usdKrw']} KRW ({kimchi['fxSource']})"
    )
  print(f"Crypto Fear & Greed: {fng} ({fng_info['labelKo']})")
  if us_fng:
    print(
        "US (CNN) Fear & Greed:"
        f" {us_fng['value']} ({us_fng['labelKo']}) · components"
        f" {len(us_fng.get('components') or [])}개"
    )
  else:
    print("Warning: US Fear & Greed value unavailable this run.")
  if vix:
    print(f"VIX: {vix['value']} ({vix.get('labelKo')}) as of {vix.get('asof')}")
  if move:
    print(f"MOVE: {move['value']} ({move.get('labelKo')}) as of {move.get('asof')}")
  if gvz:
    print(f"GVZ: {gvz['value']} ({gvz.get('labelKo')}) as of {gvz.get('asof')}")
  if ovx:
    print(f"OVX: {ovx['value']} ({ovx.get('labelKo')}) as of {ovx.get('asof')}")
  for pair, info in (fx_vol or {}).items():
    print(
        f"FX realized vol {pair}: {info['value']}% as of {info.get('asof')}"
    )
  if kospi_vol:
    print(
        "KOSPI 20d realized vol:"
        f" {kospi_vol['value']}% ({kospi_vol.get('labelKo')}) as of"
        f" {kospi_vol.get('asof')}"
    )
  kospi_item = next(
      (it for cat in categories for it in cat["items"]
       if it["ticker"] == "KOSPI"),
      None,
  )
  if kospi_item:
    print(
        f"KOSPI: {kospi_item['price']} ({kospi_item['score']}점) as of"
        f" {kospi_item.get('asof')}"
    )

  # 신호등 분포를 로그에 남깁니다 (커트라인 80 / 40)
  all_items = [it for cat in categories for it in cat["items"]]
  greens = [it["ticker"] for it in all_items if it.get("score", 0) >= 80]
  print(
      f"Signal split: 🟢 {len(greens)} / 🟡"
      f" {sum(1 for it in all_items if 40 <= it.get('score', 0) < 80)} / 🔴"
      f" {sum(1 for it in all_items if it.get('score', 0) < 40)} (total"
      f" {len(all_items)})"
  )
  print(f"🟢 지금 사요(80점↑): {', '.join(greens) if greens else '없음'}")

  etf_assets = (etf_flows_by_asset or {}).get("assets") or {}
  for asset_id in (etf_flows_by_asset or {}).get("order") or []:
    snap = etf_assets.get(asset_id)
    if not snap or not snap.get("asof"):
      print(f"Warning: {asset_id} ETF flows unavailable this run.")
      continue
    latest = snap.get("latest") or {}
    total = latest.get("total")
    head = f"{asset_id} ETF flows: {snap['asof']}"
    print(
        f"{head} {total:+.1f} $M" if isinstance(total, (int, float)) else f"{head} (합계 없음)"
    )
    note = []
    if snap.get("partial"):
      note.append("미집계 " + ",".join(snap.get("partialTickers") or []))
    if snap.get("stale"):
      note.append("직전값 유지")
    if snap.get("splitGuard"):
      note.append("분할 의심일 제외")
    if note:
      print("  · " + " · ".join(note))
    streak = snap.get("streak") or {}
    tail = (
        f"  · 최근 5거래일 {snap.get('sum5')} $M"
        f" · 최근 7거래일 {snap.get('sum7')} $M"
        f" · 연속 {streak.get('dir')} {streak.get('days')}일"
    )
    if isinstance(snap.get("aum"), (int, float)):
      tail += f" · 운용자산 {snap['aum']:,.0f} $M"
    print(tail)

  if mvrv_z and mvrv_z.get("date"):
    mvrv_note = " (직전값 유지)" if mvrv_z.get("stale") else ""
    print(
        f"BTC MVRV Z-Score: {mvrv_z['date']}"
        f" {mvrv_z.get('value')}{mvrv_note}"
    )
  else:
    print("Warning: BTC MVRV Z-Score unavailable this run.")

  # ── 수집 현황(조용한 열화 방지) ────────────────────────────────
  status = STATUS.as_dict()
  print(
      f"데이터 소스: {status['sources']['failed']}/{status['sources']['total']}"
      f" 실패 · degraded={status['degraded']}"
  )
  if status["degraded"]:
    for f in status["failedDetail"]:
      print(f"  · 실패: {f['source']} — {f['reason']}")

  # 주요 소스가 절반 이상 실패하면 데이터가 크게 비어 있을 수 있으므로
  # 워크플로를 실패로 끝내 눈에 띄게 합니다(직전 data.json 은 이미 보존됨).
  code = exit_code_for(STATUS)
  if code:
    print(
        "Error: 주요 소스의 절반 이상이 실패했습니다"
        f"({status['sources']['failed']}/{status['sources']['total']})"
        " → 워크플로 실패로 처리합니다."
    )
    sys.exit(code)


if __name__ == "__main__":
  main()
