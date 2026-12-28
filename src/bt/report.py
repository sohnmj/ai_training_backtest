"""비교 보고서: python -m bt.report -> results/archive/비교_보고서.md

2024년까지의 결과만 쓴다. 저장한 원장이 없으면 계산한다.
"""
from collections import defaultdict
from dataclasses import replace
from types import SimpleNamespace

import pandas as pd

from bt.config import BASELINE, ROOT, grid_stage1, load_rules
from bt.experiment import (END, FINAL, HIGH_COST, SPLITS, STAGE2, STAGE3, collected, commit, cost_gate, run_params,
                           search, survives_cost, version)
from bt.ledger import FINAL_CUT
from bt.metrics import account_metrics, total_return, trade_metrics
from bt.panel import load_panel
from bt.selection import HALVES, gate, neighbors_of, period, summarize
from bt.signals import traded
from bt.sizing import buy_amount, shares

YEARS = [2022, 2023, 2024]
CONDITIONS = {"median": "중앙값 +0.10%p", "mdd": "최대낙폭", "low10": "하위 10%", "consistency": "구간 일관성", "violations": "위반 0건", "neighbors": "이웃 값"}
REASONS = {  # 원장이 신호를 거르는 순서
    "no_score": "점수 없음", "earnings_blocked": "실적 발표 임박", "earnings_unknown": "실적 일정 확인 불가", "cut": "조사 문턱 미달",
    "holding_corr": "보유 종목과 상관", "daily_cap": "하루 20종목 초과", "candidate_corr": "먼저 고른 후보와 상관",
    "pending_exit": "증액 불가: 청산 예정", "loss": "증액 불가: 손실 중", "lower_stop": "증액 불가: 손절선 하락",
    "distance": "손절 거리 8% 초과", "liquidity": "유동성 한도", "sector": "업종 한도", "account": "계좌 위험 한도",
    "name": "종목 한도", "trade": "거래당 위험 한도", "cash": "현금 부족",
    "gap": "시가 갭(시가가 전일 종가보다 높음)", "untradable": "거래정지·시가 없음", "filled": "체결"}

SIZE_LIMITS = ["trade", "account", "name", "sector", "liquidity", "cash"]


def pct(value, digits=2) -> str:
    return "산출 불가" if value is None or pd.isna(value) else f"{value:.{digits}%}"


def ratio(value) -> str:
    return "산출 불가" if value is None or pd.isna(value) else f"{value:.2f}"


def table(header, rows) -> str:
    return "\n".join("| " + " | ".join(map(str, row)) + " |" for row in [header, ["---"] * len(header), *rows])


def label(p) -> str:
    if p == BASELINE:
        return "**기준안**"
    weights = "균등" if len(set(p.weights)) == 1 else "·".join(f"{w:g}" for w in p.weights)
    cost = f" / 비용 {p.roundtrip_cost:.2%}" if p.roundtrip_cost != BASELINE.roundtrip_cost else ""
    return f"{weights} / {p.cut:g}점 / {p.min_marcap / 1e8:,.0f}억 / {p.account_risk:.2%}{cost}"


def entries(result) -> list[int]:
    """반년별 신규 매수 수(증액 제외)."""
    return [int(result.trades.entry_date.between(*HALVES[h]).sum()) for h in HALVES]


def funnel(result) -> pd.DataFrame:
    """신호가 어디에서 걸렸는지 연도별로 센 표. 체결까지 더하면 신호 합계다."""
    events = pd.concat([result.skips[["date", "reason"]], result.orders[["date", "status"]].rename(columns={"status": "reason"})])
    years = pd.to_datetime(events.date).dt.year
    out = pd.DataFrame({y: events.reason[years == y].value_counts() for y in YEARS}).reindex(REASONS).fillna(0).astype(int)
    out = out.rename(index=REASONS)
    out.loc["신호 합계"] = out.sum()
    return out


def gap_returns(orders, panel, n) -> pd.Series:
    """시가 갭으로 못 산 주문의 지정가 대비 n거래일째(주문일이 1일째) 종가 등락률. 비용은 빼지 않는다."""
    days, close = panel.close.index, panel.close.ffill()
    found = [close[o.code].iloc[days.get_loc(o.date) + n - 1] / o.limit - 1
             for o in orders[orders.status == "gap"].itertuples() if days.get_loc(o.date) + n <= len(days)]
    return pd.Series(found, dtype=float)


