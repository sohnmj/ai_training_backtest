"""규칙 변경 시험의 채택 기준, 한 번만 하는 확인, 보고서 집계."""
import pickle
import tomllib
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from conftest import make_panel

from bt import experiment, rule_test
from bt.config import BASELINE
from bt.experiment import run_params
from bt.ledger import NAV, ORDERS, SKIPS, TRADES, Result
from bt.rule_test import CONFIRM_END, SETTINGS, confirm, exit_table, judge, measure, no_score, largest, outcome, trade_changes, unchanged, winner

ONE, TWO, THREE, ALL = SETTINGS.values()
BASE = {"return": -0.04, "halves": [-0.01] * 4, "mdd": 0.05, "violations": 0, "without_top": -0.08, "costly": -0.05, "buys": 52}
GOOD = {"return": 0.02, "halves": [0.01] * 3 + [-0.02], "mdd": 0.07, "violations": 0, "without_top": -0.07, "costly": -0.04, "buys": 30}


def test_settings():
    rules = [(p.far_stop, p.limit_up, p.ma60_twice) for p in SETTINGS.values()]
    assert rules == [(True, False, False), (False, True, False), (False, False, True), (True, True, True)]
    assert all(replace(p, far_stop=False, limit_up=False, ma60_twice=False) == BASELINE for p in SETTINGS.values())


def test_all_criteria_pass():
    assert judge(GOOD, BASE) == dict.fromkeys(["return", "halves", "risk", "without_top", "costly", "buys"], True)


@pytest.mark.parametrize("change, failed", [
    ({"return": 0.0}, "return"),
    ({"halves": [0.01, 0.01, -0.01, -0.02]}, "halves"),  # 같은 반년은 이긴 것이 아니다
    ({"mdd": 0.0701}, "risk"), ({"violations": 1}, "risk"),
    ({"without_top": -0.08}, "without_top"), ({"without_top": -0.09}, "without_top"),
    ({"costly": -0.05}, "costly"), ({"costly": -0.06}, "costly"),
    ({"buys": 29}, "buys"),
])
def test_each_criterion_fails_alone(change, failed):
    assert [name for name, ok in judge(GOOD | change, BASE).items() if not ok] == [failed]


def test_return_must_beat_both_zero_and_baseline():
    base = BASE | {"return": 0.02}
    assert not judge(GOOD, base)["return"]  # 기준안과 같다
    assert not judge(GOOD | {"return": 0.01}, base)["return"]
    assert judge(GOOD | {"return": 0.03}, base)["return"]
    assert not judge(GOOD | {"return": -0.01}, BASE)["return"]  # 기준안보다 높아도 잃었으면 탈락


def test_winner_is_single_best():
    ok, no = dict.fromkeys(judge(GOOD, BASE), True), dict.fromkeys(judge(GOOD, BASE), True) | {"buys": False}
    values = {ONE: {"return": 0.01}, TWO: {"return": 0.03}, THREE: {"return": 0.05}, ALL: {"return": 0.02}}
    assert winner(values, {ONE: ok, TWO: ok, THREE: no, ALL: ok}) == TWO
    assert winner(values, dict.fromkeys(values, no)) is None
    with pytest.raises(ValueError, match="같"):
        winner(values | {TWO: {"return": 0.02}}, {ONE: ok, TWO: ok, THREE: no, ALL: ok})


def test_outcome_line():
    assert outcome(None).endswith('"수익성 미입증"')
    assert "② 시가 갭" in outcome(TWO) and "미입증" not in outcome(TWO)


PANEL = make_panel(800)
DAYS = PANEL.close.index


def fake(pnls, last=None, first_nav=1e8, end_nav=None, violations=0):
    """2023년에 하루에 한 건씩 산 계좌. last는 끝까지 남은 거래의 (수량, 매수가)."""
    trades = [("A0", "20", pd.Timestamp("2022-12-01"), pd.Timestamp("2023-02-01"), 1.0, 1.0, 1.0, 0.0, 0.0, 9e6, "ma60")]  # 2022년에 산 거래
    trades += [("A0", "20", d, d + pd.Timedelta(days=7), 100.0, 1e4, 1e4, 0.0, 0.0, float(x), "ma60")
               for d, x in zip(pd.bdate_range("2023-03-01", periods=len(pnls)), pnls)]
    orders = []
    if last:
        d = pd.Timestamp("2024-12-02")
        trades.append(("B0", "20", d, pd.NaT, last[0], last[1], np.nan, 1_000.0, 0.0, np.nan, ""))
        orders.append((d, d, "B0", "20", False, last[0], last[0], last[1], 1.0, last[1], 1_000.0, "filled"))
    days = DAYS[DAYS <= "2024-12-31"]
    end_nav = end_nav or first_nav + 9e6 + sum(pnls)
    nav = pd.DataFrame({"date": days, "nav": np.where(days < "2024-12-31", first_nav, end_nav)}).reindex(columns=NAV)
    trades = pd.DataFrame(trades, columns=TRADES)
    return Result(nav, trades, pd.DataFrame(orders, columns=ORDERS), pd.DataFrame(columns=SKIPS), violations)


