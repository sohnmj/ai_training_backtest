from types import SimpleNamespace

import pandas as pd
import pytest
from conftest import make_panel

from bt.config import BASELINE, load_rules
from bt.ledger import Market, run
from bt.metrics import account_metrics, trade_metrics, windows

DAYS = pd.bdate_range("2023-01-02", periods=40)
ORDERS = ["date", "code", "add", "units", "price", "cost", "status"]
TRADES = ["code", "kind", "entry_date", "exit_date", "units", "entry_price", "exit_price", "cost", "pnl", "reason"]


def make_result(nav, stock=0.0, orders=(), trades=(), violations=0):
    """날짜는 행 번호로 적는다. 미청산의 청산일은 None."""
    def day(i):
        return pd.NaT if i is None else DAYS[i]
    table = pd.DataFrame({"date": DAYS[:len(nav)], "nav": nav}).assign(stock=stock)
    orders = pd.DataFrame([(day(i), *rest) for i, *rest in orders], columns=ORDERS)
    trades = pd.DataFrame([(code, kind, day(a), day(b), *rest) for code, kind, a, b, *rest in trades], columns=TRADES)
    return SimpleNamespace(nav=table, orders=orders, trades=trades, violations=violations)


def series(values):
    return pd.Series(values, index=DAYS[:len(values)], dtype=float)


def test_windows():
    # 첫 값은 구간 직전. 창 1(1~10일째) = 110/100-1 = 0.10, 창 2(2~11일째) = 126/105-1 = 0.20
    nav = series([100, 105, 1, 1, 1, 1, 1, 1, 1, 1, 110, 126])
    got = windows(nav, DAYS[1], DAYS[11])
    assert list(got) == pytest.approx([0.10, 0.20])
    assert list(got.index) == [DAYS[10], DAYS[11]]


def test_windows_stay_inside_segment():
    nav = series(range(100, 140))
    # 5~16번째 날이면 거래일 12개, 창은 12-10+1 = 3개. 첫 창 = 114/104-1, 마지막 창 = 116/106-1
    got = windows(nav, DAYS[5], DAYS[16])
    assert list(got) == pytest.approx([10 / 104, 10 / 105, 10 / 106])


def test_first_day_of_run_has_no_window():
    # 직전 순자산이 없으면 첫날 순자산이 기준이 된다. 11개 값 → 창 1개
    assert list(windows(series(range(100, 111)), DAYS[0], DAYS[10])) == pytest.approx([0.10])


def test_segment_without_nav_is_an_error():
    with pytest.raises(ValueError):
        windows(series([100, 101]), DAYS[5], DAYS[9])


def test_mdd_includes_previous_peak():
    # 그 전 고점 200은 쓰지 않는다. 직전 120 → 90 = 25%. 직전을 빼면 100 → 90 = 10%가 된다
    m = account_metrics(make_result([200, 120, 100, 90, 110]), DAYS[2], DAYS[4])
    assert m["mdd"] == pytest.approx(0.25)
    assert m["total_return"] == pytest.approx(110 / 120 - 1)


def test_low10():
    # 창 1~3은 100에서 94, 97, 98.5로 끝나 -6%, -3%, -1.5%. 창 11~13은 그 값에서 100으로 회복해 양수, 나머지는 0
    # 25 x 10% = 2.5 → 3개: (-6 - 3 - 1.5) / 3 = -3.5%   (2개면 -4.5%)
    nav = [100] * 10 + [94, 97, 98.5] + [100] * 22
    m = account_metrics(make_result(nav), DAYS[1], DAYS[34])
    assert len(windows(series(nav), DAYS[1], DAYS[34])) == 25
    assert m["win_low10"] == pytest.approx(-0.035)
    assert m["win_positive"] == pytest.approx(3 / 25)
    assert m["win_median"] == 0


