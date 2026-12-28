"""Export the local 2022–26 stock data in Plan 14's four-file format."""
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "공용데이터"
DEST = SOURCE / "plan14_cache"
BASE = ROOT / "plan14_engine" / "cache"


def rows(path):
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as file:
        yield from csv.DictReader(file)


def read(path):
    return json.loads(path.read_bytes())


def main():
    with (SOURCE / "자료목록.csv").open(encoding="utf-8-sig") as file:
        for item in csv.DictReader(file):
            path = SOURCE / item["파일"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != item["SHA256"]:
                raise ValueError(path)
    indices = {k: read(SOURCE / "지수" / (k + ".json")) for k in ("KOSPI", "KOSDAQ")}
    dates = {row[0] for row in indices["KOSPI"]}
    meta = {v["code"]: v for v in read(BASE / "universe.json")}
    sectors = {v["Code"]: v["업권"] for v in rows(SOURCE / "재무/금융공시.csv.gz")}
    bars = defaultdict(list)
    latest = {}
    for year in range(2022, 2027):
        for v in rows(SOURCE / f"주가/{year}.csv.gz"):
            d, c = v["Date"], v["Code"]
            if d not in dates or (bars[c] and d <= bars[c][-1][0]):
                raise ValueError((c, d))
            o, h, l, close, vol = (int(v[k]) for k in ("Open", "High", "Low", "Close", "Volume"))
            if not (o or h or l or vol):
                o = h = l = close
            if not (0 < l <= min(o, close) <= max(o, close) <= h and vol >= 0):
                raise ValueError(v)
            bars[c].append([d, o, h, l, close, vol])
            latest[c] = v
    universe = []
    for c, v in latest.items():
        info = meta.get(c, {})
        universe.append(dict(code=c, name=v["Name"], market=v["Market"].replace("KOSDAQ GLOBAL", "KOSDAQ"),
                             mcap_eok=int(v["Marcap"]) / 1e8, last_close=int(v["Close"]),
                             sector=info.get("sector") or sectors.get(c, ""),
                             listing_date=info.get("listing_date"), shares_est=int(v["Stocks"])))
    universe.sort(key=lambda v: (-v["mcap_eok"], v["code"]))
    financials = {}
    for code, metrics in read(BASE / "financials.json").items():
        if code in bars and metrics:
            annual = {k: {y: x for y, x in values.items() if y in ("2022", "2023", "2024", "2025")}
                      for k, values in metrics.items() if isinstance(values, dict)}
            if any(annual.values()):
                financials[code] = annual
    # FY2022 annual reports available before the April 2023 replay.
    for code, report in read(SOURCE / "재무/사업보고서_2022.json").items():
        if code not in bars or report["receipt"][:8] > "20230331":
            raise ValueError(code)
        for metric, values in report["metrics"].items():
            target = financials.setdefault(code, {}).setdefault(metric, {})
            for year, value in values.items():
                if target.get(year) is not None and target[year] != value:
                    raise ValueError((code, metric, year))
                target[year] = value
    DEST.mkdir(exist_ok=True)
    for name, obj in dict(ohlcv=bars, indices=indices, universe=universe, financials=financials).items():
        path = DEST / (name + ".json")
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        if path.exists() and path.read_bytes() != data:
            raise FileExistsError(path)
        path.write_bytes(data)
        if read(path) != obj:
            raise ValueError(path)
        print(name, len(obj), len(data))


if __name__ == "__main__":
    main()
