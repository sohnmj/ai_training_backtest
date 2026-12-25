import warnings

import numpy as np
import pandas as pd
import pytest
from conftest import make_fin, make_panel

from bt.finance import FINANCE
from bt.scoring import SHARE, area_scores, indicators, points, rank_points, total

CODES = ("A0", "B0", "C0", "D0")


@pytest.fixture(autouse=True)
def no_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        yield


def moving(days=130, codes=CODES):
    """종목과 지수가 날마다 다르게 움직이는 표와, 종목마다 다른 재무 지표."""
    panel, rng = make_panel(days, codes), np.random.default_rng(7)
    shape = panel.close.shape
    panel.close[:] = 10_000 * np.exp(rng.normal(0, 0.02, shape).cumsum(axis=0))
    panel.volume[:] = rng.uniform(1e5, 1e6, shape)
    panel.turnover[:] = rng.uniform(1e10, 1e11, shape)
    panel.kospi[:] = 2_500 * np.exp(rng.normal(0, 0.01, days).cumsum())
    fin = make_fin(panel)
    columns = [*FINANCE[:-1], "net_income"]
    fin[columns] = rng.uniform(0.1, 1, (len(fin), len(columns)))
    return panel, fin


def everyone(panel):
    return panel.close.notna()


def table(**columns):
    """모든 지표가 갖춰진 두 종목 이상의 지표 표. 적지 않은 지표는 모두 같은 값이다."""
    n = len(next(iter(columns.values())))
    return pd.DataFrame({k: columns.get(k, [1.0] * n) for share in SHARE.values() for k in share})


def test_rank_points():
    assert rank_points(pd.Series([1, 2, 2, 4])).tolist() == [0, 0.5, 0.5, 1]


@pytest.mark.parametrize("name", ["debt_ratio", "downside_vol", "max_drawdown", "abs_beta"])
def test_lower_is_better(name):
    assert points(table(**{name: [1.0, 2.0, 3.0]}))[name].tolist() == [1, 0.5, 0]


@pytest.mark.parametrize("name", ["roa", "op_margin", "rev_growth", "margin_change", "interest_cover", "cash_flow", "earnings_yield",
                                  "ma_gap", "mid_slope", "rel_strength", "vol_ratio", "liquidity"])
def test_higher_is_better(name):
    assert points(table(**{name: [1.0, 2.0, 3.0]}))[name].tolist() == [0, 0.5, 1]


def test_single_stock_has_no_score():
    assert rank_points(pd.Series([3.0])).isna().all()
    panel, fin = moving()
    fin.loc[fin.code != "A0", "roa"] = np.nan  # 적격은 넷이지만 비교 대상은 하나다
    assert area_scores(panel, fin, everyone(panel)).empty


def test_negative_income_gets_zero_yield():
    # 0점인 종목도 비교 대상 수에는 남는다
    assert points(table(earnings_yield=[-0.2, -0.1, 0.0, 0.1, 0.2]))["earnings_yield"].tolist() == [0, 0, 0, 0.75, 1]


def test_no_interest_gets_full_points():
    cover = [np.inf, np.inf, 5.0, 3.0, -np.inf, -np.inf]
    assert points(table(interest_cover=cover))["interest_cover"].tolist() == [1, 1, 0.6, 0.4, 0, 0]


def spoil_finance(panel, fin):
    fin.loc[fin.code == "D0", "cash_flow"] = np.nan


def spoil_income(panel, fin):
    fin.loc[fin.code == "D0", "net_income"] = np.nan


def spoil_price(panel, fin):
    panel.close.iloc[5, 3] = np.nan


def spoil_volume(panel, fin):
    panel.volume.iloc[115, 3] = np.nan


def spoil_turnover(panel, fin):
    panel.turnover.iloc[115, 3] = np.nan


@pytest.mark.parametrize("spoil", [spoil_finance, spoil_income, spoil_price, spoil_volume, spoil_turnover])
def test_missing_indicator_leaves_population(spoil):
    panel, fin = moving(122)
    without = everyone(panel)
    without["D0"] = False
    assert set(area_scores(panel, fin, everyone(panel)).code) == set(CODES)
    expected = area_scores(panel, fin, without)
    spoil(panel, fin)
    got = area_scores(panel, fin, everyone(panel))
    assert set(got.code) == {"A0", "B0", "C0"}
    pd.testing.assert_frame_equal(got, expected)


