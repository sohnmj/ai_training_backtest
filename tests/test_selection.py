from dataclasses import replace
from types import SimpleNamespace

import pandas as pd
import pytest

from bt.config import BASELINE, Params
from bt.selection import HALVES, choose, gate

FOUR = ["2023H1", "2023H2", "2024H1", "2024H2"]
DAYS = pd.bdate_range("2022-12-30", "2024-12-31")
HALF = pd.Series([f"{d.year}H{1 if d.month < 7 else 2}" for d in DAYS], index=DAYS)
FLAT = {h: 0.0 for h in FOUR}


def account(gains=0.0, shock=0.0, violations=0):
    """10거래일마다 한 번 gains만큼 오르는 계좌.

    어느 10거래일 창이든 오른 날이 정확히 하루 들어가므로 모든 창의 수익률이 gains와 같다.
    gains는 숫자 하나거나 {반년: 값}이고, shock은 마지막 반년 첫날 한 번의 등락이다.
    """
    nav, value = [], 1e8
    for i, half in enumerate(HALF):
        if i:  # 첫날은 구간 직전
            value *= 1 + (gains.get(half, 0) if isinstance(gains, dict) else gains) * (i % 10 == 0)
            if shock and half == "2024H2" and HALF.iloc[i - 1] == "2024H1":
                value *= 1 + shock
        nav.append(value)
    return SimpleNamespace(nav=pd.DataFrame({"date": DAYS, "nav": nav}), violations=violations)


def failed(**changed):
    args = dict(base=account(0.01), cand=account(0.02), neighbors=[account(0.015)], halves=FOUR) | changed
    return {name for name, ok in gate(**args).items() if not ok}


def test_halves():
    assert list(HALVES) == ["2022H1", "2022H2", *FOUR]
    assert HALVES["2022H1"] == ("2022-01-01", "2022-06-30") and HALVES["2024H2"] == ("2024-07-01", "2024-12-31")


def test_gate_each_condition():
    assert failed() == set()
    assert gate(account(0.01), account(0.02), [], FOUR).keys() == {"median", "mdd", "low10", "consistency", "violations", "neighbors"}
    # 개선이 0.05%p뿐
    assert failed(cand=account(0.0105)) == {"median"}
    # 기준안은 떨어진 날이 없어 낙폭 0. 후보는 하루 1% 하락, 그날을 품은 창 10개는 1.02 x 0.99 - 1 = 0.98%로 기준안의 1%보다 낮지만
    # 창 약 500개의 하위 10%는 50개라 나머지 40개가 2%다: (10 x 0.98 + 40 x 2) / 50 = 1.8% > 1%
    assert failed(cand=account(0.02, shock=-0.01)) == {"mdd"}
    assert failed(cand=account(0.02, violations=1)) == {"violations"}
    assert failed(neighbors=[account(0.015), account(0.01)]) == {"neighbors"}   # 동률은 개선이 아니다
    assert failed(neighbors=[account(0.015, shock=-0.01)]) == {"neighbors"}     # 낙폭 0 → 1%
    assert failed(neighbors=[account(0.015, violations=1)]) == {"neighbors"}


def test_low10_condition():
    # 기준안: 네 반년 모두 1%. 후보: 세 반년은 2%, 한 반년은 0.5%
    # 창의 약 1/4이 0.5%라 하위 10% 평균은 0.5% < 1%. 중앙값 2%, 개선된 반년 3개, 낙폭 0
    assert failed(cand=account(dict(zip(FOUR, [0.02, 0.02, 0.02, 0.005])))) == {"low10"}


def test_consistency_needs_more_than_half():
    # 후보가 두 반년만 3%, 나머지 둘은 기준안과 같은 0% → 2 > 4/2가 아니다. 동률은 세지 않는다
    # 2023년은 2024년보다 거래일이 적어 0%인 창이 더 많으면 중앙값이 0이 될 수 있으므로 더 긴 두 반년에 3%를 준다
    count = HALF[1:].value_counts()
    long = list(count.sort_values(ascending=False).index[:2])
    cand = account({h: 0.03 for h in long})
    assert count[long].sum() > count.drop(long).sum()
    assert failed(base=account(0), cand=cand, neighbors=[]) == {"consistency"}
    assert failed(base=account(0), cand=account(FLAT | dict.fromkeys(FOUR[:3], 0.03)), neighbors=[]) == set()


def test_one_of_two_halves_is_not_enough():
    base = account(dict(zip(FOUR, [0.01, 0.01])))
    cand = account(dict(zip(FOUR, [0.03, 0.01])))
    assert "consistency" in failed(base=base, cand=cand, neighbors=[], halves=FOUR[:2])


@pytest.mark.parametrize("start", [0.0, 0.0007, 0.01, 0.0333])
def test_median_boundary(start):
    assert "median" not in failed(base=account(start), cand=account(start + 0.001))
    assert "median" in failed(base=account(start), cand=account(start + 0.000999))


