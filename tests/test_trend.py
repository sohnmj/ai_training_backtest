"""추세추종 규칙: 강한 추세의 매수 금액과 매도, 시가 갭, 상황별 손절."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel
from test_ledger import COST, RULES, day, go, make_market, put, random_market, reasons

from bt import experiment
from bt.config import BASELINE, PREVIOUS, TREND
from bt.experiment import pick_x, run_params
from bt.ledger import NAV, ORDERS, SKIPS, TRADES, Market, Result
from bt.signals import strong_sectors
from bt.trend_test import exact, gap_over, judge, outcome, without_top

A, B, C, D = TREND.values()
S = 260  # 224일선의 20거래일 전 값까지 있는 판단일
FREE = {**RULES, "corr_limit": 2}  # 함께 움직이는 가짜 종목도 사게 한다


def rising(codes=("A0", "B0"), days=300):
    """날마다 10원씩 오른다. 판단일 종가 12,600, 60일선 12,305, 120일선 12,005, 224일선 11,485원."""
    panel = make_panel(days, codes)
    close = 10_000.0 + 10 * np.arange(days)
    for name in ("open", "high", "low", "close", "raw_close"):
        getattr(panel, name)[:] = np.tile(close[:, None], len(codes))
    panel.turnover[:] = 1e12
    return panel


def buy(panel, params, stop=0.95, last=S + 12, first=S, rules=RULES, signal=((S, "A0", "20"),)):
    return go(make_market(panel, signal, stop=stop), first, last, params, rules)


def closes(panel, values):
    for i, value in values.items():
        put(panel, S + i, close=value)


def test_settings():
    assert PREVIOUS == replace(BASELINE, far_stop=True, limit_up=True, ma60_twice=True)
    assert A == replace(PREVIOUS, limit_up=False, account_risk=0.06, trend=True)
    assert [(p.trend_days, p.regime) for p in TREND.values()] == [(0, False), (2, False), (3, False), (5, False)]
    assert all(replace(p, trend_days=0) == A for p in TREND.values())


# 강한 추세


@pytest.mark.parametrize("first, last, close, strong", [
    (0, 0, 0, True),
    (S, S + 1, 12_300, False),     # 종가 < 60일선
    (141, 201, 13_500, False),     # 60일선 < 120일선
    (50, 100, 14_000, False),      # 120일선 < 224일선
    (121, 141, 13_000, False),     # 120일선이 20거래일 전보다 낮다
    (17, 37, 50_000, False),       # 224일선이 20거래일 전보다 낮다
    (100, 101, np.nan, False),     # 224일선을 계산할 수 없다
])
def test_strong_definition(first, last, close, strong):
    panel = rising()
    put(panel, slice(first, last), close=close)
    assert buy(panel, A).sizes.strong.tolist() == [strong]


def test_strong_needs_244_closes():
    panel = rising()
    for i, strong in ((242, False), (243, True)):
        assert buy(panel, A, first=i, last=i + 1, signal=[(i, "A0", "20")]).sizes.strong.tolist() == [strong]


def test_strong_name_is_sized_by_ma60():
    result = buy(rising(), A)
    assert result.orders.shares.tolist() == [1_587]  # 종목 한도 20,000,000 / 12,600. 거래당 위험은 보지 않는다
    assert result.sizes.limit.tolist() == ["name"] and result.violations == 0
    assert result.nav.planned_risk.iloc[1] == pytest.approx(1_587 * 295)  # 손절선이 아니라 그날 60일선까지
    result = buy(rising(), replace(A, account_risk=0.002))
    assert (result.orders.shares.tolist(), result.sizes.limit.tolist()) == ([677], ["account"])  # 200,000 / 295


def test_other_names_keep_trade_risk():
    panel = make_panel()
    panel.turnover[:] = 1e12
    result = go(make_market(panel, [(100, "A0", "20")]), params=A)
    assert (result.orders.shares.tolist(), result.sizes.limit.tolist()) == ([1_500], ["trade"])  # 750,000 / 500
    assert result.nav.planned_risk.iloc[1] == pytest.approx(750_000)


def test_sector_limit_is_40():
    codes = ("A0", "B0", "C0")
    result = buy(rising(codes), A, rules=FREE, signal=[(S, c, "20") for c in codes])
    assert result.sizes.limit.tolist()[:2] == ["name", "name"]
    amount = result.orders.units * result.orders.limit
    assert amount.sum() <= 40_000_000 and (len(amount) == 2 or amount.iloc[2] < 30_000)


def add_panel():
    panel = rising()
    panel.turnover[:] = 1e10  # 한 번에 500만 원까지
    return panel


def test_strong_add_ignores_lower_stop_but_not_loss():
    panel, signal = add_panel(), [(S, "A0", "20"), (S + 8, "A0", "20")]
    stop = panel.close * 0.95
    stop.iloc[S + 8] = 11_000
    result = buy(panel, A, stop, signal=signal)
    assert result.orders["add"].tolist() == [False, True] and result.violations == 0
    closes(panel, {8: 12_590})
    assert reasons(buy(panel, A, stop, signal=signal)) == {"A0": "loss"}


def test_lower_stop_replaces_old_stop_in_a():
    panel, signal = add_panel(), [(S, "A0", "20"), (S + 8, "A0", "20")]
    stop = panel.close * 0.99
    stop.iloc[S + 8] = 11_000
    closes(panel, {10: 12_400})  # 처음 손절선 12,474원 아래, 새 손절선 위
    assert buy(panel, A, stop).trades.reason.tolist() == ["stop"]
    assert buy(panel, A, stop, signal=signal).trades.exit_date.isna().all()


def test_add_follows_first_classification():
    result = buy(add_panel(), A, first=230, signal=[(230, "A0", "20"), (S, "A0", "20")])
    assert result.orders["add"].tolist() == [False, True]
    assert result.sizes.strong.tolist() == [False, False]


# 시가 갭


def test_gap_is_filled_at_open():
    panel = rising()
    put(panel, S + 1, open=13_860)
    order = buy(panel, A).orders.iloc[0]
    assert (order.status, order.price, order.shares, order["limit"]) == ("filled", 13_860, 1_587, 12_600)
    assert buy(panel, PREVIOUS).orders.status.tolist() == ["gap"]


@pytest.mark.parametrize("ratio, status", [(1.294, "filled"), (1.295, "limit_up"), (1.30, "limit_up")])
def test_limit_up_open_is_not_filled(ratio, status):
    panel = rising()
    put(panel, S + 1, open=12_600 * ratio)
    result = buy(panel, A)
    assert result.orders.status.tolist() == [status]
    assert result.trades.empty == (status == "limit_up")


CODES = ("A0", "B0", "C0", "D0", "E0", "F0")


def sectors_apart():
    panel = rising(CODES)
    panel.sector[:] = np.tile(np.array(CODES, dtype=object), (300, 1))
    return panel


def test_gap_reduces_to_affordable_shares():
    panel = sectors_apart()
    panel.open.iloc[S + 1] = 12_600 * 1.29
    result = buy(panel, A, rules=FREE, last=S + 1, signal=[(S, c, "20") for c in CODES[:5]])
    assert result.orders.status.tolist() == ["filled"] * 4 + ["cash"]
    assert result.sizes.shares.tolist()[:4] == [1_587] * 4
    paid = 12_600 * 1.29 * (1 + COST)
    left = 1e8 - 3 * 1_587 * paid
    assert result.orders.shares.iloc[3] == int(left / paid) < 1_587
    assert 0 <= result.nav.cash.iloc[-1] < paid
    assert result.violations == 0


def test_gap_does_not_use_same_day_sale():
    panel = sectors_apart()
    panel.turnover["E0"] = 2e10  # E0는 1,000만 원까지
    put(panel, S + 3, "A0", close=11_000)  # 다음 날 시가에 판다
    put(panel, S + 4, "F0", open=14_000)
    signal = [(S, c, "20") for c in CODES[:5]] + [(S + 3, "F0", "20")]
    result = buy(panel, A, rules=FREE, last=S + 5, signal=signal)
    assert result.trades.exit_date.iloc[0] == day(panel, S + 4)
    before = result.nav.cash.iloc[3]
    assert result.orders.shares.iloc[-1] == int(before / (14_000 * (1 + COST))) < result.sizes.shares.iloc[-1]


# 강한 추세의 매도


@pytest.mark.parametrize("params, exit_day, reason", [(A, 4, "stop"), (B, 5, "ma60"), (C, 6, "ma60"), (D, 8, "ma60")])
def test_ma60_exit_days(params, exit_day, reason):
    panel = rising()
    closes(panel, dict.fromkeys(range(3, 13), 12_000))  # 손절선 12,474원과 20일선, 60일선 아래
    trade = buy(panel, params, stop=0.99).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, S + exit_day), reason)


@pytest.mark.parametrize("params, exit_day", [(B, 5), (C, 9), (D, 11)])
def test_ma60_count_resets(params, exit_day):
    panel = rising()
    closes(panel, dict.fromkeys((3, 4, 6, 7, 8, 9, 10, 11), 12_000))
    trade = buy(panel, params).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, S + exit_day), "ma60")


@pytest.mark.parametrize("params", [C, D])
def test_two_days_when_long_average_is_not_rising(params):
    panel = rising()
    put(panel, slice(37, 41), close=30_000)  # S+4일에 224일선이 20거래일 전보다 낮아진다. S일에는 강한 추세다
    closes(panel, dict.fromkeys(range(3, 13), 12_000))
    result = buy(panel, params)
    assert result.sizes.strong.tolist() == [True]
    assert result.trades.exit_date.iloc[0] == day(panel, S + 5)


def test_ma20_rule_only_in_a():
    panel = rising()
    closes(panel, dict.fromkeys(range(3, 9), 12_430))  # 60일선 위, 20일선 아래
    assert buy(panel, A, last=S + 8).trades.reason.tolist() == ["ma20"]
    assert buy(panel, B, last=S + 8).trades.exit_date.isna().all()


def test_open_below_stop_only_in_a():
    panel = rising()
    put(panel, S + 1, open=11_900)
    assert buy(panel, A).trades.reason.tolist() == ["open_below_stop"]
    assert buy(panel, B).trades.exit_date.isna().all()


def test_other_names_keep_stop_and_two_days():
    panel = make_panel()
    put(panel, slice(103, None), close=9_900)
    for stop, exit_day, reason in ((0.95, 105, "ma60+ma20"), (0.995, 104, "stop")):
        trade = go(make_market(panel, [(100, "A0", "20")], stop=stop), params=replace(D, regime=True)).trades.iloc[0]
        assert (trade.exit_date, trade.reason) == (day(panel, exit_day), reason)


# 상황별 손절

E = replace(B, regime=True)
MARKETS = {"상승장 강함": 0.0001, "상승장 약함": 0.002, "하락장": -0.001}  # 코스피 하루 등락률. 업종의 60일 수익률은 5%


def regime_panel(market, codes=("A0", "B0", "C0")):
    panel = rising(codes)
    panel.high[:], panel.low[:] = panel.close + 50, panel.close - 50
    panel.kospi[:] = 2_500 * (1 + MARKETS[market]) ** np.arange(len(panel.kospi))
    return panel


@pytest.mark.parametrize("market, sold", [("상승장 강함", False), ("상승장 약함", True), ("하락장", True)])
def test_regime_ma20(market, sold):
    panel = regime_panel(market)
    closes(panel, dict.fromkeys(range(3, 9), 12_430))
    trade = buy(panel, E, last=S + 8).trades.iloc[0]
    assert (trade.reason == "ma20" and trade.exit_date == day(panel, S + 5)) if sold else pd.isna(trade.exit_date)


@pytest.mark.parametrize("market, sold", [("상승장 강함", False), ("상승장 약함", False), ("하락장", True)])
def test_regime_trailing_stop(market, sold):
    panel = regime_panel(market)
    # 최고 종가 12,620원. 하루 400원 내리면 ATR은 약 125원이고, 60일선 아래는 하루뿐이다
    put(panel, S + 3, close=12_220, low=12_170, high=12_270)
    trade = buy(panel, E, last=S + 8).trades.iloc[0]
    assert (trade.reason == "trail" and trade.exit_date == day(panel, S + 4)) if sold else pd.isna(trade.exit_date)


def test_trailing_stop_needs_atr():
    panel = regime_panel("하락장")
    put(panel, S + 3, close=12_220, low=12_170, high=12_270)
    put(panel, S + 2, volume=0)
    assert buy(panel, E, last=S + 8).trades.exit_date.isna().all()


def test_two_name_sector_is_weak():
    panel = regime_panel("상승장 강함", ("A0", "B0"))
    closes(panel, dict.fromkeys(range(3, 9), 12_430))
    assert buy(panel, E, last=S + 8).trades.reason.tolist() == ["ma20"]


def test_regime_keeps_wait_for_reclaim():
    panel = regime_panel("하락장")
    closes(panel, dict.fromkeys(range(1, 7), 12_480))  # 20일선을 회복한 적이 없는 60일선 눌림 매수
    assert buy(panel, E, last=S + 6, signal=[(S, "A0", "60")]).trades.exit_date.isna().all()
    assert buy(panel, E, last=S + 6).trades.reason.tolist() == ["ma20"]


def test_strong_sector_is_median_against_kospi():
    panel = make_panel(70, ("A0", "B0", "C0", "D0"))
    put(panel, 69, "B0", close=11_000)
    put(panel, 69, "C0", close=13_000)
    assert strong_sectors(panel).iloc[69].all()  # 0, 0, 10, 30%의 중앙값 5%
    panel.kospi.iloc[69] = 2_500 * 1.05
    assert not strong_sectors(panel).iloc[69].any()  # 같으면 약함이다
    panel.kospi.iloc[69] = 2_500 * 1.04
    assert strong_sectors(panel).iloc[69].all()
    put(panel, 9, "D0", close=np.nan)  # 수익률을 계산할 수 없는 종목은 뺀다. 중앙값 10%
    panel.kospi.iloc[69] = 2_500 * 1.09
    assert strong_sectors(panel).iloc[69].all()
    panel.sector.iloc[69, 0] = "유통"
    assert not strong_sectors(panel).iloc[69].any()  # 계산할 수 있는 종목이 둘과 하나다
    assert not strong_sectors(panel).iloc[:60].any().any()


# 전체 성질


def random_trend_market(seed):
    """난수 자료에 오름세를 더해 강한 추세와 그 밖의 종목이 섞이게 한다."""
    market = random_market(seed, days=450)
    panel, rng = market.panel, np.random.default_rng(seed + 100)
    up = np.exp(0.001 * np.arange(450))[:, None]
    for name in ("close", "open", "raw_close"):
        getattr(panel, name)[:] = getattr(panel, name).to_numpy() * up
    panel.raw_close[:] = panel.raw_close.round()
    panel.high[:], panel.low[:] = panel.close * 1.01, panel.close * 0.99
    market.stop[:] = panel.close * 0.95
    panel.kospi[:] = 2_500 * np.exp(np.cumsum(rng.normal(0.001, 0.012, 450)))
    return market


@pytest.mark.parametrize("params", [A, E, replace(D, regime=True)], ids=["A", "B+E", "D+E"])
@pytest.mark.parametrize("seed", range(4))
def test_ledger_properties(seed, params):
    market = random_trend_market(seed)
    full = go(market, 80, 449, params)
    assert full.sizes.strong.any() and not full.sizes.strong.all()
    assert (full.orders.price > full.orders["limit"] * 1.001).any()
    nav = full.nav.set_index("date")
    assert (nav.nav - nav.cash - nav.stock).abs().max() < 1 and nav.cash.min() >= 0
    assert full.violations == 0
    fills, sold = full.orders[full.orders.status == "filled"], full.trades.dropna(subset="exit_date")
    paid = (fills.units * fills.price * (1 + COST)).groupby(fills.date).sum()
    got = (sold.units * sold.exit_price * (1 - COST)).groupby(sold.exit_date).sum()
    cash = 1e8 + (got.reindex(nav.index, fill_value=0) - paid.reindex(nav.index, fill_value=0)).cumsum()
    assert (cash - nav.cash).abs().max() < 1

    days = market.panel.close.index  # 351번째 날부터의 자료를 모두 바꿔도 그 전날까지의 결과는 같다
    later = market.panel.cut(days[-1])
    for name in ("open", "high", "low", "close", "raw_close", "volume", "turnover"):
        getattr(later, name).iloc[351:] *= 3
    later.kospi.iloc[351:] /= 2
    later.sector.iloc[351:] = "다른 업종"
    changed = Market(later, market.areas, market.sig20, market.sig60, market.stop, market.earnings)
    other = go(changed, 80, 449, params)
    for name, column in (("nav", "date"), ("orders", "date"), ("skips", "date"), ("sizes", "decided")):
        a, b = (getattr(r, name) for r in (full, other))
        until = days[350]
        pd.testing.assert_frame_equal(a[a[column] <= until], b[b[column] <= until], check_exact=True)
    a, b = (r.trades[r.trades.exit_date <= days[350]] for r in (full, other))
    pd.testing.assert_frame_equal(a, b, check_exact=True)


# X 고르기와 계산 허용


def test_pick_x():
    assert pick_x({A: (0.10, 0.15), B: (0.30, 0.1501), C: (0.20, 0.15), D: (0.05, 0.01)}) == C  # (수익률, 낙폭)
    assert pick_x({A: (0.10, 0.30), B: (0.90, 0.21), C: (0.20, 0.20), D: (0.05, 0.25)}) == C  # 모두 15%를 넘으면 낙폭이 가장 작은 것
    with pytest.raises(ValueError, match="같"):
        pick_x({A: (0.10, 0.10), B: (0.10, 0.12)})


def test_only_approved_settings_go_past_2024(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment, "ROOT", tmp_path)
    monkeypatch.setattr(experiment, "version", lambda: "v1")
    monkeypatch.setattr(experiment, "build_market", lambda min_marcap, end, groups=False: None)
    gains, done = {A: 0.1, B: 0.2, C: 0.4, D: 0.3}, []

    def run(market, params, rules, start, end):
        done.append(params)
        days = pd.bdate_range("2022-01-03", end)
        nav = pd.DataFrame({"date": days, "nav": np.linspace(1e8, 1e8 * (1 + gains.get(params, 0)), len(days))}).reindex(columns=NAV)
        return Result(nav, *(pd.DataFrame(columns=c) for c in (TRADES, ORDERS, SKIPS)), 0)

    monkeypatch.setattr(experiment, "run", run)
    end = "2026-12-24"

    def refused(p, end=end):
        with pytest.raises(ValueError, match="고정"):
            run_params(p, end)

    for p in (replace(A, roundtrip_cost=0.01), replace(A, trend_days=4), replace(A, cut=55), replace(PREVIOUS, regime=True)):
        refused(p)
    refused(A, "2026-12-25")
    costly = [replace(p, roundtrip_cost=0.005) for p in (BASELINE, PREVIOUS, *TREND.values())]
    allowed = [*TREND.values(), *costly]
    for p in allowed:
        run_params(p, end)
    e = [replace(C, regime=True), replace(C, regime=True, roundtrip_cost=0.005)]
    for p in e:
        run_params(p, end)
    for p in (A, B, D):  # X가 아닌 설정의 E는 계산하지 않는다
        refused(replace(p, regime=True))
    assert done == allowed + e


# 채택 기준과 보고서 집계

BASE = {"return": 0.5, "mdd": 0.06, "violations": 0, "returns": [0.15, 0.33], "without_top": [0.0, 0.04]}
GOOD = {"return": 0.9, "mdd": 0.15, "violations": 0, "returns": [0.20, 0.40], "without_top": [0.01, 0.05]}


def test_all_criteria_pass():
    assert judge(GOOD, BASE) == {"return": True, "without_top": True, "risk": True}


@pytest.mark.parametrize("change, failed", [
    ({"returns": [0.15, 0.40]}, "return"), ({"returns": [0.20, 0.33]}, "return"),  # 같은 값은 탈락이다
    ({"without_top": [0.0, 0.05]}, "without_top"), ({"without_top": [0.01, 0.04]}, "without_top"),
    ({"mdd": 0.1501}, "risk"), ({"violations": 1}, "risk"),
])
def test_each_criterion_fails_alone(change, failed):
    assert [name for name, ok in judge(GOOD | change, BASE).items() if not ok] == [failed]


def test_outcome():
    assert "없다" in outcome(None, {"C": C})
    assert "C" in outcome(C, {"C": C}) and "승인" in outcome(C, {"C": C})


def test_without_top_values_trades_at_period_end():
    """2024년에 사서 2025년에 판 거래는 2024년 마지막 종가로 평가한다."""
    panel = make_panel(1_000)
    days = panel.close.index
    bought, sold, end = (days.get_loc(pd.Timestamp(d)) for d in ("2024-12-02", "2025-01-10", "2024-12-31"))
    put(panel, slice(bought + 1, end + 1), close=11_000)
    trades = pd.DataFrame([("A0", "20", days[bought], days[sold], 100.0, 1e4, 5e4, 0.0, 0.0, 4e6, "ma60")], columns=TRADES)
    order = (days[bought - 1], days[bought], "A0", "20", False, 100, 100.0, 1e4, 9e3, 1e4, 0.0, "filled")
    nav = pd.DataFrame({"date": days, "nav": 1e8}).reindex(columns=NAV)
    result = Result(nav, trades, pd.DataFrame([order], columns=ORDERS), pd.DataFrame(columns=SKIPS), 0)
    assert without_top(result, panel, "2023-01-01", "2024-12-31") == pytest.approx(-100_000 / 1e8)
    assert without_top(result, panel, "2025-01-01", "2025-06-30") == 0  # 이 기간에 산 거래가 아니다


def test_gap_over_counts_only_fills_pushed_over():
    panel = rising()
    put(panel, S + 1, open=12_600)
    assert gap_over(buy(panel, A), panel, A) == {"종목 한도": 0, "업종 한도": 0, "계좌 위험 한도": 0, "거래당 위험 한도": 0, "합계(중복 제외)": 0}
    put(panel, S + 1, open=13_860)
    assert gap_over(buy(panel, A), panel, A)["종목 한도"] == 1  # 20%를 채운 뒤 10% 비싸게 샀다
    panel = make_panel()
    panel.turnover[:] = 1e12
    put(panel, 101, open=10_100)
    found = gap_over(go(make_market(panel, [(100, "A0", "20")]), params=A), panel, A)
    assert (found["거래당 위험 한도"], found["종목 한도"], found["합계(중복 제외)"]) == (1, 0, 1)


@pytest.mark.parametrize("seed", range(2))
def test_no_order_is_over_before_gap(seed):
    """체결가 대신 주문가로 세면 한도를 넘은 주문이 없어야 한다. 원장과 따로 계산한 위반 검사다."""
    market = random_trend_market(seed)
    result = go(market, 80, 449, E)
    assert gap_over(result, market.panel, E)["합계(중복 제외)"] > 0
    result.orders["price"] = result.orders["limit"] * (1 + 1e-12)
    assert gap_over(result, market.panel, E)["합계(중복 제외)"] == 0


def test_exact_comparison():
    panel = rising()
    old, new = buy(panel, A), buy(panel, A)
    assert all(exact(old, new).values())
    new.nav.loc[3, "nav"] += 1e-7
    assert [name for name, ok in exact(old, new).items() if not ok] == ["nav"]
