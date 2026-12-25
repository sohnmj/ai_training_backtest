import numpy as np
import pandas as pd
import pytest

from bt.signals import atr, signals, stop_line
from conftest import make_panel

PRICES = ("open", "high", "low", "close")


def put(panel, table, rows, value):
    getattr(panel, table).iloc[rows, 0] = value


def add(panel, table, rows, value):
    getattr(panel, table).iloc[rows, 0] += value


def last(panel):
    on20, on60 = signals(panel)
    return on20.iloc[-1, 0], on60.iloc[-1, 0]


def panel20():
    """10,000원에 머물다 마지막 날 거래량과 함께 오른다. 전일 종가는 전일 20일선과 같다."""
    p = make_panel()
    put(p, "close", -1, 10_100)
    put(p, "volume", -1, 1_300_000)
    p.kospi.iloc[-1] = 2_600
    return p


def panel60():
    """하루 2원씩 오르다 3거래일 전에 60일선을 건드린다. 마지막 날 종가 − 60일선 = 59원."""
    p = make_panel()
    close = 10_000 + 2.0 * np.arange(300)
    for name, gap in (("open", -1), ("high", 10), ("low", -10), ("close", 0)):
        getattr(p, name)["A0"] = close + gap
    add(p, "low", -4, -290)
    add(p, "high", -1, 1_000)
    p.kospi.iloc[-1] = 2_600
    return p


def test_each_signal_turns_on_alone():
    assert last(panel20()) == (True, False)
    assert last(panel60()) == (False, True)


@pytest.mark.parametrize("changes", [
    [("volume", -1, -100_000)],  # 정확히 1.2배
    [("close", -2, 1)],                                                              # 전일 종가 > 전일 20일선
    [("close", slice(-60, -21), -1_000), ("close", -1, -100)],                       # 종가 = 20일선
    [("close", slice(-60, -20), 1_000), ("close", slice(-120, -60), -1_000)],        # 60일선 아래
    [("close", slice(-120, -60), 1_000), ("close", slice(-224, -120), -1_000)],      # 120일선 아래
    [("close", slice(-224, -120), 1_000)],                                           # 224일선 아래
])
def test_signal20_needs_every_condition(changes):
    p = panel20()
    for change in changes:
        add(p, *change)
    assert not last(p)[0]


@pytest.mark.parametrize("changes", [
    [("close", slice(-20, -8), -200)],                                # 20일선 < 60일선
    [("close", slice(-120, -70), 200)],                               # 60일선 < 120일선
    [("close", slice(-70, -60), 200)],                                # 60일선이 10일 전보다 낮음
    [("close", slice(-224, -120), 1_000)],                            # 224일선 아래
    [("close", -4, -300)],                                            # 직전 5일 중 하루 120일선 아래
    [("low", -4, 290)],                                               # 접촉 없음
    [("low", -4, 290), ("low", -1, -290)],                            # 접촉일이 T일뿐
    [("low", -4, 290), ("low", -7, -290)],                            # 접촉일이 6거래일 전
    [("high", -4, -210)],                                             # 고가가 60일선 아래
    [("close", -2, -105), ("close", -1, -100), ("open", -1, -101)],   # 종가 < 60일선
    [("open", -1, 1)],                                                # 종가 = 시가
    [("close", -2, 2)],                                               # 종가 = 전일 종가
    [("high", -1, -1_000), ("low", -4, 230)],                         # 이격 > 1.5 ATR
    [("volume", -1, -100_001)],
    [("turnover", -1, -1.01e9)],
])
def test_signal60_needs_every_condition(changes):
    p = panel60()
    for change in changes:
        add(p, *change)
    assert not last(p)[1]


@pytest.mark.parametrize("make, which", [(panel20, 0), (panel60, 1)])
def test_kospi_must_be_above_its_average(make, which):
    p = make()
    p.kospi.iloc[-1] = 2_500  # 정확히 60일선
    assert not last(p)[which]
    p.kospi.iloc[-1] = 2_500.1
    assert last(p)[which]


