"""거래소 일별 자료 수집: python -m bt.collect_krx --start 20201005 --end 20261224"""
import argparse
import json
from pathlib import Path
from urllib.parse import urlencode

import pandas as pd

from bt.config import ROOT
from bt.fetch import cached, request

URL = "https://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.krx.co.kr/"}
QUOTES, SECTORS, STATUS = "MDCSTAT01501", "MDCSTAT03901", "MDCSTAT02001"
FIELDS = {  # 응답 키와 꼭 있어야 하는 필드
    QUOTES: ("OutBlock_1", ("ISU_SRT_CD", "ISU_ABBRV", "TDD_CLSPRC", "ACC_TRDVAL", "MKTCAP", "LIST_SHRS")),
    SECTORS: ("block1", ("ISU_SRT_CD", "IDX_IND_NM")),
    STATUS: ("OutBlock_1", ("HALT_YN", "ADMISU_YN", "NVST_WARN_YN", "NVST_RISK_YN")),
}
NUMBERS = {"raw_close": "TDD_CLSPRC", "turnover": "ACC_TRDVAL", "marcap": "MKTCAP", "shares": "LIST_SHRS"}


def download(name: str, day: str) -> bytes:
    key, fields = FIELDS[name]

    def check(body):
        data = json.loads(body)
        rows = data.get(key) if isinstance(data, dict) else None
        if not rows or not all(isinstance(r, dict) and set(fields) <= r.keys() for r in rows):
            raise ValueError(f"{name} {day}: 응답 구조가 다름")

    args = {"bld": f"dbms/MDC/STAT/standard/{name}", "mktId": "STK", "trdDd": day,
            "share": "1", "money": "1", "csvxls_isNo": "false", "locale": "ko_KR"}
    return request(URL, urlencode(args).encode(), HEADERS, check)


def parse_day(quotes: dict, sectors: dict, day: str) -> pd.DataFrame | None:
    rows = quotes["OutBlock_1"]
    if all(r["TDD_CLSPRC"] == "-" for r in rows):  # 휴장일
        return None
    sector = {r["ISU_SRT_CD"]: r["IDX_IND_NM"] for r in sectors["block1"]}
    date = pd.Timestamp(day)
    return pd.DataFrame([
        {"date": date, "code": r["ISU_SRT_CD"], "name": r["ISU_ABBRV"], "sector": sector.get(r["ISU_SRT_CD"]),
         **{column: int(r[field].replace(",", "")) for column, field in NUMBERS.items()}}
        for r in rows if r["ISU_SRT_CD"].endswith("0")  # 보통주
    ])


def today() -> pd.Timestamp:
    return pd.Timestamp.today().normalize()


def collect(start: str, end: str) -> None:
    raw = ROOT / "data" / "raw" / "krx"
    # 오늘은 장이 안 끝났을 수 있어 확정 자료로 저장하지 않는다
    last = min(pd.Timestamp(end), today() - pd.Timedelta(days=1))
    days = pd.bdate_range(start, last).strftime("%Y%m%d")
    frames = []
    for i, day in enumerate(days, 1):
        quotes, sectors = (
            json.loads(cached(raw / f"{day}_{name}.json", lambda: download(name, day)))
            for name in (QUOTES, SECTORS)
        )
        frame = parse_day(quotes, sectors, day)
        if frame is not None:
            frames.append(frame)
        if i % 50 == 0 or i == len(days):
            print(f"{i}/{len(days)} {day} 거래일 {len(frames)}", flush=True)
    pd.concat(frames, ignore_index=True).to_parquet(ROOT / "data" / "krx.parquet", index=False)


def save_status() -> Path:
    """현재 지정 상태. 항상 오늘 값이라 과거 자료에 붙이지 않는다."""
    day = today().strftime("%Y%m%d")
    path = ROOT / "data" / "raw" / "krx_status" / f"{day}.json"
    cached(path, lambda: download(STATUS, day))
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    args = parser.parse_args()
    collect(args.start, args.end)
