import subprocess
import tomllib
from dataclasses import replace

import pandas as pd
import pytest
from conftest import make_audit, make_company, make_fin, make_panel
from test_ledger import random_market

from bt import experiment, ledger, report
from bt.config import BASELINE, load_rules
from bt.experiment import FINAL, SPLITS, freeze, run_params, search, survives_cost
from bt.ledger import NAV, ORDERS, SKIPS, TRADES, Result
from bt.sizing import buy_amount, shares

DAYS = pd.bdate_range("2022-01-03", "2024-12-31")
LIKED = replace(BASELINE, weights=(30, 40, 30), cut=55)


def account(gain, last_gain=None, shock=0.0):
    """10거래일마다 gain만큼 오르는 계좌. last_gain은 2024년 하반기의 값, shock은 2023-01-02 하루의 등락이다."""
    nav, value = [], 1e8
    for i, day in enumerate(DAYS):
        value *= 1 + (gain if last_gain is None or day < pd.Timestamp("2024-07-01") else last_gain) * (i % 10 == 9)
        value *= 1 + shock * (day == pd.Timestamp("2023-01-02"))
        nav.append(value)
    table = pd.DataFrame({"date": DAYS, "nav": nav}).reindex(columns=NAV)
    return Result(table, *(pd.DataFrame(columns=c) for c in (TRADES, ORDERS, SKIPS)), 0)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment, "ROOT", tmp_path)
    monkeypatch.setattr(experiment, "version", lambda: "v1")
    return tmp_path


@pytest.fixture
def runs(root, monkeypatch):
    """원장 대신 설정별로 정해 둔 계좌를 돌려주고, 실행한 (설정, 종료일)을 순서대로 남긴다."""
    done, accounts = [], {}

    def run(market, params, rules, start, end):
        done.append((params, str(end)[:10]))
        return accounts.get(params, account(0.01))

    monkeypatch.setattr(experiment, "run", run)
    monkeypatch.setattr(experiment, "build_market", lambda min_marcap, end, groups=False: None)
    run.done, run.accounts = done, accounts
    return run


def test_segments():
    assert FINAL == ["2023H1", "2023H2", "2024H1", "2024H2"]
    assert SPLITS[0] == (["2022H1", "2022H2"], "2023H1")
    assert SPLITS[3] == (["2022H1", "2022H2", "2023H1", "2023H2", "2024H1"], "2024H2") and len(SPLITS) == 4


def test_refuses_2025_until_frozen(root, runs):
    for end in ("2025-01-01", "2026-12-24", "20250102"):
        with pytest.raises(ValueError, match="고정"):
            run_params(BASELINE, end)
    assert runs.done == []
    freeze_file = root / "frozen.toml"
    freeze_file.write_text("")
    run_params(BASELINE, "2025-01-02")
    assert runs.done == [(BASELINE, "2025-01-02")]


def test_same_params_run_once(runs, monkeypatch):
    first = run_params(BASELINE)
    again = run_params(replace(BASELINE, cut=60.0), "20241231")
    pd.testing.assert_frame_equal(first.nav, again.nav)
    assert len(runs.done) == 1
    # 설정, 종료일, 코드·자료 판본 중 하나라도 다르면 다시 계산한다
    others = [replace(BASELINE, weights=(30, 40, 30)), replace(BASELINE, cut=55), replace(BASELINE, min_marcap=2000e8),
              replace(BASELINE, account_risk=0.0275), replace(BASELINE, roundtrip_cost=0.005),
              *(replace(BASELINE, **{rule: True}) for rule in ("far_stop", "limit_up", "ma60_twice", "trend", "regime")),
              replace(BASELINE, trend_days=2)]
    for p in others:
        run_params(p)
    run_params(BASELINE, "2023-12-31")
    assert len(runs.done) == 13
    monkeypatch.setattr(experiment, "version", lambda: "v2")
    run_params(BASELINE)
    assert len(runs.done) == 14


