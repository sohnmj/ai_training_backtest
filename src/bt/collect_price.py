"""수정 일봉과 KOSPI 지수 수집: python -m bt.collect_price"""
import io
import re

import pandas as pd

from bt.collect_krx import today
from bt.config import ROOT
from bt.fetch import cached, request

BARS_URL = "https://fchart.stock.naver.com/sise.nhn?symbol={}&timeframe=day&count=1700&requestType=0"
INDEX_URL = "https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/master/data/index/year_ks11/{}.csv"
HEADERS = {"User-Agent": "Mozilla/5.0"}
MIN_MARCAP = 200_000_000_000
ITEM = re.compile(rb'<item data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|(\d+)"\s*/>')
COLUMNS = ["date", "code", "open", "high", "low", "close", "volume"]


class NoBars(Exception):
    """정상 응답이지만 일봉이 하나도 없음."""


def parse_bars(raw: bytes, code: str) -> pd.DataFrame:
    rows = [[x.decode() for x in r] for r in ITEM.findall(raw)]
    df = pd.DataFrame(rows, columns=[c for c in COLUMNS if c != "code"])
    df["date"] = pd.to_datetime(df.date, format="%Y%m%d")
    prices = ["open", "high", "low", "close"]
    df[prices] = df[prices].astype(float)
    df["volume"] = df.volume.astype("int64")
    df[prices[:3]] = df[prices[:3]].mask(df[prices[:3]] == 0)  # 거래정지일은 0으로 온다
    df.insert(1, "code", code)
    return df


def download_bars(code: str) -> bytes:
    def check(body):
        if body.rstrip().endswith(b"<protocol />"):
            return
        whole = body.rstrip().endswith(b"</protocol>") and b"</chartdata>" in body
        if not (whole and f'symbol="{code}"'.encode() in body
                and body.count(b"<item") == len(ITEM.findall(body))):
            raise ValueError(f"{code}: 일봉 응답 구조가 다름")

    body = request(BARS_URL.format(code), headers=HEADERS, check=check)
    if not ITEM.search(body):
        raise NoBars  # 빈 응답은 캐시에 남기지 않는다
    return body


def download_index(year: int) -> bytes:
    def check(body):
        lines = body.decode("utf-8-sig").splitlines()
        if len(lines) < 2 or not lines[0].startswith("Date,Close,"):
            raise ValueError(f"지수 {year}: 응답 구조가 다름")

    return request(INDEX_URL.format(year), headers=HEADERS, check=check)


def collect() -> None:
    data = ROOT / "data"
    krx = pd.read_parquet(data / "krx.parquet", columns=["date", "code", "marcap"])
    stocks = krx.groupby("code").agg(marcap=("marcap", "max"), first=("date", "min"), last=("date", "max"))
    stocks = stocks[stocks.marcap >= MIN_MARCAP]
    start = krx.date.min()
    # 오늘 일봉은 미완성일 수 있어 버린다
    end = min(krx.date.max(), today() - pd.Timedelta(days=1))
    # 수정주가는 나중에 달라질 수 있어 수집 종료일별로 저장한다
    key = end.strftime("%Y%m%d")

    index = pd.concat(
        pd.read_csv(io.BytesIO(cached(data / "raw" / "kospi" / key / f"{year}.csv", lambda: download_index(year))),
                    encoding="utf-8-sig", usecols=["Date", "Close"], parse_dates=["Date"])
        for year in range(2020, end.year + 1))
    index.columns = ["date", "close"]
    index = index[index.date <= end].astype({"close": float}).sort_values("date")
    index.to_parquet(data / "kospi.parquet", index=False)

    frames, empty = [], []
    for i, code in enumerate(stocks.index, 1):
        try:
            raw = cached(data / "raw" / "price" / key / f"{code}.xml", lambda: download_bars(code))
        except NoBars:
            empty.append(code)
        else:
            bars = parse_bars(raw, code)
            bars = bars[bars.date.between(start, end)]
            if bars.empty:
                empty.append(code)
            else:
                frames.append(bars)
        if i % 50 == 0 or i == len(stocks):
            print(f"{i}/{len(stocks)} 일봉 없음 {len(empty)}", flush=True)
    bars = pd.concat(frames, ignore_index=True)
    bars.to_parquet(data / "bars.parquet", index=False)
    (data / "no_bars.txt").write_text("".join(f"{code}\n" for code in empty))

    delisted = stocks.index[stocks["last"] < krx.date.max()]
    print(f"대상 {len(stocks)}종목, 폐지 {len(delisted)}종목")
    print(f"일봉 없음 {len(empty)}종목 {empty}")
    # 상장일(거래소 자료의 첫 날)보다 늦게 시작하는 일봉
    first = bars.groupby("code").date.min()
    late = first[first > stocks["first"].reindex(first.index)]
    print(f"늦게 시작 {len(late)}종목 {list(late.index)}")


if __name__ == "__main__":
    collect()