def size_limits(result, panel, params) -> pd.Series:
    """주문마다 수량을 정한 한도. 원장이 남기지 않으므로 판단일의 계좌를 되살려 다시 계산하고, 수량이 원장과 다르면 멈춘다."""
    rules, close, median = load_rules(), panel.close.ffill(), traded(panel, "turnover").shift().rolling(20).median()
    nav, trades, orders = result.nav.set_index("date"), result.trades, result.orders
    fills = orders[orders.status == "filled"]
    found = {}
    for day, group in orders.groupby("decided"):
        now, amounts, risks, sectors = nav.loc[day], defaultdict(float), defaultdict(float), defaultdict(float)
        for t in trades[(trades.entry_date <= day) & ~(trades.exit_date <= day)].itertuples():
            own = fills[(fills.code == t.code) & fills.date.between(t.entry_date, day)]
            price = close.at[day, t.code]
            amounts[t.code] = own.units.sum() * price
            risks[t.code] = own.units.sum() * max(price - own.stop.iloc[-1], 0)
            sectors[panel.sector.at[day, t.code]] += amounts[t.code]
        cash, risk, side = now.cash, now.planned_risk, params.roundtrip_cost / 2
        for o in group.itertuples():  # 주문 표는 순위대로다
            sector, raw, distance = panel.sector.at[day, o.code], panel.raw_close.at[day, o.code], (o.limit - o.stop) / o.limit
            most, found[o.Index] = buy_amount(now.nav, distance, params.account_risk, risks[o.code], risk, amounts[o.code],
                                              sectors[sector], median.at[day, o.code], cash, side, rules)
            if shares(most, raw) != o.shares:
                raise ValueError(f"원장과 다른 수량: {day:%Y-%m-%d} {o.code} {shares(most, raw)} != {o.shares}")
            amount = o.shares * raw
            cash, risk = cash - amount * (1 + side), risk + amount * distance
            sectors[sector] += amount
    return pd.Series(found, dtype=object).reindex(orders.index)


def holding_days(trades, days) -> pd.Series:
    """매수일부터 매도일까지의 거래일 수. 판 거래만 센다."""
    done = trades.dropna(subset="exit_date")
    return pd.Series(days.get_indexer(done.exit_date) - days.get_indexer(done.entry_date), dtype=float)


def account_row(result, halves) -> list[str]:
    s, m = summarize(result, halves), account_metrics(result, *period(halves))
    # 창 지표는 채택 판정과 같게 반년 안에서 완결된 창만 모아 계산한다
    wins, parts = pd.concat(s.wins), [account_metrics(result, *HALVES[h]) for h in halves]
    nobuy = sum(p["win_nobuy"] * len(w) for p, w in zip(parts, s.wins)) / len(wins)
    return [pct(m["total_return"]), pct(s.mdd), pct(s.median, 3), pct((wins > 0).mean(), 1), pct(s.low10), pct(nobuy, 1),
            pct(m["win_median_separate"], 3), pct(m["avg_stock"], 1), pct(m["turnover"], 0), m["fills"], m["violations"]]


ACCOUNT = ["누적수익률", "최대낙폭", "10일 중앙값", "오른 창", "하위 10% 평균", "무매수 창", "겹치지 않는 창 중앙값", "평균 주식 비중", "회전율", "매수 체결", "한도 위반"]


def judged(p, results, halves) -> dict[str, bool]:
    return gate(results[BASELINE], results[p], [results[n] for n in neighbors_of(p)], halves)


def gate_row(p, results, halves) -> list[str]:
    passed = judged(p, results, halves)
    return ["해당 없음" if name == "neighbors" and not neighbors_of(p) else "○" if passed[name] else "×" for name in CONDITIONS]


def condition_note(passed, different) -> str:
    """통과 표에서 읽은 문장. passed는 기준안을 뺀 {설정: 조건별 통과}, different는 {설정: 기준안과 다른 거래 수}.

    모두 중앙값에서 걸린 것이 아니면 멈춘다.
    """
    if any(row["median"] for row in passed.values()):
        raise ValueError("중앙값 조건을 통과한 설정이 있어 보고서의 결론 문장을 다시 써야 한다")
    failed = {p: [name for name in CONDITIONS if not row[name]] for p, row in passed.items() if p.cut <= FINAL_CUT}
    only = [p for p, names in failed.items() if names == ["median"]]
    fewest = min(map(len, failed.values()))
    near = ", ".join(f"{label(p)}(탈락: {', '.join(CONDITIONS[x] for x in names)}; 기준안과 다른 거래 {different[p]}건)" for p, names in failed.items() if len(names) == fewest)
    return (f"선택할 수 있는 설정(문턱 60점 이하) {len(failed)}개 가운데 중앙값을 빼고 나머지 조건을 "
            f"모두 통과한 설정은 {f'{len(only)}개다' if only else '없다'}. 탈락한 조건이 가장 적은 것은 {near}이다.")