def test_version_follows_code_rules_and_data(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment, "ROOT", tmp_path)
    files = [tmp_path / "src/bt/ledger.py", tmp_path / "config.toml", *(tmp_path / "data" / x for x in experiment.DATA)]
    for path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("a")
    seen = {experiment.version.__wrapped__()}
    for path in files:
        path.write_text("b")
        seen.add(experiment.version.__wrapped__())
    assert len(seen) == len(files) + 1


def test_search_inherits_and_never_picks_high_cut(runs):
    good, best = account(0.02), account(0.03)
    for cut in (50, 55, 60, 65, 70, 75):  # 이웃 조건을 통과하도록 같은 배점은 모두 기준안보다 낫다
        runs.accounts[replace(LIKED, cut=cut)] = good
    for cut in (65, 70, 75):
        runs.accounts[replace(LIKED, cut=cut)] = best
    runs.accounts[LIKED] = account(0.025)
    big = replace(LIKED, min_marcap=5000e8)
    runs.accounts |= {replace(LIKED, min_marcap=2000e8): good, big: best, replace(big, account_risk=0.0275): good}

    assert search(FINAL) == [LIKED, big, big]  # 2.75%는 통과하지만 수익률이 낮아 그대로 둔다
    done = [p for p, _ in runs.done]
    assert done[24:] == [replace(LIKED, min_marcap=2000e8), big, replace(big, account_risk=0.0275)]
    search(FINAL)
    assert len(runs.done) == len(set(runs.done)) == 27


def test_search_keeps_baseline_when_nothing_passes(runs):
    assert search(FINAL) == [BASELINE] * 3
    assert len(runs.done) == 27


def test_change_from_baseline_needs_higher_return(runs):
    # 10거래일 중앙값은 높고 낙폭은 작지만 한 구간의 손실로 누적수익률은 낮다
    runs.accounts[BASELINE] = account(0.01, last_gain=0.10)
    small = replace(BASELINE, min_marcap=2000e8)
    runs.accounts[small] = account(0.012)
    assert search(FINAL) == [BASELINE] * 3


def test_past_search_ignores_later_half(runs):
    for cut in (50, 55, 60, 65):  # 2024년 하반기에만 크게 잃는다
        runs.accounts[replace(LIKED, cut=cut)] = account(0.02, last_gain=-0.2)
    assert search(SPLITS[3][0])[0].weights == LIKED.weights
    assert search(FINAL) == [BASELINE] * 3


def test_survives_cost(runs):
    base, cand = (replace(p, roundtrip_cost=0.005) for p in (BASELINE, LIKED))
    runs.accounts |= {base: account(0.01), cand: account(0.02)}
    assert survives_cost(LIKED)
    assert {p for p, _ in runs.done} == {base, cand}  # 비교하는 둘 다 0.50%다


@pytest.mark.parametrize("cand", [account(0.0105), account(0.02, shock=-0.03)])
def test_cost_removes_candidate(runs, cand):
    runs.accounts[replace(LIKED, roundtrip_cost=0.005)] = cand
    assert not survives_cost(LIKED)


def test_freeze(root, monkeypatch):
    monkeypatch.setattr(experiment, "commit", lambda: "abc123")
    monkeypatch.setattr(experiment, "collected", lambda: "2026-12-25")
    freeze(LIKED)
    saved = tomllib.loads((root / "frozen.toml").read_text(encoding="utf-8"))
    assert saved["params"] == {"weights": [30, 40, 30], "cut": 55, "min_marcap": 3000e8, "account_risk": 0.025, "roundtrip_cost": 0.0033,
                               "far_stop": False, "limit_up": False, "ma60_twice": False,
                               "trend": False, "trend_days": 0, "regime": False,
                               "halt_fix": False, "modes": False, "groups": False, "overheat": False}
    assert saved["commit"] == "abc123" and saved["data_collected"] == "2026-12-25"
    assert abs(pd.Timestamp(saved["frozen_at"]) - pd.Timestamp.now(tz="Asia/Seoul")) < pd.Timedelta(minutes=1)
    with pytest.raises(FileExistsError):  # 한 번 고정한 설정은 덮어쓰지 않는다
        freeze(BASELINE)


