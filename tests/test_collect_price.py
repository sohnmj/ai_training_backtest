import json

import pandas as pd
import pytest

from bt import collect_price, fetch
from bt.collect_price import adjust, parse_bars


def xml(code, *rows):
    items = "".join(f'<item data="{r}" />\n' for r in rows)
    return (f'<?xml version="1.0" encoding="EUC-KR" ?>\n<protocol>\n<chartdata symbol="{code}" name="x">\n'
            f"{items}</chartdata>\n</protocol>\n").encode()


EMPTY = b'\n<?xml version="1.0" encoding="EUC-KR" ?>\n<protocol />'
BAR = "100|110|90|105|1000"


def test_halted_day_has_no_ohl():
    df = parse_bars(b'<item data="20180503|0|0|0|53000|0" /><item data="20180504|53000|53900|51800|51900|39565391" />', "005930")
    assert df.open.isna().tolist() == [True, False] and df.close.tolist() == [53000, 51900]


def test_parses_columns_and_types():
    df = parse_bars(xml("005930", "20220613|100|110|90|105|1000"), "005930")
    assert list(df.columns) == ["date", "code", "open", "high", "low", "close", "volume"]
    assert df.date.iloc[0] == pd.Timestamp("2022-06-13") and df.code.iloc[0] == "005930"
    assert df.iloc[0, 2:].tolist() == [100, 110, 90, 105, 1000]


INDEX_DAYS = ("01-03", "01-04", "01-05", "01-06", "01-07")


def setup(tmp_path, monkeypatch, bodies, today="2022-01-07", index_days=INDEX_DAYS):
    """krx는 2022-01-04~06, 종목 000010(시총 충분), 000020(일봉 없음), 000030(시총 미달)."""
    (tmp_path / "data").mkdir()
    days = pd.to_datetime(["2022-01-04", "2022-01-05", "2022-01-06"])
    rows = [(d, c, m) for c, m in (("000010", 200_000_000_000), ("000020", 300_000_000_000),
                                  ("000030", 199_999_999_999))
            for d in days if not (c == "000020" and d == days[-1])]
    pd.DataFrame(rows, columns=["date", "code", "marcap"]).to_parquet(tmp_path / "data" / "krx.parquet")
    asked = []

    def send(request, timeout):
        url = request.full_url
        asked.append(url)
        if "year_ks11" in url:
            year = url[-8:-4]
            return ("\ufeffDate,Close,UpDown\n" + "".join(f"{year}-{d},2989.24,1\n" for d in index_days)).encode()
        return bodies[url.split("symbol=")[1].split("&")[0]]

    monkeypatch.setattr(collect_price, "ROOT", tmp_path)
    monkeypatch.setattr(collect_price, "today", lambda: pd.Timestamp(today))
    monkeypatch.setattr(fetch, "_send", send)
    monkeypatch.setattr(fetch.time, "sleep", lambda seconds: None)
    return asked


def bars(code):
    return xml(code, f"20220103|{BAR}", f"20220104|{BAR}", f"20220106|{BAR}", f"20220107|{BAR}")


def test_collect_targets_trims_and_records_missing(tmp_path, monkeypatch):
    asked = setup(tmp_path, monkeypatch, {"000010": bars("000010"), "000020": EMPTY})
    collect_price.collect()
    data = tmp_path / "data"
    df = pd.read_parquet(data / "naver_bars.parquet")
    assert set(df.code) == {"000010"} and not any("000030" in u for u in asked)
    assert list(df.date) == list(pd.to_datetime(["2022-01-04", "2022-01-06"]))
    assert (data / "no_bars.txt").read_text().split() == ["000020"]
    # 빈 응답은 저장하지 않는다
    assert [p.name for p in (data / "raw" / "price" / "20220106").iterdir()] == ["000010.xml"]


def test_index_has_exactly_krx_days(tmp_path, monkeypatch):
    asked = setup(tmp_path, monkeypatch, {})
    collect_price.collect_index()
    kospi = pd.read_parquet(tmp_path / "data" / "kospi.parquet")
    assert list(kospi.columns) == ["date", "close"] and kospi.close.dtype == float
    assert list(kospi.date) == list(pd.to_datetime(["2022-01-04", "2022-01-05", "2022-01-06"]))
    assert len(asked) == 1 and "year_ks11/2022" in asked[0]  # 네이버는 부르지 않는다