def test_market_indicators_follow_formula():
    panel, fin = moving()
    got = indicators(panel, fin, 125, np.array([0, 2])).loc["C0"]
    c, v, k = panel.close["C0"].iloc[:126], panel.volume["C0"].iloc[:126], panel.kospi.iloc[:126]
    r, m = c.pct_change().iloc[-120:], k.pct_change().iloc[-120:]
    assert got.ma_gap == pytest.approx(c.iloc[-20:].mean() / c.iloc[-60:].mean() - 1)
    assert got.mid_slope == pytest.approx(c.iloc[-60:].mean() / c.iloc[-80:-20].mean() - 1)
    assert got.rel_strength == pytest.approx(c.iloc[-1] / c.iloc[-61] - k.iloc[-1] / k.iloc[-61])
    assert got.vol_ratio == pytest.approx(v.iloc[-1] / v.iloc[-21:-1].mean())
    assert got.downside_vol == pytest.approx(sum(min(x, 0) ** 2 for x in r.iloc[-60:]) ** 0.5 / 60 ** 0.5)
    last = c.iloc[-120:].tolist()
    assert got.max_drawdown == pytest.approx(max(1 - low / high for i, high in enumerate(last) for low in last[i:]))
    assert got.abs_beta == pytest.approx(abs(r.cov(m) / m.var()))
    assert got.liquidity == pytest.approx(panel.turnover["C0"].iloc[106:126].mean())


def test_earnings_yield_uses_marcap_of_the_day():
    panel, fin = moving()
    fin["net_income"] = 5e10
    panel.marcap.iloc[125, 0] = 2e12
    assert indicators(panel, fin, 125, np.array([0, 1])).earnings_yield.tolist() == [0.025, 0.05]


def test_flat_prices():
    panel, fin = moving()
    panel.close["A0"] = 10_000.0
    flat = indicators(panel, fin, 125, np.arange(4)).loc["A0"]
    assert (flat.downside_vol, flat.max_drawdown, flat.abs_beta) == (0, 0, 0)
    panel.kospi[:] = 2_500.0  # 시장 분산이 0이면 베타를 정할 수 없다
    assert indicators(panel, fin, 125, np.arange(4)).abs_beta.isna().all()
    assert area_scores(panel, fin, everyone(panel)).empty


def test_no_volume_before_today_is_missing():
    panel, fin = moving()
    panel.volume.iloc[105:125, 0] = 0.0
    assert indicators(panel, fin, 125, np.arange(4)).vol_ratio.isna().tolist() == [True, False, False, False]


def test_area_scores_combine_points_by_share():
    panel, fin = moving(122)
    got = area_scores(panel, fin, everyone(panel))
    assert got.columns.tolist() == ["date", "code", "finance", "trend", "risk"]
    assert got.date.unique().tolist() == panel.close.index[120:].tolist()  # 베타에 일봉 121개가 필요하다
    p = points(indicators(panel, fin, 121, np.arange(4)))
    last = got[got.date == panel.close.index[121]].set_index("code")
    assert last.finance.tolist() == pytest.approx(p[FINANCE].mean(axis=1).tolist())
    assert last.trend.tolist() == pytest.approx(((2 * p.ma_gap + p.mid_slope + 2 * p.rel_strength + p.vol_ratio) / 6).tolist())
    assert last.risk.tolist() == pytest.approx(((2 * p.downside_vol + 2 * p.max_drawdown + p.abs_beta + p.liquidity) / 6).tolist())


def test_only_eligible_stocks_are_ranked():
    panel, fin = moving(123)
    ok = everyone(panel)
    ok.iloc[120, 0] = False
    ok.iloc[121, 1:] = False  # 적격이 하나뿐인 날
    got = area_scores(panel, fin, ok)
    assert got.groupby("date").code.apply(list).tolist() == [["B0", "C0", "D0"], list(CODES)]


def test_future_does_not_change_scores():
    panel, fin = moving(220)
    day = panel.close.index[170]
    before = area_scores(panel, fin, everyone(panel))
    rng = np.random.default_rng(1)
    for name in ("open", "high", "low", "close", "volume", "raw_close", "turnover", "marcap"):
        frame = getattr(panel, name)
        frame.iloc[171:] *= rng.uniform(0.5, 2, frame.iloc[171:].shape)
    panel.kospi.iloc[171:] *= rng.uniform(0.5, 2, len(panel.kospi) - 171)
    later = fin.usable_after >= day  # 그날 공개된 자료는 다음 거래일부터 쓴다
    fin.loc[later, [*FINANCE[:-1], "net_income"]] = rng.uniform(-1, 1, (later.sum(), 8))
    after = area_scores(panel, fin, everyone(panel))
    pd.testing.assert_frame_equal(before[before.date <= day], after[after.date <= day])
    assert not before[before.date > day].equals(after[after.date > day])


def test_total():
    areas = pd.DataFrame({"finance": [0.5, 1 / 3], "trend": [1.0, 0.0], "risk": [0.0, 0.0]})
    assert total(areas, (40, 30, 30)).tolist() == pytest.approx([50, 40 / 3], abs=1e-12)


def test_no_finance_yet():
    panel, fin = moving(122)
    assert area_scores(panel, fin.iloc[:0], everyone(panel)).empty
