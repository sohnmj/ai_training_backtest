"""주문 수량 (계획서 ⑤ 위험 한도와 자산 배분)."""
import math

import pandas as pd

EPS_DISTANCE = 1e-9   # (P - S) / P 가 0.08 을 1ulp 넘는 경우 허용
EPS_WON = 1e-6        # 이보다 작은 금액 차이는 부동소수점 오차

# 코스피 호가 단위 (이 가격 미만, 단위). 2023-01-25에 바뀌었다
TICK_REFORM = pd.Timestamp("2023-01-25")
TICKS_OLD = [(1_000, 1), (5_000, 5), (10_000, 10), (50_000, 50), (100_000, 100), (500_000, 500), (math.inf, 1_000)]
TICKS_NEW = [(2_000, 1), (5_000, 5), (20_000, 10), (50_000, 50), (200_000, 100), (500_000, 500), (math.inf, 1_000)]


def buy_amount(nav, distance, account_risk, entry_risk_used, account_risk_used,
               name_amount, sector_amount, median_turnover, cash, cost_side,
               rules) -> tuple[float, str]:
    """매수 가능 금액과 가장 먼저 걸린 한도 이름."""
    if not 0 < distance <= rules["max_stop_distance"] + EPS_DISTANCE:  # NaN 도 걸린다
        return 0, "distance"
    if not median_turnover > 0:
        return 0, "liquidity"
    limits = {  # 순서가 동률일 때의 우선순위
        "trade": (nav * rules["trade_risk"] - entry_risk_used) / distance,
        "account": (nav * account_risk - account_risk_used) / distance,
        "name": nav * rules["name_limit"] - name_amount,
        "sector": nav * rules["sector_limit"] - sector_amount,
        "liquidity": median_turnover * rules["liquidity_limit"],
        "cash": cash / (1 + cost_side),
    }
    limits = {k: v if v > EPS_WON else 0 for k, v in limits.items()}
    lowest = min(limits.values())
    return next((v, k) for k, v in limits.items() if v <= lowest + EPS_WON)


def limit_price(raw_close: float, order_day) -> int:
    """실제 종가 × 1.01을 주문일의 호가 단위로 내린 지정가."""
    price = raw_close * 101 / 100  # 1.01을 바로 곱하면 소수 오차가 생긴다
    tick = next(tick for top, tick in (TICKS_NEW if order_day >= TICK_REFORM else TICKS_OLD) if price < top)
    return math.floor(price / tick + 1e-9) * tick


def shares(amount: float, raw_price: float) -> int:
    """1주 단위 내림."""
    q = amount / raw_price
    nearest = round(q)
    # 499.99999999999994 같은 오차만 500 으로 본다
    return nearest if math.isclose(q, nearest, rel_tol=1e-12) else math.floor(q)
