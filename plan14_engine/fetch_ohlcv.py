import concurrent.futures
import json
import re
import time
from pathlib import Path
import requests

CACHE_DIR = Path(__file__).resolve().parents[1] / "data" / "plan14"
REFERENCE_UNIVERSE = Path(__file__).resolve().parent / "cache" / "universe.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}


def parse_number(val):
    if val is None:
        return None
    s = str(val).replace(",", "").strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def fetch_fchart(symbol, count=650):
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={symbol}&timeframe=day&count={count}&requestType=0"
    for attempt in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                time.sleep(0.3)
                continue
            text = r.content.decode("euc-kr", errors="replace")
            matches = re.findall(r'data="([^"]+)"', text)
            bars = []
            for raw in matches:
                parts = raw.split("|")
                if len(parts) < 6:
                    continue
                dt = parts[0].strip()
                if not re.fullmatch(r"\d{8}", dt):
                    continue
                o, h, l, c, v = (
                    parse_number(parts[1]),
                    parse_number(parts[2]),
                    parse_number(parts[3]),
                    parse_number(parts[4]),
                    parse_number(parts[5]),
                )
                if c is None or c <= 0:
                    continue
                bars.append([dt, o if (o and o > 0) else c, h if (h and h > 0) else c, l if (l and l > 0) else c, c, v or 0.0])
            return bars
        except Exception:
            time.sleep(0.3)
    return []


def main():
    t0 = time.time()
    universe_path = CACHE_DIR / "universe.json"
    if not universe_path.is_file():
        universe_path = REFERENCE_UNIVERSE
    universe = json.loads(universe_path.read_text(encoding="utf-8"))

    indices = {
        "KOSPI": fetch_fchart("KOSPI", count=650),
        "KOSDAQ": fetch_fchart("KOSDAQ", count=650),
    }
    print(f"[Indices] KOSPI={len(indices['KOSPI'])}, KOSDAQ={len(indices['KOSDAQ'])}")
    if indices["KOSPI"]:
        print("  KOSPI range:", indices["KOSPI"][0][0], "->", indices["KOSPI"][-1][0])

    ohlcv = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        fut_map = {ex.submit(fetch_fchart, st["code"], 650): st["code"] for st in universe}
        done_cnt = 0
        for fut in concurrent.futures.as_completed(fut_map):
            code = fut_map[fut]
            bars = fut.result()
            if bars:
                ohlcv[code] = bars
            done_cnt += 1
            if done_cnt % 150 == 0 or done_cnt == len(universe):
                print(f"[OHLCV Progress] {done_cnt}/{len(universe)} (ok={len(ohlcv)}, {time.time() - t0:.1f}s)")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (CACHE_DIR / "indices.json").write_text(json.dumps(indices), encoding="utf-8")
    (CACHE_DIR / "ohlcv.json").write_text(json.dumps(ohlcv), encoding="utf-8")
    print(f"[Done] Saved indices & {len(ohlcv)} OHLCV series in {CACHE_DIR} ({time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()