def test_market_does_not_see_after_end(root, monkeypatch):
    panel = make_panel(300)
    slope = pd.Series(range(300), index=panel.close.index)
    panel.kospi = panel.kospi + slope * 3 + slope % 7  # 지수가 움직이지 않으면 베타를 계산할 수 없다
    end = panel.close.index[270]
    changed = panel.cut(panel.close.index[-1])
    for name in ("open", "high", "low", "close", "volume", "turnover", "marcap"):
        getattr(changed, name).loc[end + pd.Timedelta(days=1):] *= 3
    folder = root / "data"
    folder.mkdir()
    make_fin(panel).to_parquet(folder / "finance.parquet")
    make_company(panel).to_parquet(folder / "company.parquet")
    monkeypatch.setattr(experiment, "load_audit", lambda: make_audit(panel))
    monkeypatch.setattr(experiment, "load_calendar", lambda days: days)
    found = []
    for table in (panel, changed):
        monkeypatch.setattr(experiment, "load_panel", lambda: table)
        experiment.build_market.cache_clear()
        found.append(experiment.build_market(3000e8, str(end.date())))
    experiment.build_market.cache_clear()
    a, b = found
    assert a.panel.close.index[-1] == a.earnings[-1] == end and len(a.areas)
    pd.testing.assert_frame_equal(a.areas, b.areas)
    for name in ("sig20", "sig60", "stop"):
        pd.testing.assert_frame_equal(getattr(a, name), getattr(b, name))


def test_report_counts():
    result = account(0.01)
    result.trades = pd.DataFrame([("A0", "2022-02-03"), ("A0", "2023-06-30"), ("B0", "2023-07-03"), ("A0", "2023-07-04")],
                                 columns=["code", "entry_date"]).astype({"entry_date": "datetime64[ns]"})
    assert report.entries(result) == [1, 0, 1, 2, 0, 0]

    result.skips = pd.DataFrame([("2023-01-03", "A0", "no_score"), ("2023-01-03", "B0", "account"), ("2023-02-01", "B0", "cut"),
                                 ("2024-02-01", "A0", "account")], columns=SKIPS).astype({"date": "datetime64[ns]"})
    result.orders = pd.DataFrame({"date": pd.to_datetime(["2023-01-05", "2024-01-05"]), "status": ["gap", "filled"]})
    table = report.funnel(result)
    assert table.loc["신호 합계"].tolist() == [0, 4, 2]  # 점수 없음 1 + 문턱 1 + 한도 1 + 갭 1, 한도 1 + 체결 1
    assert table.loc["계좌 위험 한도"].tolist() == [0, 1, 1]
    assert table.loc["점수 없음"].tolist() == [0, 1, 0]  # 한도 때문에 못 산 것과 따로 센다
    assert report.funnel(account(0.01)).loc["신호 합계"].tolist() == [0, 0, 0]


def test_report_shows_missing_value_as_unavailable():
    assert report.pct(None) == report.pct(float("nan")) == "산출 불가"
    assert report.pct(0.0) == "0.00%"


def test_gap_orders_are_followed_from_limit():
    panel = make_panel(20)
    day = panel.close.index[10]
    panel.close.loc[panel.close.index[14], "A0"] = 11_000  # 주문일을 1일째로 세어 5거래일째
    orders = pd.DataFrame({"date": [day, day, panel.close.index[17]], "code": ["A0", "B0", "A0"], "limit": 10_000.0, "status": ["gap", "filled", "gap"]})
    after = report.gap_returns(orders, panel, 5)
    assert after.tolist() == pytest.approx([0.1])  # 5거래일이 남지 않은 주문은 뺀다