def test_equal_values_pass():
    # 원금만 1/3인 같은 계좌는 소수 오차만 다르다. 낙폭과 하위 10%는 동률이면 통과
    base = account(0.01, shock=-0.05)
    cand = SimpleNamespace(nav=base.nav.assign(nav=base.nav.nav / 3), violations=0)
    result = gate(base, cand, [], FOUR)
    assert result["mdd"] and result["low10"]
    assert not result["median"] and not result["consistency"]
    # 1e-13 차이는 오차다. 더 큰 낙폭으로도, 개선으로도 보지 않는다
    noisy = account(0.01 + 1e-13, shock=-0.05 - 1e-13)
    result = gate(base, noisy, [noisy], FOUR)
    assert result["mdd"] and not result["consistency"] and not result["neighbors"]


def test_drawdown_runs_across_halves():
    # 2024H1의 마지막 순자산에서 2024H2 첫날 5% 하락. 2024H2만 봐도 직전 순자산을 고점으로 잡아야 보인다
    base, cand = account(0.01), account(0.02, shock=-0.05)
    assert not gate(base, cand, [], FOUR)["mdd"]
    assert not gate(base, cand, [], ["2024H2"])["mdd"]
    assert gate(base, cand, [], ["2023H1", "2023H2"])["mdd"]


def test_only_given_halves_count():
    cand = account({"2023H1": 0.02, "2023H2": 0.02, "2024H1": -0.5, "2024H2": -0.5})
    assert failed(cand=cand, neighbors=[], halves=FOUR[:2]) == set()


def test_halves_must_be_contiguous():
    with pytest.raises(ValueError):
        gate(account(), account(), [], ["2023H1", "2024H1"])


def test_different_dates_are_an_error():
    short = account()
    short.nav = short.nav.iloc[:-1]
    with pytest.raises(ValueError):
        gate(account(), short, [], FOUR)


W = (30, 40, 30)


def pick(gains, allowed=None):
    """gains: 설정별 창 수익률. 적지 않은 문턱은 1.2%로 두어 이웃 검사를 통과하게 한다."""
    results = {Params(weights=w, cut=c): account(0.012) for w in (BASELINE.weights, W) for c in (50, 55, 60, 65)}
    results |= {BASELINE: account(0.01)} | {p: account(g) for p, g in gains.items()}
    return choose(results, allowed or list(gains), FOUR)


def test_choose_highest_return_then_fewest_changes():
    one, two = Params(cut=55), Params(weights=W, cut=55)
    assert pick({one: 0.02, two: 0.03}) == two
    for order in ([one, two], [two, one]):
        assert pick({one: 0.02, two: 0.02}, order) == one  # 수익률이 같으면 바뀐 항목 1개 < 2개
    assert pick({one: 0.02, two: 0.02 + 1e-13}) == one  # 소수 오차만큼 높은 것은 동률이다
    a, b = Params(cut=50), Params(cut=55)
    assert pick({a: 0.02, b: 0.02}, [a, b]) == pick({a: 0.02, b: 0.02}, [b, a]) == a


def test_choose_returns_baseline_when_none_pass():
    assert pick({Params(cut=55): 0.0105}) == BASELINE
    assert pick({}, [BASELINE]) == BASELINE


def test_choose_only_from_allowed():
    best = Params(weights=W, cut=65)
    assert pick({Params(weights=W): 0.02, best: 0.05}, [Params(weights=W)]) == Params(weights=W)


def test_neighbors_by_cut():
    w60 = Params(weights=W)
    assert pick({w60: 0.02, Params(weights=W, cut=65): 0.01}, [w60]) == BASELINE  # 65점은 60점의 이웃
    assert pick({w60: 0.02, Params(weights=W, cut=55): 0.01}, [w60]) == BASELINE
    c50, c55 = Params(cut=50), Params(cut=55)
    assert pick({c50: 0.02, c55: 0.01}, [c50]) == BASELINE
    assert pick({c55: 0.02}) == c55  # 60점(기준안)은 이웃에서 뺀다
    assert pick({c55: 0.02, c50: 0.01}, [c55]) == BASELINE


def test_cut_60_is_a_neighbor_for_other_weights():
    w50, w55, w60, w65, w70 = (Params(weights=W, cut=c) for c in (50, 55, 60, 65, 70))
    assert pick({w55: 0.02, w60: 0.009}, [w55]) == BASELINE  # 기준안 1%보다 낮은 이웃
    assert pick({w55: 0.02, w50: 0.012, w60: 0.012}, [w55]) == w55
    assert pick({w65: 0.02, w60: 0.009, w70: 0.012}, [w65]) == BASELINE
    assert pick({w65: 0.02, w60: 0.012, w70: 0.012}, [w65]) == w65


def test_missing_cut_60_neighbor_is_an_error():
    w50, w55 = Params(weights=W, cut=50), Params(weights=W, cut=55)
    with pytest.raises(KeyError):
        choose({BASELINE: account(0.01), w50: account(0.012), w55: account(0.02)}, [w55], FOUR)


def test_marcap_and_account_limit_have_no_neighbors():
    for p in (Params(cut=55, min_marcap=2000e8), Params(cut=55, account_risk=0.0275)):
        assert pick({p: 0.02}) == p


def test_missing_neighbor_is_an_error():
    p = Params(cut=55)
    with pytest.raises(KeyError):
        choose({BASELINE: account(0.01), p: account(0.02)}, [p], FOUR)


def test_violation_is_never_chosen():
    p = replace(BASELINE, cut=50)
    results = {BASELINE: account(0.01), p: account(0.05, violations=1), Params(cut=55): account(0.02)}
    assert choose(results, [p], FOUR) == BASELINE
