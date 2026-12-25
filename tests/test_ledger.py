from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from bt import ledger
from bt.config import BASELINE, load_rules
from bt.ledger import Market, PendingReview, Review, run

RULES = load_rules()
COST = BASELINE.roundtrip_cost / 2
FAR, LIMIT, SLOW = (replace(BASELINE, **{name: True}) for name in ("far_stop", "limit_up", "ma60_twice"))
ALL = replace(BASELINE, far_stop=True, limit_up=True, ma60_twice=True)
T = 100  # 첫 판단일의 행 번호


class Calendar:
    def __init__(self, answers=()):
        self.answers, self.asked = dict(answers), []

    def status(self, code, decision, order):
        self.asked.append((code, decision, order))
        return self.answers.get(code, "ok")


def make_market(panel, buys, scores=80, stop=0.95, calendar=None) -> Market:
    """buys는 (행 번호, 종목, "20" | "60" | "both"). scores는 점수 하나 또는 종목별 점수, stop은 종가 대비 비율 또는 표."""
    days, codes = panel.close.index, panel.close.columns
    sig = {kind: pd.DataFrame(False, index=days, columns=codes) for kind in ("20", "60")}
    for i, code, kind in buys:
        for k in ("20", "60") if kind == "both" else (kind,):
            sig[k].loc[days[i], code] = True
    if not isinstance(scores, dict):
        scores = dict.fromkeys(codes, scores)
    areas = pd.DataFrame([(day, code, *[s / 100] * 3) for day in days for code, s in scores.items()],
                         columns=["date", "code", "finance", "trend", "risk"])
    stop = stop if isinstance(stop, pd.DataFrame) else panel.close * stop
    return Market(panel, areas, sig["20"], sig["60"], stop, calendar or Calendar())


def go(market, first=T, last=T + 20, params=BASELINE, rules=RULES, review=None):
    days = market.panel.close.index
    return run(market, params, rules, days[first], days[last], review)


def put(panel, i, code="A0", **values):
    for name, value in values.items():
        table = getattr(panel, name)
        table.iloc[i, table.columns.get_loc(code)] = value


def day(panel, i):
    return panel.close.index[i]


# 1. 체결과 청산


def test_fill_only_at_or_below_limit():
    panel = make_panel()
    result = go(make_market(panel, [(T, "A0", "20")]))
    order = result.orders.iloc[0]
    assert (len(result.orders), order.status, order.date, order.price) == (1, "filled", day(panel, T + 1), 10_000)
    assert order.shares == 500  # 유동성 한도 500만 원

    put(panel, T + 1, open=10_001)
    result = go(make_market(panel, [(T, "A0", "20")]))
    assert result.orders.status.tolist() == ["gap"]
    assert result.trades.empty
    assert (result.nav.cash == 1e8).all()  # 예약이 모두 풀린다


@pytest.mark.parametrize("change", [{"volume": 0}, {"open": np.nan}, {"open": 0}])
def test_untradable_order_is_not_carried_over(change):
    panel = make_panel()
    put(panel, T + 1, **change)
    result = go(make_market(panel, [(T, "A0", "20")]))
    assert result.orders.status.tolist() == ["untradable"]
    assert result.trades.empty


def test_split_between_signal_and_open():
    panel = make_panel()
    panel.raw_close.iloc[: T + 1] = 20_000.0  # T+1일에 2:1 분할. 수정주가는 그대로다
    result = go(make_market(panel, [(T, "A0", "20")]))
    order = result.orders.iloc[0]
    assert (order.status, order.shares, order.units) == ("filled", 250, 500)
    assert (result.nav.stock.iloc[1:] == 5_000_000).all()


def test_split_while_holding():
    panel = make_panel()
    panel.raw_close.iloc[: T + 5] = 20_000.0
    result = go(make_market(panel, [(T, "A0", "20")]))
    assert result.nav.nav.iloc[1:].nunique() == 1


def test_open_below_stop_exits_next_open():
    panel = make_panel()
    put(panel, T + 1, open=9_400)
    put(panel, T + 2, open=9_900)
    trade = go(make_market(panel, [(T, "A0", "20")])).trades.iloc[0]
    assert (trade.entry_date, trade.entry_price) == (day(panel, T + 1), 9_400)
    assert (trade.exit_date, trade.exit_price, trade.reason) == (day(panel, T + 2), 9_900, "open_below_stop")


def test_intraday_breach_is_ignored():
    panel = make_panel()
    put(panel, T + 3, low=9_000)
    trade = go(make_market(panel, [(T, "A0", "20")])).trades.iloc[0]
    assert pd.isna(trade.exit_date)


def test_close_at_stop_exits():
    panel = make_panel()
    put(panel, T + 3, close=9_500)
    trade = go(make_market(panel, [(T, "A0", "20")])).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 4), "stop+ma60")  # 겹친 사유를 모두 남긴다


def test_ma60_break_exits():
    panel = make_panel()
    put(panel, T + 3, close=9_990)
    trade = go(make_market(panel, [(T, "A0", "20")])).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 4), "ma60")


def above_ma60_panel():
    """20일선은 10,000원 근처이고 60일선은 훨씬 낮다."""
    panel = make_panel()
    panel.close.iloc[: T - 20] = 9_000.0
    return panel


def test_two_closes_below_ma20():
    panel = above_ma60_panel()
    for i in (3, 5, 6):  # 하루 이탈, 회복, 이틀 연속 이탈
        put(panel, T + i, close=9_900)
    trade = go(make_market(panel, [(T, "A0", "20")])).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 7), "ma20")


def test_ma20_counts_from_entry_day_close():
    panel = above_ma60_panel()
    for i in (1, 2):
        put(panel, T + i, close=9_900)
    trade = go(make_market(panel, [(T, "A0", "20")])).trades.iloc[0]
    assert trade.exit_date == day(panel, T + 3)


