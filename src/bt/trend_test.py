"""추세추종 규칙 시험: python -m bt.trend_test -> results/archive/추세_시험_보고서.md

규칙과 채택 기준은 docs/superpowers/specs/2026-12-26-trend-test.md에 시험 전에 고정했다.
"""
import math
import pickle
from collections import defaultdict
from dataclasses import replace

import pandas as pd

from bt.config import PREVIOUS, ROOT, TREND, Params, load_rules
from bt.experiment import HIGH_COST, MAX_MDD, START, TREND_END, collected, commit, run_params, trend_x, version
from bt.metrics import max_drawdown, segment, total_return
from bt.panel import load_panel
from bt.report import holding_days, pct, table
from bt.rule_test import EXITS, exact, exit_table, mark, new_trades, profits, winner, won
from bt.selection import EPS
from bt.signals import bull

SPEC = "docs/superpowers/specs/2026-12-26-trend-test.md"
OLD_RUNS = "results/runs/5b7ba2e13a6c-ba2d368c2033"  # 추세추종 규칙을 넣기 전 코드로 계산한 결과
JUDGED = {"2023~2024": ("2023-01-01", "2024-12-31"), "2025~2026": ("2025-01-01", TREND_END)}
WHOLE = {"2022~2026 전체": (START, TREND_END)}
PERIODS = {"2022": (START, "2022-12-31"), **JUDGED, **WHOLE}
HALVES = {f"{year} {half}": (f"{year}-{first}", f"{year}-{last}") for year in range(2022, 2027)
          for half, first, last in (("상반기", "01-01", "06-30"), ("하반기", "07-01", "12-31"))}
CRITERIA = {"return": "1. 두 기간 모두 R보다 높음", "without_top": "2. 상위 3건을 빼도 두 기간 모두 R보다 높음", "risk": "3. 낙폭 15% 이하, 위반 0건"}
CHIPS = {"005930": "삼성전자", "000660": "SK하이닉스", "009150": "삼성전기"}
LIMITS = {"trade": "거래당 위험", "account": "계좌 위험", "name": "종목", "sector": "업종", "liquidity": "유동성", "cash": "현금"}
SKIPPED = {"no_score": "점수 없음", "earnings_blocked": "실적 발표 임박", "earnings_unknown": "실적 일정 확인 불가", "cut": "점수 60점 미만",
           "holding_corr": "보유 종목과 상관", "daily_cap": "하루 20종목 초과", "candidate_corr": "먼저 고른 후보와 상관",
           "pending_exit": "매도 예정", "loss": "손실 중이라 증액 안 함", "lower_stop": "손절선이 낮아져 증액 안 함", "distance": "손절 거리",
           "liquidity": "유동성 한도", "sector": "업종 한도", "account": "계좌 위험 한도", "name": "종목 한도", "trade": "거래당 위험 한도", "cash": "현금 부족"}


def nav_of(result) -> pd.Series:
    return result.nav.set_index("date").nav


def own_trades(result, panel, start, end) -> pd.DataFrame:
    """기간 안에 새로 산 거래와 비용을 뺀 손익(원), 손익률. 기간 뒤에 판 거래는 기간 마지막 종가로 평가한다."""
    trades = new_trades(result, start, end)
    trades = trades.assign(exit_date=trades.exit_date.where(trades.exit_date <= pd.Timestamp(end)))
    gain = profits(trades, result, panel, end)
    fills = result.orders[result.orders.status == "filled"]
    amount = fills.units * fills.price
    paid = [amount[(fills.code == code) & fills.date.between(first, last)].sum()
            for code, first, last in zip(trades.code, trades.entry_date, trades.exit_date.fillna(pd.Timestamp(end)))]
    return trades.assign(gain=gain, ret=gain / pd.Series(paid, index=trades.index, dtype=float))


def without_top(result, panel, start, end, n=3) -> float:
    """가장 많이 번 n건의 손익을 뺀 수익률."""
    values = segment(nav_of(result), start, end)
    top = own_trades(result, panel, start, end).gain.nlargest(n).sum()
    return float((values.iloc[-1] - values.iloc[0] - top) / values.iloc[0])


