"""비교 실험: python -m bt.experiment search

설정별 원장은 2022년 첫 거래일부터 끊지 않고 한 번만 계산해 results/runs에 둔다.
"""
import hashlib
import pickle
import subprocess
import sys
import tomllib
from dataclasses import asdict, replace
from functools import cache

import pandas as pd

from bt.config import BASELINE, PREVIOUS, REGIME, ROOT, TREND, Params, grid_stage1, load_rules
from bt.earnings import load_calendar
from bt.ledger import FINAL_CUT, Market, Result, run
from bt.metrics import max_drawdown, total_return
from bt.panel import eligible, load_audit, load_panel
from bt.regime import cyclicality
from bt.scoring import area_scores
from bt.selection import EPS, HALVES, choose, gate, items, period
from bt.signals import signals, stop_line

START, END = "2022-01-01", "2024-12-31"
FINAL = list(HALVES)[2:]  # 최종 후보를 고르는 2023~2024년
SPLITS = [(list(HALVES)[:i], list(HALVES)[i]) for i in range(2, 6)]  # (과거, 이후 반년)
STAGE2 = [{"min_marcap": 2000e8}, {"min_marcap": 5000e8}]
STAGE3 = [{"account_risk": 0.0275}]
HIGH_COST = 0.005
TREND_END = "2026-12-24"  # 추세추종 시험을 계산하도록 승인받은 마지막 날
MAX_MDD = 0.15
DATA = ["krx.parquet", "bars.parquet", "kospi.parquet", "finance.parquet", "audit.parquet", "audit_unread.txt",
        "company.parquet", "filings_A.parquet", "filings_I.parquet", "earnings.parquet"]  # 원장이 읽는 파일


@cache
def version() -> str:
    """코드와 자료의 내용으로 만든 이름. 하나라도 바뀌면 저장한 결과를 쓰지 않는다."""
    code = [p for p in sorted((ROOT / "src" / "bt").glob("*.py")) if p.name not in ("report.py", "rule_test.py", "trend_test.py", "regime_test.py")]
    parts = []
    for paths in ([*code, ROOT / "config.toml"], [ROOT / "data" / name for name in DATA]):
        digest = hashlib.sha256()
        for path in paths:
            digest.update(path.name.encode() + hashlib.sha256(path.read_bytes()).digest())
        parts.append(digest.hexdigest()[:12])
    return "-".join(parts)


@cache
def load_inputs(end):
    """end까지 자른 일별 표와, 시가총액 하한과 상관없는 입력."""
    panel = load_panel().cut(pd.Timestamp(end))
    fin, company = (pd.read_parquet(ROOT / "data" / f"{name}.parquet") for name in ("finance", "company"))
    return panel, fin, load_audit(), company, signals(panel), stop_line(panel), load_calendar(panel.close.index)


@cache
def build_market(min_marcap, end, groups=False) -> Market:
    """groups면 재무 지표의 순위에 경기 민감도 그룹 안의 순위를 섞는다."""
    panel, fin, audit, company, (sig20, sig60), stop, calendar = load_inputs(end)
    ok, _ = eligible(panel, fin, audit, company, None, min_marcap)
    return Market(panel, area_scores(panel, fin, ok, cyclicality(panel) if groups else None), sig20, sig60, stop, calendar)


def runs_folder():
    return ROOT / "results" / "runs" / version()


def params_toml(p: Params) -> str:
    def text(value):
        return str(value).lower() if isinstance(value, bool) else str(list(value) if isinstance(value, tuple) else value)

    return "\n".join(["[params]", *(f"{name} = {text(value)}" for name, value in asdict(p).items())]) + "\n"


def confirm_record():
    return ROOT / "results" / "archive" / "규칙_확인_기록.toml"


def recorded() -> list[Params]:
    """규칙 변경 시험에서 한 번만 확인하기로 기록한 설정과 기준안. 기록이 없으면 비어 있다."""
    if not confirm_record().exists():
        return []
    saved = tomllib.loads(confirm_record().read_text(encoding="utf-8"))["params"]
    return [BASELINE, Params(**saved | {"weights": tuple(saved["weights"])})]


def pick_x(values: dict) -> Params:
    """{설정: (수익률, 최대낙폭)}에서 낙폭 15% 이하 중 수익률 1위. 없으면 낙폭이 가장 작은 설정."""
    safe = {p: value for p, (value, mdd) in values.items() if mdd <= MAX_MDD + EPS} or {p: -mdd for p, (_, mdd) in values.items()}
    best = [p for p, value in safe.items() if value >= max(safe.values()) - EPS]
    if len(best) > 1:
        raise ValueError("값이 같아 X를 하나로 정할 수 없다")
    return best[0]


def trend_x() -> Params:
    """추세추종 시험의 X."""
    navs = {p: run_params(p, TREND_END).nav.set_index("date").nav for p in TREND.values()}
    return pick_x({p: (total_return(nav, START, TREND_END), max_drawdown(nav, START, TREND_END)) for p, nav in navs.items()})