def high_cut_note(rows) -> str:
    """선택 대상이 아닌 65~75점 설정의 설명. rows는 {설정: (누적수익률, 신규 매수)}."""
    base, bought = rows[BASELINE]

    def describe(group):
        returns, buys = zip(*group.values())
        return f"설정 {len(group)}개는 신규 매수가 {min(buys)}~{max(buys)}건(기준안 {bought}건)이고 누적수익률은 {pct(min(returns))}~{pct(max(returns))}다."

    few = {p: x for p, x in rows.items() if p.cut >= 70}
    many = {p: x for p, x in rows.items() if p.cut == 65}
    if any(x[0] < base for x in few.values()):
        raise ValueError("70점 이상에서 기준안보다 더 잃은 설정이 있어 보고서의 문장을 다시 써야 한다")
    worse = [label(p) for p, x in many.items() if x[0] < base]
    return (f"- 문턱 70~75점 {describe(few)} 거의 사지 않아 적게 잃은 것이므로 좋은 문턱이라는 근거가 아니다.\n"
            f"- 문턱 65점 {describe(many)} "
            + (f"문턱을 높인다고 늘 덜 잃은 것도 아니다. {', '.join(worse)}는 기준안보다 더 잃었다. " if worse else "")
            + "65점 이상은 최종 심사 문턱 60점보다 높아 처음부터 선택 대상이 아니었다.")


def trade_rows(name, result, market, start, end) -> list[list]:
    rows = []
    for kind, m in trade_metrics(result, market, start, end).iterrows():
        rows.append([name, f"{kind}일선", m.completed, m.unfinished, pct(m.mean_return), ratio(m.payoff), pct(m.low5), pct(m.early_stop, 0),
                     m.ret10_count, pct(m.ret10_mean), pct(m.ret10_median), pct(m.ret10_by_date), pct(m.excess10_mean), pct(m.excess10_median)])
    return rows


TRADE = ["설정", "신호", "완료 거래", "미완료", "거래당 손익률", "손익비", "하위 5% 평균", "5일 안 손절", "10일 관측 수",
         "10일 수익률 평균", "10일 수익률 중앙값", "신호일별 평균", "코스피 대비 평균", "코스피 대비 중앙값"]


def tried(halves) -> tuple[list, list]:
    """(그 구간에서 비교한 설정 전부, 단계별 선택). 순서는 실행 순서다."""
    picks, found = search(halves), grid_stage1()
    for pick, changes in zip(picks, (STAGE2, STAGE3)):
        found += [replace(pick, **change) for change in changes]
    return found, picks


def limits() -> str:
    text = (ROOT / "results" / "archive" / "자료_품질.md").read_text(encoding="utf-8")
    return text.split("## 알려진 한계")[1].strip()