def measure(result, panel) -> dict:
    nav = nav_of(result)
    return {"return": total_return(nav, START, TREND_END), "mdd": max_drawdown(nav, START, TREND_END), "violations": result.violations,
            "returns": [total_return(nav, *p) for p in JUDGED.values()],
            "without_top": [without_top(result, panel, *p) for p in JUDGED.values()]}


def judge(m, base) -> dict[str, bool]:
    """기준 1~3의 통과 여부. 같은 값이면 탈락이다."""
    def higher(name):
        return all(a > b + EPS for a, b in zip(m[name], base[name]))

    return {"return": higher("returns"), "without_top": higher("without_top"), "risk": m["mdd"] <= MAX_MDD + EPS and m["violations"] == 0}


def outcome(best: Params | None, settings) -> str:
    if best is None:
        return "기준을 모두 통과한 설정이 없다."
    name = next(name for name, p in settings.items() if p == best)
    return f"기준을 모두 통과한 설정 중 2022~2026년 수익률 1위는 {name}이다. 설정 고정은 사용자 승인을 따로 받는다."


def gap_over(result, panel, params, limits=None) -> dict[str, int]:
    """판단일의 계좌에 주문가 대신 체결가를 넣었을 때 한도를 넘는 매수 체결 수. 주문가보다 비싸게 산 것만 센다.

    limits(판단일, 종목, 강한 추세)는 그 주문의 한도. 없으면 추세추종 시험의 한도를 쓴다.
    """
    fixed = load_rules() | {"account_risk": params.account_risk} | ({"name_limit": 0.20, "sector_limit": 0.40} if params.trend else {})
    limits = limits or (lambda day, code, strong: fixed | ({"trade_risk": math.inf} if strong else {}))
    close, ma60 = panel.close.ffill(), panel.close.rolling(60).mean().ffill()
    nav, trades = nav_of(result), result.trades
    strong = dict(zip(zip(result.sizes.decided, result.sizes.code), result.sizes.strong))
    fills = result.orders[result.orders.status == "filled"]
    fills = fills.assign(strong=[strong[o.decided, o.code] for o in fills.itertuples()])
    found = dict.fromkeys(("종목 한도", "업종 한도", "계좌 위험 한도", "거래당 위험 한도", "합계(중복 제외)"), 0)
    for day, group in fills.groupby("decided"):
        if not (group.price > group.limit).any():
            continue
        name, sector, risk = defaultdict(float), defaultdict(float), defaultdict(float)
        for t in trades[(trades.entry_date <= day) & ~(trades.exit_date <= day)].itertuples():
            own = fills[(fills.code == t.code) & fills.date.between(t.entry_date, day)]
            units, price = own.units.sum(), close.at[day, t.code]
            name[t.code] += units * price
            sector[panel.sector.at[day, t.code]] += units * price
            risk[t.code] += units * max(price - (ma60.at[day, t.code] if own.strong.iloc[0] else own.stop.iloc[-1]), 0)
        for o in group.itertuples():
            name[o.code] += o.units * o.price
            sector[panel.sector.at[day, o.code]] += o.units * o.price
            risk[o.code] += o.units * (o.price - (ma60.at[day, o.code] if o.strong else o.stop))
        most = nav[day] + 0.01 / 0.0075  # 원장의 위반 검사와 같은 0.01원의 여유
        for o in group[group.price > group.limit].itertuples():
            rules = limits(day, o.code, o.strong)
            hit = {"종목 한도": name[o.code] > most * rules["name_limit"], "업종 한도": sector[panel.sector.at[day, o.code]] > most * rules["sector_limit"],
                   "계좌 위험 한도": sum(risk.values()) > most * rules["account_risk"],
                   "거래당 위험 한도": risk[o.code] > most * rules["trade_risk"]}
            for key, over in hit.items():
                found[key] += bool(over)
            found["합계(중복 제외)"] += any(hit.values())
    return found