def approved(p: Params, end) -> bool:
    """추세추종 시험에서 승인받은 설정: A~D, X에 상황별 손절을 더한 E, 그리고 비용 0.50%로 계산한 이들과 R, 기준안.
    국면별 매매 시험의 R′, G1~G3도 두 비용으로 계산할 수 있다."""
    if end > TREND_END or p.roundtrip_cost not in (BASELINE.roundtrip_cost, HIGH_COST):
        return False
    q = replace(p, roundtrip_cost=BASELINE.roundtrip_cost)
    if q in (BASELINE, PREVIOUS):
        return p != q
    if q in REGIME.values():
        return True
    x = replace(q, regime=False)
    return x in TREND.values() and (not q.regime or x == trend_x())


def run_params(p: Params, end=END) -> Result:
    """저장한 결과가 있으면 읽고, 없으면 계산해 저장한다.

    설정을 고정하기 전에는 2025년 이후를 계산하지 않는다. 규칙 변경 시험에서 확인하기로 기록한 설정과 기준안,
    추세추종 시험과 국면별 매매 시험에서 승인받은 설정만 예외다.
    """
    end = str(pd.Timestamp(end).date())
    if end > END and not (ROOT / "frozen.toml").exists() and p not in recorded() and not approved(p, end):
        raise ValueError(f"설정을 고정하기 전에는 {END} 이후를 계산할 수 없다: {end}")
    values = (*p.weights, p.cut, p.min_marcap, p.account_risk, p.roundtrip_cost, p.far_stop, p.limit_up, p.ma60_twice, p.trend, p.trend_days, p.regime,
              p.halt_fix, p.modes, p.groups, p.overheat)
    path = runs_folder() / ("_".join(str(float(v)) for v in values) + f"_{end}.pkl")
    if path.exists():
        return pickle.loads(path.read_bytes())
    result = run(build_market(p.min_marcap, end, p.groups), p, load_rules(), START, end)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_bytes(pickle.dumps(result))
    part.replace(path)
    return result


def search(halves: list[str]) -> list[Params]:
    """1~3단계에서 차례로 고른 설정. 마지막이 최종 선택이다."""
    grid = grid_stage1()
    results = {p: run_params(p) for p in grid}
    picks = [choose(results, [p for p in grid if p.cut <= FINAL_CUT], halves)]
    for changes in (STAGE2, STAGE3):
        now = picks[-1]
        tried = [replace(now, **change) for change in changes]
        results |= {p: run_params(p) for p in tried}
        new = choose(results, [now, *tried], halves)
        # choose는 기준안과 수익률을 비교하지 않는다. 바꾸려면 앞 단계의 설정보다 수익률이 높아야 한다
        old_return, new_return = (total_return(results[p].nav.set_index("date").nav, *period(halves)) for p in (now, new))
        picks.append(new if new_return > old_return else now)
    return picks


def cost_gate(p: Params) -> dict[str, bool]:
    """기준안과 후보를 모두 비용 0.50%로 계산한 판정."""
    base, cand = (run_params(replace(q, roundtrip_cost=HIGH_COST)) for q in (BASELINE, p))
    return gate(base, cand, [], FINAL)


def survives_cost(p: Params) -> bool:
    passed = cost_gate(p)
    return passed["median"] and passed["mdd"]


def commit() -> str:
    """현재 커밋. src나 config.toml에 커밋하지 않은 내용이 있으면(추가하지 않은 파일 포함) -dirty가 붙는다."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()

    changed = git("status", "--porcelain", "--untracked-files=all", "--", "src", "config.toml")
    return git("rev-parse", "HEAD") + ("-dirty" if changed else "")


def collected() -> str:
    """자료 파일을 마지막으로 만든 날."""
    return str(pd.Timestamp(max((ROOT / "data" / name).stat().st_mtime for name in DATA), unit="s", tz="Asia/Seoul").date())


def freeze(p: Params) -> None:
    """대회에 쓸 설정을 frozen.toml에 고정한다. 이미 있으면 멈춘다."""
    lines = [f'frozen_at = "{pd.Timestamp.now(tz="Asia/Seoul"):%Y-%m-%dT%H:%M:%S%z}"', f'commit = "{commit()}"',
             f'data_collected = "{collected()}"', "", params_toml(p)]
    with open(ROOT / "frozen.toml", "x", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main() -> None:
    if sys.argv[1:] != ["search"]:
        raise SystemExit("사용법: python -m bt.experiment search")
    for halves, later in [(FINAL, None), *SPLITS]:
        print(f"{halves[0]}~{halves[-1]}{f' → {later}' if later else ''}")
        for stage, p in enumerate(search(halves), 1):
            print(f"  {stage}단계 {'기준안' if p == BASELINE else items(p)}", flush=True)
    best = search(FINAL)[-1]
    if best == BASELINE:
        run_params(replace(BASELINE, roundtrip_cost=HIGH_COST))
        print("후보 없음. 기준안 유지")
    else:
        print(f"비용 0.50%: {'통과' if survives_cost(best) else '탈락. 기준안 유지'} {cost_gate(best)}")
    print(f"원장 실행 {len(list(runs_folder().glob('*.pkl')))}회, 판본 {version()}")


if __name__ == "__main__":
    main()