# 배율을 바꾸면 소수 오차의 방향이 달라진다
@pytest.mark.parametrize("scale", [1, 0.1, 0.7, 1 / 3, 1.1, 7.3, 1234.567])
def test_exact_boundaries(scale):
    p = panel60()
    put(p, "low", -4, p.close.iloc[-4, 0] - 59)      # 60일선에 정확히 닿음
    need = 59 / 1.5 * 14 - (12 * 20 + 69)            # ATR×1.5가 정확히 59원이 되는 T일 진폭
    put(p, "high", -1, p.low.iloc[-1, 0] + need)
    put(p, "volume", -1, 900_000)
    put(p, "turnover", -1, 9e9)
    for name in (*PRICES, "volume", "turnover"):
        setattr(p, name, getattr(p, name) * scale)
    assert last(p)[1]
    put(p, "high", -1, p.high.iloc[-1, 0] - 0.01 * scale)
    assert not last(p)[1]

    p = panel20()
    for name in (*PRICES, "volume"):
        setattr(p, name, getattr(p, name) * scale)
    assert last(p)[0]                                # 전일 종가 = 전일 20일선
    put(p, "volume", -1, 1_200_000 * scale)
    assert not last(p)[0]
    put(p, "volume", -1, 1_200_001 * scale)
    assert last(p)[0]


@pytest.mark.parametrize("table, row, which", [
    ("close", -224, 0), ("volume", -21, 0), ("close", -224, 1), ("low", -14, 1), ("turnover", -21, 1), ("open", -1, 1)])
def test_missing_value_gives_no_signal(table, row, which):
    p = panel60() if which else panel20()
    put(p, table, row, np.nan)
    assert not last(p)[which]


@pytest.mark.parametrize("make, which", [(panel20, 0), (panel60, 1)])
def test_halted_day(make, which):
    """거래량 0인 날의 종가는 이동평균에 들어가지만, 거래량·진폭 비교에는 쓰지 않는다."""
    p = make()
    put(p, "volume", -22, 0)
    assert last(p)[which]
    put(p, "volume", -21, 0)
    assert not last(p)[which]


def test_atr_is_simple_average():
    p = make_panel(days=16)
    p.high += 100
    p.low -= 50
    put(p, "close", -2, 10_500)   # 마지막 날 |저가 − 전일 종가| = 550
    a = atr(p)["A0"]
    assert a.iloc[:14].isna().all()  # 첫날은 전일 종가가 없다
    assert a.iloc[14] == pytest.approx(150)
    assert a.iloc[15] == pytest.approx((13 * 150 + 550) / 14)


def test_stop_line():
    p = make_panel(days=30)
    p.high += 100
    p.low -= 100
    put(p, "low", -5, 9_500)
    put(p, "low", -6, 9_000)
    value = (12 * 200 + 600 + 1_100) / 14
    assert stop_line(p).iloc[-1, 0] == pytest.approx(9_500 - value / 2)
    put(p, "volume", -14, 0)
    assert np.isnan(stop_line(p).iloc[-1, 0])
    assert stop_line(p).iloc[-1, 1] == pytest.approx(9_800)


def test_future_data_changes_nothing():
    rng = np.random.default_rng(0)
    p = make_panel(days=700, codes=[f"C{i}" for i in range(40)])
    close = 10_000 * np.exp(np.cumsum(rng.normal(0.0007, 0.015, p.close.shape), axis=0))
    p.close[:] = close
    p.open[:] = close * (1 + rng.normal(0, 0.007, close.shape))
    p.high[:] = np.maximum(p.open, close) * 1.01
    p.low[:] = np.minimum(p.open, close) * 0.99
    p.volume[:] = 1e6 * np.exp(rng.normal(0, 0.4, close.shape))
    p.turnover[:] = p.volume * close
    p.kospi[:] = 2_500 * np.exp(np.cumsum(rng.normal(0.001, 0.005, len(close))))
    day = p.close.index[600]
    whole = [*signals(p), stop_line(p), atr(p)]
    changed = p.cut(p.close.index[-1])
    for name in (*PRICES, "volume", "turnover", "kospi"):
        getattr(changed, name).iloc[601:] *= 3
    for other in (p.cut(day), changed):
        for a, b in zip(whole, [*signals(other), stop_line(other), atr(other)]):
            pd.testing.assert_frame_equal(a.loc[:day], b.loc[:day])
    assert all(x.loc[:day].to_numpy().sum() > 10 for x in whole[:2])