def unchanged(folder) -> list[tuple]:
    """이전 코드로 저장한 모든 결과와 지금 코드의 결과가 정확히 같은지: (설정, 종료일, 표별 결과)."""
    found = []
    for path in sorted(folder.glob("*.pkl")):
        *values, end = path.stem.split("_")
        a, b, c, *rest = map(float, values)
        p = Params((a, b, c), *rest)
        found.append((p, end, exact(pickle.loads(path.read_bytes()), run_params(p, end))))
    return found


# 보고서


def trade_table(results, panel, start, end) -> str:
    rows = []
    for name, r in results.items():
        t = own_trades(r, panel, start, end)
        days = holding_days(t, panel.close.index)
        base = segment(nav_of(r), start, end).iloc[0]
        top = t.loc[t.gain.idxmax()]
        rows.append([name, f"{len(t)}건", pct((t.gain > 0).mean(), 1), pct(t.ret.mean()), pct(t.ret.median()), f"{days.mean():.1f}일",
                     pct(without_top(r, panel, start, end)), f"{panel.name.at[top.entry_date, top.code]} ({top.entry_date:%Y-%m-%d} 매수)",
                     f"{won(top.gain)} ({pct(top.gain / base)}p)"])
    return table(["설정", "신규 매수", "이익 난 비율", "거래당 평균 손익률", "거래당 중앙값", "평균 보유 거래일", "상위 3건을 뺀 수익률", "가장 많이 번 거래", "그 손익(기간 수익률 중 몫)"], rows)


def chip_table(result, panel, params) -> str:
    trades = own_trades(result, panel, START, TREND_END)
    strong = dict(zip(zip(result.sizes.decided, result.sizes.code), result.sizes.strong))
    fills = result.orders[(result.orders.status == "filled") & ~result.orders["add"].astype(bool)].set_index(["date", "code"]).decided
    rows = [[CHIPS[t.code], f"{t.entry_date:%Y-%m-%d}", "보유 중" if pd.isna(t.exit_date) else f"{t.exit_date:%Y-%m-%d}",
             "-" if not params.trend else "강한 추세" if strong[fills[t.entry_date, t.code], t.code] else "그 밖", f"{t.units * t.entry_price:,.0f}원", pct(t.ret), won(t.gain),
             " + ".join(text for key, text in EXITS.items() if key in t.reason.split("+")) if pd.notna(t.exit_date) else "-"]
            for t in trades[trades.code.isin(CHIPS)].itertuples()]
    if not rows:
        return "세 종목을 한 번도 사지 않았다."
    return table(["종목", "산 날", "판 날", "구분", "매수 금액(증액 포함)", "손익률", "손익", "매도 사유"], rows)


def same_note(x_name, x, e) -> str:
    """E가 X와 같은 계좌가 됐을 때의 설명."""
    if not nav_of(x).equals(nav_of(e)):
        return ""
    trail = e.trades.reason.str.contains("trail")
    alone = int((trail & (e.trades.reason == "trail")).sum())
    return (f"\n**E의 결과는 {x_name}와 완전히 같다.** {x_name}는 이미 모든 종목을 20일선 2일 이탈로 팔기 때문에 E가 새로 더하는 것은 하락장의 3×ATR 규칙뿐이다. "
            f"이 규칙은 {int(trail.sum())}번 걸렸고, 이 규칙만으로 판 거래는 {alone}건이다. 나머지는 같은 날 다른 규칙에도 걸려 매도일이 바뀌지 않았다. "
            "그래서 이 시험으로는 '상황별 손절'이 B, C, D에 도움이 되는지 알 수 없다. 정한 규칙에 따라 그 조합은 계산하지 않았다.\n")


def electric_table(settings) -> str:
    """HD현대일렉트릭을 2024-01-04에 샀는지에 따라 달라진 2023~2024년 수익률."""
    rows = []
    for name, p in settings.items():
        for cost in (p.roundtrip_cost, HIGH_COST):
            r = run_params(replace(p, roundtrip_cost=cost), TREND_END)
            bought = ((r.trades.code == "267260") & (r.trades.entry_date == "2024-01-04")).any()
            rows.append([name, f"{cost:.2%}", "샀다" if bought else "못 샀다", pct(total_return(nav_of(r), *JUDGED["2023~2024"]))])
    return table(["설정", "비용", "2024-01-04 매수", "2023~2024 수익률"], rows)