def test_measure_excludes_top3_by_won():
    result = fake([5e6, 1e6, -2e6, 3e6, 4e6], violations=2)
    m = measure(result, fake([1e6]), PANEL)
    assert m["return"] == pytest.approx(0.20)
    assert m["without_top"] == pytest.approx(0.08)  # 2천만 − (5백+4백+3백만). 2022년에 산 900만은 빼지 않는다
    assert m["costly"] == pytest.approx(0.10)
    assert (m["buys"], m["violations"], m["mdd"]) == (5, 2, 0)
    assert m["halves"] == pytest.approx([0, 0, 0, 0.20])


def test_measure_values_open_trade():
    # 100주를 5만 원 싸게 산 것이 아니라 5,000원에 사서 1만 원이 된 거래. 비용 1,000원
    result = fake([1e5, 2e5, 3e5], last=(100.0, 5_000.0), end_nav=2e8)
    m = measure(result, result, PANEL)
    assert m["without_top"] == pytest.approx(1 - (3e5 + 2e5 + 499_000) / 1e8)
    assert m["buys"] == 4


def test_top3_exclusion_applies_to_both_accounts():
    base, cand = fake([9e6, 9e6, 9e6, 1e6]), fake([30e6, 30e6, 30e6, 0.5e6])
    b, c = (measure(r, r, PANEL) for r in (base, cand))
    assert c["return"] > b["return"]
    assert (b["without_top"], c["without_top"]) == (pytest.approx(0.10), pytest.approx(0.095))
    assert not judge(c, b)["without_top"]


# 한 번만 하는 확인


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment, "ROOT", tmp_path)
    monkeypatch.setattr(experiment, "version", lambda: "v1")
    monkeypatch.setattr(experiment, "build_market", lambda min_marcap, end, groups=False: None)
    monkeypatch.setattr(rule_test, "commit", lambda: "abc123")
    (tmp_path / "results" / "archive").mkdir(parents=True)
    done, gains = [], {}

    def run(market, params, rules, start, end):
        done.append((params, end))
        days = pd.bdate_range("2022-01-03", end)
        gain = gains.get(params, 0.0)
        nav = pd.DataFrame({"date": days, "nav": np.where(days < "2025-01-01", 1e8, 1e8 * (1 + gain))}).reindex(columns=NAV)
        return Result(nav, *(pd.DataFrame(columns=c) for c in (TRADES, ORDERS, SKIPS)), 0)

    monkeypatch.setattr(experiment, "run", run)
    run.done, run.gains, run.record = done, gains, tmp_path / "results" / "archive" / "규칙_확인_기록.toml"
    return run


def pick(monkeypatch, p):
    monkeypatch.setattr(rule_test, "evaluate", lambda: ({}, {}, p))


def test_confirm_runs_once(runs, monkeypatch):
    pick(monkeypatch, TWO)
    runs.gains |= {TWO: 0.05, BASELINE: 0.02}
    found = confirm(TWO)
    assert found == {"return": pytest.approx(0.05), "base": pytest.approx(0.02), "passed": True}
    assert runs.done == [(TWO, CONFIRM_END), (BASELINE, CONFIRM_END)]
    saved = tomllib.loads(runs.record.read_text(encoding="utf-8"))
    assert saved["params"]["limit_up"] is True and saved["params"]["far_stop"] is False
    with pytest.raises(FileExistsError):
        confirm(TWO)
    pick(monkeypatch, ONE)  # 뒤에 다른 설정이 1위가 되어도 거절한다
    with pytest.raises(FileExistsError):
        confirm(ONE)
    assert len(runs.done) == 2


@pytest.mark.parametrize("gain, base", [(0.0, -0.1), (0.02, 0.02), (0.01, 0.02), (-0.01, -0.02)])
def test_confirm_fails_unless_higher_than_both(runs, monkeypatch, gain, base):
    pick(monkeypatch, TWO)
    runs.gains |= {TWO: gain, BASELINE: base}
    assert confirm(TWO)["passed"] is False


@pytest.mark.parametrize("best, asked", [(TWO, ONE), (TWO, BASELINE), (None, TWO), (None, None)])
def test_confirm_accepts_only_winner(runs, monkeypatch, best, asked):
    pick(monkeypatch, best)
    with pytest.raises(ValueError, match="1위"):
        confirm(asked)
    assert runs.done == [] and not runs.record.exists()


