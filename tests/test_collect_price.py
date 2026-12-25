import pandas as pd
import pytest

from bt import collect_price, fetch
from bt.collect_price import parse_bars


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


def setup(tmp_path, monkeypatch, bodies, today="2022-01-07"):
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
            return f"\ufeffDate,Close,UpDown\n{year}-01-04,2989.24,1\n{year}-01-07,2954.89,2\n".encode()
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
    df = pd.read_parquet(data / "bars.parquet")
    assert set(df.code) == {"000010"} and not any("000030" in u for u in asked)
    assert list(df.date) == list(pd.to_datetime(["2022-01-04", "2022-01-06"]))
    assert (data / "no_bars.txt").read_text().split() == ["000020"]
    # 빈 응답은 저장하지 않는다
    assert [p.name for p in (data / "raw" / "price" / "20220106").iterdir()] == ["000010.xml"]
    kospi = pd.read_parquet(data / "kospi.parquet")
    assert list(kospi.columns) == ["date", "close"] and kospi.close.dtype == float
    assert kospi.date.iloc[0] == pd.Timestamp("2020-01-04")
    assert kospi.date.iloc[-1] == pd.Timestamp("2022-01-04")  # 01-07은 잘린다


def test_collect_drops_today_and_keys_cache_by_end(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, {"000010": bars("000010"), "000020": EMPTY}, today="2022-01-06")
    collect_price.collect()
    assert list(pd.read_parquet(tmp_path / "data" / "bars.parquet").date) == [pd.Timestamp("2022-01-04")]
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
