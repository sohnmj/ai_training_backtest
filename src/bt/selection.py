"""채택 판정 (설계 6절 선택 규칙)."""
from dataclasses import dataclass, replace

import pandas as pd

from bt.config import BASELINE, Params, grid_stage1
from bt.metrics import max_drawdown, tail_mean, total_return, windows

HALVES = {f"{year}{half}": (f"{year}-{first}", f"{year}-{last}")
          for year in (2022, 2023, 2024) for half, first, last in (("H1", "01-01", "06-30"), ("H2", "07-01", "12-31"))}
MIN_GAIN = 0.001  # 중앙값 개선폭 0.10%p
EPS = 1e-10       # 소수 오차. 이만큼의 차이는 같은 값으로 본다


@dataclass
class Summary:
    wins: list[pd.Series]  # 반년별 10거래일 창
    median: float          # 반년 안에서 완결된 창을 모두 합친 중앙값
    low10: float
    mdd: float             # 반년 경계에서 끊지 않은 전체 기간의 낙폭


def period(halves) -> tuple[str, str]:
    order = sorted(list(HALVES).index(h) for h in halves)
    if order != list(range(order[0], order[-1] + 1)):
        raise ValueError(f"이어지지 않는 구간: {halves}")
    return HALVES[min(halves)][0], HALVES[max(halves)][1]


def summarize(result, halves) -> Summary:
    nav = result.nav.set_index("date").nav
    wins = [windows(nav, *HALVES[h]) for h in halves]
    pooled = pd.concat(wins)
    return Summary(wins, pooled.median(), tail_mean(pooled, 10), max_drawdown(nav, *period(halves)))


def gate(base, cand, neighbors: list, halves: list[str]) -> dict[str, bool]:
    """1차 조건별 통과 여부. base는 원래 기준안이고 모든 결과의 날짜가 같아야 한다."""
    b, c, *near = (summarize(r, halves) for r in (base, cand, *neighbors))
    for other in (c, *near):
        if not all(x.index.equals(y.index) for x, y in zip(b.wins, other.wins)):
            raise ValueError("기준안과 날짜가 다른 결과")
    better = sum(y.median() > x.median() + EPS for x, y in zip(b.wins, c.wins))
    return {
        "median": bool(c.median - b.median >= MIN_GAIN - EPS),
        "mdd": bool(c.mdd <= b.mdd + EPS),
        "low10": bool(c.low10 >= b.low10 - EPS),
        "consistency": bool(better > len(halves) / 2),
        "violations": cand.violations == 0,
        "neighbors": all(bool(s.median > b.median + EPS and s.mdd <= b.mdd + EPS) and r.violations == 0
                         for r, s in zip(neighbors, near)),
    }


def neighbors_of(p: Params) -> list[Params]:
    """같은 배점에서 문턱이 한 칸 옆인 설정. 기준 배점의 60점은 기준안 자신이라 뺀다.

    시총·계좌 한도를 바꾼 설정은 이웃을 실행하지 않으므로 없다.
    """
    if (p.min_marcap, p.account_risk) != (BASELINE.min_marcap, BASELINE.account_risk):
        return []
    cuts = sorted({g.cut for g in grid_stage1()})
    i = cuts.index(p.cut)
    return [replace(p, cut=c) for c in cuts[max(i - 1, 0):i] + cuts[i + 1:i + 2] if (p.weights, c) != (BASELINE.weights, BASELINE.cut)]


def items(p: Params) -> tuple:
    return p.weights, p.cut, p.min_marcap, p.account_risk


def choose(results: dict, allowed: list[Params], halves: list[str]) -> Params:
    """allowed 중 1차 조건을 모두 통과하고 누적수익률이 가장 높은 설정. 없으면 기준안.

    수익률이 같으면 바뀐 항목이 적은 쪽, 그것도 같으면 배점·문턱·시총·계좌 한도 값이 작은 쪽이다.
    results에는 기준안과 allowed의 이웃도 있어야 한다.
    """
    base = results[BASELINE]
    passed = {p: total_return(results[p].nav.set_index("date").nav, *period(halves)) for p in allowed
              if p != BASELINE and all(gate(base, results[p], [results[n] for n in neighbors_of(p)], halves).values())}
    if not passed:
        return BASELINE
    best = max(passed.values())
    tied = [p for p, value in passed.items() if value >= best - EPS]
    return min(tied, key=lambda p: (sum(a != b for a, b in zip(items(p), items(BASELINE))), items(p)))