def test_commit_marks_uncommitted_source(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment, "ROOT", tmp_path)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True, capture_output=True)

    code = tmp_path / "src" / "a.py"
    code.parent.mkdir()
    code.write_text("1")
    git("init")
    git("add", ".")
    git("commit", "-m", "first")
    clean = experiment.commit()
    assert len(clean) == 40
    (tmp_path / "report.md").write_text("보고서는 코드가 아니다", encoding="utf-8")
    assert experiment.commit() == clean
    new = tmp_path / "src" / "b.py"
    new.write_text("2")  # git에 추가하지 않은 파일
    assert experiment.commit() == f"{clean}-dirty"
    new.unlink()
    code.write_text("3")
    assert experiment.commit() == f"{clean}-dirty"


def test_high_cut_note_describes_65_separately():
    low = replace(BASELINE, weights=(35, 25, 40))
    rows = {BASELINE: (-0.04, 52), replace(BASELINE, cut=65): (-0.02, 28), replace(low, cut=65): (-0.05, 32),
            replace(BASELINE, cut=70): (-0.01, 7), replace(BASELINE, cut=75): (0.002, 0)}
    few, many = report.high_cut_note(rows).splitlines()
    assert "70~75점" in few and "0~7건" in few and "-1.00%~0.20%" in few and "65점" not in few
    assert "65점" in many and "28~32건" in many and "-5.00%~-2.00%" in many and "35·25·40 / 65점" in many
    with pytest.raises(ValueError):  # 70점 이상이 기준안보다 더 잃으면 문장이 틀린다
        report.high_cut_note(rows | {replace(BASELINE, cut=70): (-0.05, 7)})


def test_condition_note_follows_pass_table():
    ok = dict.fromkeys(report.CONDITIONS, True)
    near, far = replace(BASELINE, min_marcap=2000e8), replace(BASELINE, cut=50)
    passed = {near: ok | {"median": False, "consistency": False}, far: dict.fromkeys(report.CONDITIONS, False)}
    text = report.condition_note(passed, {near: 1, far: 9})
    assert "모두 통과한 설정은 없다" in text and "2,000억" in text and "50점" not in text and "중앙값 +0.10%p, 구간 일관성; 기준안과 다른 거래 1건" in text
    assert "모두 통과한 설정은 1개" in report.condition_note(passed | {near: ok | {"median": False}}, {near: 1, far: 9})
    # 문턱 65점 이상은 선택 대상이 아니라 세지 않는다
    assert "없다" in report.condition_note(passed | {replace(BASELINE, cut=70): ok | {"median": False}}, {near: 1, far: 9})
    with pytest.raises(ValueError):
        report.condition_note(passed | {far: ok}, {near: 1, far: 9})


@pytest.mark.parametrize("seed", [0, 1])
def test_size_limit_of_each_order(seed, monkeypatch):
    """분할, 증액, 상장폐지가 섞인 자료에서 원장이 실제로 받은 한도 이름과 같아야 한다."""
    market, used = random_market(seed), []

    def record(*args):
        used.append(buy_amount(*args))
        return used[-1]

    placed = []

    def count(amount, price):
        placed.append(shares(amount, price))
        return placed[-1]

    monkeypatch.setattr(ledger, "buy_amount", record)
    monkeypatch.setattr(ledger, "shares", count)
    days = market.panel.close.index
    result = ledger.run(market, BASELINE, load_rules(), days[80], days[-1])
    expected = [reason for (_, reason), n in zip(used, placed) if n]
    assert result.orders["add"].any() and len(set(expected)) >= 4
    assert report.size_limits(result, market.panel, BASELINE).tolist() == expected
    result.orders.loc[0, "shares"] += 1
    with pytest.raises(ValueError, match="수량"):  # 원장과 다른 수량이면 멈춘다
        report.size_limits(result, market.panel, BASELINE)


def test_holding_days():
    days = make_panel(20).close.index
    trades = pd.DataFrame({"entry_date": days[[0, 4, 5]], "exit_date": [days[1], days[14], pd.NaT]})
    assert report.holding_days(trades, days).tolist() == [1, 10]