def test_missing_index_day_is_named_and_not_cached(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, {}, index_days=("01-04",))
    with pytest.raises(RuntimeError, match="2022-01-05, 2022-01-06"):
        collect_price.collect_index()
    assert not list((tmp_path / "data" / "raw").rglob("*.csv"))
    assert not (tmp_path / "data" / "kospi.parquet").exists()


def test_naver_failure_does_not_block_krx_bars_and_index(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, {"000010": b"", "000020": b""})
    for day in ("20220104", "20220105", "20220106"):
        krx_day(tmp_path, day, [("000010", "10", "10", "10", "10", "0", "1")])
    with pytest.raises(RuntimeError):
        collect_price.main()
    assert len(pd.read_parquet(tmp_path / "data" / "bars.parquet")) == 3
    assert len(pd.read_parquet(tmp_path / "data" / "kospi.parquet")) == 3


def test_collect_drops_today_and_keys_cache_by_end(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, {"000010": bars("000010"), "000020": EMPTY}, today="2022-01-06")
    collect_price.collect()
    assert list(pd.read_parquet(tmp_path / "data" / "naver_bars.parquet").date) == [pd.Timestamp("2022-01-04")]
    assert (tmp_path / "data" / "raw" / "price" / "20220105" / "000010.xml").exists()


@pytest.mark.parametrize("body", [
    b"", b"<html>blocked</html>",
    xml("000010", f"20220104|{BAR}")[:-30],             # 중간에 끊김
    xml("000010", f"20220104|{BAR}", "20220105|1|2"),   # 깨진 행
    xml("999999", f"20220104|{BAR}"),                   # 다른 종목
])
def test_malformed_response_is_not_cached(tmp_path, monkeypatch, body):
    setup(tmp_path, monkeypatch, {"000010": body, "000020": EMPTY})
    with pytest.raises(RuntimeError):
        collect_price.collect()
    assert not list((tmp_path / "data" / "raw").rglob("*.xml"))


def quotes(*rows, code="000010"):
    """행마다 (종가, 전일 대비, 거래량). 시가·고가·저가는 종가와 같다."""
    days = pd.bdate_range("2022-01-03", periods=len(rows))
    return pd.DataFrame([{"date": d, "code": code, "open": c, "high": c, "low": c, "close": c,
                          "change": change, "volume": v} for d, (c, change, v) in zip(days, rows)])


def test_split_adjusts_past():
    df = adjust(quotes((1000, 0, 100), (210, 10, 700)))
    assert list(df.columns) == ["date", "code", "open", "high", "low", "close", "volume"]
    assert df.close.tolist() == [200, 210] and df.open.tolist() == [200, 210]
    assert df.high.tolist() == [200, 210] and df.low.tolist() == [200, 210]
    assert df.volume.tolist() == [500, 700]


def test_reverse_split():
    df = adjust(quotes((100, 0, 100), (1000, 0, 7)))
    assert df.close.tolist() == [1000, 1000] and df.volume.tolist() == [10, 7]


def test_plain_change_is_not_event():
    df = adjust(quotes((100, 0, 5), (110, 10, 6), (99, -11, 7)))
    assert df.close.tolist() == [100, 110, 99] and df.volume.tolist() == [5, 6, 7]


def test_halted_day_has_nan_ohl():
    raw = quotes((100, 0, 5), (100, 0, 0))
    raw.loc[1, ["open", "high", "low"]] = 0
    df = adjust(raw)
    assert df[["open", "high", "low"]].iloc[1].isna().all()
    assert df.close.iloc[1] == 100 and df.volume.iloc[1] == 0


def test_codes_do_not_mix():
    split = quotes((1000, 0, 100), (210, 10, 700))
    other = quotes((50, 0, 1), (60, 10, 2), code="000020")
    df = adjust(pd.concat([other, split]).sample(frac=1, random_state=1))  # 순서가 섞여도 같다
    assert df[df.code == "000020"].close.tolist() == [50, 60]
    assert df[df.code == "000010"].close.tolist() == [200, 210]


