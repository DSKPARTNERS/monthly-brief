#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSK PARTNERS · LIVE MARKET DESK — 1시간 자동 갱신 스크립트 (표준 라이브러리만 사용).

매 시간 GitHub Actions(.github/workflows/update-market-desk.yml)에서 실행되며
같은 폴더의 ../market-rates.json 을 갱신한다.

원칙
  * 실제로 응답(HTTP 200)을 확인하고 파싱에 성공한 값만 갱신한다.
  * 실패한 항목은 기존 market-rates.json 의 이전 값을 그대로 보존한다(빈 값/NaN 금지).
  * 값이 비정상(범위 밖)이면 버리고 이전 값을 유지한다.

사용:  python3 scripts/update_market_rates.py [--out ../market-rates.json]
"""
import argparse
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.normpath(os.path.join(HERE, "..", "market-rates.json"))

KST = dt.timezone(dt.timedelta(hours=9), "KST")
UA = "Mozilla/5.0 (compatible; DSKPartnersMarketDesk/1.0; +https://dskpartners.github.io/monthly-brief/)"
YAHOO_UA = UA  # Yahoo chart JSON: 브라우저형 UA 는 429(crumb 필요) → 단순 UA 로 요청
TIMEOUT = 25

# 항목 정의(순서 = 페이지 표시 순서). value/display/as_of 등은 SEED(검증된 초기값)이며,
# 실행할 때마다 원천에서 새 값을 받아 덮어쓴다. 원천 실패 시 기존 JSON 값을 보존한다.
SEEDS = [
    {
        "id": "usdkrw", "group": "fx",
        "label": "원/달러", "code": "USD/KRW",
        "value": 1326.8, "display": "1,326.80", "unit": "원", "decimals": 2,
        "as_of": "2027-01-01 19:30 KST",
        "change_text": "▼ 3.50 (−0.26%)", "change_dir": "down",
        "change_value": -3.5, "change_pct": -0.26, "prev_close": 1330.3,
        "cycle": "hourly", "cycle_label": "1시간 자동", "live_correctable": True,
        "source_name": "Yahoo Finance · USD/KRW", "source_url": "https://finance.yahoo.com/quote/KRW=X/",
    },
    {
        "id": "jpy100", "group": "fx",
        "label": "원/100엔", "code": "JPY/100",
        "value": 816.24, "display": "816.24", "unit": "원", "decimals": 2,
        "as_of": "2027-01-02 06:59 KST",
        "change_text": "▼ 1.15 (−0.14%)", "change_dir": "down",
        "change_value": -1.15, "change_pct": -0.14, "prev_close": 817.39,
        "cycle": "hourly", "cycle_label": "1시간 자동", "live_correctable": True,
        "source_name": "Yahoo Finance · USD/JPY·USD/KRW 교차환율", "source_url": "https://finance.yahoo.com/quote/JPY=X/",
    },
    {
        "id": "eurkrw", "group": "fx",
        "label": "원/유로", "code": "EUR/KRW",
        "value": 1398.0, "display": "1,398.00", "unit": "원", "decimals": 2,
        "as_of": "2027-01-02 09:10 KST",
        "change_text": "▼ 3.70 (−0.26%)", "change_dir": "down",
        "change_value": -3.7, "change_pct": -0.26, "prev_close": 1401.7,
        "cycle": "hourly", "cycle_label": "1시간 자동", "live_correctable": True,
        "source_name": "Yahoo Finance · EUR/KRW", "source_url": "https://finance.yahoo.com/quote/EURKRW=X/",
    },
    {
        "id": "bok", "group": "rates",
        "label": "한국은행 기준금리", "code": "BOK",
        "value": 3.25, "display": "3.25", "unit": "%", "decimals": 2,
        "as_of": "2026-11-26 기준",
        "change_text": "▲ 0.25%p (2026-11-26 인상)", "change_dir": "up",
        "change_value": 0.25, "change_pct": None,
        "cycle": "official", "cycle_label": "공시 기준", "live_correctable": False,
        "source_name": "한국은행 기준금리 추이 (공식 공시)", "source_url": "https://www.bok.or.kr/portal/singl/baseRate/list.do?dataSeCd=01&menuNo=200761",
    },
    {
        "id": "fed", "group": "rates",
        "label": "미국 Fed 기준금리", "code": "FOMC 목표범위",
        "value": "4.00 ~ 4.25", "display": "4.00 ~ 4.25", "unit": "%", "decimals": 2,
        "value_from": 4.0, "value_to": 4.25,
        "value_from": 4.0, "value_to": 4.25,
        "as_of": "2026-12-09 FOMC 결정",
        "change_text": "▲ 0.25%p (2026-12-09 인상)", "change_dir": "up",
        "change_value": 0.25, "change_pct": None,
        "cycle": "official", "cycle_label": "공시 기준", "live_correctable": False,
        "source_name": "뉴욕연방준비은행 EFFR 공시 · 연준 FOMC 성명", "source_url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm",
    },
    {
        "id": "ust10y", "group": "bond",
        "label": "미국 10년물 국채금리", "code": "US 10Y",
        "value": 5.21, "display": "5.21", "unit": "%", "decimals": 2,
        "as_of": "2026-12-31 기준",
        "change_text": "▲ 0.15%p (+2.96%)", "change_dir": "up",
        "change_value": 0.15, "change_pct": 2.96, "prev_close": 5.06,
        "cycle": "hourly", "cycle_label": "1시간 자동", "live_correctable": False,
        "source_name": "미국 재무부 일별 국채금리 곡선 (Par Yield)", "source_url": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve",
    },
    {
        "id": "gold_usd", "group": "gold",
        "label": "국제 금 선물", "code": "GOLD · USD/oz",
        "value": 3588.9, "display": "3,588.90", "unit": "USD/oz", "decimals": 2,
        "as_of": "2027-01-01 06:59 KST",
        "change_text": "▲ 55.30 (+1.56%)", "change_dir": "up",
        "change_value": 55.3, "change_pct": 1.56, "prev_close": 3533.6,
        "cycle": "hourly", "cycle_label": "1시간 자동", "live_correctable": False,
        "source_name": "COMEX 금 선물 (GC=F) · Yahoo Finance", "source_url": "https://finance.yahoo.com/quote/GC=F/",
    },
    {
        "id": "gold_krw_g", "group": "gold",
        "label": "국내 금 1g", "code": "KRX GOLD · 원/g",
        "value": 153790, "display": "153,790", "unit": "원/g", "decimals": 0,
        "as_of": "2026-12-30 기준",
        "change_text": "▼ 1,590 (−1.02%)", "change_dir": "down",
        "change_value": -1590, "change_pct": -1.02, "prev_close": 155380,
        "cycle": "hourly", "cycle_label": "1시간 자동", "live_correctable": False,
        "source_name": "네이버 금융 국내 금 시세 (한국금거래소 기준)", "source_url": "https://stock.naver.com/marketindex/metals/M04020000/price",
    },
    {
        "id": "wti", "group": "oil",
        "label": "WTI 원유", "code": "WTI · USD/bbl",
        "value": 80.64, "display": "80.64", "unit": "USD/bbl", "decimals": 2,
        "as_of": "2027-01-01 06:59 KST",
        "change_text": "▲ 4.28 (+5.61%)", "change_dir": "up",
        "change_value": 4.28, "change_pct": 5.61, "prev_close": 76.36,
        "cycle": "hourly", "cycle_label": "1시간 자동", "live_correctable": False,
        "source_name": "NYMEX WTI 원유 선물 (CL=F) · Yahoo Finance", "source_url": "https://finance.yahoo.com/quote/CL=F/",
    },
    {
        "id": "brent", "group": "oil",
        "label": "브렌트유", "code": "BRENT · USD/bbl",
        "value": 90.26, "display": "90.26", "unit": "USD/bbl", "decimals": 2,
        "as_of": "2027-01-01 06:59 KST",
        "change_text": "▲ 3.23 (+3.71%)", "change_dir": "up",
        "change_value": 3.23, "change_pct": 3.71, "prev_close": 87.03,
        "cycle": "hourly", "cycle_label": "1시간 자동", "live_correctable": False,
        "source_name": "ICE 브렌트유 선물 (BZ=F) · Yahoo Finance", "source_url": "https://finance.yahoo.com/quote/BZ=F/",
    },
]

# 값이 이 범위를 벗어나면 비정상 응답으로 보고 버린다(이전 값 보존).
VALID_RANGE = {
    "usdkrw": (500, 5000), "jpy100": (300, 5000), "eurkrw": (500, 5000),
    "bok": (0, 20), "fed": (0, 20), "ust10y": (0.1, 25),
    "gold_usd": (200, 30000), "gold_krw_g": (20000, 3000000),
    "wti": (5, 500), "brent": (5, 500),
}
ITEM_URL = {
    "usdkrw": "https://finance.yahoo.com/quote/KRW=X/",
    "jpy100": "https://finance.yahoo.com/quote/JPY=X/",
    "eurkrw": "https://finance.yahoo.com/quote/EURKRW=X/",
    "ust10y": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve",
    "gold_usd": "https://finance.yahoo.com/quote/GC=F/",
    "gold_krw_g": "https://stock.naver.com/marketindex/metals/M04020000/price",
    "wti": "https://finance.yahoo.com/quote/CL=F/",
    "brent": "https://finance.yahoo.com/quote/BZ=F/",
}

WARNINGS = []


def warn(msg):
    WARNINGS.append(msg)
    print("  ! " + msg, file=sys.stderr)


# --------------------------------------------------------------------------- http
def http_get(url, ua=UA, tries=3, pause=1.4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": ua,
                "Accept": "application/json,text/html,text/csv,application/xml,*/*",
                "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
                if res.status != 200:
                    raise urllib.error.HTTPError(url, res.status, "HTTP %s" % res.status, res.headers, None)
                raw = res.read()
                return raw.decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001 - 어떤 이유든 다음 재시도/보존
            last = exc
            if i + 1 < tries:
                time.sleep(pause * (i + 1))
    raise RuntimeError("GET 실패 %s (%s)" % (url, last))


def http_get_json(url, ua=UA, tries=3, pause=1.4):
    return json.loads(http_get(url, ua=ua, tries=tries, pause=pause))


# --------------------------------------------------------------------------- formatting
def num(v, d):
    return ("{:,.%df}" % d).format(v)


def fmt_delta(delta, decimals, pct=None, unit_suffix=""):
    """(change_text, change_dir) — 예: '▼ 3.50 (−0.26%)'."""
    tiny = 0.5 * (10 ** -decimals)
    if abs(delta) < tiny and (pct is None or abs(pct) < 0.005):
        return "보합", "flat"
    arrow = "▲" if delta > 0 else "▼"
    direction = "up" if delta > 0 else "down"
    txt = "%s %s%s" % (arrow, num(abs(delta), decimals), unit_suffix)
    if pct is not None:
        sign = "+" if pct > 0 else "−"
        txt += " (%s%.2f%%)" % (sign, abs(pct))
    return txt, direction


def kst_label(when_utc, with_date=True):
    k = when_utc.astimezone(KST)
    return k.strftime("%Y-%m-%d %H:%M KST") if with_date else k.strftime("%H:%M KST")


def utc_from_ts(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc)


# --------------------------------------------------------------------------- yahoo
def yahoo_chart(symbol):
    """Yahoo Finance chart JSON → dict(price, pct, prev, bar_prev, time, short_name)."""
    q = urllib.parse.quote(symbol, safe="")
    last = None
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = "https://%s/v8/finance/chart/%s?range=1mo&interval=1d" % (host, q)
        try:
            doc = http_get_json(url, ua=YAHOO_UA, tries=2, pause=2.0)
            res = (doc.get("chart") or {}).get("result") or []
            if not res:
                raise ValueError("empty chart result")
            r = res[0]
            meta = r.get("meta") or {}
            price = meta.get("regularMarketPrice")
            if price is None:
                price = meta.get("fulldayPrice")
            if not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
                raise ValueError("no regularMarketPrice")
            mtime = meta.get("regularMarketTime")
            when = utc_from_ts(mtime) if mtime else dt.datetime.now(dt.timezone.utc)
            pct = meta.get("regularMarketChangePercent")
            if pct is None:
                pct = meta.get("fulldayChangePercent")
            if pct is None:
                pct = meta.get("regularMarketChange")  # 드묾
            # 일봉 종가(세션 기준 이전 종가 계산)
            ts = r.get("timestamp") or []
            closes = ((r.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            bars = []
            tz_off = meta.get("gmtoffset") or 0
            for t, c in zip(ts, closes):
                if isinstance(c, (int, float)) and math.isfinite(c) and c > 0:
                    bars.append((t, c))
            bar_prev = None
            if len(bars) >= 2:
                last_t, _ = bars[-1]
                # 마지막 봉 날짜(거래소 현지)와 현재 시세 시각의 날짜가 같으면 그 봉은 '오늘' 봉 → 전일 종가는 그 앞 봉
                tz = dt.timezone(dt.timedelta(seconds=tz_off))
                if utc_from_ts(last_t).astimezone(tz).date() == when.astimezone(tz).date():
                    bar_prev = bars[-2][1]
                else:
                    bar_prev = bars[-1][1]
            time.sleep(1.1)  # Yahoo 연속 호출 예의
            return {"price": float(price), "pct": float(pct) if isinstance(pct, (int, float)) else None,
                    "bar_prev": float(bar_prev) if bar_prev else None, "time": when,
                    "short_name": meta.get("shortName") or symbol}
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5)
    raise RuntimeError("Yahoo %s 실패 (%s)" % (symbol, last))


# --------------------------------------------------------------------------- updaters
def upd_fx(item, sym):
    y = yahoo_chart(sym)
    price = y["price"]
    pct = y["pct"]
    prev = price / (1 + pct / 100.0) if pct is not None and pct > -99 else None
    if prev is None:
        prev = y["bar_prev"]
        if prev is None:
            raise RuntimeError("previous close 없음")
        pct = (price / prev - 1) * 100.0
    delta = price - prev
    item.update({
        "value": round(price, 4), "display": num(price, 2), "prev_close": round(prev, 4),
        "change_value": round(delta, 4), "change_pct": round(pct, 2),
        "as_of": kst_label(y["time"]),
    })
    item["change_text"], item["change_dir"] = fmt_delta(delta, 2, pct)
    item["source_url"] = ITEM_URL[item["id"]]


def upd_ust10y(item):
    """미국 재무부 일별 국채금리 곡선 CSV (Par Yield). 2027년 파일이 아직 없으면 전년도 파일."""
    now = dt.datetime.now(KST)
    rows = None
    for yr in (now.year, now.year - 1, now.year - 2):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
               "daily-treasury-rates.csv/%d/all?type=daily_treasury_yield_curve&field_tdr_date_value=%d&_format=csv" % (yr, yr))
        try:
            text = http_get(url, tries=2, pause=1.5)
            if not text.lstrip().startswith("Date,"):
                raise ValueError("CSV 아님")
            parsed = []
            for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
                d = row.get("Date")
                y = row.get("10 Yr")
                if not d or y in (None, ""):
                    continue
                try:
                    m, dd, yy = [int(x) for x in d.strip().split("/")]
                    parsed.append((dt.date(yy, m, dd), float(y)))
                except Exception:  # noqa: BLE001
                    continue
            if parsed:
                rows = sorted(parsed, key=lambda r: r[0], reverse=True)
                break
        except Exception as exc:  # noqa: BLE001
            low = str(exc).lower()
            if "404" not in low:
                warn("미 재무부 %d CSV: %s" % (yr, exc))
    if not rows:
        raise RuntimeError("미 재무부 CSV 응답 없음")
    (d0, v0), (d1, v1) = rows[0], rows[1] if len(rows) > 1 else (rows[0][0], None)
    if v1 is None:
        raise RuntimeError("전일 행 없음")
    delta = v0 - v1
    pct = (v0 / v1 - 1) * 100.0 if v1 else None
    item.update({
        "value": v0, "display": num(v0, 2), "prev_close": v1,
        "change_value": round(delta, 3), "change_pct": round(pct, 2) if pct is not None else None,
        "as_of": d0.strftime("%Y-%m-%d 기준"),
        "source_name": "미국 재무부 일별 국채금리 곡선 (Par Yield, %s)" % d0.strftime("%Y-%m-%d"),
    })
    item["change_text"], item["change_dir"] = fmt_delta(delta, 2, pct, unit_suffix="%p")
    item["source_url"] = ITEM_URL["ust10y"]


def upd_futures(item, sym):
    y = yahoo_chart(sym)
    price = y["price"]
    prev = y["bar_prev"]
    if prev is None:
        raise RuntimeError("전일 종가 없음")
    delta = price - prev
    pct = (price / prev - 1) * 100.0
    item.update({
        "value": round(price, 4), "display": num(price, 2), "prev_close": round(prev, 4),
        "change_value": round(delta, 4), "change_pct": round(pct, 2),
        "as_of": kst_label(y["time"]),
    })
    item["change_text"], item["change_dir"] = fmt_delta(delta, 2, pct)
    item["source_url"] = ITEM_URL[item["id"]]


def upd_gold_krw(item):
    url = "https://m.stock.naver.com/front-api/marketIndex/prices?category=metals&reutersCode=M04020000"
    doc = http_get_json(url)
    rows = (doc or {}).get("result") or []
    if not rows:
        raise RuntimeError("결과 없음")
    r0 = rows[0]
    price = float(str(r0["closePrice"]).replace(",", ""))
    delta = float(str(r0.get("fluctuations", "0")).replace(",", ""))
    if str(r0.get("fluctuationsType", {}).get("name", "")).upper().startswith("FALL") and delta > 0:
        delta = -delta
    pct = float(str(r0.get("fluctuationsRatio", "0")).replace(",", ""))
    if delta < 0 and pct > 0:
        pct = -pct
    d = str(r0.get("localTradedAt", ""))[:10]
    item.update({
        "value": price, "display": num(price, 0), "prev_close": price - delta,
        "change_value": delta, "change_pct": round(pct, 2),
        "as_of": "%s 기준" % d if d else item["as_of"],
        "source_name": "네이버 금융 국내 금 시세 (한국금거래소 기준, %s)" % d,
    })
    item["change_text"], item["change_dir"] = fmt_delta(delta, 0, pct)
    item["source_url"] = ITEM_URL["gold_krw_g"]


def upd_bok(item):
    url = "https://www.bok.or.kr/portal/singl/baseRate/list.do?dataSeCd=01&menuNo=200761"
    html = http_get(url)
    pairs = []
    # 1) 표에 보이는 최신 순 목록: "2026 11월 26일 3.25"
    text = re.sub(r"<script.*?</script>", " ", html, flags=re.S)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;?", " ", text)
    text = re.sub(r"\s+", " ", text)
    for m in re.finditer(r"(20\d{2})\s*\.?\s*(1[0-2]|0?[1-9])\s*월\s*(3[01]|[12]?\d)\s*일\s*([0-9]+(?:\.[0-9]+)?)", text):
        pairs.append((dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), float(m.group(4))))
    if not pairs:
        # 2) 차트 데이터 배열 chartObj2_s
        m = re.search(r"chartObj2_s\s*=\s*(\[\s*\[.*?\]\s*\])", html, flags=re.S)
        if m:
            for dm in re.finditer(r'\[\s*"(20\d{2})/(\d{1,2})/(\d{1,2})[^"]*"\s*,\s*([0-9.]+)\s*\]', m.group(1)):
                pairs.append((dt.date(int(dm.group(1)), int(dm.group(2)), int(dm.group(3))), float(dm.group(4))))
    if not pairs:
        raise RuntimeError("기준금리 표 파싱 실패")
    # 최신순 정렬, 같은 날짜 중복 제거
    seen, rows = set(), []
    for d, v in sorted(pairs, key=lambda r: r[0], reverse=True):
        if d in seen:
            continue
        seen.add(d)
        rows.append((d, v))
    cur_d, cur_v = rows[0]
    # 이전(직전 결정) 값: 현재 값과 다른 첫 값
    prev_v = next((v for _, v in rows[1:] if abs(v - cur_v) > 1e-9), None)
    changed = abs(cur_v - item.get("value_num", cur_v)) > 1e-9 if isinstance(item.get("value"), (int, float)) else True
    item.update({
        "value": cur_v, "display": ("%.2f" % cur_v), "value_num": cur_v,
        "as_of": cur_d.strftime("%Y-%m-%d 기준"),
    })
    if prev_v is not None:
        delta = cur_v - prev_v
        if abs(delta) > 1e-9:
            verb = "인상" if delta > 0 else "인하"
            item["change_text"] = "%s %s%%p (%s %s)" % ("▲" if delta > 0 else "▼", ("%.2f" % abs(delta)), cur_d.strftime("%Y-%m-%d"), verb)
            item["change_dir"] = "up" if delta > 0 else "down"
            item["change_value"] = round(delta, 2)
        else:
            item["change_text"], item["change_dir"] = "동결", "flat"
    item["source_url"] = "https://www.bok.or.kr/portal/singl/baseRate/list.do?dataSeCd=01&menuNo=200761"


def upd_fed(item):
    effr = http_get_json("https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json")
    ref = ((effr or {}).get("refRates") or [])[0]
    lo, hi = float(ref["targetRateFrom"]), float(ref["targetRateTo"])
    eff_date = str(ref.get("effectiveDate", ""))
    # 연준 FOMC 성명 날짜(공식 RSS)
    stmt_date, stmt_url = None, None
    try:
        feed = http_get("https://www.federalreserve.gov/feeds/press_monetary.xml", tries=2, pause=1.0)
        for m in re.finditer(r"<item>(.*?)</item>", feed, flags=re.S):
            it = m.group(1)
            ti = re.search(r"<title>(.*?)</title>", it, flags=re.S)
            if ti and "FOMC statement" in ti.group(1):
                pd_ = re.search(r"<pubDate>(.*?)</pubDate>", it, flags=re.S)
                li = re.search(r"<link>(.*?)</link>", it, flags=re.S)
                if li:
                    stmt_url = li.group(1).replace("<![CDATA[", "").replace("]]>", "").strip()
                    # 성명 URL 의 날짜(monetary20261209a.htm) = 미국 동부 기준 발표일
                    um = re.search(r"monetary(20\d{2})(\d{2})(\d{2})", stmt_url)
                    if um:
                        stmt_date = dt.date(int(um.group(1)), int(um.group(2)), int(um.group(3)))
                if stmt_date is None and pd_:
                    raw = pd_.group(1).replace("<![CDATA[", "").replace("]]>", "").strip()
                    t = dt.datetime.strptime(raw[5:25].strip(), "%d %b %Y %H:%M:%S").replace(tzinfo=dt.timezone.utc)
                    stmt_date = (t - dt.timedelta(hours=5)).date()  # 14:00 ET(EST) 기준 미국 발표일
                break
    except Exception as exc:  # noqa: BLE001
        warn("연준 RSS: %s" % exc)
    if stmt_date is None and eff_date:
        stmt_date = dt.date.fromisoformat(eff_date[:10]) - dt.timedelta(days=1)
    new_val = "%.2f ~ %.2f" % (lo, hi)
    old_lo, old_hi = item.get("value_from"), item.get("value_to")
    changed = old_lo is None or abs(lo - old_lo) > 1e-9 or abs(hi - old_hi) > 1e-9
    item.update({
        "value": new_val, "display": new_val, "value_from": lo, "value_to": hi,
    })
    if stmt_date:
        item["as_of"] = "%s FOMC 결정" % stmt_date.strftime("%Y-%m-%d")
    if changed:
        if old_hi is not None:
            delta = hi - old_hi
            verb = "인상" if delta > 0 else "인하"
            item["change_text"] = "%s %s%%p (%s %s)" % ("▲" if delta > 0 else "▼", "%.2f" % abs(delta), stmt_date.strftime("%Y-%m-%d") if stmt_date else "", verb)
            item["change_dir"] = "up" if delta > 0 else "down"
            item["change_value"] = round(delta, 2)
        else:
            item["change_text"], item["change_dir"] = "", "flat"
    if stmt_url:
        item["source_url"] = stmt_url
    if eff_date:
        item["effective_date"] = eff_date


def upd_eurkrw(item):
    upd_fx(item, "EURKRW=X")


def run(out_path):
    now = dt.datetime.now(dt.timezone.utc)
    prev_doc = {}
    if os.path.exists(out_path):
        try:
            prev_doc = json.load(open(out_path, encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            warn("기존 JSON 읽기 실패(무시): %s" % exc)
    items = {}
    for it in prev_doc.get("items", []) if isinstance(prev_doc, dict) else []:
        if isinstance(it, dict) and it.get("id"):
            items[it["id"]] = dict(it)
    for seed in SEEDS:
        if seed["id"] not in items:
            items[seed["id"]] = json.loads(json.dumps(seed))
        else:
            # 새로 추가된 정적 필드는 보충
            for k, v in seed.items():
                items[seed["id"]].setdefault(k, v)

    def safe(item_id, fn, *a):
        it = items[item_id]
        before = {k: it.get(k) for k in ("value", "display", "as_of", "change_text", "change_dir")}
        try:
            fn(it, *a)
            v = it.get("value")
            numeric = isinstance(v, (int, float))
            lo_hi = VALID_RANGE.get(item_id)
            if numeric and lo_hi and not (lo_hi[0] <= v <= lo_hi[1]):
                raise ValueError("값 범위 밖: %r" % (v,))
            if numeric and not math.isfinite(v):
                raise ValueError("NaN/Inf")
            if v in (None, ""):
                raise ValueError("빈 값")
            print("  ✓ %-10s %-14s %s | %s" % (item_id, str(it.get("display")), it.get("as_of", ""), it.get("change_text", "")))
            return True
        except Exception as exc:  # noqa: BLE001
            it.update(before)  # 이전 값 보존
            warn("%s 갱신 실패 → 이전 값 유지: %s" % (item_id, exc))
            return False

    safe("usdkrw", upd_fx, "KRW=X")
    try:
        if items["usdkrw"].get("prev_close"):
            # JPY/100 교차환율은 USD/KRW 와 USD/JPY 를 함께 받아 계산
            jpy = yahoo_chart("JPY=X")
            kp, kprev = items["usdkrw"]["value"], items["usdkrw"]["prev_close"]
            jp, jpct = jpy["price"], jpy["pct"]
            jprev = jp / (1 + jpct / 100.0) if jpct is not None else (jpy["bar_prev"] or 0)
            cross = kp / jp * 100.0
            cprev = kprev / jprev * 100.0
            delta = cross - cprev
            pct = (cross / cprev - 1) * 100.0
            it = items["jpy100"]
            if 300 <= cross <= 5000:
                it.update({"value": round(cross, 4), "display": num(cross, 2), "prev_close": round(cprev, 4),
                           "change_value": round(delta, 4), "change_pct": round(pct, 2), "as_of": kst_label(jpy["time"])})
                it["change_text"], it["change_dir"] = fmt_delta(delta, 2, pct)
                print("  ✓ %-10s %-14s %s | %s" % ("jpy100", it["display"], it["as_of"], it["change_text"]))
            else:
                raise ValueError("교차환율 범위 밖 %.2f" % cross)
        else:
            raise ValueError("USD/KRW 전일값 없음")
    except Exception as exc:  # noqa: BLE001
        warn("jpy100 갱신 실패 → 이전 값 유지: %s" % exc)
    safe("eurkrw", upd_eurkrw)
    safe("bok", upd_bok)
    safe("fed", upd_fed)
    safe("ust10y", upd_ust10y)
    safe("gold_usd", upd_futures, "GC=F")
    safe("gold_krw_g", upd_gold_krw)
    safe("wti", upd_futures, "CL=F")
    safe("brent", upd_futures, "BZ=F")

    ordered = []
    for seed in SEEDS:
        it = items[seed["id"]]
        it["source_url"] = it.get("source_url") or ITEM_URL.get(seed["id"], "")
        ordered.append(it)

    out = {
        "schema": 1,
        "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "updated_label": kst_label(now),
        "update_mode": "hourly + live-browser",
        "update_cycle": "1시간마다 자동 갱신(매시 정각 · GitHub Actions) · 환율은 접속 시 실시간 보정",
        "live_fx_api": "https://open.er-api.com/v6/latest/USD",
        "items": ordered,
    }
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, out_path)
    print("→ %s  (updated %s, 경고 %d)" % (out_path, out["updated_label"], len(WARNINGS)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args()
    run(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