def test_record_is_written_before_computing(runs, monkeypatch):
    pick(monkeypatch, TWO)

    def crash(*_):
        assert runs.record.exists()
        raise RuntimeError("중단")

    monkeypatch.setattr(experiment, "run", crash)
    with pytest.raises(RuntimeError):
        confirm(TWO)
    with pytest.raises(FileExistsError):  # 계산하다 멈췄어도 다시 하지 않는다
        confirm(TWO)


def test_only_recorded_setting_goes_past_2024(runs, monkeypatch):
    for p in (BASELINE, TWO):
        with pytest.raises(ValueError, match="고정"):
            run_params(p, CONFIRM_END)
    pick(monkeypatch, TWO)
    confirm(TWO)
    for p in (ONE, THREE, ALL, replace(TWO, roundtrip_cost=0.005), replace(BASELINE, cut=55)):
        with pytest.raises(ValueError, match="고정"):
            run_params(p, CONFIRM_END)
    assert len(runs.done) == 2


# 보고서 집계


def test_exit_table_adds_up():
    result = fake([1e5, -3e5, 2e5], last=(100.0, 5_000.0))
    result.trades["reason"] = ["ma60", "ma60", "stop+ma60", "ma60+stop", ""]
    rows = {row[0]: row[1:] for row in exit_table(result, PANEL, "2023-01-01", "2024-12-31")}
    assert rows["60일선"] == [1, "5.0일", "+100,000원", "10.00%"]
    assert rows["손절선 + 60일선"] == [2, "5.0일", "-50,000원", "-5.00%"]  # 적힌 순서가 달라도 같은 사유다
    assert rows["보유 중(평가손익)"] == [1, "-", "+499,000원", "99.80%"]
    assert rows["합계"][0] == 4


def test_largest_trade_and_its_share():
    result = fake([5e6, 1e6, 3e6])  # 2022년에 산 900만 원 거래는 구간 밖이다
    trade, pnl, share = largest(result, PANEL)
    assert (trade.entry_date, pnl, share) == (pd.Timestamp("2023-03-01"), 5e6, pytest.approx(0.05))


def test_no_score_groups_add_up():
    panel = make_panel(10, codes=("A0", "B0", "C0", "D0"))
    failed = {name: np.zeros(panel.close.shape, dtype=bool) for name in ("시가총액 미달", "금융 업종", "재무자료 없음", "감사의견 미확인")}
    failed["시가총액 미달"][3, [0, 1]] = failed["금융 업종"][3, 1] = True
    failed["재무자료 없음"][3, [1, 2]] = failed["감사의견 미확인"][3, 2] = True
    day = panel.close.index[3]
    skips = pd.DataFrame([(day, c, "no_score") for c in panel.close.columns] + [(day, "A0", "cut")], columns=SKIPS)
    short, unknown, missing = no_score(skips, panel, failed)
    assert (len(short), len(unknown), missing) == (2, 1, 1)  # 자격 미달과 자료 없음이 겹치면 자격 미달이다
    assert short.sum().to_dict() == {"시가총액 미달": 2, "금융 업종": 1}
    assert unknown.sum().to_dict() == {"재무자료 없음": 1, "감사의견 미확인": 1}


def test_trade_changes():
    base = fake([1e5, 2e5, 3e5], last=(100.0, 5_000.0))
    other = fake([1e5, 2e5, 3e5], last=(100.0, 5_000.0))
    assert trade_changes(base, other, "2022-01-01") == [0, 0, 0, 0]
    other.trades.loc[1, "code"] = "C0"
    other.trades.loc[2, "exit_date"] += pd.Timedelta(days=1)
    other.trades.loc[3, "units"] += 1
    assert trade_changes(base, other, "2022-01-01") == [1, 1, 1, 1]  # 새로 삼, 사지 않음, 매도일 다름, 수량만 다름


def test_unchanged_compares_every_table(runs, tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    name = "40.0_30.0_30.0_55.0_300000000000.0_0.025_0.0033_2024-12-31.pkl"
    same = run_params(replace(BASELINE, cut=55))
    (old / name).write_bytes(pickle.dumps(same))
    assert unchanged(old) == [(replace(BASELINE, cut=55), {"nav": True, "trades": True, "orders": True, "skips": True, "violations": True})]
    same.nav.loc[5, "nav"] += 1e-7
    (old / name).write_bytes(pickle.dumps(replace(same, violations=1)))
    assert unchanged(old)[0][1] == {"nav": False, "trades": True, "orders": True, "skips": True, "violations": False}
