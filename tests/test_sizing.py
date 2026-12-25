import math

import pytest

from bt.config import load_rules
from bt.sizing import buy_amount, shares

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