def conclusion(best, results, market) -> str:
    if best != BASELINE:
        return f"- 선택 규칙과 비용 0.50% 확인을 통과한 후보는 {label(best)}이다. 독립 검증 전까지는 후보일 뿐이다."
    start, end = period(FINAL)
    base, others = results[BASELINE], [p for p in results if p != BASELINE]
    nav = base.nav.set_index("date").nav
    wins, s = pd.concat(summarize(base, FINAL).wins), summarize(base, FINAL)
    returns = {p: total_return(results[p].nav.set_index("date").nav, start, end) for p in results}
    passed = {p: judged(p, results, FINAL) for p in others}
    traded_on = {p: set(zip(r.trades.entry_date, r.trades.code)) for p, r in results.items()}
    different = {p: len(traded_on[p] ^ traded_on[BASELINE]) for p in others}
    best_median = max(summarize(results[p], FINAL).median - s.median for p in others)
    most_up = max((pd.concat(summarize(r, FINAL).wins) > 0).mean() for r in results.values())
    count = sum(entries(base)[2:])
    allowed = {p: r for p, r in returns.items() if p.cut <= FINAL_CUT}
    top = max(allowed, key=allowed.get)
    n_top = sum(entries(results[top])[2:])
    m = account_metrics(base, start, end)
    bought = base.trades[base.trades.entry_date.between(start, end)]
    gross = bought.pnl.sum() + bought.cost.sum()
    segment_nav = nav.loc[:end]
    change = segment_nav.iloc[-1] - segment_nav.loc[:start].iloc[-1]
    if abs(bought.pnl.sum() - change) > 1 or not gross < -bought.cost.sum():
        raise ValueError("구간의 손익이 거래 손익과 다르거나 비용이 더 커서 보고서의 문장을 다시 써야 한다")
    return f"""- **네 가지 값 모두 기준안을 유지한다.** 배점 40·30·30, 조사 문턱 60점, 시가총액 3,000억 원, 계좌 한도 2.50%다. 비교한 {len(others)}개 설정 가운데 채택 조건을 모두 통과한 것이 없었다.
- **기준안이 가장 좋다는 뜻은 아니다.** 더 낫다고 볼 증거를 찾지 못했다는 뜻이다. 기준안도 2023~2024년에 {pct(returns[BASELINE])}로 돈을 잃었고, 같은 기간 코스피는 {pct(total_return(market.panel.kospi, start, end))}였다. 기준안은 평균적으로 순자산의 {pct(m['avg_stock'], 1)}만 주식으로 들고 있었으므로 지수와 바로 견줄 수는 없다.
- **모든 후보가 '10일 중앙값이 0.10%p 이상 높을 것'에서 걸렸다.** 기준안의 중앙값은 {pct(s.median, 3)}이고 가장 많이 나아진 설정도 {best_median * 100:+.3f}%p였다. 중앙값이 0보다 크려면 오른 창이 절반을 넘어야 하는데, 오른 창이 가장 많은 설정도 {pct(most_up, 1)}뿐이다. 기준안의 창은 오른 것 {pct((wins > 1e-12).mean(), 1)}, 내린 것 {pct((wins < -1e-12).mean(), 1)}, 내내 현금이라 그대로인 것 {pct((wins.abs() <= 1e-12).mean(), 1)}다. 현금으로 있는 날이 많은 계좌에서는 이 조건이 설정 사이의 작은 차이를 가려내지 못한다.
- **중앙값 조건 때문에만 탈락한 것도 아니다.** {condition_note(passed, different)}
- **차이는 작고 거래 수가 적다.** 2023~2024년 신규 매수는 기준안이 {count}건이다. 최종 후보가 될 수 있는 설정(문턱 60점 이하) 중 누적수익률이 가장 높은 것은 {label(top)}의 {pct(allowed[top])}(신규 매수 {n_top}건)로, 기준안과 {(allowed[top] - returns[BASELINE]) * 100:.2f}%p 차이다. 거래 몇 건의 결과로 뒤바뀔 수 있는 크기다.
{high_cut_note({p: (returns[p], sum(entries(results[p])[2:])) for p in results if p == BASELINE or p.cut > FINAL_CUT})}
- **기준안의 손실은 주가 손실이 더 크고 비용이 이를 키웠다.** 2023~2024년에 산 {len(bought)}건은 비용을 빼기 전에 {gross / 1e4:+,.0f}만 원, 비용 {bought.cost.sum() / 1e4:,.0f}만 원을 빼면 {bought.pnl.sum() / 1e4:+,.0f}만 원이다. 비용을 뺀 뒤 이익이 난 거래는 {(bought.pnl > 0).sum()}건이다.
- 기준안의 신규 매수는 {nav.index[0].year}~2024년을 모두 합쳐도 {sum(entries(base))}건이고, 이 중 2022년은 {sum(entries(base)[:2])}건뿐이다."""


