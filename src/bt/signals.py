"""20일선·60일선 눌림 신호와 최초 손절선. T일까지의 값만 쓰고, 계산 구간에 결측이 있으면 신호가 없다.

거래량이 0인 날의 종가는 거래소가 준 값 그대로 이동평균에 넣는다. 시가·고가·저가·거래량·거래대금은 결측으로 본다.
"""
import numpy as np
import pandas as pd

from bt.config import load_rules

TOLERANCE = 1e-9  # 소수 오차로 경계값 판정이 뒤집히지 않게 하는 상대 오차


def above(a, b):
    return a > b * (1 + TOLERANCE)


def at_least(a, b):
    return a >= b * (1 - TOLERANCE)


def traded(panel, name) -> pd.DataFrame:
    return getattr(panel, name).where(panel.volume > 0)


def atr(panel, n=14) -> pd.DataFrame:
    high, low, before = traded(panel, "high"), traded(panel, "low"), panel.close.shift()
    return np.maximum(high - low, np.maximum((high - before).abs(), (low - before).abs())).rolling(n).mean()


def stop_line(panel) -> pd.DataFrame:
    return traded(panel, "low").rolling(5).min() - 0.5 * atr(panel)


def bull(panel) -> pd.Series:
    """상승장: 코스피 종가가 60일선보다 높다."""
    return above(panel.kospi, panel.kospi.rolling(60).mean())


def strong_trend(panel) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(강한 추세, 120일선과 224일선이 모두 20거래일 전보다 높음)."""
    ma60, ma120, ma224 = (panel.close.rolling(n).mean() for n in load_rules()["ma_days"][1:])
    rising = above(ma120, ma120.shift(20)) & above(ma224, ma224.shift(20))
    return above(panel.close, ma60) & above(ma60, ma120) & above(ma120, ma224) & rising, rising


def strong_sectors(panel) -> pd.DataFrame:
    """그날 업종의 60거래일 수익률 중앙값이 코스피보다 높은지. 계산할 수 있는 종목이 3개 미만이면 거짓이다."""
    ret = (panel.close / panel.close.shift(60) - 1).where(panel.raw_close.notna())
    kospi = panel.kospi / panel.kospi.shift(60) - 1
    out = {}
    for day in ret.index:
        groups = ret.loc[day].groupby(panel.sector.loc[day])
        out[day] = (groups.transform("count") >= 3) & (groups.transform("median") > kospi[day] + TOLERANCE)
    return pd.DataFrame.from_dict(out, orient="index")


def signals(panel) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(20일선 눌림, 60일선 눌림) 날짜×종목 참·거짓. 거래 자격은 보지 않는다."""
    close, volume, turnover = panel.close, traded(panel, "volume"), traded(panel, "turnover")
    ma20, ma60, ma120, ma224 = (close.rolling(n).mean() for n in load_rules()["ma_days"])
    market = bull(panel).to_numpy()[:, None]
    common = above(close, ma60) & above(close, ma120) & above(close, ma224) & market

    on20 = (common & at_least(ma20, close).shift(fill_value=False) & above(close, ma20)
            & above(volume, 1.2 * volume.shift().rolling(20).mean()))

    held = at_least(close, ma120).shift().rolling(5).sum() == 5
    touch = at_least(ma60, traded(panel, "low")) & at_least(traded(panel, "high"), ma60)
    on60 = (common & above(ma20, ma60) & above(ma60, ma120) & above(ma60, ma60.shift(10))
            & held & (touch.shift().rolling(5).sum() > 0)
            & above(close, traded(panel, "open")) & above(close, close.shift())
            & at_least(ma60 + 1.5 * atr(panel), close)
            & at_least(volume, 0.9 * volume.shift().rolling(20).median())
            & at_least(turnover, 0.9 * turnover.shift().rolling(20).median()))
    return on20, on60