def test_later_split_keeps_ratios():
    rows = [(1000, 0, 1), (210, 10, 1), (231, 21, 1)]
    before = adjust(quotes(*rows)).close
    after = adjust(quotes(*rows, (120, 4.5, 1))).close  # 기준가 115.5 = 231의 절반
    assert after.iloc[0] == pytest.approx(before.iloc[0] / 2)
    assert after.pct_change().iloc[1:3].tolist() == pytest.approx(before.pct_change().iloc[1:].tolist())


def krx_day(tmp_path, day, rows):
    path = tmp_path / "data" / "raw" / "krx" / f"{day}_MDCSTAT01501.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = ("ISU_SRT_CD", "TDD_OPNPRC", "TDD_HGPRC", "TDD_LWPRC", "TDD_CLSPRC", "CMPPREVDD_PRC", "ACC_TRDVOL")
    path.write_text(json.dumps({"OutBlock_1": [dict(zip(keys, r)) for r in rows]}), encoding="utf-8")


def test_build_bars_reads_krx_raw_for_targets(tmp_path, monkeypatch):
    krx_day(tmp_path, "20220103", [("000010", "1,000", "1,000", "1,000", "1,000", "0", "1,100"),
                                  ("000030", "5", "5", "5", "5", "0", "1")])
    krx_day(tmp_path, "20220104", [("000010", "200", "220", "190", "190", "-10", "2,000"),
                                  ("000030", "5", "5", "5", "5", "0", "1")])
    pd.DataFrame([(pd.Timestamp(d), c, m) for d in ("2022-01-03", "2022-01-04")
                  for c, m in (("000010", 200_000_000_000), ("000030", 1))],
                 columns=["date", "code", "marcap"]).to_parquet(tmp_path / "data" / "krx.parquet")
    monkeypatch.setattr(collect_price, "ROOT", tmp_path)
    collect_price.build_bars()
    df = pd.read_parquet(tmp_path / "data" / "bars.parquet")
    assert set(df.code) == {"000010"} and df.close.tolist() == [200, 190] and df.volume.tolist() == [5500, 2000]


def test_compare_records_mismatch(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    days = pd.to_datetime(["2026-09-09", "2026-09-10", "2026-09-11", "2026-09-14"])

    def frame(code, closes, volumes=(1, 1, 1, 1)):
        return pd.DataFrame({"date": days, "code": code, "close": closes, "volume": volumes})

    # 000010은 09-09만 다르고(09-10은 거래 없음, 09-14는 대조 밖), 000020은 배율만 다르다
    pd.concat([frame("000010", [100, 100, 100, 100], (1, 0, 1, 1)),
               frame("000020", [10, 11, 12, 13])]).to_parquet(data / "bars.parquet")
    pd.concat([frame("000010", [103, 150, 100, 150]),
               frame("000020", [20, 22, 24, 99])]).to_parquet(data / "naver_bars.parquet")
    pd.DataFrame({"date": days[:2], "code": "000010", "name": ["옛이름", "가"]}).to_parquet(data / "krx.parquet")
    events = pd.DataFrame({"date": [days[1]], "code": ["000010"], "ratio": [0.5]})
    monkeypatch.setattr(collect_price, "ROOT", tmp_path)
    collect_price.compare(events)
    out = pd.read_csv(data / "price_mismatch.csv", dtype={"code": str})
    assert out.to_dict("records") == [{"code": "000010", "name": "가", "first": "2026-09-09",
                                       "last": "2026-09-09", "rows": 1, "events": "2026-09-10:0.5"}]


def test_build_bars_rejects_code_that_returns_after_gap(tmp_path, monkeypatch):
    row = ("10", "10", "10", "10", "0", "1")
    krx_day(tmp_path, "20220103", [("000010", *row), ("000030", *row)])
    krx_day(tmp_path, "20220104", [("000030", *row)])
    krx_day(tmp_path, "20220105", [("000010", *row), ("000030", *row)])
    pd.DataFrame([(pd.Timestamp(d), c, 200_000_000_000) for d in ("2022-01-03", "2022-01-04", "2022-01-05")
                  for c in ("000010", "000030") if (d, c) != ("2022-01-04", "000010")],
                 columns=["date", "code", "marcap"]).to_parquet(tmp_path / "data" / "krx.parquet")
    monkeypatch.setattr(collect_price, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="000010 2022-01-05"):
        collect_price.build_bars()
    assert not (tmp_path / "data" / "bars.parquet").exists()