def build() -> str:
    panel = load_panel().cut(pd.Timestamp(END))
    market = SimpleNamespace(panel=panel)  # trade_metrics는 일별 표만 쓴다
    segments = [(FINAL, None), *SPLITS]
    searched = {tuple(halves): tried(halves) for halves, _ in segments}
    settings = list(dict.fromkeys(p for found, _ in searched.values() for p in found))
    results = {p: run_params(p) for p in settings}
    start, end = period(FINAL)
    candidate = searched[tuple(FINAL)][1][-1]
    best = candidate if candidate == BASELINE or survives_cost(candidate) else BASELINE
    costly = [replace(p, roundtrip_cost=HIGH_COST) for p in dict.fromkeys([BASELINE, candidate])]
    results_cost = {p: run_params(p) for p in costly}
    ids = {p: f"E{i:02d}" for i, p in enumerate([*settings, *costly], 1)}
    main = list(dict.fromkeys([BASELINE, *(p for _, picks in searched.values() for p in picks)]))
    base = results[BASELINE]

    stages = searched[tuple(FINAL)][0]
    accounts = table(["실험", "설정", *ACCOUNT], [[ids[p], label(p), *account_row(results[p], FINAL)] for p in stages])
    counts = table(["실험", "설정", "2023~2024 합계", *HALVES],
                   [[ids[p], label(p), sum(entries(results[p])[2:]), *entries(results[p])] for p in stages])
    gates = table(["실험", "설정", "신규 매수", *CONDITIONS.values(), "선택 대상"],
                  [[ids[p], label(p), sum(entries(results[p])[2:]), *gate_row(p, results, FINAL), "예" if p.cut <= FINAL_CUT else "아니오"]
                   for p in stages if p != BASELINE])
    cost = table(["실험", "설정", "신규 매수", *ACCOUNT],
                 [[ids[p], "기준안 / 비용 0.50%" if replace(p, roundtrip_cost=BASELINE.roundtrip_cost) == BASELINE else label(p),
                   sum(entries(r)[2:]), *account_row(r, FINAL)] for p, r in results_cost.items()])
    cost_note = ("비용 0.50%로 확인할 후보가 없어 기준안만 다시 계산했다." if candidate == BASELINE
                 else f"후보 판정: 중앙값 {'○' if cost_gate(candidate)['median'] else '×'}, 최대낙폭 {'○' if cost_gate(candidate)['mdd'] else '×'}")

    walk, past_gates = [], []
    for halves, later in SPLITS:
        found, picks = searched[tuple(halves)]
        pick, position = picks[-1], list(HALVES).index(later)
        rows = [("기준안", BASELINE)] if pick == BASELINE else [("고른 값", pick), ("기준안", BASELINE)]
        for kind, p in rows:
            past, after = summarize(results[p], halves), summarize(results[p], [later])
            nav = results[p].nav.set_index("date").nav
            name = "기준안(고른 값)" if pick == BASELINE else f"{kind}: {label(p)}"
            walk.append([f"{halves[0]}~{halves[-1]}", later, name, pct(total_return(nav, *period(halves))), pct(past.mdd), pct(past.median, 3),
                         sum(entries(results[p])[:position]), pct(total_return(nav, *HALVES[later])), pct(after.mdd), pct(after.median, 3),
                         entries(results[p])[position], pct(total_return(panel.kospi, *HALVES[later]))])
        rows = [[ids[p], label(p), sum(entries(results[p])[:position]), *gate_row(p, results, halves)]
                for p in found if p != BASELINE and p.cut <= FINAL_CUT]
        past_gates.append(f"### 과거 {halves[0]}~{halves[-1]} (이후 {later})\n\n" + table(["실험", "설정", "신규 매수", *CONDITIONS.values()], rows))

    trades = table(TRADE, [row for p in main for row in trade_rows(label(p), results[p], market, start, end)])
    by_half = table(TRADE, [row for h in HALVES for row in trade_rows(f"기준안 {h}", base, market, *HALVES[h])])
    all_trades = table(TRADE, [row for p in stages for row in trade_rows(f"{ids[p]} {label(p)}", results[p], market, start, end)])
    flows = "\n\n".join(f"### {label(p)}\n\n" + table(["이유", *YEARS, "합계"], [
        [reason, *row, sum(row)] for reason, *row in funnel(results[p]).itertuples()
        if sum(row) or reason in ("유동성 한도", "업종 한도", "계좌 위험 한도")]) for p in main)
    blocked = {p: funnel(results[p]).loc["계좌 위험 한도"].sum() for p in stages}
    limited = ["시가 갭(시가가 전일 종가보다 높음)", "손절 거리 8% 초과", "유동성 한도", "업종 한도", "계좌 위험 한도", "종목 한도", "점수 없음"]
    blocks = table(["실험", "설정", "신호 합계", "체결", *limited],
                   [[ids[p], label(p), *(f.loc[["신호 합계", "체결", *limited]].sum(axis=1))] for p in stages for f in [funnel(results[p])]])
    filled = base.orders[base.orders.status == "filled"].assign(size=size_limits(base, panel, BASELINE))
    sized = pd.DataFrame({y: filled["size"][filled.date.dt.year == y].value_counts() for y in YEARS}).reindex(SIZE_LIMITS).fillna(0).astype(int)
    sizes = table(["수량을 정한 한도", *YEARS, "합계"], [[REASONS[k], *row, sum(row)] for k, *row in sized.itertuples()])
    recent = filled[filled.date.between(start, end)]
    share = recent.units * recent.limit / base.nav.set_index("date").nav[recent.decided].to_numpy()
    held = holding_days(base.trades[base.trades.entry_date.between(start, end)], panel.close.index)
    risk = base.nav.planned_risk / base.nav.nav
    gaps = table(["거래일", "관측 수", "평균", "중앙값"], [[f"{n}일째", len(x), pct(x.mean()), pct(x.median())] for n in (5, 10) for x in [gap_returns(base.orders, panel, n)]])
    violated = [ids[p] for p, r in (results | results_cost).items() if r.violations]
    fin = pd.read_parquet(ROOT / "data" / "finance.parquet", columns=["period_end", "interest_source"])
    interest = fin.interest_source[fin.period_end.between("2021-12-01", "2024-09-30")]
    rules = load_rules()
    listing = table(["실험", "설정"], [[i, label(p)] for p, i in ids.items()])

    return f"""# 비교 실험 보고서

네 가지 값(배점, 조사 문턱, 시가총액 하한, 계좌 한도)을 바꿔 가며 같은 과거 자료로 가상 매매를 한 결과다. 이 보고서는 2024년 12월까지만 계산했다. 2025년 이후는 설정을 고정한 뒤에 계산한다.

## 1. 결론

{conclusion(best, results, market)}

## 2. 숫자 읽는 법

| 말 | 뜻 |
| --- | --- |
| 설정 표기 | 재무·추세·위험 배점 / 조사 문턱 / 시가총액 하한 / 계좌 한도. 기준안은 40·30·30 / 60점 / 3,000억 / 2.50% |
| 신규 매수 | 새로 산 종목 수. 이미 가진 종목을 더 산 증액은 빼고 센다. 이 수가 적을수록 결과를 믿기 어렵다 |
| 누적수익률 | 비용을 뺀 뒤 구간 전체에서 계좌가 늘거나 준 비율 |
| 최대낙폭 | 가장 높았던 때부터 가장 많이 줄어든 비율. 작을수록 안전하다 |
| 10일 창 | 하루씩 옮기며 잰 10거래일 동안의 계좌 수익률. 서로 겹치므로 독립된 표본이 아니다 |
| 10일 중앙값 | 10일 창을 줄 세웠을 때 한가운데 값 |
| 오른 창, 무매수 창 | 수익이 난 창의 비율, 그 열흘 동안 새로 산 종목이 없는 창의 비율 |
| 하위 10% 평균 | 가장 나빴던 10% 창의 평균. 0에 가까울수록 덜 잃었다 |
| 평균 주식 비중 | 순자산 가운데 주식으로 들고 있던 비율의 평균. 나머지는 현금이다 |
| 회전율 | (산 금액 + 판 금액) ÷ 2 ÷ 평균 순자산. 2년 합계다 |
| 한도 위반 | 주문할 때 정해 둔 위험 한도를 넘긴 횟수. 0이어야 한다. 2022~2024년 전체를 센다 |
| 손익비 | 이익 난 거래의 평균 이익률 ÷ 손실 난 거래의 평균 손실률. 한쪽이 없으면 산출 불가 |

- 2023H1은 2023년 상반기(1~6월), H2는 하반기(7~12월)다.
- 비용은 사고파는 것을 합쳐 0.33%이며 세금을 포함한다. 배당은 넣지 않았다.

## 3. 설정별 결과 (2023~2024년)

E01~E24는 배점 4가지와 문턱 6가지를 짝지은 것이고, 그다음은 앞에서 고른 값에서 시가총액 하한과 계좌 한도만 바꾼 것이다.

{accounts}

{same_note(stages, results, ids)}기준안의 한도 위반은 {base.violations}건이다. 전체 실험에서 위반이 있는 설정: {", ".join(violated) or "없음"}.

### 신규 매수 수

{counts}

- 2022년은 코스피가 60일선 아래인 날이 많아 신호가 적다. 코스피가 60일선보다 높은 날은 2022년 {above_days(panel, 2022)}, 2023년 {above_days(panel, 2023)}, 2024년 {above_days(panel, 2024)}이다.

## 4. 채택 조건 통과 표 (2023~2024년)

○는 통과, ×는 탈락이다. 모두 ○여야 후보가 된다. 비교 상대는 언제나 원래 기준안이다.

{gates}

- 중앙값 +0.10%p: 10일 중앙값이 기준안보다 0.10%p 이상 높다.
- 최대낙폭, 하위 10%: 기준안보다 나쁘지 않다.
- 구간 일관성: 네 반년 가운데 세 번 이상 중앙값이 기준안보다 높다.
- 이웃 값: 문턱을 한 칸 옆으로 옮겨도 중앙값이 기준안보다 높고 최대낙폭이 커지지 않는다. 시가총액과 계좌 한도는 비교할 이웃이 없다.
- 단계별 선택: {" → ".join("기준안" if p == BASELINE else label(p) for p in searched[tuple(FINAL)][1])} (배점·문턱 → 시가총액 → 계좌 한도)

## 5. 비용을 0.50%로 높인 결과

{cost_note}

{cost}

## 6. 과거에서 고른 값이 이후에도 통했는가

각 구간의 과거 자료만으로 같은 순서로 고르고, 바로 다음 반년의 성과를 적었다.

{table(["과거", "이후", "설정", "과거 수익률", "과거 낙폭", "과거 중앙값", "과거 신규 매수", "이후 수익률", "이후 낙폭", "이후 중앙값", "이후 신규 매수", "이후 코스피"], walk)}

{"- 네 구간 모두 통과한 설정이 없어 기준안을 골랐다. 그래서 이 표는 기준안의 반년 성적일 뿐이며, '바꾼 값이 이후에도 통하는가'는 확인하지 못했다." if all(searched[tuple(h)][1][-1] == BASELINE for h, _ in SPLITS) else ""}
- 구간별 통과 표는 부록 A에 있다. 첫 구간의 과거인 2022년은 신규 매수가 기준안 기준 {sum(entries(base)[:2])}건뿐이라 판단 근거가 약하다.

## 7. 거래 성과 (눌림 신호별, 2023~2024년)

20일선은 주가가 20일 평균 아래로 내려갔다가 다시 올라온 신호, 60일선은 60일 평균에 닿았다가 반등한 신호다. 둘 다 해당하면 20일선으로 센다.

{trades}

- 거래당 손익률은 판 것까지 끝난 거래의 비용 뺀 평균이다. 10일 수익률은 산 날부터 10거래일째까지이고, 그 전에 팔았으면 나머지 날은 현금으로 둔 것으로 본다.
- 신호일별 평균은 같은 날 산 종목을 하나로 묶어 계산한 값이다. 코스피 대비는 같은 기간 코스피 등락을 뺀 값이다.
- 거래가 20건 이하이면 하위 5% 평균은 가장 나쁜 거래 한 건의 값이다.

### 기준안의 반년별 거래

{by_half}

## 8. 못 산 이유 (2022~2024년)

기술적 신호가 난 종목·날짜를 하나씩 따라가 어디에서 걸렸는지 센 것이다. 신호는 코스피 보통주 전체에서 세므로 거래 자격이 없는 종목도 들어 있다.

{flows}

- **점수 없음은 한도 때문에 못 산 것이 아니다.** 거래 자격이 없는 종목(시가총액·거래대금 미달, 금융업, 적자 등)이거나 점수에 필요한 지표가 하나라도 없는 종목이다. 둘은 나누어 세지 않았다.
- 한도 이름은 **한 주도 살 수 없게 만든** 한도다. 한도 때문에 수량이 줄었지만 산 경우는 들어 있지 않다.
- **계좌 한도가 매수를 막은 횟수는 기준안 {blocked[BASELINE]}건이고, 모든 설정 중 가장 많은 것이 {max(blocked.values())}건이다.** 보유분의 계획손실 합계는 기준안에서 평균 {pct(risk.mean())}, 최대 {pct(risk.max())}로, 한도인 순자산의 {BASELINE.account_risk:.2%}와 비교된다.

### 산 종목의 수량은 무엇이 정했나 (기준안)

{sizes}

- 앞의 '못 산 이유' 표에서 유동성 한도가 0인 것은 "유동성 때문에 한 주도 못 산 적이 없다"는 뜻이지 한도가 작동하지 않았다는 뜻이 아니다. 체결 {len(filled)}건 가운데 {sized.loc["liquidity"].sum()}건은 유동성 한도(하루 거래대금 중앙값의 {rules["liquidity_limit"]:.2%})가 수량을 정했다. 증액도 한 건으로 센다.
- **평균 주식 비중이 {pct(account_metrics(base, start, end)["avg_stock"], 1)}에 그친 까닭:** 2023~2024년({len(base.nav[base.nav.date.between(start, end)])}거래일)에 {len(recent)}번 샀고, 한 번의 주문 금액은 평균 순자산의 {pct(share.mean(), 1)}였으며, 평균 {held.mean():.1f}거래일(중앙값 {held.median():.0f}거래일) 만에 팔았다. 산 횟수가 적고, 한 번의 주문 금액이 종목 한도 {rules["name_limit"]:.0%}보다 작고, 금방 팔아 대부분 현금으로 있었다.

### 설정별 비교

{blocks}

### 시가 갭으로 못 산 종목의 이후 등락 (기준안)

{gaps}

주문 가격(전일 종가) 대비 등락이며 비용을 빼지 않았다. 실제로는 그 가격에 살 수 없었으므로 놓친 수익이 아니라 참고값이다.

## 9. 자료의 한계

{limits()}
- 일부 회사는 공시 항목 이름이 모호해 순이익이 틀렸을 수 있다. NAVER(035420) 2022년 1분기까지, 미래산업(025560) 2023년 4분기와 2024년 4분기, LS네트웍스(000680) 2022년, 와이투솔루션(011690) 2023년 4분기~2024년 3분기다. 점수 가운데 이익수익률 하나에만 영향을 준다.
- 전년도 숫자를 다시 썼거나 계산 기준이 섞인 분기는 해당 지표를 비워 두었다. 그 때문에 모든 지표가 갖춰진 비율이 해마다 약 5~9%p 낮아졌다.
- **이자비용 대신 이자지급액을 쓴 자료가 많다.** 이자비용을 공시하지 않은 보고서는 현금흐름표의 이자지급액으로 이자보상배율을 계산했다. 운용계획서는 이 경우를 미확인으로 두므로 원칙과 다르다(설계 5절). 그대로 빼면 비교할 종목이 거의 남지 않아 정한 처리다. 결산일이 2021년 12월~2024년 9월인 재무자료 {len(interest):,}줄 가운데 {(interest == "int_paid").sum():,}줄({pct((interest == "int_paid").mean(), 1)})이 여기에 해당한다. 점수 가운데 이자보상배율 하나에 영향을 준다.
- LLM 점수 보정은 넣지 않았다. 여기의 결과는 기본점수만 쓴 가상 계좌다.
- 2023~2024년은 후보를 고르는 데 쓴 기간이다. 이 기간의 성적은 앞으로의 성적을 보장하지 않는다.

## 10. 재현 정보

- 서로 다른 설정 {len(ids)}개를 계산했다(비용 0.50% 포함).
- 보고서를 만들 때의 마지막 커밋 {commit()}, 코드·자료 내용으로 만든 판본 {version()}
- 자료 파일을 만든 날 {collected()}, 계산 기간 {panel.close.loc["2022":].index[0]:%Y-%m-%d} ~ {panel.close.index[-1]:%Y-%m-%d}
- 시작 잔고 {rules["start_cash"]:,}원. 전날 종가를 주문 가격으로 두고 다음 날 시가가 그 이하일 때만 시가에 전량 체결된 것으로 본다.
- 고정한 한도: 거래당 {rules["trade_risk"]:.2%}, 종목 {rules["name_limit"]:.0%}, 업종 {rules["sector_limit"]:.0%}, 하루 거래대금 중앙값의 {rules["liquidity_limit"]:.2%}, 손절 거리 {rules["max_stop_distance"]:.0%}

{listing}

## 부록 A. 과거 구간별 채택 조건

문턱 60점 이하와 시가총액·계좌 한도 비교만 적었다. 신규 매수는 과거 구간의 합계다.

{(chr(10) * 2).join(past_gates)}

## 부록 B. 모든 설정의 거래 성과 (2023~2024년)

{all_trades}
"""