def test_separate_windows():
    # 거래일 25개 → 겹치지 않는 창은 1~10일째와 11~20일째 두 개, 뒤 5일은 버린다
    # 110/100-1 = 10%, 132/110-1 = 20% → 중앙값 15%
    nav = [100] * 10 + [110] * 10 + [132] + [500] * 5
    m = account_metrics(make_result(nav), DAYS[1], DAYS[25])
    assert m["win_median_separate"] == pytest.approx(0.15)


def test_buys_and_turnover():
    orders = [
        (1, "A0", False, 10, 10.0, 0.1, "filled"),   # 구간 전
        (3, "B0", False, 10, 12.0, 0.1, "filled"),   # 120
        (13, "B0", True, 5, 8.0, 0.1, "filled"),     # 증액 40. 신규가 아니다
        (14, "C0", False, 5, None, None, "gap"),
    ]
    trades = [("A0", "20", 1, 5, 10, 10.0, 24.0, 0.2, 139.8, "ma20"),  # 매도 240
              ("B0", "20", 3, 20, 15, 10.0, 30.0, 0.2, 1.0, "ma20")]   # 구간 뒤 매도
    m = account_metrics(make_result([100.0] * 25, 25.0, orders, trades), DAYS[2], DAYS[15])
    assert m["fills"] == 2
    assert m["turnover"] == pytest.approx((120 + 40 + 240) / 2 / 100)
    assert m["avg_stock"] == pytest.approx(0.25)
    # 거래일 2~15 → 창 5개(끝나는 날 11~15). 3일째 매수는 끝이 11, 12인 창에만 들어간다 → 3/5
    assert m["win_nobuy"] == pytest.approx(0.6)


def test_no_trades():
    r = make_result([100.0] * 20)
    m = account_metrics(r, DAYS[1], DAYS[19])
    assert (m["total_return"], m["mdd"], m["turnover"], m["fills"], m["win_nobuy"]) == (0, 0, 0, 0, 1)
    t = trade_metrics(r, make_market(), DAYS[1], DAYS[19])
    assert list(t.index) == ["20", "60"]
    assert (t.completed == 0).all() and (t.unfinished == 0).all()
    for column in ("payoff", "mean_return", "low5", "unfinished_share", "early_stop", "ret10_mean", "ret5_median"):
        assert all(v is None for v in t[column]), column


def test_short_segment_has_no_windows():
    m = account_metrics(make_result([100.0] * 5), DAYS[1], DAYS[4])
    assert m["win_median"] is m["win_low10"] is m["win_positive"] is m["win_nobuy"] is m["win_median_separate"] is None


def make_market(kospi=100.0, **closes):
    """종목별 종가 목록. 적지 않은 뒷날은 마지막 값이 이어진다."""
    close = pd.DataFrame({c: pd.Series(v, index=DAYS[:len(v)], dtype=float).reindex(DAYS) for c, v in closes.items()}, index=DAYS)
    kospi = pd.Series(kospi, index=DAYS, dtype=float)
    return SimpleNamespace(panel=SimpleNamespace(close=close, kospi=kospi))


def fill(day, code, units=10, price=100.0, add=False):
    return (day, code, add, units, price, units * price * 0.001, "filled")  # 편도 0.1%


def trade(code, a, b, pnl, reason="ma20", kind="20", exit_price=100.0):
    return (code, kind, a, b, 10, 100.0, exit_price, 2.0, pnl, reason)  # 매수금액 1,000


def test_completed_trades():
    pnls = [100, 50, -30, -20, 0]  # 손익률 10%, 5%, -3%, -2%, 0%
    codes = "ABCDE"
    trades = [trade(c, 2, 12, p) for c, p in zip(codes, pnls)]
    r = make_result([1.0] * 40, orders=[fill(2, c) for c in codes], trades=trades)
    t = trade_metrics(r, make_market(**{c: [100] for c in codes}), DAYS[1], DAYS[39])
    row = t.loc["20"]
    assert row.completed == 5
    assert row.mean_return == pytest.approx(0.02)       # (10+5-3-2+0)/5
    assert row.payoff == pytest.approx(0.075 / 0.025)   # 평균 이익 7.5%, 평균 손실 2.5%. 0은 어느 쪽도 아니다
    assert row.low5 == pytest.approx(-0.03)             # 5 x 5% = 0.25 → 1개
    assert t.loc["60"].completed == 0