def test_type60_counts_ma20_after_reclaim():
    panel = above_ma60_panel()
    for i in (1, 2, 3, 5, 6):  # 매수 뒤 사흘은 회복 전이다
        put(panel, T + i, close=9_900)
    put(panel, T + 4, close=10_050)
    trade = go(make_market(panel, [(T, "A0", "60")])).trades.iloc[0]
    assert (trade.exit_date, trade.reason, trade.kind) == (day(panel, T + 7), "ma20", "60")


def test_halted_close_stays_in_average():
    panel = above_ma60_panel()
    put(panel, T + 2, close=11_000, volume=0)  # 20일선이 10,050원이 되어 이후 10,000원은 이탈이다
    trade = go(make_market(panel, [(T, "A0", "20")])).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 5), "ma20")

    panel = above_ma60_panel()
    put(panel, T + 3, close=9_900)
    put(panel, T + 4, close=9_900, volume=0)  # 정지일 종가도 이탈 하루로 센다
    trade = go(make_market(panel, [(T, "A0", "20")])).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 5), "ma20")


def test_halted_turnover_is_missing():
    panel = make_panel()
    put(panel, T - 5, volume=0, turnover=0)
    assert reasons(go(make_market(panel, [(T, "A0", "20")]))) == {"A0": "liquidity"}  # 20개가 안 되면 보류


def test_exit_waits_for_halt():
    panel = make_panel()
    put(panel, T + 3, close=9_400)
    put(panel, T + 4, volume=0, close=9_400)
    put(panel, T + 5, open=np.nan, close=np.nan)
    put(panel, T + 6, open=9_300)
    result = go(make_market(panel, [(T, "A0", "20")]))
    trade = result.trades.iloc[0]
    assert (trade.exit_date, trade.exit_price) == (day(panel, T + 6), 9_300)
    assert result.nav.stock.iloc[3:7].tolist() == [500 * 9_400] * 3 + [0]


def test_delisting_uses_last_close():
    panel = make_panel()
    put(panel, T + 4, close=9_800)
    put(panel, slice(T + 5, None), open=np.nan, high=np.nan, low=np.nan, close=np.nan, volume=np.nan,
        raw_close=np.nan, turnover=np.nan, sector=np.nan)
    result = go(make_market(panel, [(T, "A0", "20")]))
    trade = result.trades.iloc[0]
    assert (trade.exit_date, trade.exit_price, trade.reason) == (day(panel, T + 5), 9_800, "delisted")
    assert result.nav.cash.iloc[-1] == pytest.approx(1e8 - 5_000_000 * (1 + COST) + 4_900_000 * (1 - COST))


def test_run_boundaries():
    panel = make_panel()
    market = make_market(panel, [(T - 1, "A0", "20"), (T + 20, "B0", "20")])
    result = go(market)
    assert result.nav.date.tolist() == list(panel.close.index[T : T + 21])
    assert result.nav.nav.iloc[0] == RULES["start_cash"]
    assert result.orders.empty and result.skips.empty  # 시작 전 신호와 마지막 날의 신호는 주문이 되지 않는다


def test_costs_on_both_sides_and_loss_reconciliation():
    panel = make_panel()
    put(panel, T + 1, open=9_950)
    put(panel, T + 3, close=9_400)
    put(panel, T + 4, open=9_300)
    result = go(make_market(panel, [(T, "A0", "20")]))
    trade, order = result.trades.iloc[0], result.orders.iloc[0]
    assert trade.cost == pytest.approx(500 * 9_950 * COST + 500 * 9_300 * COST)
    assert trade.planned_loss == pytest.approx(500 * 500)
    # 실현손실 = 계획손실 − 지정가보다 싸게 산 금액 + 손절선 아래에서 판 금액 + 비용
    better, slip = 500 * (order["limit"] - order.price), 500 * (order.stop - trade.exit_price)
    assert -trade.pnl == pytest.approx(trade.planned_loss - better + slip + trade.cost)
    assert result.nav.nav.iloc[-1] == pytest.approx(1e8 + trade.pnl)


# 2. 주문


def noisy_panel(codes, seed=0, days=300):
    """종목마다 따로 움직이며 오르는 종가라 추세 청산이 없다. 시가는 전일 종가와 같아 주문이 늘 체결된다."""
    panel = make_panel(days, codes)
    ret = np.random.default_rng(seed).normal(0.003, 0.002, (days, len(codes)))
    panel.close[:] = 10_000 * np.cumprod(1 + ret, axis=0)
    panel.raw_close[:] = panel.close
    panel.open[:] = panel.close.shift().bfill()
    panel.turnover[:] = 1e12  # 유동성 한도에 걸리지 않는다
    return panel


def reasons(result):
    return dict(zip(result.skips.code, result.skips.reason))


def ordered(result):
    return result.orders.code.tolist()


def test_sale_proceeds_not_used_same_day():
    rules = {**RULES, "trade_risk": 1, "name_limit": 1, "sector_limit": 1, "start_cash": 10_000_000}
    params = replace(BASELINE, account_risk=1)
    panel = noisy_panel(["A0", "B0"])
    put(panel, T + 2, close=5_000)
    put(panel, T + 3, open=5_000, close=5_000)
    panel.raw_close["B0"] = panel.close["B0"] * 5  # A0를 사고 남은 잔돈으로는 한 주도 못 산다
    stop = panel.close * 0.95
    market = make_market(panel, [(T, "A0", "20"), (T + 2, "B0", "20"), (T + 3, "B0", "20")], stop=stop)
    result = go(market, params=params, rules=rules)
    assert reasons(result) == {"B0": "cash"}
    assert result.trades.exit_date.iloc[0] == day(panel, T + 3)
    second = result.orders.iloc[1]
    assert (second.code, second.decided) == ("B0", day(panel, T + 3))  # 판 돈은 그날 마감 뒤 주문부터 쓴다