def same_note(stages, results, ids) -> str:
    """기준안과 다른데 서로 순자산이 똑같은 시가총액 설정이 있으면 오류가 아닌 이유를 적는다."""
    low, high = (replace(BASELINE, **change) for change in STAGE2)
    if low not in stages or not results[low].nav.equals(results[high].nav):
        return ""
    bought = [set(zip(r.trades.entry_date, r.trades.code)) for r in (results[BASELINE], results[low], results[high])]
    only = ", ".join(f"{code}({day:%Y-%m-%d})" for day, code in sorted(bought[0] - bought[1]))
    return (f"{ids[low]}와 {ids[high]}의 성적이 같은 것은 우연이다. 후보와 점수는 서로 다르지만 실제로 산 종목이 같았다. "
            f"둘 다 기준안이 산 {only} 한 건만 사지 않았다. 기준안에서도 문턱을 겨우 넘은 종목이라 점수가 조금 바뀌자 60점 아래로 내려갔다.\n\n")


def above_days(panel, year) -> str:
    over = (panel.kospi > panel.kospi.rolling(60).mean()).loc[str(year)]
    return f"{over.sum()}일({over.mean():.0%})"


def main() -> None:
    path = ROOT / "results" / "archive" / "비교_보고서.md"
    path.write_text(build(), encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
