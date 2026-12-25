import math

import pandas as pd
import pytest

from bt.config import load_rules
from bt.sizing import TICKS_NEW, TICKS_OLD, buy_amount, limit_price, shares

RULES = load_rules()


def amount(**kw):
    args = dict(nav=100_000_000, distance=0.05, account_risk=0.025, entry_risk_used=0,
                account_risk_used=0, name_amount=0, sector_amount=0,
                median_turnover=1e12, cash=100_000_000, cost_side=0.00165, rules=RULES)
    return buy_amount(**(args | kw))


def check(result, expected, reason):
    assert result == (pytest.approx(expected), reason)


def test_liquidity_binds():
    result = amount(median_turnover=10_000_000_000)
    check(result, 5_000_000, "liquidity")
    assert shares(result[0], 10_000) == 500


def test_name_binds():
    check(amount(), 10_000_000, "name")


def test_trade_binds():
    check(amount(distance=0.08), 9_375_000, "trade")


def test_account_binds():
    check(amount(account_risk_used=2_400_000), 2_000_000, "account")


def test_sector_and_cash():
    check(amount(sector_amount=19_000_000), 1_000_000, "sector")
    check(amount(cash=1_000_000), 1_000_000 / 1.00165, "cash")


@pytest.mark.parametrize("distance", [0, -0.01, 0.0801, math.nan])
def test_distance_limits(distance):
    assert amount(distance=distance) == (0, "distance")


def test_distance_boundary_float_error():
    distance = (10.0 - 9.2) / 10.0
    assert distance > 0.08  # 부동소수점 오차로 살짝 넘는 값
    check(amount(distance=distance), 9_375_000, "trade")


@pytest.mark.parametrize("kw, reason", [
    (dict(entry_risk_used=800_000), "trade"),
    (dict(account_risk_used=3_000_000), "account"),
    (dict(name_amount=11_000_000), "name"),
    (dict(sector_amount=21_000_000), "sector"),
    (dict(cash=-1), "cash"),
])
def test_used_up_limit(kw, reason):
    assert amount(**kw) == (0, reason)


@pytest.mark.parametrize("turnover", [math.nan, 0, -1])
def test_bad_turnover(turnover):
    assert amount(median_turnover=turnover) == (0, "liquidity")


def test_tie_takes_first_in_order():
    # 둘 다 소진: 더 많이 초과한 쪽이 아니라 앞선 한도
    assert amount(entry_risk_used=750_000, cash=-1) == (0, "trade")
    assert amount(name_amount=10_000_000, sector_amount=30_000_000) == (0, "name")
    # trade 가 10_000_000.000000004 로 계산되어도 name 과 동률
    check(amount(distance=(104.0 - 96.2) / 104.0), 10_000_000, "trade")


def test_shares_floor():
    assert shares(4_999_999.999999999, 10_000) == 500
    assert shares(4_999_999.99, 10_000) == 499
    assert shares(9_999, 10_000) == 0
    assert shares(0, 10_000) == 0


OLD, NEW = pd.Timestamp("2023-01-24"), pd.Timestamp("2023-01-25")


@pytest.mark.parametrize("raw, old, new", [  # 종가 × 1.01을 내린 값. 구간은 올린 뒤의 값으로 정한다
    (50, 50, 50),                    # 한 호가가 1%보다 크면 종가 그대로다
    (989, 998, 998), (995, 1_000, 1_004),
    (1_503, 1_515, 1_518), (1_980, 1_995, 1_999), (1_981, 2_000, 2_000),
    (4_950, 4_995, 4_995), (4_955, 5_000, 5_000),
    (9_900, 9_990, 9_990), (9_910, 10_000, 10_000),
    (15_030, 15_150, 15_180), (19_800, 19_950, 19_990), (19_810, 20_000, 20_000),
    (49_500, 49_950, 49_950), (49_550, 50_000, 50_000),
    (99_000, 99_900, 99_900), (99_100, 100_000, 100_000),
    (100_700, 101_500, 101_700), (198_000, 199_500, 199_900), (198_100, 200_000, 200_000),
    (495_000, 499_500, 499_500), (495_500, 500_000, 500_000), (1_000_000, 1_010_000, 1_010_000),
])
def test_limit_price_uses_tick_of_order_day(raw, old, new):
    assert (limit_price(raw, OLD), limit_price(raw, NEW)) == (old, new)


def test_limit_price_has_no_float_error():
    for raw in [*range(1, 60_000), *range(60_000, 1_200_000, 100)]:
        for day, ticks in ((OLD, TICKS_OLD), (NEW, TICKS_NEW)):
            tick = next(t for top, t in ticks if raw * 101 < top * 100)
            assert limit_price(float(raw), day) == raw * 101 // (100 * tick) * tick