def correlated(panel, a, b, rho):
    """T일까지 60개 수익률의 상관계수가 정확히 rho가 되게 b의 종가를 바꾼다."""
    ra = panel.close[a].pct_change().to_numpy()[T - 59 : T + 1]
    x = ra - ra.mean()
    other = np.random.default_rng(9).normal(size=60)
    other -= other.mean()
    other -= x * (other @ x) / (x @ x)
    rb = rho * x / np.sqrt(x @ x) + np.sqrt(1 - rho**2) * other / np.sqrt(other @ other)
    path = 10_000 * np.cumprod(np.r_[1, 1 + rb * 0.01])
    put(panel, slice(T - 60, T + 1), b, close=path, raw_close=path)
    put(panel, T + 1, b, open=path[-1])


@pytest.mark.parametrize("rho, passes", [(0.69, True), (0.7, False), (0.71, False), (-0.9, True)])
def test_correlation_with_holding_and_between_candidates(rho, passes):
    panel = noisy_panel(["A0", "B0"])
    correlated(panel, "A0", "B0", rho)
    both = go(make_market(panel, [(T, "A0", "20"), (T, "B0", "20")], scores={"A0": 80, "B0": 70}))
    assert ordered(both) == (["A0", "B0"] if passes else ["A0"])
    assert reasons(both) == ({} if passes else {"B0": "candidate_corr"})

    holding = go(make_market(panel, [(T - 1, "A0", "20"), (T, "B0", "20")]), first=T - 1)
    assert ordered(holding) == (["A0", "B0"] if passes else ["A0"])
    assert reasons(holding) == ({} if passes else {"B0": "holding_corr"})


def test_correlation_unknown_is_excluded():
    panel = noisy_panel(["A0", "B0", "C0"])
    put(panel, slice(0, T + 1), "B0", close=10_000, raw_close=10_000)  # 수익률이 모두 0
    put(panel, slice(0, T - 58), "C0", close=np.nan)  # 수익률이 58개뿐
    result = go(make_market(panel, [(T, code, "20") for code in ("A0", "B0", "C0")], scores={"A0": 90, "B0": 80, "C0": 70}))
    assert ordered(result) == ["A0"]
    assert reasons(result) == {"B0": "candidate_corr", "C0": "candidate_corr"}


def held_pair(shock=1.05, frozen=False):
    """T+1일에 상관이 낮은 A0와 B0를 조금 산 뒤, 새 신호가 나는 날에는 상관이 높거나(공통 급변) 계산할 수 없다(A0가 멈춤)."""
    panel = noisy_panel(["A0", "B0", "C0"])
    panel.turnover[:] = 1e9  # 첫 매수는 50만 원까지
    if frozen:
        i = T + 65
        flat = panel.close["A0"].iloc[T + 2]
        put(panel, slice(T + 3, None), "A0", open=flat, close=flat, raw_close=flat)
    else:
        i = T + 3
        for table in (panel.close, panel.raw_close):
            table.iloc[i:] *= shock
        panel.open.iloc[i + 1 :] *= shock
    return panel, [(T, "A0", "20"), (T, "B0", "20"), (i, "B0", "20"), (i, "C0", "20")], i


@pytest.mark.parametrize("frozen", [False, True])
def test_add_ignores_correlation_but_new_candidate_does_not(frozen):
    panel, signal, i = held_pair(frozen=frozen)
    pair = panel.close[["A0", "B0"]].pct_change().iloc[i - 59 : i + 1]
    corr = np.nan if pair.A0.std() < 1e-9 else pair.corr().iloc[0, 1]
    assert np.isnan(corr) if frozen else corr > 0.7
    result = go(make_market(panel, signal), last=i + 1)
    assert list(zip(result.orders.code, result.orders["add"], result.orders.status)) == [
        ("A0", False, "filled"), ("B0", False, "filled"), ("B0", True, "filled")]
    assert reasons(result) == {"C0": "holding_corr"}
    assert result.violations == 0


@pytest.mark.parametrize("reason, shock, params, rules", [
    ("name", 1.05, BASELINE, {**RULES, "name_limit": 0.005}),
    ("loss", 0.96, BASELINE, RULES),
    ("account", 1.05, replace(BASELINE, account_risk=0.0006), RULES),
])
def test_correlated_add_respects_other_limits(reason, shock, params, rules):
    panel, signal, i = held_pair(shock)
    result = go(make_market(panel, signal), last=i + 1, params=params, rules=rules)
    assert ordered(result) == ["A0", "B0"]
    assert reasons(result) == {"B0": reason, "C0": "holding_corr"}


def test_new_candidate_is_compared_with_holding_waiting_to_be_sold():
    panel = noisy_panel(["A0", "B0"])
    for table in (panel.close, panel.raw_close):
        table.iloc[T + 3 :] *= 0.9  # A0는 손절되고 두 종목의 상관은 높아진다
    result = go(make_market(panel, [(T, "A0", "20"), (T + 3, "B0", "20")]))
    assert result.trades.exit_date.iloc[0] == day(panel, T + 4)
    assert reasons(result) == {"B0": "holding_corr"}


def test_unsized_candidate_does_not_block_others():
    panel = noisy_panel(["A0", "B0"])
    correlated(panel, "A0", "B0", 0.9)
    stop = panel.close * 0.95
    stop["A0"] = panel.close["A0"] * 0.9
    result = go(make_market(panel, [(T, "A0", "20"), (T, "B0", "20")], scores={"A0": 80, "B0": 70}, stop=stop))
    assert reasons(result) == {"A0": "distance"}
    assert ordered(result) == ["B0"]  # 주문하지 못한 종목은 편입한 것이 아니다