@pytest.mark.parametrize("pnl", [100, -100])
def test_payoff_needs_both_sides(pnl):
    r = make_result([1.0] * 40, orders=[fill(2, "A")], trades=[trade("A", 2, 12, pnl)])
    assert trade_metrics(r, make_market(A=[100]), DAYS[1], DAYS[39]).loc["20"].payoff is None


def test_unfinished_trades_excluded():
    # 구간 5~20
    orders = [fill(3, "A"), fill(5, "B"), fill(6, "C"), fill(15, "C", 5, 110.0, add=True), fill(25, "C", 99, 130.0, add=True), fill(7, "D")]
    trades = [trade("A", 3, 10, 500),    # 구간 전에 진입: 어느 쪽에도 세지 않는다
              trade("B", 5, 20, 100),    # 마지막 날 청산: 완료
              trade("C", 6, 30, 900),    # 구간 뒤 청산: 미완료
              trade("D", 7, None, None, "")]
    r = make_result([1.0] * 40, orders=orders, trades=trades)
    market = make_market(A=[100], B=[100], C=[100] * 20 + [120] + [999], D=[90])
    row = trade_metrics(r, market, DAYS[5], DAYS[20]).loc["20"]
    assert (row.completed, row.unfinished) == (1, 2)
    assert row.mean_return == pytest.approx(0.1)
    assert row.unfinished_share == pytest.approx(2 / 3)
    # C: 15주 x 120 - (1,000 + 550) - 비용 (1 + 0.55) = 248.45. 25일째 증액은 구간 뒤라 뺀다
    # D: 10주 x 90 - 1,000 - 1 = -101
    assert row.unfinished_pnl == pytest.approx(248.45 - 101)


def test_ten_and_five_day_returns():
    # A: 2일째 100에 진입, 10거래일째는 11일째(종가 120), 5거래일째는 6일째(종가 105). 보유 중이라 매수 비용만
    #    10일 = 1.20-1-0.001 = 0.199, 5일 = 0.049
    # B: 2일째 진입, 5일째 90에 청산 → 두 값 모두 0.9 x 0.999 - 1.001 = -0.1019
    # C: 3일째 진입, 12일째 종가 110 → 0.099. 7일째 종가 100 → -0.001
    orders = [fill(2, "A"), fill(8, "A", 10, 118.0, add=True), fill(2, "B"), fill(3, "C")]
    trades = [trade("A", 2, 20, 1), trade("B", 2, 5, -1, exit_price=90.0), trade("C", 3, 20, 1)]
    r = make_result([1.0] * 40, orders=orders, trades=trades)
    market = make_market(A=[100] * 6 + [105] + [100] * 4 + [120, 300], B=[100], C=[100] * 12 + [110, 300])
    # 지수: 1일째 100, 2일째 104, 5거래일째(6, 7일째) 102, 11·12일째 110. A, B는 1일째 100부터, C는 2일째 104부터
    market.panel.kospi.iloc[[2, 6, 7, 11, 12]] = [104, 102, 102, 110, 110]
    row = trade_metrics(r, market, DAYS[1], DAYS[30]).loc["20"]
    a, b, c = 0.199, -0.1019, 0.099
    assert row.ret10_count == 3
    assert row.ret10_mean == pytest.approx((a + b + c) / 3)
    assert row.ret10_median == pytest.approx(c)
    assert row.ret10_by_date == pytest.approx(((a + b) / 2 + c) / 2)  # 신호일 두 개
    ex = [a - 0.10, b - 0.10, c - (110 / 104 - 1)]
    assert row.excess10_mean == pytest.approx(sum(ex) / 3)
    assert row.excess10_median == pytest.approx(c - (110 / 104 - 1))
    assert row.ret5_mean == pytest.approx((0.049 - 0.1019 - 0.001) / 3)
    assert row.ret5_median == pytest.approx(-0.001)
    assert row.excess5_mean == pytest.approx((0.049 - 0.02 - 0.1019 - 0.02 - 0.001 - (102 / 104 - 1)) / 3)


