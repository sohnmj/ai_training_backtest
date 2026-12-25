"""수정 일봉과 KOSPI 지수: python -m bt.collect_price

일봉은 거래소 원자료로 계산하고, 네이버 일봉은 대조에만 쓴다.
"""
import io
import json
import re

import pandas as pd

from bt.collect_krx import QUOTES, today
from bt.config import ROOT
from bt.fetch import cached, request

BARS_URL = "https://fchart.stock.naver.com/sise.nhn?symbol={}&timeframe=day&count=1700&requestType=0"
INDEX_URL = "https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/master/data/index/year_ks11/{}.csv"
HEADERS = {"User-Agent": "Mozilla/5.0"}
MIN_MARCAP = 200_000_000_000
ITEM = re.compile(rb'<item data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|(\d+)"\s*/>')
COLUMNS = ["date", "code", "open", "high", "low", "close", "volume"]
KRX_FIELDS = {"open": "TDD_OPNPRC", "high": "TDD_HGPRC", "low": "TDD_LWPRC", "close": "TDD_CLSPRC",
              "change": "CMPPREVDD_PRC", "volume": "ACC_TRDVOL"}
COMPARE_END = pd.Timestamp("2026-09-11")  # 이후 네이버 값은 거래소와 다르다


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


def targets(krx: pd.DataFrame) -> pd.DataFrame:
    stocks = krx.groupby("code").agg(marcap=("marcap", "max"), first=("date", "min"), last=("date", "max"))
    return stocks[stocks.marcap >= MIN_MARCAP]


def last_day(days: pd.Series) -> pd.Timestamp:
    # 오늘 자료는 미완성일 수 있어 버린다
    return min(days.max(), today() - pd.Timedelta(days=1))


def collect_index() -> None:
    """krx.parquet의 거래일과 정확히 같은 KOSPI 종가."""
    data = ROOT / "data"
    days = pd.DatetimeIndex(pd.read_parquet(data / "krx.parquet", columns=["date"]).date.unique()).sort_values()
    end = last_day(days)
    days = days[days <= end]
    frames, missing = [], []
    for year in days.year.unique():
        path = data / "raw" / "kospi" / f"{end:%Y%m%d}" / f"{year}.csv"
        frame = pd.read_csv(io.BytesIO(cached(path, lambda: download_index(year))), encoding="utf-8-sig",
                            usecols=["Date", "Close"], parse_dates=["Date"]).dropna()
        absent = days[days.year == year].difference(frame.Date)
        if len(absent):
            path.unlink()  # 늦게 갱신된 응답은 남기지 않고 다음에 다시 받는다
            missing.extend(absent.strftime("%Y-%m-%d"))
        frames.append(frame)
    if missing:
        raise RuntimeError(f"KOSPI 지수가 없는 거래일 {len(missing)}일: {', '.join(missing)}")
    index = pd.concat(frames)
    index.columns = ["date", "close"]
    index = index[index.date.isin(days)].astype({"close": float}).sort_values("date")
    index.to_parquet(data / "kospi.parquet", index=False)


def collect() -> None:
    """대조용 네이버 일봉."""
    data = ROOT / "data"
    krx = pd.read_parquet(data / "krx.parquet", columns=["date", "code", "marcap"])
    stocks = targets(krx)
    start = krx.date.min()
    end = last_day(krx.date)
    # 수정주가는 나중에 달라질 수 있어 수집 종료일별로 저장한다
    key = end.strftime("%Y%m%d")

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
    bars.to_parquet(data / "naver_bars.parquet", index=False)
    (data / "no_bars.txt").write_text("".join(f"{code}\n" for code in empty))

    delisted = stocks.index[stocks["last"] < krx.date.max()]
    print(f"대상 {len(stocks)}종목, 폐지 {len(delisted)}종목")
    print(f"일봉 없음 {len(empty)}종목 {empty}")
    # 상장일(거래소 자료의 첫 날)보다 늦게 시작하는 일봉
    first = bars.groupby("code").date.min()
    late = first[first > stocks["first"].reindex(first.index)]
    print(f"늦게 시작 {len(late)}종목 {list(late.index)}")