def test_order_by_score_turnover_code():
    codes = ["A0", "B0", "C0", "D0", "E0"]
    panel = noisy_panel(codes)
    for code in ("C0", "D0"):
        panel.turnover[code] = 2e12
    scores = {"A0": 70, "B0": 70 + 1e-13, "C0": 70, "D0": 70, "E0": 75}
    assert scores["B0"] > scores["A0"]
    seen = []

    def review(day, candidates):
        seen.extend(candidates)
        return {c.code: Review(False, 0) for c in candidates}

    market = make_market(panel, [(T, code, "20") for code in codes], scores=scores)
    panel.sector.iloc[:] = codes
    params = replace(BASELINE, account_risk=1)
    expected = ["E0", "C0", "D0", "A0", "B0"]  # 1e-13 차이는 동점이다
    assert ordered(go(market, params=params)) == expected
    assert ordered(go(market, params=params, review=review)) == expected
    assert [c.code for c in seen] == expected
    raw = market.areas[market.areas.code == "B0"][["finance", "trend", "risk"]].iloc[0] @ np.array([40.0, 30, 30])
    assert seen[-1].score == raw  # 보고하는 점수는 반올림하지 않는다


def test_daily_cap_20():
    codes = [f"{n:02}" for n in range(25)]
    panel = noisy_panel(codes)
    scores = {code: 99 - n for n, code in enumerate(codes)}
    scores["00"] = 61  # 점수가 가장 낮은 보유 종목. 증액은 상한에 들지 않는다
    seen = []

    def review(day, candidates):
        seen.append([c.code for c in candidates])
        return {c.code: Review(False, 0) for c in candidates}

    market = make_market(panel, [(T - 1, "00", "20")] + [(T, code, "20") for code in codes], scores=scores)
    result = go(market, first=T - 1, review=review)
    assert seen[1] == codes[1:21] + ["00"]
    capped = result.skips[result.skips.reason == "daily_cap"]
    assert capped.code.tolist() == codes[21:]


def add_case(close=10_100, stop=9_700, **changes):
    """T일에 사서 T+3일에 새 신호가 난다. 유동성 한도 때문에 첫 매수는 500주다."""
    panel = make_panel()
    put(panel, slice(T + 3, None), close=close, raw_close=close, open=close)
    for i, values in changes.items():
        put(panel, T + int(i[1:]), **values)
    stops = panel.close * 0.95
    stops.iloc[T + 3] = stop
    return panel, make_market(panel, [(T, "A0", "20"), (T + 3, "A0", "60")], stop=stops)


def test_add_requires_profit_and_higher_stop():
    panel, market = add_case(d5={"close": 9_650})
    result = go(market)
    assert result.orders["add"].tolist() == [False, True]
    trade = result.trades.iloc[0]
    assert trade.kind == "20"  # 청산 유형은 최초 진입을 따른다
    # 순자산 100,041,750원의 10%에서 보유분 5,050,000원을 빼고 10,100원으로 나누면 490.5주다
    assert trade.units == pytest.approx(500 + 490)
    assert trade.entry_price == pytest.approx((500 * 10_000 + 490 * 10_100) / 990)
    assert trade.planned_loss == pytest.approx(500 * 500 + 490 * 400)
    assert "stop" in trade.reason  # 처음 손절선 9,500원이 아니라 9,700원에 걸린다

    result = go(add_case(stop=9_499)[1])
    assert (len(result.orders), reasons(result)) == (1, {"A0": "lower_stop"})

    # 10,020원이면 수익이지만 왕복 비용 0.33%를 빼면 손실이다
    result = go(add_case(close=10_020)[1])
    assert (len(result.orders), reasons(result)) == (1, {"A0": "loss"})


def test_unfilled_add_keeps_stop():
    panel, market = add_case(d4={"open": 10_200}, d5={"close": 9_650})
    result = go(market)
    assert result.orders.status.tolist() == ["filled", "gap"]
    assert "stop" not in result.trades.reason.iloc[0]


def test_add_shares_entry_risk_and_name_limit():
    panel = make_panel()
    panel.turnover[:] = 1e12
    put(panel, slice(T + 3, None), close=10_100, raw_close=10_100, open=10_100)
    stops = panel.close * 0.92
    rules = {**RULES, "name_limit": 0.5}
    result = go(make_market(panel, [(T, "A0", "20"), (T + 3, "A0", "20")], stop=stops), rules=rules)
    # 첫 매수가 0.75%를 다 썼고 주가가 올라 남은 거래 위험이 없다
    assert reasons(result) == {"A0": "trade"}
    result = go(make_market(panel, [(T, "A0", "20"), (T + 3, "A0", "20")], stop=panel.close * 0.95))
    assert reasons(result) == {"A0": "name"}


def test_pending_exit_cannot_be_bought():
    panel = make_panel()
    put(panel, T + 3, close=9_400)
    put(panel, T + 4, volume=0)
    result = go(make_market(panel, [(T, "A0", "20"), (T + 3, "A0", "20"), (T + 4, "A0", "20")]))
    assert len(result.orders) == 1
    assert result.skips.reason.tolist() == ["pending_exit"] * 2


def test_both_signals_use_type20():
    result = go(make_market(make_panel(), [(T, "A0", "both")]))
    assert result.orders.kind.tolist() == ["20"]


def test_review_changes_order():
    codes = ["A0", "B0", "C0", "D0", "E0"]
    panel = noisy_panel(codes)
    market = make_market(panel, [(T, code, "20") for code in codes],
                         scores={"A0": 90, "B0": 58, "C0": 61, "D0": 60, "E0": 54})
    answers = {"A0": Review(True, 5), "B0": Review(False, 3), "C0": Review(False, -2), "D0": Review(False, 0)}
    result = go(market, params=replace(BASELINE, cut=55), review=lambda day, candidates: answers)
    assert ordered(result) == ["B0", "D0"]
    assert reasons(result) == {"A0": "review_hold", "C0": "final_score", "E0": "cut"}


@pytest.mark.parametrize("score, passes", [(60, True), (60 - 1e-10, True), (60 - 1e-6, False)])
def test_score_boundary(score, passes):
    panel = make_panel()
    signal = [(T, "A0", "20")]
    assert len(go(make_market(panel, signal, scores=score)).orders) == passes
    result = go(make_market(panel, signal, scores=score - 2), params=replace(BASELINE, cut=50),
                review=lambda day, candidates: {"A0": Review(False, 2)})
    assert len(result.orders) == passes


