import concurrent.futures
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
import requests

CACHE_DIR = Path(__file__).resolve().parents[1] / "data" / "plan14"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}

FINANCE_KEYWORDS = [
    "금융", "은행", "증권", "보험", "캐피탈", "신탁", "자산운용",
    "저축은행", "신용카드", "여신", "투자금융", "기업인수목적", "스팩",
    "리츠", "부동산투자", "선물", "벤처투자", "창업투자"
]

NAME_EXCLUDE_KEYWORDS = [
    "스팩", "SPAC", "리츠", "REIT", "ETF", "ETN", "인버스", "레버리지",
    "금융지주", "증권", "생명", "화재", "손해보험", "캐피탈", "은행", "카드",
    "신탁", "자산운용", "벤처투자", "창업투자", "투자증권", "인프라"
]


def parse_number(val):
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace(",", "").replace("%", "").strip()
    if not s or s in ("-", "N/A", "nan", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def fetch_kind_sectors():
    """Fetch KRX KIND listed corp list for sector (업종) and listing date."""
    url = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13"
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    # KIND returns euc-kr / cp949 HTML table
    text = r.content.decode("cp949", errors="replace")
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", text, flags=re.S | re.I)
    info = {}
    for row in rows[1:]:
        cols = re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S | re.I)
        if len(cols) < 5:
            continue
        clean = [re.sub(r"<[^>]+>", "", c).strip() for c in cols]
        # Typical columns: 회사명, 시장구분, 종목코드, 업종, 주요제품, 상장일, ...
        # Or: 회사명, 종목코드, 업종, 주요제품, 상장일
        code = None
        sector = ""
        list_date = ""
        for idx, c in enumerate(clean):
            if re.fullmatch(r"\d{6}", c):
                code = c
                if idx + 1 < len(clean):
                    sector = clean[idx + 1]
                for c2 in clean[idx + 1:]:
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", c2):
                        list_date = c2
                        break
                break
        if code:
            info[code] = {"sector": sector, "listing_date": list_date}
    print(f"[KIND] Loaded {len(info)} corp sectors")
    return info


def fetch_naver_market_list(market):
    """Fetch KOSPI or KOSDAQ stocks sorted by market cap from Naver mobile API."""
    stocks = []
    for page in range(1, 25):
        url = f"https://m.stock.naver.com/api/stocks/marketValue/{market}?page={page}&pageSize=100"
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code != 200:
            break
        data = r.json()
        items = data.get("stocks", [])
        if not items:
            break
        stopped = False
        for it in items:
            code = str(it.get("itemCode", "")).strip()
            name = str(it.get("stockName", "")).strip()
            mcap_eok = parse_number(it.get("marketValue"))  # 억원 단위
            close_p = parse_number(it.get("closePrice"))
            if not re.fullmatch(r"\d{6}", code):
                continue
            # Common stock check: in Korea, preferred stocks usually don't end with '0'
            if not code.endswith("0"):
                continue
            if mcap_eok is None:
                continue
            if mcap_eok < 2000:  # 2,000억 원 이상 버퍼 확보 (기간 중 3,000억 도달 가능 종목 포함)
                stopped = True
                break
            stocks.append({
                "code": code,
                "name": name,
                "market": market,
                "mcap_eok": mcap_eok,
                "last_close": close_p,
            })
        if stopped or len(items) < 100:
            break
    print(f"[Naver {market}] Loaded {len(stocks)} common stocks (mcap >= 2000억)")
    return stocks


def fetch_fchart(symbol, count=650):
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={symbol}&timeframe=day&count={count}&requestType=0"
    for attempt in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                time.sleep(0.3)
                continue
            root = ET.fromstring(r.content)
            bars = []
            for item in root.iter("item"):
                raw = item.attrib.get("data", "")
                parts = raw.split("|")
                if len(parts) < 6:
                    continue
                dt = parts[0]
                o, h, l, c, v = (
                    parse_number(parts[1]),
                    parse_number(parts[2]),
                    parse_number(parts[3]),
                    parse_number(parts[4]),
                    parse_number(parts[5]),
                )
                if c is None or c <= 0:
                    continue
                bars.append([dt, o or c, h or c, l or c, c, v or 0.0])
            return bars
        except Exception:
            time.sleep(0.4)
    return []