def read_quotes(days, codes) -> pd.DataFrame:
    """거래소 원자료에서 거래일과 종목을 골라 읽는다. change는 전일 대비."""
    rows = []
    for day in days:
        path = ROOT / "data" / "raw" / "krx" / f"{day:%Y%m%d}_{QUOTES}.json"
        for r in json.loads(path.read_bytes())["OutBlock_1"]:
            if r["ISU_SRT_CD"] in codes:
                rows.append((day, r["ISU_SRT_CD"], *(r[field] for field in KRX_FIELDS.values())))
    df = pd.DataFrame(rows, columns=["date", "code", *KRX_FIELDS])
    for column in KRX_FIELDS:
        df[column] = df[column].str.replace(",", "").astype("int64")
    return df


def event_ratios(raw: pd.DataFrame) -> pd.Series:
    """기준가격(종가 - 전일 대비) / 직전 거래일 종가. 분할, 병합, 권리락이 아니면 1."""
    previous = raw.sort_values(["code", "date"]).groupby("code").close.shift()
    return ((raw.close - raw.change) / previous.reindex(raw.index)).fillna(1.0)


def adjust(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.sort_values(["code", "date"]).reset_index(drop=True)
    total = event_ratios(df).groupby(df.code).cumprod()
    factor = total.groupby(df.code).transform("last") / total  # 이후 날짜들의 비율의 곱
    prices = ["open", "high", "low", "close"]
    df[prices] = df[prices].where(df[prices] != 0).mul(factor, axis=0)
    df["volume"] = df.volume / factor
    return df[COLUMNS]


def check_gaps(raw: pd.DataFrame, days) -> None:
    """빠진 거래일 뒤의 비율은 오래된 종가로 계산되므로 멈춘다."""
    ordered = raw.sort_values(["code", "date"])
    position = ordered.date.map({day: i for i, day in enumerate(days)})
    back = ordered[position.groupby(ordered.code).diff() > 1]
    if len(back):
        listed = ", ".join(f"{r.code} {r.date:%Y-%m-%d}" for r in back.itertuples())
        raise ValueError(f"거래일이 빈 뒤 다시 나온 종목: {listed}")


def build_bars() -> pd.DataFrame:
    """bars.parquet를 만들고 조정 내역(date, code, ratio)을 돌려준다."""
    data = ROOT / "data"
    krx = pd.read_parquet(data / "krx.parquet", columns=["date", "code", "marcap"])
    days = sorted(krx.date.unique())
    raw = read_quotes(days, set(targets(krx).index))
    check_gaps(raw, days)
    bars = adjust(raw)
    bars.to_parquet(data / "bars.parquet", index=False)
    events = raw[["date", "code"]].assign(ratio=event_ratios(raw))
    events = events[events.ratio != 1]
    print(f"수정 일봉 {len(bars)}행 {bars.code.nunique()}종목, 조정 {len(events)}건")
    return events


def compare(events: pd.DataFrame) -> None:
    """네이버와 1% 넘게 다른 종목을 price_mismatch.csv에 적는다. 배율은 마지막 공통일에 맞춘다."""
    data = ROOT / "data"
    ours, naver = (pd.read_parquet(data / name) for name in ("bars.parquet", "naver_bars.parquet"))
    both = ours.merge(naver[["date", "code", "close"]], on=["date", "code"], suffixes=("", "_naver"))
    both = both[(both.date <= COMPARE_END) & (both.volume > 0)].sort_values(["code", "date"])
    ratio = both.close / both.close_naver
    off = both[(ratio / ratio.groupby(both.code).transform("last") - 1).abs() > 0.01]
    out = off.groupby("code").date.agg(first="min", last="max", rows="size").reset_index()
    names = pd.read_parquet(data / "krx.parquet", columns=["date", "code", "name"])
    out.insert(1, "name", out.code.map(names.sort_values("date").groupby("code").name.last()))
    listed = {code: "; ".join(f"{e.date:%Y-%m-%d}:{e.ratio:.6g}" for e in group.sort_values("date").itertuples())
              for code, group in events.groupby("code")}
    out["events"] = out.code.map(listed).fillna("")
    out.to_csv(data / "price_mismatch.csv", index=False, encoding="utf-8-sig", date_format="%Y-%m-%d")
    print(f"대조 {len(both)}행, 1% 초과 {len(off)}행 {len(out)}종목 {list(out.code)}")


def main() -> None:
    # 네이버가 실패해도 거래소 일봉과 지수는 만들어지도록 마지막에 받는다
    collect_index()
    events = build_bars()
    collect()
    compare(events)


if __name__ == "__main__":
    main()