def test_pending_review_reaches_caller():
    panel = make_panel()

    def review(day, candidates):
        raise PendingReview(day, candidates)

    with pytest.raises(PendingReview) as caught:
        go(make_market(panel, [(T, "A0", "60")]), review=review)
    assert caught.value.day == day(panel, T)
    assert [(c.code, c.turnover, c.kind) for c in caught.value.candidates] == [("A0", 1e10, "60")]


def test_skip_reason_is_the_first_in_document_order():
    codes = ["A0", "B0", "C0", "D0", "E0"]
    panel = noisy_panel(codes)
    panel.turnover["E0"] = 0
    calendar = Calendar({"A0": "blocked", "B0": "blocked", "C0": "unknown"})
    market = make_market(panel, [(T, code, "20") for code in codes], calendar=calendar,
                         scores={"B0": 10, "C0": 10, "D0": 10, "E0": 80})
    result = go(market)
    assert reasons(result) == {"A0": "no_score", "B0": "earnings_blocked", "C0": "earnings_unknown", "D0": "cut", "E0": "liquidity"}
    assert set(calendar.asked) == {(code, day(panel, T), day(panel, T + 1)) for code in codes[1:]}


def test_reservations_reduce_what_is_left():
    codes = ["A0", "B0", "C0", "D0"]
    panel = noisy_panel(codes)
    scores = {"A0": 90, "B0": 80, "C0": 70, "D0": 65}
    signal = [(T, code, "20") for code in codes]
    # 같은 업종: 10% 두 종목이 20%를 채우고, 내림으로 남은 금액은 비싼 뒤 종목의 한 주에 못 미친다
    for code in ("C0", "D0"):
        panel.raw_close[code] = panel.close[code] * 5
    result = go(make_market(panel, signal, scores=scores))
    assert ordered(result) == ["A0", "B0"]
    assert reasons(result) == {"C0": "sector", "D0": "sector"}
    # 업종이 다르면 손절 거리 8%인 종목이 0.75%씩 쓰고 네 번째는 남은 0.25%만 쓴다
    panel.sector.iloc[:] = codes
    result = go(make_market(panel, signal, scores=scores, stop=0.92), last=T + 1)
    risk = result.orders.units * (result.orders["limit"] - result.orders.stop)
    assert risk.tolist() == pytest.approx([750_000] * 3 + [250_000], abs=6_000)  # 비싼 종목의 한 주 위험이 약 5,400원
    assert result.nav.nav.iloc[0] * 0.025 >= risk.sum()


def test_reserved_cash_includes_cost():
    rules = {**RULES, "trade_risk": 1, "name_limit": 1, "sector_limit": 1, "start_cash": 10_000_000}
    panel = noisy_panel(["A0", "B0"])
    panel.raw_close[:] = 100.0  # 한 주가 싸서 남는 돈이 거의 없다
    panel.turnover["A0"] = 1e10  # A0는 500만 원까지
    market = make_market(panel, [(T, "A0", "20"), (T, "B0", "20")], scores={"A0": 80, "B0": 70})
    result = go(market, params=replace(BASELINE, account_risk=1), rules=rules, last=T + 1)
    assert result.orders.status.tolist() == ["filled"] * 2
    assert 0 <= result.nav.cash.iloc[-1] < 101


def test_holdings_use_sector_of_decision_day():
    panel = noisy_panel(["A0", "B0", "C0"])
    panel.sector["C0"] = "유통"
    panel.sector.iloc[T + 2 :] = "유통"
    signal = [(T, "A0", "20"), (T, "B0", "20"), (T + 2, "C0", "20")]
    result = go(make_market(panel, signal))
    # 매수일 업종으로 세면 C0를 1천만 원어치 산다. 보유분이 올라 판단일 업종의 20%는 이미 찼다
    assert ordered(result) == ["A0", "B0"]
    assert reasons(result) == {"C0": "sector"}


def test_median_turnover_excludes_decision_day():
    panel = make_panel()
    put(panel, slice(T - 20, T - 9), turnover=2e10)  # T일 제외 20일 중 11일. T일을 넣어도 셈이 달라진다
    put(panel, T, turnover=1.0)
    order = go(make_market(panel, [(T, "A0", "20")])).orders.iloc[0]
    assert order.shares == 1_000


# 3. 켜고 끄는 규칙


def rich_panel():
    """유동성 한도에 걸리지 않는 표."""
    panel = make_panel()
    panel.turnover[:] = 1e12
    return panel


def test_far_stop_buys_by_risk():
    market = make_market(rich_panel(), [(T, "A0", "20")], stop=0.90)
    assert reasons(go(market)) == {"A0": "distance"}
    result = go(market, params=FAR)
    assert result.orders.shares.tolist() == [750]  # 750,000 / 0.10 / 10,000
    assert result.trades.planned_loss.tolist() == pytest.approx([750_000])
    assert result.violations == 0


@pytest.mark.parametrize("stop", [1.0, 1.01])
def test_far_stop_still_needs_stop_below_limit(stop):
    result = go(make_market(rich_panel(), [(T, "A0", "20")], stop=stop), params=FAR)
    assert reasons(result) == {"A0": "distance"}


def test_far_stop_keeps_other_limits():
    panel = make_panel()  # 유동성 한도 500만 원
    assert go(make_market(panel, [(T, "A0", "20")], stop=0.90), params=FAR).orders.shares.tolist() == [500]


@pytest.mark.parametrize("opening, status", [(9_900, "filled"), (10_050, "filled"), (10_100, "filled"), (10_101, "gap")])
def test_limit_up_fills_at_open(opening, status):
    panel = rich_panel()
    put(panel, T + 1, open=opening)
    market = make_market(panel, [(T, "A0", "20")], stop=0.93)
    order = go(market, params=LIMIT).orders.iloc[0]
    assert (order["limit"], order.status) == (10_100, status)
    assert order.price == opening if status == "filled" else np.isnan(order.price)
    assert go(market).orders.status.iloc[0] == ("filled" if opening <= 10_000 else "gap")