def test_ten_day_return_must_end_inside_segment():
    # 2일째 진입의 10거래일째는 11일째, 3일째 진입은 12일째. 구간이 11일째에 끝나면 B는 이미 청산했어도 뺀다
    r = make_result([1.0] * 40, orders=[fill(2, "A"), fill(3, "B")], trades=[trade("A", 2, 20, 1), trade("B", 3, 5, 1)])
    row = trade_metrics(r, make_market(A=[110], B=[100]), DAYS[1], DAYS[11]).loc["20"]
    assert (row.ret10_count, row.ret5_count) == (1, 2)
    assert row.ret10_mean == pytest.approx(0.099)


def test_early_stop():
    # 진입일이 1일째 → 2일째 진입이면 6일째가 5일째, 7일째는 6일째
    trades = [trade("A", 2, 6, -1, "ma60+stop"), trade("B", 2, 7, -1, "stop"), trade("C", 2, 4, -1, "ma20"),
              trade("D", 2, 3, -1, "open_below_stop"), trade("E", 2, None, None, "")]
    r = make_result([1.0] * 40, orders=[fill(2, c) for c in "ABCDE"], trades=trades)
    row = trade_metrics(r, make_market(**{c: [100] for c in "ABCDE"}), DAYS[1], DAYS[39]).loc["20"]
    assert row.early_stop == pytest.approx(2 / 4)  # 완료 4건 중 A, D


def test_types_are_separate():
    r = make_result([1.0] * 40, orders=[fill(2, "A"), fill(2, "B")],
                    trades=[trade("A", 2, 12, 100), trade("B", 2, 12, -40, kind="60")])
    t = trade_metrics(r, make_market(A=[100], B=[100]), DAYS[1], DAYS[39])
    assert list(t.mean_return) == pytest.approx([0.10, -0.04])


def test_real_ledger_result():
    panel = make_panel()  # 모든 가격 10,000원, 유동성 한도 500만 원 → 500주
    days, codes, t = panel.close.index, panel.close.columns, 100
    panel.close.loc[days[t + 3], "A0"] = panel.open.loc[days[t + 4], "A0"] = 9_400  # 손절선 9,500 이탈 → 다음 시가 매도
    panel.close.loc[days[t + 20], "B0"] = 11_000
    sig20, sig60 = (pd.DataFrame(False, index=days, columns=codes) for _ in range(2))
    sig20.loc[days[t], "A0"] = sig60.loc[days[t + 5], "B0"] = True
    areas = pd.DataFrame([(d, c, 0.8, 0.8, 0.8) for d in days for c in codes], columns=["date", "code", "finance", "trend", "risk"])
    market = Market(panel, areas, sig20, sig60, panel.close * 0.95, SimpleNamespace(status=lambda *_: "ok"))
    result = run(market, BASELINE, load_rules(), days[t], days[t + 20])

    # A0: 470만 - 500만 - 비용 0.165% x (500만 + 470만) = -316,005원, 매수금액의 -6.3201%
    # B0: 미청산. 550만 - 500만 - 8,250 = 491,750원
    table = trade_metrics(result, market, days[t], days[t + 20])
    a, b = table.loc["20"], table.loc["60"]
    assert (a.completed, a.unfinished, b.completed, b.unfinished) == (1, 0, 0, 1)
    assert [a.mean_return, a.ret10_mean] == pytest.approx([-0.063201] * 2)
    assert a.early_stop == 1
    assert b.unfinished_pnl == pytest.approx(491_750)
    m = account_metrics(result, days[t], days[t + 20])
    assert (m["fills"], m["violations"]) == (2, 0)
    assert m["total_return"] == pytest.approx((491_750 - 316_005) / 1e8)
    assert m["turnover"] == pytest.approx((5e6 + 4.7e6 + 5e6) / 2 / 1e8, rel=0.005)  # 평균 순자산은 1억에서 0.5% 안
