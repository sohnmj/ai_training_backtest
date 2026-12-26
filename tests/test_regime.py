"""국면별 매매 규칙: 시장 모드, 경기 민감도, 규모, 과열, 거래정지."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel
from test_ledger import RULES, day, go, make_market, put, reasons
from test_scoring import table
from test_trend import FREE, S, closes, random_trend_market, rising

from bt import ledger
from bt.config import BASELINE, GROUPS, MODES, PREVIOUS, REGIME
from bt.experiment import approved
from bt.finance import FINANCE
from bt.ledger import Market
from bt.regime import confirm, cyclicality, daily_modes, market_modes, overheated, size_ranks
from bt.regime_test import by_mode
from bt.scoring import points, rank_points
from bt.trend_test import gap_over

RP, G1, G2, G3 = REGIME.values()
ATTACK, NEUTRAL, DEFENSE = "공격", "중립", "방어"


def test_settings():
    assert RP == replace(PREVIOUS, halt_fix=True)
    assert [(p.halt_fix, p.modes, p.groups, p.overheat) for p in REGIME.values()] == [
        (True, False, False, False), (True, True, False, False), (True, True, True, False), (True, True, True, True)]
    assert all(replace(p, halt_fix=False, modes=False, groups=False, overheat=False) == PREVIOUS for p in REGIME.values())
    assert not (BASELINE.halt_fix or BASELINE.modes or BASELINE.groups or BASELINE.overheat)
    assert all(sum(weights) == 100 for weights, _ in GROUPS.values())


def test_only_fixed_settings_are_approved():
    for p in REGIME.values():
        assert approved(p, "2026-12-24") and approved(replace(p, roundtrip_cost=0.005), "2026-12-24")
        assert not approved(p, "2026-12-25") and not approved(replace(p, cut=55), "2026-12-24")
    assert not approved(replace(RP, overheat=True), "2026-12-24")


# 1. 시장 모드


def test_mode_order():
    """나빠지면 그날, 좋아지면 셋째 날에 바뀐다."""
    a, n, d = ATTACK, NEUTRAL, DEFENSE
    assert confirm([n, a, a, a, n, d, d]) == [n, n, n, a, n, d, d]
    assert confirm([a, a, n, a, a, a]) == [n, n, n, n, n, a]        # 이어지지 않으면 다시 센다
    assert confirm([d, a, n, a, n]) == [d, d, d, a, n]              # 셋째 날의 판정으로 바꾼다
    assert confirm([d, a, a, n, a, a, a]) == [d, d, d, n, n, n, a]  # 중립이 된 뒤 공격은 새로 센다
    assert confirm([d, n, d, n, n, n]) == [d, d, d, d, d, n]


def market(kospi, up=1.0, codes=10):
    """코스피 종가와, 마지막 날 60일선 위에 있는 종목 비율."""
    panel = make_panel(len(kospi), [f"{n}0" for n in range(codes)])
    panel.kospi[:] = kospi
    panel.close.iloc[-1] = np.where(np.arange(codes) < up * codes, 10_100.0, 9_900.0)
    return panel


def last(kospi, **options):
    return daily_modes(market(kospi, **options)).iloc[-1]


def test_daily_stages():
    flat, days = np.full(300, 2_500.0), np.arange(300)
    up, down = 2_000 + 2.0 * days, 3_000 - 2.0 * days
    assert last(flat) == NEUTRAL       # 횡보
    assert last(up) == ATTACK          # 강한 상승
    assert last(down) == DEFENSE       # 강한 하락 ①: 하락 중인 120일선 아래
    assert last(np.where(days == 299, up * 0.97, up)) == NEUTRAL   # 20일선 아래, 20일선 상승, 하락폭 5% 미만, 60일선 아래: 횡보
    assert last(np.where(days == 299, up - 25, up)) == ATTACK      # 20일선 아래여도 60일선과 120일선 위: 일반 상승
    assert last(np.where(days >= 290, up - 6 * (days - 289), up)) == NEUTRAL  # 20일선 아래이고 20일선 하락: 조정
    assert (daily_modes(market(up[:139])) == NEUTRAL).all()        # 120일선의 20거래일 전 값이 없다
    assert last(up[:140]) == ATTACK


def test_crash_by_drawdown():
    days = np.arange(300)
    up = 2_000 + 2.0 * days
    fall = lambda size: np.where(days >= 280, up[279] * (1 - size * (days - 279) / 20), up)
    # 60일선이 120일선 위라 하락폭 15%가 있어야 강한 하락이다. 폭락 전이라 공포 조건은 하락폭 하나뿐이다
    assert (last(fall(0.16)), last(fall(0.14))) == (DEFENSE, NEUTRAL)


@pytest.mark.parametrize("drop, up, daily, mode", [
    (0.10, 0.2, 0, DEFENSE), (0.099, 0.2, 0, NEUTRAL), (0.10, 0.3, 0, NEUTRAL),  # 시장 폭 30%는 공포가 아니다
    (0.10, 1.0, 0.03, DEFENSE), (0.10, 1.0, 0.029, NEUTRAL), (0.05, 0.2, 0.03, DEFENSE)])
def test_fear_needs_two(drop, up, daily, mode):
    kospi = np.full(300, 2_500.0)
    kospi[-30:] = 2_500 * (1 - drop) / (1 - daily)  
    kospi[-1] = 2_500 * (1 - drop)
    kospi[:200] = 2_000  # 120일선은 오른다
    assert last(kospi, up=up) == mode


def test_breadth_counts_listed_names_with_average():
    kospi = np.full(300, 2_500.0)
    kospi[:140], kospi[-30:] = 2_000, 2_250
    panel = market(kospi, up=0.3)
    assert daily_modes(panel).iloc[-1] == NEUTRAL  # 10개 중 3개
    panel.raw_close.iloc[-1, 0] = np.nan           # 상장돼 있지 않다: 9개 중 2개
    assert daily_modes(panel).iloc[-1] == DEFENSE
    panel.close.iloc[-10, 5:] = np.nan             # 60일선이 없다: 4개 중 2개
    assert daily_modes(panel).iloc[-1] == NEUTRAL


# 2. 모드별 주문


def fix(monkeypatch, mode, group=None, small=False, hot=False, hot_sector=False):
    """원장이 쓰는 모드·그룹·규모·과열을 정한 값으로 바꾼다. mode는 하나 또는 {판단일 뒤 며칠째부터: 모드}."""
    changes = mode if isinstance(mode, dict) else {-S: mode}

    def modes(panel):
        out = pd.Series(NEUTRAL, index=panel.close.index, dtype=object)
        for i, value in changes.items():
            out.iloc[S + i :] = value
        return out

    def same(value):
        return lambda panel: pd.DataFrame(value, index=panel.close.index, columns=panel.close.columns)

    monkeypatch.setattr(ledger, "market_modes", modes)
    monkeypatch.setattr(ledger, "size_ranks", same(np.nan if small == "없음" else 101.0 if small else 100.0))
    if group:
        monkeypatch.setattr(ledger, "cyclicality", same(group))
    if hot or hot_sector:
        monkeypatch.setattr(ledger, "overheated", lambda panel: (same(hot)(panel), same(hot_sector)(panel)))


def buy(panel, params, stop=0.95, last=S + 12, rules=RULES, signal=((S, "A0", "20"),), scores=80):
    return go(make_market(panel, signal, stop=stop, scores=scores), S, last, params, rules)


def sizes(result):
    return list(zip(result.orders.shares, result.sizes.limit, result.sizes.strong))


def test_strong_name_limits_by_mode(monkeypatch):
    """종가 12,600원, 60일선 12,305원."""
    panel = rising()
    fix(monkeypatch, ATTACK)
    result = buy(panel, G1)
    assert sizes(result) == [(1_984, "name", True)] and result.violations == 0  # 25,000,000 / 12,600
    fix(monkeypatch, NEUTRAL)
    result = buy(panel, G1)
    assert result.orders["limit"].tolist() == [12_700]  # 12,726원을 호가 50원으로 내린다
    assert sizes(result) == [(787, "name", True)] and result.violations == 0    # 10,000,000 / 12,700
    fix(monkeypatch, DEFENSE)
    result = buy(panel, G1)
    assert result.orders.empty and reasons(result) == {"A0": "mode"}


def test_trade_risk_by_mode(monkeypatch):
    panel = make_panel()
    panel.turnover[:] = 1e12
    fix(monkeypatch, ATTACK)
    assert sizes(buy(panel, G1, stop=0.90)) == [(1_500, "trade", False)]  # 1,500,000 / 1,000
    fix(monkeypatch, NEUTRAL)
    result = buy(panel, G1, stop=0.90)
    assert sizes(result) == [(681, "trade", False)]  # 750,000 / (10,100 - 9,000)
    assert buy(panel, RP, stop=0.90).orders.shares.tolist() == [681]


def test_strong_name_keeps_trade_risk_in_neutral(monkeypatch):
    panel = rising()
    panel.close.iloc[S], panel.raw_close.iloc[S] = 14_000, 14_000
    fix(monkeypatch, NEUTRAL)
    result = buy(panel, G1)
    line = panel.close.iloc[S - 59 : S + 1, 0].mean()
    assert sizes(result) == [(int(750_000 / (14_100 - line)), "trade", True)] and result.violations == 0
    fix(monkeypatch, ATTACK)
    assert sizes(buy(panel, G1)) == [(1_785, "name", True)]  # 거래당 위험을 보지 않는다


def test_account_sector_and_liquidity_by_mode(monkeypatch):
    codes = ("A0", "B0", "C0", "D0")
    signal = [(S, c, "20") for c in codes]
    fix(monkeypatch, ATTACK)
    result = buy(rising(codes), G1, rules=FREE, signal=signal)
    amount = (result.orders.units * result.orders["limit"]).to_numpy()
    assert result.sizes.limit.tolist()[:2] == ["name", "name"] and 49_900_000 < amount.sum() <= 50_000_000  # 업종 50%
    panel = make_panel(300, codes)
    panel.turnover[:] = 1e12
    for n, code in enumerate(codes):
        panel.sector[code] = f"업종{n}"
        panel.close.iloc[S - 30 - n, n] = 10_010  # 움직이지 않으면 상관을 계산할 수 없다
    result = buy(panel, G1, stop=0.5, rules=FREE, signal=signal)
    assert result.sizes.limit.tolist() == ["trade"] * 4  # 1.5% × 4 < 10%
    panel.turnover[:] = 1e10
    assert sizes(buy(panel, G1))[0][:2] == (2_000, "liquidity")  # 100억의 0.2%
    fix(monkeypatch, NEUTRAL)
    assert sizes(buy(panel, G1))[0][:2] == (495, "liquidity")    # 100억의 0.05% / 10,100
    panel.turnover[:] = 1e12
    assert buy(panel, G1, stop=0.5, rules=FREE, signal=signal).sizes.limit.tolist() == ["trade"] * 3 + ["account"]  # 2.5%


def test_account_limit_is_10_percent_in_attack(monkeypatch):
    codes = [f"{c}0" for c in "ABCDEFGH"]
    panel = make_panel(300, codes)
    panel.turnover[:] = 1e12
    panel.sector[:] = np.tile(np.array(codes, dtype=object), (300, 1))
    for n in range(8):
        panel.close.iloc[S - 30 - n, n] = 10_010
    fix(monkeypatch, ATTACK)
    result = buy(panel, G1, stop=0.8, rules=FREE, signal=[(S, c, "20") for c in codes])
    assert result.sizes.limit.tolist() == ["trade"] * 6 + ["account"]  # 1.5% × 6 + 1%
    assert result.violations == 0


def test_cut_by_mode(monkeypatch):
    for mode, score, skipped in ((ATTACK, 60, False), (ATTACK, 59.9, True), (NEUTRAL, 65, False), (NEUTRAL, 64.9, True)):
        fix(monkeypatch, mode)
        assert reasons(buy(rising(), G1, scores=score)) == ({"A0": "cut"} if skipped else {})


def test_neutral_buys_only_top_100(monkeypatch):
    for small in (True, "없음"):
        fix(monkeypatch, NEUTRAL, small=small)
        assert reasons(buy(rising(), G1)) == {"A0": "size"}
        fix(monkeypatch, ATTACK, small=small)
        assert buy(rising(), G1).orders.shares.tolist() == [1_984]  # 규모별 종목 한도는 G2부터다


def test_order_type_and_stop_by_mode(monkeypatch):
    panel = rising()
    panel.high[:], panel.low[:] = panel.close + 50, panel.close - 50  # ATR 100원
    put(panel, S + 1, open=13_860)
    fix(monkeypatch, {-S: ATTACK, 1: DEFENSE})  # 다음 날 모드가 바뀌어도 취소하지 않는다
    order = buy(panel, G1).orders.iloc[0]
    assert (order.status, order.price, order["limit"]) == ("filled", 13_860, 12_600)
    assert order.stop == pytest.approx(12_600 * 0.95 - 100)  # 5일 최저가 - 1.5 ATR
    fix(monkeypatch, {-S: NEUTRAL, 1: ATTACK})
    order = buy(panel, G1).orders.iloc[0]
    assert (order.status, order["limit"], order.stop) == ("gap", 12_700, pytest.approx(12_600 * 0.95))
    put(panel, S + 1, open=12_600 * 1.295)
    fix(monkeypatch, ATTACK)
    assert buy(panel, G1).orders.status.tolist() == ["limit_up"]


def test_adding_follows_the_day(monkeypatch):
    panel, signal = rising(), [(S, "A0", "20"), (S + 8, "A0", "20")]
    panel.turnover[:] = 1e9
    fix(monkeypatch, ATTACK)
    assert buy(panel, G1, signal=signal).orders["add"].tolist() == [False, True]
    fix(monkeypatch, {-S: ATTACK, 8: DEFENSE})
    result = buy(panel, G1, signal=signal)
    assert result.orders["add"].tolist() == [False] and reasons(result) == {"A0": "mode"}
    closes(panel, {8: 12_590})
    fix(monkeypatch, ATTACK)
    assert reasons(buy(panel, G1, signal=signal)) == {"A0": "loss"}


def test_limits_shrink_but_holdings_stay(monkeypatch):
    """공격 모드에서 25%까지 산 종목은 중립 모드에서 팔지 않고, 더 사지도 않는다. 위반으로 세지도 않는다."""
    panel = rising()
    fix(monkeypatch, {-S: ATTACK, 5: NEUTRAL})
    result = buy(panel, G1, rules=FREE, signal=[(S, "A0", "20"), (S + 8, "A0", "20"), (S + 8, "B0", "20")])
    assert result.trades.exit_date.isna().all() and result.violations == 0
    assert reasons(result) == {"A0": "name", "B0": "sector"}


def test_violations_use_mode_and_group_limits(monkeypatch):
    """한도 계산을 일부러 넓혀 주문이 모드·그룹 한도를 넘으면 센다."""
    real = ledger.buy_amount
    monkeypatch.setattr(ledger, "buy_amount", lambda *a: real(*a[:-1], a[-1] | {"name_limit": 0.20, "account_risk": 1}))
    panel = rising()
    for params, mode, group, count in ((G1, ATTACK, None, 0), (G1, NEUTRAL, None, 1), (G2, ATTACK, "방어", 1), (G2, ATTACK, "혼합", 0)):
        fix(monkeypatch, mode, group)
        assert buy(panel, params).violations == count
    fix(monkeypatch, ATTACK, "혼합", small=True)
    assert buy(panel, G2).violations == 1  # 25%의 절반
    monkeypatch.setattr(ledger, "buy_amount", lambda *a: (24_000_000, "name"))
    panel.close.iloc[S], panel.raw_close.iloc[S] = 14_000, 14_000
    fix(monkeypatch, ATTACK)
    assert buy(panel, G1).violations == 0
    fix(monkeypatch, NEUTRAL)
    assert buy(panel, G1).violations == 4  # 거래당 위험, 계좌 위험, 종목, 업종


# 3. 모드와 그룹별 매도


def sale(panel, params, **options):
    trade = buy(panel, params, **options).trades.iloc[0]
    return (None, "") if pd.isna(trade.exit_date) else (panel.close.index.get_loc(trade.exit_date) - S, trade.reason)


@pytest.mark.parametrize("params, group, exit_day, reason", [
    (G1, None, 6, "ma60"), (G2, "민감(전기전자)", 8, "ma60"), (G2, "민감(기타)", 6, "ma60"), (G2, "방어", 6, "ma60"), (G2, "혼합", 4, "stop")])
def test_attack_exit_days(monkeypatch, params, group, exit_day, reason):
    panel = rising()
    closes(panel, dict.fromkeys(range(3, 13), 12_000))
    fix(monkeypatch, ATTACK, group)
    assert sale(panel, params, stop=0.99) == (exit_day, reason)
    put(panel, slice(37, 41), close=30_000)  # S+4일부터 224일선이 20거래일 전보다 낮다
    if group != "혼합":
        assert sale(panel, params, stop=0.99) == (5, "ma60")


def test_mixed_group_uses_ma20_in_attack_only(monkeypatch):
    panel = rising(("A0", "B0", "C0"))
    panel.kospi[:] = 2_500.0  # 종목은 오르고 코스피는 그대로라 강한 업종이다
    closes(panel, dict.fromkeys(range(3, 13), 12_430))  # 60일선 위, 20일선 아래
    for mode, group, out in ((ATTACK, "혼합", (5, "ma20")), (ATTACK, "방어", (None, "")), (NEUTRAL, "혼합", (None, ""))):
        fix(monkeypatch, mode, group)
        assert sale(panel, G2, last=S + 8) == out


@pytest.mark.parametrize("weak, out", [(False, (None, "")), (True, (5, "ma20"))])
def test_neutral_ma20_only_in_weak_sector(monkeypatch, weak, out):
    panel = rising(("A0", "B0", "C0"))
    panel.kospi[:] = 2_500 * (1.002 if weak else 1.0) ** np.arange(300)
    closes(panel, dict.fromkeys(range(3, 13), 12_430))
    fix(monkeypatch, NEUTRAL)
    assert sale(panel, G1, stop=0.99, last=S + 8) == out  # 손절선 12,474원은 쓰지 않는다


def test_neutral_sells_after_two_days_below_ma60(monkeypatch):
    panel = rising(("A0", "B0", "C0"))
    closes(panel, dict.fromkeys(range(3, 13), 12_000))
    fix(monkeypatch, NEUTRAL)
    assert sale(panel, G1) == (5, "ma60")


def test_defense_uses_every_rule(monkeypatch):
    panel = rising()
    panel.high[:], panel.low[:] = panel.close + 50, panel.close - 50
    fix(monkeypatch, {-S: ATTACK, 1: DEFENSE})
    closes(panel, dict.fromkeys(range(3, 13), 12_430))
    assert sale(panel, G1, last=S + 8) == (5, "ma20")
    assert sale(panel, G1, stop=0.999, last=S + 8) == (4, "stop")  # 손절선 12,487원
    panel = rising()
    panel.high[:], panel.low[:] = panel.close + 50, panel.close - 50
    put(panel, S + 3, close=12_220, low=12_170, high=12_270)  # 최고 종가 12,620원에서 3 × ATR(약 125원) 넘게 하락
    assert sale(panel, G1, last=S + 8) == (4, "trail")
    fix(monkeypatch, ATTACK)
    assert sale(panel, G1, last=S + 8) == (None, "")


def test_other_names_keep_r_rules(monkeypatch):
    panel = make_panel()
    put(panel, slice(S + 3, None), close=9_900)
    for mode in (ATTACK, NEUTRAL):
        fix(monkeypatch, mode)
        assert sale(panel, G1) == (5, "ma60+ma20")
        assert sale(panel, G1, stop=0.995) == (4, "stop")  # ATR이 0이라 손절선은 9,950원이다
        assert sale(panel, RP, stop=0.995) == (4, "stop")


def test_days_below_are_counted_across_modes(monkeypatch):
    panel = rising(("A0", "B0", "C0"))
    closes(panel, dict.fromkeys(range(3, 13), 12_000))
    fix(monkeypatch, {-S: ATTACK, 4: NEUTRAL})  # 공격 모드에서 센 하루를 이어 센다
    assert sale(panel, G1) == (5, "ma60")
    fix(monkeypatch, {-S: NEUTRAL, 4: ATTACK})
    assert sale(panel, G1) == (6, "ma60")


@pytest.mark.parametrize("params, first, group, sold", [
    (G1, ATTACK, None, False), (G1, NEUTRAL, None, False), (G1, DEFENSE, None, True), (G2, ATTACK, "혼합", True), (G2, ATTACK, "방어", False)])
def test_open_below_stop_follows_the_entry_day(monkeypatch, params, first, group, sold):
    panel = rising()
    put(panel, S + 1, open=11_800)  # 손절선 11,970원
    fix(monkeypatch, {-S: ATTACK, 1: first}, group)
    assert sale(panel, params) == ((2, "open_below_stop") if sold else (None, ""))


# 4. 경기 민감도와 규모


def test_groups_follow_the_day_sector():
    panel = make_panel(3, ("A0", "B0", "C0", "D0"))
    panel.sector.iloc[:] = [["전기·전자", "화학", "통신", "제약"]] * 3
    panel.sector.iloc[1] = ["광업", "음식료·담배", "전기·가스", "농업, 임업 및 어업"]
    panel.sector.iloc[2] = [np.nan, "금속", "모르는 업종", "IT 서비스"]
    assert cyclicality(panel).to_numpy().tolist() == [["민감(전기전자)", "민감(기타)", "방어", "혼합"], ["민감(기타)", "방어", "방어", "혼합"],
                                                      ["혼합", "민감(기타)", "혼합", "혼합"]]


def test_group_table_is_the_fixed_one():
    assert {name: (weights, set(sectors)) for name, (weights, sectors) in GROUPS.items()} == {
        "민감(전기전자)": ((30, 40, 30), {"전기·전자"}),
        "민감(기타)": ((30, 30, 40), {"화학", "유통", "운송장비·부품", "금속", "기계·장비", "건설", "운송·창고", "섬유·의류", "비금속", "종이·목재", "기타제조", "광업"}),
        "방어": ((50, 20, 30), {"음식료·담배", "전기·가스", "통신"}), "혼합": ((40, 30, 30), set())}


def test_group_ranks_are_blended():
    rng = np.random.default_rng(0)
    values = table(**{name: rng.permutation(np.arange(1.0, 20)) for name in [*FINANCE, "ma_gap", "downside_vol"]})
    group = np.array(["방어"] * 9 + ["혼합"] * 10)  # 9개는 전체 순위만 쓴다
    whole, got = points(values), points(values, group)
    pd.testing.assert_frame_equal(got.iloc[:9], whole.iloc[:9])
    better = values.debt_ratio * -1  # 부채비율은 낮을수록 좋다
    assert np.allclose(got.debt_ratio.iloc[9:], (whole.debt_ratio.iloc[9:] + rank_points(better.iloc[9:])) / 2)
    assert np.allclose(got.op_margin.iloc[9:], (whole.op_margin.iloc[9:] + rank_points(values.op_margin.iloc[9:])) / 2)
    other = [name for name in values if name not in FINANCE]
    pd.testing.assert_frame_equal(got[other], whole[other])


def test_exceptions_apply_after_blending():
    n = 12
    values = table(earnings_yield=[-0.1, 0.0] + [0.1 * k for k in range(1, n - 1)],
                   interest_cover=[np.inf, np.inf, -np.inf] + [float(k) for k in range(n - 3)])
    got = points(values, np.array(["혼합"] * n))
    assert got.earnings_yield.iloc[:2].tolist() == [0, 0]
    assert got.interest_cover.iloc[:3].tolist() == [1, 1, 0]


def test_weights_by_group_and_size(monkeypatch):
    panel = rising()
    market = make_market(panel, [(S, "A0", "20")])
    market.areas = market.areas.assign(finance=0.9, trend=0.5, risk=0.2)
    for group, small, score in (("민감(전기전자)", False, 53), ("민감(기타)", False, 50), ("방어", False, 61), ("혼합", False, 57),
                                ("혼합", True, 50), ("방어", True, 54), ("민감(전기전자)", "없음", 46)):
        fix(monkeypatch, ATTACK, group, small)
        account = ledger.Account(market, G2, RULES)
        assert account.score[S, 0] == pytest.approx(score)


@pytest.mark.parametrize("group, small, shares", [("혼합", False, 1_984), ("방어", False, 1_190), ("혼합", True, 992), ("방어", True, 595)])
def test_name_limit_by_group_and_size(monkeypatch, group, small, shares):
    fix(monkeypatch, ATTACK, group, small)  # 25%, 15%, 12.5%, 7.5%
    result = buy(rising(), G2)
    assert sizes(result) == [(shares, "name", True)] and result.violations == 0
    if group == "방어" and not small:
        fix(monkeypatch, NEUTRAL, group)
        assert buy(rising(), G2).orders.shares.tolist() == [787]


def test_cyclical_names_are_not_bought_in_neutral(monkeypatch):
    fix(monkeypatch, NEUTRAL, "민감(기타)")
    assert reasons(buy(rising(), G2)) == {"A0": "cyclical"}
    assert len(buy(rising(), G1).orders) == 1
    fix(monkeypatch, ATTACK, "민감(기타)")
    assert len(buy(rising(), G2).orders) == 1


def size_panel():
    """2022-01-03부터 300 평일. A0은 보통주, B5는 우선주다."""
    panel = make_panel(300, ("A0", "B5", "C0", "D0"))
    panel.marcap[:] = np.array([3e12, 9e12, 2e12, 1e12])
    return panel


def test_size_changes_on_first_day_of_march_and_september():
    panel = size_panel()
    panel.marcap.loc["2022-06-01":"2022-08-31", "D0"] = 4e12
    ranks = size_ranks(panel)
    assert ranks.loc[:"2022-02-28"].isna().all().all()
    assert ranks["B5"].isna().all()  # 보통주가 아니다
    assert (ranks.loc["2022-03-01":"2022-08-31", ["A0", "C0", "D0"]] == [1, 2, 3]).all().all()
    assert (ranks.loc["2022-09-01":"2023-02-24", ["A0", "C0", "D0"]] == [2, 3, 1]).all().all()


def test_size_uses_three_full_months():
    panel = size_panel()
    panel.marcap.loc["2022-05-31", "D0"] = panel.marcap.loc["2022-09-01", "D0"] = 1e18  # 앞선 3개 달 밖이다
    assert size_ranks(panel).at["2022-09-01", "D0"] == 3
    panel.marcap.loc["2022-06-01":"2022-08-30", "D0"] = np.nan  # 새로 상장한 종목은 상장된 날의 평균
    panel.marcap.loc["2022-08-31", "D0"] = 5e12
    assert size_ranks(panel).at["2022-09-01", "D0"] == 1
    panel.marcap.loc["2022-09-01":, "A0"] = np.nan  # 변경일에 상장돼 있지 않으면 뺀다
    assert size_ranks(panel).loc["2022-09-01", ["A0", "C0"]].isna().tolist() == [True, False]


# 5. 과열


def hot_panel():
    """B0~F0는 같은 업종. 마지막 날 최근 5일 회전율이 2배이고 20일 수익률이 20%인 종목이 과열이다."""
    panel = make_panel(40, [f"{c}0" for c in "ABCDEF"])
    panel.sector["A0"] = "유통"
    return panel


def heat(panel, codes, times=2.0, gain=1.2):
    for code in codes:
        panel.turnover.loc[panel.turnover.index[-5:], code] = 1e10 * times
        panel.close.loc[panel.close.index[-1], code] = 10_000 * gain


def last_hot(panel):
    return [table.iloc[-1].tolist() for table in overheated(panel)]


def test_hot_name():
    panel = hot_panel()
    heat(panel, ["A0"])
    heat(panel, ["B0"], times=1.99)
    heat(panel, ["C0"], gain=1.199)
    assert last_hot(panel)[0] == [True] + [False] * 5
    panel.volume.iloc[-25, 0] = 0  # 25거래일 안에 거래가 없는 날
    assert not last_hot(panel)[0][0]
    panel.volume.iloc[-25, 0], panel.volume.iloc[-26, 0] = 1e6, 0
    assert last_hot(panel)[0][0]
    panel.marcap.iloc[-5:, 0] *= 2  # 시가총액으로 나눈 회전율이다
    assert not last_hot(panel)[0][0]


def test_hot_sector():
    panel = hot_panel()
    heat(panel, ["B0", "C0"])
    assert last_hot(panel)[1] == [False] * 6
    heat(panel, ["D0"])
    assert last_hot(panel)[1] == [False] + [True] * 5
    panel.volume.iloc[-3, 5] = 0  # 유효 종목이 4개다
    assert last_hot(panel)[1] == [False] * 6
    codes = [f"{n:02}0" for n in range(16)]
    for count in (15, 16):  # 3 ÷ 15 = 20%
        panel = make_panel(40, codes[:count])
        heat(panel, codes[:3])
        assert last_hot(panel)[1] == [count == 15] * count


@pytest.mark.parametrize("option, reason", [({"hot": True}, "hot"), ({"hot_sector": True}, "hot_sector")])
def test_hot_names_are_not_bought_or_added(monkeypatch, option, reason):
    fix(monkeypatch, ATTACK, "방어", **option)
    assert reasons(buy(rising(), G3)) == {"A0": reason}
    assert len(buy(rising(), G2).orders) == 1


@pytest.mark.parametrize("mode", [ATTACK, NEUTRAL, DEFENSE])
def test_hot_name_is_sold_on_first_day_below_ma20(monkeypatch, mode):
    panel = rising(("A0", "B0", "C0"))
    panel.high[:], panel.low[:] = panel.close + 200, panel.close - 200
    closes(panel, dict.fromkeys(range(3, 13), 12_430))
    fix(monkeypatch, {-S: ATTACK, 1: mode}, "방어")

    def hot(panel):
        table = pd.DataFrame(False, index=panel.close.index, columns=panel.close.columns)
        table.iloc[S + 1 :] = True
        return table, table & False

    monkeypatch.setattr(ledger, "overheated", hot)
    assert sale(panel, G3, last=S + 8) == (4, "hot")


# 6. 거래정지


def halt_panel():
    """A0을 산 뒤 거래가 멈춘다. B0은 A0과 상관이 낮다."""
    panel = make_panel()
    rng = np.random.default_rng(1)
    panel.close[:] = panel.raw_close[:] = (10_000 * np.exp(rng.normal(0, 0.001, (300, 2)))).round()
    panel.close.iloc[102:, 0] = 10_050.0
    panel.volume.iloc[102:, 0] = 0
    return panel


def halted(params, panel, held=("A0",)):
    signal = [(100, c, "20") for c in held] + [(180, "B0", "20")]
    return go(make_market(panel, signal, stop=0.9), 100, 185, params)


def test_halted_holding_is_left_out_of_correlation():
    panel = halt_panel()
    assert reasons(halted(PREVIOUS, panel)) == {"B0": "holding_corr"}
    result = halted(RP, panel)
    assert reasons(result) == {} and result.orders.code.tolist() == ["A0", "B0"]


def test_unknown_correlation_still_blocks():
    panel = halt_panel()
    panel.volume.iloc[180, 0] = 1  # 판단일에는 거래됐지만 60일 동안 움직이지 않았다
    assert reasons(halted(RP, panel)) == {"B0": "holding_unknown"}
    codes = ("A0", "B0", "C0")  # C0은 B0과 똑같이 움직인다. 높은 상관이 하나라도 있으면 그쪽으로 센다
    wide = make_panel(300, codes)
    wide.close[:] = wide.raw_close[:] = panel.close[["A0", "B0", "B0"]].to_numpy()
    wide.volume["A0"] = panel.volume["A0"]
    result = go(make_market(wide, [(100, "A0", "20"), (178, "C0", "20"), (180, "B0", "20")], stop=0.9), 100, 185, RP)
    assert reasons(result) == {"B0": "holding_corr"}


# 전체 성질


def regime_market(seed):
    """모드, 그룹, 규모, 과열이 모두 나오는 난수 자료."""
    market = random_trend_market(seed)
    panel, rng = market.panel, np.random.default_rng(seed + 200)
    panel.kospi[:] = 2_500 * np.exp(np.cumsum(rng.normal(0.0006, 0.01, 450) + 0.004 * np.sin(np.arange(450) / 25)))
    sectors = ["전기·전자", "화학", "통신", "제약", "금속"]
    panel.sector[:] = np.array([sectors[n % 5] for n in range(30)], dtype=object)
    for table in vars(panel).values():
        if isinstance(table, pd.DataFrame):
            table.columns = [f"{n:03}0" for n in range(30)]
    for table in (market.sig20, market.sig60, market.stop):
        table.columns = panel.close.columns
    market.areas["code"] += "0"
    panel.marcap[:] = 1e12 * np.arange(1, 31)
    return market


@pytest.fixture
def few_large(monkeypatch):
    """종목이 30개뿐이라 15위 밖을 101위 밖으로 본다."""
    monkeypatch.setattr(ledger, "size_ranks", lambda panel: size_ranks(panel) + 85)


@pytest.mark.parametrize("params", [RP, G1, G2, G3], ids=list(REGIME))
@pytest.mark.parametrize("seed", range(4))
def test_ledger_properties(seed, params, few_large):
    market = regime_market(seed)
    full = go(market, 80, 449, params)
    nav = full.nav.set_index("date")
    assert full.violations == 0 and nav.cash.min() >= 0 and len(full.orders) > 10
    account = ledger.Account(market, params, RULES)
    mode = market_modes(market.panel)
    if params.modes:
        assert {ATTACK, NEUTRAL, DEFENSE} == set(mode[80:])
        assert DEFENSE not in set(mode[full.orders.decided])

    days, codes = market.panel.close.index, market.panel.close.columns
    limits = lambda day, code, strong: account.limits(days.get_loc(day), codes.get_loc(code), strong)
    planned = replace_prices(full)
    assert gap_over(planned, market.panel, params, limits)["합계(중복 제외)"] == 0  # 따로 계산한 위반 검사

    later = market.panel.cut(days[-1])  # 351번째 날부터의 자료를 모두 바꿔도 그 전날까지의 결과는 같다
    for name in ("open", "high", "low", "close", "raw_close", "volume", "turnover"):
        getattr(later, name).iloc[351:] *= 3
    later.kospi.iloc[351:] /= 2
    later.marcap.iloc[351:] = later.marcap.iloc[351:, ::-1].to_numpy()
    later.sector.iloc[351:] = "다른 업종"
    other = go(Market(later, market.areas, market.sig20, market.sig60, market.stop, market.earnings), 80, 449, params)
    for name, column in (("nav", "date"), ("orders", "date"), ("skips", "date"), ("sizes", "decided")):
        a, b = (getattr(r, name) for r in (full, other))
        pd.testing.assert_frame_equal(a[a[column] <= days[350]], b[b[column] <= days[350]], check_exact=True)


def replace_prices(result):
    """체결가 대신 주문가로 샀다고 본 결과."""
    orders = result.orders.assign(price=result.orders["limit"] * (1 + 1e-12))
    return replace(result, orders=orders)


@pytest.mark.parametrize("seed", range(3))
def test_truncated_data_gives_same_judgements(seed):
    panel = regime_market(seed).panel
    short = panel.cut(panel.close.index[350])
    until = short.close.index[-1]
    pd.testing.assert_series_equal(market_modes(short), market_modes(panel)[:until])
    pd.testing.assert_frame_equal(size_ranks(short), size_ranks(panel)[:until])
    for a, b in zip(overheated(short), overheated(panel)):
        pd.testing.assert_frame_equal(a, b[:until])


def test_mode_limits_are_the_fixed_ones():
    assert MODES == {ATTACK: {"cut": 60, "account_risk": 0.10, "name_limit": 0.25, "sector_limit": 0.50, "trade_risk": 0.015, "liquidity_limit": 0.002},
                     NEUTRAL: {"cut": 65, "account_risk": 0.025}, DEFENSE: {}}
    assert (RULES["name_limit"], RULES["sector_limit"], RULES["trade_risk"], RULES["liquidity_limit"]) == (0.10, 0.20, 0.0075, 0.0005)


def test_report_splits_trades_by_decision_day_mode(monkeypatch):
    panel = rising()
    closes(panel, dict.fromkeys(range(3, 13), 12_000))
    fix(monkeypatch, {-S: ATTACK, 1: DEFENSE})
    result = buy(panel, G1)
    mode = pd.Series(ATTACK, index=panel.close.index, dtype=object)
    mode.iloc[S + 1 :] = DEFENSE
    entries, exits = by_mode(result, panel, mode)
    assert [row[:2] for row in entries] == [[ATTACK, "1건"]]
    assert [row[:3] for row in exits] == [[DEFENSE, "최고 종가 − 3×ATR", "1건"]]
