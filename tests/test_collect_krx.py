import json
import urllib.error

import pandas as pd
import pytest

from bt import collect_krx, fetch
from bt.collect_krx import parse_day
from bt.fetch import cached


def quote(code="005930", close="6,990", value="959,136,610"):
    holiday = close == "-"
    return {"ISU_SRT_CD": code, "ISU_ABBRV": "가" + code, "TDD_CLSPRC": close, "ACC_TRDVAL": value,
            "MKTCAP": "-" if holiday else "327,287,842,050", "LIST_SHRS": "46,822,295"}


def quotes(close="6,990", value="959,136,610"):
    return {"OutBlock_1": [quote(close=close, value=value)]}


def quotes_two(codes):
    return {"OutBlock_1": [quote(c) for c in codes]}


def sectors(codes=("005930", "005935")):
    return {"block1": [{"ISU_SRT_CD": c, "IDX_IND_NM": "전기전자"} for c in codes]}


def test_holiday_is_not_trading_day():
    assert parse_day(quotes(close="-", value="-"), sectors(), "20220101") is None


def test_parses_numbers_and_common_stock_only():
    df = parse_day(quotes_two(codes=("005930", "005935")), sectors(), "20220613")
    assert list(df.code) == ["005930"] and df.marcap.iloc[0] == 327287842050
    assert list(df.columns) == ["date", "code", "name", "sector", "raw_close", "turnover", "marcap", "shares"]
    assert df.date.iloc[0] == pd.Timestamp("2022-06-13") and df.sector.iloc[0] == "전기전자"
    assert (df.raw_close.iloc[0], df.turnover.iloc[0], df.shares.iloc[0]) == (6990, 959136610, 46822295)


def test_halted_stock_is_kept():
    df = parse_day(quotes(value="0"), sectors(), "20220613")
    assert len(df) == 1 and df.turnover.iloc[0] == 0 and df.raw_close.iloc[0] == 6990


def test_cached_does_not_refetch(tmp_path):
    calls = []

    def get():
        calls.append(1)
        return b"x"

    path = tmp_path / "sub" / "a.json"
    assert cached(path, get) == cached(path, get) == b"x"
    assert len(calls) == 1 and list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("body", [b"", b"LOGOUT", b"{}", b'{"OutBlock_1": []}',
                                  b'{"OutBlock_1": [{"ISU_SRT_CD": "005930"}]}',
                                  urllib.error.URLError("x")])
def test_bad_response_is_retried_then_not_cached(tmp_path, monkeypatch, body):
    calls, waits = [], []

    def send(request, timeout):
        calls.append(1)
        if isinstance(body, Exception):
            raise body
        return body

    monkeypatch.setattr(fetch, "_send", send)
    monkeypatch.setattr(fetch.time, "sleep", waits.append)
    with pytest.raises(RuntimeError):
        cached(tmp_path / "a.json", lambda: collect_krx.download("MDCSTAT01501", "20220613"))
    assert len(calls) == 5 and not list(tmp_path.iterdir())
    backoff = [w for w in waits if w >= 5]
    assert backoff == sorted(set(backoff)) and len(backoff) == 4


def test_requests_are_at_least_one_second_apart(monkeypatch):
    now, waits = [100.0], []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(fetch.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(fetch.time, "sleep", sleep)
    monkeypatch.setattr(fetch, "_send", lambda request, timeout: b"ok")
    monkeypatch.setattr(fetch, "_last", 0.0)
    fetch.request("https://example.invalid")
    fetch.request("https://example.invalid")
    assert waits == [pytest.approx(1.0)]


def test_collect_skips_weekend_holiday_and_today(tmp_path, monkeypatch):
    asked = []

    def download(name, day):
        asked.append(day)
        if name == "MDCSTAT03901":
            return json.dumps(sectors()).encode()
        return json.dumps(quotes(close="-", value="-") if day == "20220103" else quotes()).encode()

    monkeypatch.setattr(collect_krx, "ROOT", tmp_path)
    monkeypatch.setattr(collect_krx, "download", download)
    monkeypatch.setattr(collect_krx, "today", lambda: pd.Timestamp("2022-01-05"))
    collect_krx.collect("20220101", "20220107")
    df = pd.read_parquet(tmp_path / "data" / "krx.parquet")
    assert sorted(set(asked)) == ["20220103", "20220104"]
    assert list(df.date) == [pd.Timestamp("2022-01-04")] and df.code.iloc[0] == "005930"
    assert df.date.dtype.kind == "M"


def test_status_is_saved_under_collection_date(tmp_path, monkeypatch):
    body = {"OutBlock_1": [{"HALT_YN": "X", "ADMISU_YN": "X", "NVST_WARN_YN": "X", "NVST_RISK_YN": "O"}]}
    monkeypatch.setattr(collect_krx, "ROOT", tmp_path)
    monkeypatch.setattr(collect_krx, "download", lambda name, day: json.dumps(body).encode())
    monkeypatch.setattr(collect_krx, "today", lambda: pd.Timestamp("2026-12-25"))
    path = collect_krx.save_status()
    assert path == tmp_path / "data" / "raw" / "krx_status" / "20261225.json"
    assert json.loads(path.read_bytes()) == body