def lower(values, base) -> str:
    """values가 base보다 낮은 기간."""
    found = [f"{name} {pct(values[name])}(비교 {pct(base[name])})" for name in values if values[name] < base[name] - EPS]
    return ", ".join(found) or "없음"


def build() -> str:
    panel = load_panel().cut(pd.Timestamp(TREND_END))
    x = trend_x()
    settings = {"R": PREVIOUS, **TREND, "E": replace(x, regime=True)}
    x_name = next(name for name, p in TREND.items() if p == x)
    results = {name: run_params(p, TREND_END) for name, p in settings.items()}
    costly = {name: nav_of(run_params(replace(p, roundtrip_cost=HIGH_COST), TREND_END)) for name, p in settings.items()}
    navs = {name: nav_of(r) for name, r in results.items()}
    values = {p: measure(results[name], panel) for name, p in settings.items()}
    new = {name: p for name, p in settings.items() if name != "R"}
    passed = {p: judge(values[p], values[PREVIOUS]) for p in new.values()}
    best = winner(values, passed)
    kospi = panel.kospi

    gates = table(["설정", *CRITERIA.values(), "모두 통과"],
                  [[name, *(mark(passed[p][c]) for c in CRITERIA), mark(all(passed[p].values()))] for name, p in new.items()])
    numbers = table(["설정", *(f"{name} 수익률" for name in JUDGED), *(f"{name} 상위 3건 제외" for name in JUDGED), "2022~2026 최대낙폭", "한도 위반", "2022~2026 수익률"],
                    [[name, *map(pct, m["returns"]), *map(pct, m["without_top"]), pct(m["mdd"]), f"{m['violations']}건", pct(m["return"])]
                     for name, p in settings.items() for m in [values[p]]]
                    + [["코스피 보유", *(pct(total_return(kospi, *p)) for p in JUDGED.values()), "-", "-",
                        pct(max_drawdown(kospi, START, TREND_END)), "-", pct(total_return(kospi, START, TREND_END))]])
    pick = table(["설정", "2022~2026 수익률", "최대낙폭", "낙폭 15% 이하"],
                 [[name, pct(values[p]["return"]), pct(values[p]["mdd"]), mark(values[p]["mdd"] <= MAX_MDD + EPS)] for name, p in TREND.items()])
    safe = any(values[p]["mdd"] <= MAX_MDD + EPS for p in TREND.values())
    why = "낙폭이 15% 이하인 설정 중 수익률이 가장 높다" if safe else "낙폭이 15% 이하인 설정이 없어 낙폭이 가장 작은 설정을 골랐다"

    lines = {**navs, "코스피 보유": kospi}
    returns = {name: {label: total_return(nav, *p) for label, p in PERIODS.items()} for name, nav in lines.items()}
    by_period = table(["설정", *PERIODS], [[name, *map(pct, row.values())] for name, row in returns.items()])
    by_half = table(["반년", *lines], [[label, *(pct(total_return(nav, *p)) for nav in lines.values())] for label, p in HALVES.items()])
    drawdowns = table(["설정", *PERIODS], [[name, *(pct(max_drawdown(nav, *p)) for p in PERIODS.values())] for name, nav in lines.items()])
    share = {name: (r.nav.stock / r.nav.nav).set_axis(r.nav.date) for name, r in results.items()}
    weights = table(["설정", *PERIODS], [[name, *(pct(s[a:b].mean(), 1) for a, b in PERIODS.values())] for name, s in share.items()])
    worse = "\n".join(f"- **{name}**: 코스피보다 낮은 기간은 {lower(returns[name], returns['코스피 보유'])}."
                      + ("" if name == "R" else f" R보다 낮은 기간은 {lower(returns[name], returns['R'])}.") for name in settings)
    trades = "\n\n".join(f"### {label}에 산 거래\n\n{trade_table(results, panel, *p)}" for label, p in (WHOLE | JUDGED).items())
    exits = "\n\n".join(f"### {name}\n\n" + table(["매도 사유", "거래 수", "평균 보유 거래일", "거래당 평균 손익", "거래당 평균 손익률"], exit_table(r, panel, START, TREND_END))
                        for name, r in results.items())

    sizes, fates, overs = [], [], []
    for name, r in results.items():
        for label, own in (("강한 추세", r.sizes[r.sizes.strong.astype(bool)]), ("그 밖", r.sizes[~r.sizes.strong.astype(bool)])):
            if name != "R" or label == "그 밖":
                sizes.append([name, label if name != "R" else "전체", len(own), *(int((own.limit == key).sum()) for key in LIMITS)])
        status = r.orders.status.value_counts()
        cut = int((r.orders.shares[r.orders.status == "filled"] < r.sizes.shares[r.orders.status == "filled"]).sum())
        fates.append([name, len(r.orders), *(int(status.get(s, 0)) for s in ("filled", "gap", "limit_up", "cash", "untradable")), cut,
                      int((r.skips.reason == "account").sum())])
        overs.append([name, *gap_over(r, panel, settings[name]).values()])
    size = table(["설정", "구분", "주문 수(증액 포함)", *LIMITS.values()], sizes)
    fate = table(["설정", "주문 수", "체결", "시가가 비싸 못 삼", "상한가로 못 삼", "현금 부족으로 못 삼", "거래정지 등", "현금이 모자라 줄여 산 것", "계좌 위험 한도로 막힌 신호"], fates)
    over = table(["설정", "종목 한도", "업종 한도", "계좌 위험 한도", "거래당 위험 한도", "합계(중복 제외)"], overs)

    chips = "\n\n".join(f"### {name}\n\n{chip_table(r, panel, settings[name])}" for name, r in results.items())
    missed = table(["종목", *settings], [[label, *(", ".join(f"{SKIPPED[k]} {n}" for k, n in r.skips[r.skips.code == code].reason.value_counts().items()) or "-"
                                                 for r in results.values())] for code, label in CHIPS.items()])

    down = ~bull(panel)[START:]
    ups = {name: nav.pct_change().reindex(down.index).fillna(0) for name, nav in lines.items()}
    down_days = table(["설정", *PERIODS], [["하락장 거래일 수", *(f"{int(down[a:b].sum())}일 / {len(down[a:b])}일" for a, b in PERIODS.values())]]
                      + [[name, *(pct((1 + u[a:b][down[a:b]]).prod() - 1) for a, b in PERIODS.values())] for name, u in ups.items()])
    down_weight = table(["설정", *PERIODS], [[name, *(pct(s[a:b][down[a:b]].mean(), 1) for a, b in PERIODS.values())] for name, s in share.items()])
    high = table(["설정", *PERIODS], [[name, *(pct(total_return(nav, *p)) for p in PERIODS.values())] for name, nav in costly.items()])

    same = unchanged(ROOT / OLD_RUNS)
    ok = sum(all(row.values()) for *_, row in same)
    checks = table(["배점", "문턱", "시가총액", "계좌 한도", "비용", "규칙 ①②③", "계산 끝", "순자산", "거래", "주문", "탈락", "위반 수"],
                   [["·".join(f"{w:.4g}" for w in p.weights), f"{p.cut:g}", f"{p.min_marcap / 1e8:,.0f}억", f"{p.account_risk:.2%}", f"{p.roundtrip_cost:.2%}",
                     "".join(mark(v) for v in (p.far_stop, p.limit_up, p.ma60_twice)), end, *("같음" if v else "다름" for v in row.values())] for p, end, row in same])

    return f"""# 추세추종 규칙 시험 보고서

오르는 종목을 더 많이 사고 더 오래 들고 가도록 바꾼 다섯 설정(A~E)을 2022년 첫 거래일부터 {TREND_END}까지 가상으로 매매한 결과다. 직전 시험의 1위 설정(R), 코스피를 사서 그대로 들고 있는 경우와 견줬다. 규칙과 채택 기준은 계산하기 전에 [고정한 문서](../{SPEC})를 따랐다. **F와 G(하락장 매수)는 사용자 요청으로 어떤 설정도 돌리기 전에 철회했고 계산하지 않았다.**

| 설정 | 내용 |
| --- | --- |
| R | 직전 시험 1위(①+②+③). 종목 10%, 업종 20%, 계좌 위험 2.5%. 다음 날 시가가 1% 넘게 오르면 사지 않는다 |
| A | 시가가 올라도 산다. 종목 20%, 업종 40%, 계좌 위험 6%. '강한 추세'인 종목은 거래당 위험 0.75%를 적용하지 않아 더 많이 산다. 매도는 R과 같다 |
| B | A + 강한 추세 종목은 손절선과 20일선을 보지 않고, 종가가 60일선 아래로 2일 연속이면 판다 |
| C | B와 같고 3일 연속 |
| D | B와 같고 5일 연속 |
| E | {x_name} + 시장과 업종에 따른 매도(코스피가 약하거나 업종이 약하면 20일선, 하락장이면 최고 종가에서 3×ATR 하락) |

- **강한 추세:** 종가 > 60일선 > 120일선 > 224일선이고 120일선과 224일선이 20거래일 전보다 높은 종목이다. C와 D는 두 장기선이 오르는 동안만 3일과 5일을 기다리고, 아니면 2일에 판다.
- **ATR:** 최근 14거래일의 하루 평균 변동폭이다.

## 1. 채택 기준 통과 표

○는 통과, ×는 탈락이다. 하나라도 ×면 탈락이고, 같은 값도 탈락이다.

{gates}

### 판단에 쓴 값

{numbers}

- 상위 3건 제외: 그 기간에 새로 산 거래 중 가장 많이 번 3건의 손익을 계좌 손익에서 뺐다. 설정마다 자기 상위 3건을 뺐고, 기간 끝에 남은 거래는 마지막 종가로 평가했다.
- 한도 위반은 주문을 정한 시점의 금액으로 센다. 최대낙폭은 계좌가 가장 높았던 때부터 가장 많이 줄어든 비율이다.

## 2. E의 바탕이 된 설정(X): {x_name}

{pick}

X는 {x_name}다. {why}.
{same_note(x_name, results[x_name], results["E"])}
## 3. 코스피나 R보다 나쁜 기간

{worse}

## 4. 기간별 수익률

{by_period}

### 반년별

{by_half}

2026년 하반기는 {TREND_END}까지다. 코스피는 지수 등락률이고 배당과 비용은 넣지 않았다.

### 기간별 최대낙폭

{drawdowns}

### 평균 주식 비중

{weights}

나머지는 현금이다. 현금 이자는 넣지 않았다.

## 5. 거래 성적

손익은 비용을 뺀 값이고, 기간 끝에 남은 거래는 마지막 종가로 평가했다. 증액은 신규 매수로 세지 않는다. 평균 보유일은 기간 안에 판 거래만 센다.

{trades}

## 6. 매도 사유 (2022~2026년에 산 거래)

사유가 겹친 거래는 겹친 조합 한 줄에 한 번만 센다. '60일선'은 R, A, B에서 2일 연속, C에서 3일, D에서 5일 연속 이탈이다(강한 추세가 아닌 종목은 모두 2일).

{exits}

## 7. 주문 금액을 정한 한도

여러 한도 중 가장 작은 금액이 주문 금액이 된다. 어떤 한도가 정했는지 센 표다.

{size}

### 주문 결과와 막힌 신호

{fate}

### 시가가 올라 체결 뒤 한도를 넘은 매수

주문할 때는 한도 안이었지만 다음 날 시가가 비싸서 체결 금액으로는 한도를 넘은 건수다. 판단일의 계좌에서 주문가만 체결가로 바꿔 셌다. 채택 기준의 위반에는 넣지 않는다.

{over}

## 8. 삼성전자, SK하이닉스, 삼성전기

{chips}

### 신호가 났지만 주문하지 않은 이유(건수)

{missed}

## 9. 하락장 (코스피 종가가 60일선 이하인 날)

모든 설정은 하락장에 새 신호를 받지 않는다. 표는 하락장인 날의 하루 수익률만 이어 곱한 값이고, 전날까지 산 종목의 손익이다. F와 G를 철회했으므로 하락장에서 새로 고른 거래는 없다.

{down_days}

### 하락장인 날의 평균 주식 비중

{down_weight}

## 10. 비용을 0.50%로 높였을 때 (참고, 채택 기준 아님)

{high}

### 거래정지된 종목 하나가 결과를 크게 바꿨다

B는 비용을 0.50%로 높이면 전체 수익률이 크게 떨어진다. 비용으로 나간 돈 때문이 아니라 **거래정지된 종목 하나가 다섯 달 동안 신규 매수를 모두 막았기 때문**이다.

- 비용이 달라지며 보유 종목이 조금씩 바뀌었고, 0.50%에서만 2023-06-19에 백광산업(001340) 6주를 샀다. 이 종목은 2023-07-18부터 2024-04-19까지 거래가 멈췄다.
- 주가가 60거래일 넘게 움직이지 않아 상관계수를 계산할 수 없게 됐고, "보유 종목과 상관계수를 계산할 수 없으면 사지 않는다"는 규칙이 2023-11-06부터 2024-04-15까지 신호 53건을 모두 막았다. 2024년에 크게 오른 HD현대일렉트릭도 그중 하나다. 8절 표의 '보유 종목과 상관'에는 이 경우가 들어 있다.
- **C와 D도 두 비용 모두에서 같은 일을 겪었다.** 그래서 B, C, D의 차이를 60일선 확인 일수(2일, 3일, 5일)의 효과로 볼 수 없다. R, A, E와 0.33%의 B는 겪지 않았다.
- HD현대일렉트릭은 B의 2023~2024년 차이를 대부분 설명하지만 전체 기간 차이는 그렇지 않다. 2025~2026년에 산 종목과 금액도 달라졌다.

{electric_table(settings)}

## 11. 이 결과의 한계

- **모든 기간의 결과를 이미 본 뒤 만든 규칙이고 다섯 가지를 비교했다.** 통과해도 과거에 맞춘 결과일 수 있다. 독립 검증은 2027-01-14부터의 새 자료로만 한다.
- 시가에 주문 수량이 모두 체결된다고 가정했다. 실제로는 일부만 체결되거나 더 비싸게 살 수 있다. 상한가 여부는 시가가 전날 종가보다 29.5% 이상 높은지로만 봤다.
- 상위 몇 건이 수익 대부분을 만드는 방식이라 짧은 기간의 결과는 크게 달라질 수 있다.
- 배당, 현금 이자, LLM 점수 보정은 넣지 않았다.

## 12. 기존 설정이 그대로인지 확인

새 규칙을 넣기 전에 저장한 결과 {len(same)}개({OLD_RUNS})를 새 코드로 다시 계산해 견줬다. 정확히 같은 것은 {ok}개, 다른 것은 {len(same) - ok}개다. 규칙 ①②③이 모두 ○인 줄이 R, 모두 ×이고 40·30·30 / 60점 / 3,000억 / 2.50%인 줄이 기준안이다.

{checks}

## 13. 재현 정보

- 보고서를 만들 때의 마지막 커밋 {commit()}, 코드·자료 내용으로 만든 판본 {version()}
- 자료 파일을 만든 날 {collected()}, 계산 기간 {navs["R"].index[0]:%Y-%m-%d} ~ {navs["R"].index[-1]:%Y-%m-%d}, 시작 잔고 {load_rules()["start_cash"]:,}원

## 14. 결과

{outcome(best, settings)}
"""


def main() -> None:
    path = ROOT / "results" / "archive" / "추세_시험_보고서.md"
    path.write_text(build(), encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