def fetch_annual_financials(code):
    url = f"https://m.stock.naver.com/api/stock/{code}/finance/annual"
    for attempt in range(2):
        try:
            r = requests.get(url, headers=HEADERS, timeout=12)
            if r.status_code != 200:
                return None
            data = r.json()
            fi = data.get("financeInfo")
            if not fi:
                return None
            cols = fi.get("trTitleList", [])
            # Map column key -> year (ignore consensus/estimate "(E)")
            year_keys = {}
            for col in cols:
                title = str(col.get("title", ""))
                key = col.get("key")
                if "(E)" in title or "E" in title:
                    continue
                m = re.search(r"(20\d{2})", title)
                if m and key:
                    year_keys[m.group(1)] = key

            rows = fi.get("rowList", [])
            parsed = {}
            for row in rows:
                rtitle = str(row.get("title", "")).strip()
                cdict = row.get("columns", {})
                vals = {}
                for yr, key in year_keys.items():
                    cell = cdict.get(key)
                    if isinstance(cell, dict):
                        vals[yr] = parse_number(cell.get("value"))
                if vals:
                    parsed[rtitle] = vals
            return parsed
        except Exception:
            time.sleep(0.3)
    return None


def main():
    t0 = time.time()
    kind_info = fetch_kind_sectors()
    kospi = fetch_naver_market_list("KOSPI")
    kosdaq = fetch_naver_market_list("KOSDAQ")

    universe = []
    seen = set()
    for st in kospi + kosdaq:
        code = st["code"]
        if code in seen:
            continue
        seen.add(code)
        k = kind_info.get(code, {})
        sector = k.get("sector", "")
        list_date = k.get("listing_date", "")
        name = st["name"]

        # Exclude financial & SPAC/REIT
        if any(kw in sector for kw in FINANCE_KEYWORDS):
            continue
        if any(kw in name for kw in NAME_EXCLUDE_KEYWORDS):
            continue

        st["sector"] = sector if sector else "기타"
        st["listing_date"] = list_date
        # Estimate shares count (shares = mcap_won / last_close) for historical mcap proxy
        if st["last_close"] and st["last_close"] > 0:
            st["shares_est"] = (st["mcap_eok"] * 1e8) / st["last_close"]
        else:
            st["shares_est"] = 0.0
        universe.append(st)

    print(f"[Universe] Filtered non-financial common stocks: {len(universe)}")

    # Fetch indices
    indices = {
        "KOSPI": fetch_fchart("KOSPI", count=650),
        "KOSDAQ": fetch_fchart("KOSDAQ", count=650),
    }
    print(f"[Indices] KOSPI bars: {len(indices['KOSPI'])}, KOSDAQ bars: {len(indices['KOSDAQ'])}")

    # Parallel fetch OHLCV and annual financials
    ohlcv = {}
    financials = {}

    def worker(st):
        code = st["code"]
        bars = fetch_fchart(code, count=650)
        fin = fetch_annual_financials(code)
        return code, bars, fin

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(worker, st) for st in universe]
        done_cnt = 0
        for fut in concurrent.futures.as_completed(futs):
            code, bars, fin = fut.result()
            if bars:
                ohlcv[code] = bars
            if fin:
                financials[code] = fin
            done_cnt += 1
            if done_cnt % 100 == 0 or done_cnt == len(universe):
                print(f"[Progress] {done_cnt}/{len(universe)} fetched ({time.time() - t0:.1f}s)")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (CACHE_DIR / "universe.json").write_text(json.dumps(universe, ensure_ascii=False), encoding="utf-8")
    (CACHE_DIR / "indices.json").write_text(json.dumps(indices), encoding="utf-8")
    (CACHE_DIR / "ohlcv.json").write_text(json.dumps(ohlcv), encoding="utf-8")
    (CACHE_DIR / "financials.json").write_text(json.dumps(financials, ensure_ascii=False), encoding="utf-8")
    print(f"[Done] Saved cache in {CACHE_DIR} ({time.time() - t0:.1f}s). OHLCV={len(ohlcv)}, FIN={len(financials)}")


if __name__ == "__main__":
    main()