def test_limit_up_sizes_from_limit():
    panel = rich_panel()
    result = go(make_market(panel, [(T, "A0", "20")], stop=0.93), params=LIMIT)
    order = result.orders.iloc[0]
    assert (order.shares, order.units) == (937, 937)  # 750,000 / (10,100 − 9,300) = 937.5
    assert result.trades.planned_loss.iloc[0] == pytest.approx(937 * 800)
    result = go(make_market(panel, [(T, "A0", "20")]), params=LIMIT)
    assert result.orders.shares.tolist() == [990]  # 종목 한도 10,000,000 / 10,100


def test_limit_up_distance_over_cap():
    market = make_market(rich_panel(), [(T, "A0", "20")], stop=0.925)  # 종가에서 7.5%, 지정가에서 8.4%
    assert len(go(market).orders) == 1
    assert reasons(go(market, params=LIMIT)) == {"A0": "distance"}
    both = go(market, params=replace(LIMIT, far_stop=True))
    assert both.orders.shares.tolist() == [882]  # 750,000 / 850


def test_limit_up_with_split_adjusted_price():
    panel = rich_panel()
    panel.raw_close.iloc[: T + 1] = 20_030.0  # 실제 주가의 절반보다 조금 작은 수정주가
    order = go(make_market(panel, [(T, "A0", "20")], stop=0.93), params=LIMIT).orders.iloc[0]
    limit = 20_200 * 10_000 / 20_030
    assert order["limit"] == pytest.approx(limit)
    assert order.shares == int(750_000 / (1 - 9_300 / limit) / 20_200)
    assert order.units == pytest.approx(order.shares * 2.003)


def test_limit_up_uses_tick_of_order_day():
    panel = rich_panel()
    panel.close[:] = panel.raw_close[:] = panel.open[:] = 15_030.0
    i = panel.close.index.get_loc(pd.Timestamp("2023-01-25"))
    for order_day, limit in ((i - 1, 15_150), (i, 15_180)):  # 판단일은 둘 다 개편 전이다
        result = go(make_market(panel, [(order_day - 1, "A0", "20")]), first=order_day - 1, last=order_day, params=LIMIT)
        assert result.orders["limit"].tolist() == [limit]


def test_limit_up_reserves_at_limit():
    rules = {**RULES, "trade_risk": 1, "name_limit": 1, "sector_limit": 1, "start_cash": 10_000_000}
    panel = noisy_panel(["A0", "B0"])
    panel.raw_close[:] = 10_000.0
    panel.turnover["A0"] = 1e10  # 500만 원까지
    market = make_market(panel, [(T, "A0", "20"), (T, "B0", "20")], scores={"A0": 80, "B0": 70})
    result = go(market, params=replace(LIMIT, account_risk=1), rules=rules, last=T + 1)
    # 495주 × 10,100원 = 4,999,500원과 매수 비용을 빼면 B0는 10,100원짜리 493.4주
    assert result.orders.shares.tolist() == [495, 493]
    # 업종 한도도 지정가로 줄어든다: 10,000,000 − 4,999,500 = 495.1주
    result = go(market, params=replace(LIMIT, account_risk=1), rules={**rules, "start_cash": 1e8, "sector_limit": 0.1}, last=T + 1)
    assert result.orders.shares.tolist() == [495, 495]


@pytest.mark.parametrize("amount, violations", [(0.0999, 0), (0.1005, 1)])
def test_violations_use_new_limit(monkeypatch, amount, violations):
    # 10.05%는 지정가로 세면 종목 한도를 넘고, 종가로 세면 9.95%라 넘지 않는다
    monkeypatch.setattr(ledger, "buy_amount", lambda nav, *_: (nav * amount, "x"))
    assert go(make_market(rich_panel(), [(T, "A0", "20")]), params=LIMIT).violations == violations


def below_ma60_panel():
    """10,000원은 20일선과 같고 60일선(약 10,650원)보다 낮다."""
    panel = make_panel()
    panel.close.iloc[: T - 20] = 11_000.0
    return panel


def test_ma60_twice_counts_from_entry_day():
    market = make_market(below_ma60_panel(), [(T, "A0", "20")])
    for params, exit_day in ((BASELINE, T + 2), (SLOW, T + 3)):
        trade = go(market, params=params).trades.iloc[0]
        assert (trade.exit_date, trade.reason) == (day(market.panel, exit_day), "ma60")


def test_ma60_twice_resets_above():
    panel = below_ma60_panel()
    for i in range(2, 21):  # 진입일 하루만 60일선 아래다
        put(panel, T + i, close=10_900)
    trade = go(make_market(panel, [(T, "A0", "20")]), params=SLOW).trades.iloc[0]
    assert pd.isna(trade.exit_date)
    for i in (3, 5, 6):  # 이탈, 회복, 이틀 연속 이탈. 20일선보다는 높다
        put(panel, T + i, close=10_600)
    assert (panel.close["A0"].rolling(20).mean().iloc[T + 1 : T + 7] <= panel.close["A0"].iloc[T + 1 : T + 7]).all()
    trade = go(make_market(panel, [(T, "A0", "20")]), params=SLOW).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 7), "ma60")


def test_ma60_twice_close_equal_to_average_resets():
    trade = go(make_market(make_panel(), [(T, "A0", "20")]), params=SLOW).trades.iloc[0]
    assert pd.isna(trade.exit_date)


def test_ma60_twice_counts_halted_day_without_reclaim():
    panel = below_ma60_panel()
    put(panel, T + 2, volume=0)  # 20일선 규칙처럼 정지일 종가도 하루로 센다
    trade = go(make_market(panel, [(T, "A0", "60")]), params=SLOW).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 3), "ma60")


def test_ma60_twice_keeps_stop_and_ma20():
    panel = make_panel()
    put(panel, T + 3, close=9_500)
    trade = go(make_market(panel, [(T, "A0", "20")]), params=SLOW).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 4), "stop")

    panel = above_ma60_panel()
    for i in (3, 5, 6):
        put(panel, T + i, close=9_900)
    trade = go(make_market(panel, [(T, "A0", "20")]), params=SLOW).trades.iloc[0]
    assert (trade.exit_date, trade.reason) == (day(panel, T + 7), "ma20")


# 4. 전체 성질


def test_hand_calculated_scenario():
    """비용 한쪽 0.165%. A0는 이익, B0는 손실로 끝난다. 기대값은 모두 손으로 계산했다."""
    panel = make_panel()
    panel.turnover[:] = 1e12
    n = np.arange(300)
    for code, history in (("A0", np.where(n % 2, 10_010, 10_000)), ("B0", np.where(n // 2 % 2, 20_040, 20_000))):
        put(panel, slice(0, None), code, close=history, raw_close=history)
    #        T        T+1     T+2     T+3     T+4
    path = {"A0": ([10_100, 10_300, 10_500, 9_990, 9_980], [0, 9_700, 10_300, 10_400, 9_980]),
            "B0": ([20_400, 20_100, 18_700, 18_500, 18_500], [0, 20_400, 20_100, 18_500, 18_500])}
    for code, (close, opening) in path.items():
        put(panel, slice(T, T + 5), code, close=close, raw_close=close, open=opening)
    stops = panel.close.copy()
    stops.iloc[T] = [9_595, 18_768]  # 손절 거리 5%, 8%
    result = go(make_market(panel, [(T, "A0", "20"), (T, "B0", "20")], scores={"A0": 80, "B0": 70}, stop=stops), last=T + 4)

    # A0: 종목 한도 10,000,000 / 10,100 = 990.1주. B0: 750,000 / 0.08 = 9,375,000, / 20,400 = 459.6주
    assert result.orders.shares.tolist() == [990, 459]
    assert result.orders.price.tolist() == [9_700, 20_400]
    # T+1: 9,603,000 + 15,844.95 + 9,363,600 + 15,449.94 지출
    # T+3: B0 매도 8,491,500 − 14,010.975,  T+4: A0 매도 9,880,200 − 16,302.33
    assert result.nav.cash.tolist() == pytest.approx(
        [100_000_000, 81_002_105.11, 81_002_105.11, 89_479_594.135, 99_343_491.805], abs=1e-3)
    assert result.nav.stock.tolist() == pytest.approx([0, 19_422_900, 18_978_300, 9_890_100, 0], abs=1e-3)
    assert result.nav.nav.tolist() == pytest.approx(
        [100_000_000, 100_425_005.11, 99_980_405.11, 99_369_694.135, 99_343_491.805], abs=1e-3)
    # T+1: 990 × 705 + 459 × 1,332,  T+2: 990 × 905 (B0는 손절선 아래)
    assert result.nav.planned_risk.tolist() == pytest.approx([0, 1_309_338, 895_950, 391_050, 0], abs=1e-3)
    assert result.nav.positions.tolist() == [0, 2, 2, 1, 0]
    trades = result.trades.set_index("code")
    assert trades.reason.to_dict() == {"A0": "ma60", "B0": "stop+ma60"}
    assert trades.pnl.to_dict() == pytest.approx({"A0": 245_052.72, "B0": -901_560.915}, abs=1e-3)
    assert trades.cost.to_dict() == pytest.approx({"A0": 32_147.28, "B0": 29_460.915}, abs=1e-3)
    assert trades.planned_loss.to_dict() == pytest.approx({"A0": 499_950, "B0": 749_088}, abs=1e-3)
    assert result.violations == 0


def test_violations_do_not_trust_sizing(monkeypatch):
    # 순자산의 절반을 산다: 거래 2.5% > 0.75%, 종목·업종 50%. 계좌 2.5%는 한도와 같다
    monkeypatch.setattr(ledger, "buy_amount", lambda nav, *_: (nav / 2, "x"))
    signal = [(T, "A0", "20")]
    assert go(make_market(make_panel(), signal)).violations == 3
    assert go(make_market(make_panel(), signal, stop=0.94)).violations == 4


def test_limit_exceeded_by_price_is_not_a_violation():
    panel = make_panel()
    panel.turnover[:] = 1e12
    put(panel, slice(T + 2, None), close=13_000, raw_close=13_000, open=13_000)
    signal = [(T, "A0", "20"), (T + 3, "A0", "20")]
    result = go(make_market(panel, signal))
    assert result.nav.stock.iloc[3] > result.nav.nav.iloc[3] * 0.1
    assert reasons(result) == {"A0": "trade"}  # 거래·종목 한도가 모두 찼으면 앞의 이름을 쓴다
    assert result.violations == 0


def random_market(seed, codes=30, days=400) -> Market:
    """분할, 거래정지, 상장폐지, 높은 상관, 증액이 섞인 난수 자료."""
    rng = np.random.default_rng(seed)
    names = [f"{n:03}" for n in range(codes)]
    panel = make_panel(days, names)
    shape = (days, codes)
    common = rng.normal(0, 0.012, (days, 10))[:, np.arange(codes) % 10]
    close = 10_000 * np.exp(np.cumsum(common + rng.normal(0.0005, 0.007, shape), axis=0))
    panel.close[:] = close
    panel.open[:] = np.vstack([close[:1], close[:-1]]) * (1 + rng.normal(0, 0.01, shape))
    split = np.where(np.arange(days)[:, None] < rng.integers(100, days * 2, codes), 5, 1)
    panel.raw_close[:] = np.round(close * split)
    panel.turnover[:] = rng.lognormal(24, 1, shape)
    panel.sector[:] = np.array([f"업종{n % 7}" for n in range(codes)], dtype=object)
    halted = rng.random(shape) < 0.02
    panel.volume[:] = np.where(halted, 0.0, 1e6)
    panel.open[:] = panel.open.mask(halted)
    for j in rng.choice(codes, 4, replace=False):
        gone = rng.integers(150, days)
        for table in vars(panel).values():
            if isinstance(table, pd.DataFrame):
                table.iloc[gone:, j] = np.nan
    listed = panel.raw_close.notna().to_numpy()
    sig20, sig60 = (pd.DataFrame((rng.random(shape) < 0.05) & listed, index=panel.close.index, columns=names) for _ in range(2))
    stop = panel.close * (1 - rng.uniform(0.01, 0.09, shape))
    i, j = np.nonzero(listed & (rng.random(shape) < 0.9))
    areas = pd.DataFrame({"date": panel.close.index[i], "code": np.array(names)[j],
                          **{name: rng.uniform(0.4, 1, len(i)) for name in ("finance", "trend", "risk")}})
    return Market(panel, areas, sig20, sig60, stop, Calendar({names[0]: "blocked"}))


SEEDS = range(6)
START = 80


@pytest.fixture(scope="module", params=[(seed, params) for params in (BASELINE, ALL) for seed in SEEDS],
                ids=lambda x: f"{'기준안' if x[1] == BASELINE else '모두 켬'}-{x[0]}")
def random_run(request):
    seed, params = request.param
    market = random_market(seed)
    return market, go(market, START, 399, params), params


def test_random_covers_the_rules(random_run):
    _, result, params = random_run
    assert {"filled", "gap"} <= set(result.orders.status)
    assert "untradable" in set(result.orders.status) or params != BASELINE  # 규칙을 켜면 우연히 없는 자료가 하나 있다
    assert result.orders["add"].any()
    assert result.trades.exit_date.notna().sum() > 20
    assert {"holding_corr", "candidate_corr", "account", "trade", "loss"} <= set(result.skips.reason)


def test_ledger_balances_every_day(random_run):
    """현금과 평가액을 주문·거래 기록만으로 다시 계산해 맞춘다."""
    market, result, _ = random_run
    nav = result.nav.set_index("date")
    assert (nav.nav - nav.cash - nav.stock).abs().max() < 1
    assert nav.cash.min() >= 0
    assert (result.orders.shares > 0).all() and (result.trades.units > 0).all()
    assert result.violations == 0

    orders, trades = result.orders[result.orders.status == "filled"], result.trades.dropna(subset="exit_date")
    paid = (orders.units * orders.price * (1 + COST)).groupby(orders.date).sum()
    received = (trades.units * trades.exit_price * (1 - COST)).groupby(trades.exit_date).sum()
    cash = 1e8 + (received.reindex(nav.index, fill_value=0) - paid.reindex(nav.index, fill_value=0)).cumsum()
    assert (cash - nav.cash).abs().max() < 1

    close = market.panel.close.ffill()
    bought = orders.pivot_table(index="date", columns="code", values="units", aggfunc="sum")
    sold = trades.pivot_table(index="exit_date", columns="code", values="units", aggfunc="sum")
    grid = {"index": nav.index, "columns": close.columns}
    units = (bought.reindex(**grid).fillna(0) - sold.reindex(**grid).fillna(0)).cumsum()
    assert units.min().min() > -1e-6
    assert ((units * close.reindex(nav.index)).sum(axis=1) - nav.stock).abs().max() < 1

    still = result.trades[result.trades.exit_date.isna()]
    unrealised = (still.units * (close.iloc[-1][still.code].to_numpy() - still.entry_price) - still.cost).sum()
    assert nav.nav.iloc[-1] == pytest.approx(1e8 + trades.pnl.sum() + unrealised, abs=1)


def test_limits_hold_after_reservation(random_run):
    """판단일마다 보유분과 주문을 더해 네 한도와 유동성·현금을 확인한다."""
    market, result, _ = random_run
    panel, nav = market.panel, result.nav.set_index("date")
    close = panel.close.ffill()
    for decided, orders in result.orders.groupby("decided"):
        now = nav.loc[decided]
        opened = result.trades[(result.trades.entry_date <= decided) & ~(result.trades.exit_date <= decided)]
        filled = result.orders[(result.orders.status == "filled") & (result.orders.date <= decided)]
        amount = {code: filled[(filled.code == code) & (filled.date >= entry)].units.sum() * close.at[decided, code]
                  for code, entry in zip(opened.code, opened.entry_date)}
        new = orders.set_index("code")
        new = new.units * new["limit"]
        amount = pd.Series(amount, dtype=float).add(new, fill_value=0)
        sector = amount.groupby(panel.sector.loc[decided, amount.index].to_numpy()).sum()
        risk = (orders.units * (orders["limit"] - orders.stop)).to_numpy()
        assert (amount[new.index] <= now.nav * 0.10 + 1).all()
        assert (sector[panel.sector.loc[decided, new.index].unique()] <= now.nav * 0.20 + 1).all()
        assert (risk <= now.nav * 0.0075 + 1).all()
        assert risk.sum() + now.planned_risk <= now.nav * 0.025 + 1
        assert new.sum() * (1 + COST) <= now.cash + 1
        i = panel.close.index.get_loc(decided)
        assert (new <= panel.turnover.iloc[i - 20 : i][new.index].median() * 0.0005 + 1).all()


def test_no_look_ahead(random_run):
    market, full, params = random_run
    last = market.panel.close.index[300]
    cut = Market(market.panel.cut(last), market.areas[market.areas.date <= last],
                 *(table.loc[:last] for table in (market.sig20, market.sig60, market.stop)), market.earnings)
    short = go(cut, START, 300, params)

    def same(a, b):
        pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True), check_dtype=False, check_exact=True)

    same(short.nav, full.nav[full.nav.date <= last])
    same(short.orders, full.orders[full.orders.date <= last])
    same(short.skips, full.skips[full.skips.date < last])  # 실행 마지막 날에는 주문을 만들지 않는다
    same(short.trades.dropna(subset="exit_date"), full.trades[full.trades.exit_date <= last])
    still = full.trades[(full.trades.entry_date <= last) & ~(full.trades.exit_date <= last)]
    assert set(short.trades[short.trades.exit_date.isna()].code) == set(still.code)
