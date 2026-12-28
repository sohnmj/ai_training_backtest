"""규칙 변경 시험: python -m bt.rule_test -> results/archive/규칙_시험_보고서.md

규칙과 채택 기준은 docs/superpowers/specs/2026-12-26-rule-change-test.md에 시험 전에 고정했다. 보고서는 2024년까지만 계산한다.
"""
import pickle
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pandas as pd

from bt.config import BASELINE, ROOT, Params, load_rules
from bt.experiment import END, FINAL, HIGH_COST, START, collected, commit, confirm_record, load_inputs, params_toml, run_params, version
from bt.metrics import max_drawdown, open_pnl, segment, total_return
from bt.panel import failures, load_panel
from bt.report import entries, holding_days, pct, table
from bt.selection import EPS, HALVES, period

SETTINGS = {"① 손절 거리": replace(BASELINE, far_stop=True), "② 시가 갭": replace(BASELINE, limit_up=True),
            "③ 60일선 매도": replace(BASELINE, ma60_twice=True),
            "①+②+③": replace(BASELINE, far_stop=True, limit_up=True, ma60_twice=True)}
CRITERIA = {"return": "1. 수익률이 0%와 기준안보다 높음", "halves": "2. 반년 3번 이상 우위", "risk": "3. 낙폭 7% 이하, 위반 0건",
            "without_top": "4-가. 상위 3건 제외", "costly": "4-나. 비용 0.50%", "buys": "5. 신규 매수 30건"}
CONFIRM_START, CONFIRM_END = "2025-01-01", "2026-12-24"
SPEC = "docs/superpowers/specs/2026-12-26-rule-change-test.md"
OLD_RUNS = "results/runs/44e7941eb516-ba2d368c2033"  # 규칙을 넣기 전 코드로 계산한 28개 설정
EXITS = {"stop": "손절선", "open_below_stop": "시가가 손절선 이하", "ma60": "60일선", "ma20": "20일선", "trail": "최고 종가 − 3×ATR", "hot": "과열 종목 20일선 1일", "delisted": "상장폐지"}
UNKNOWN = ["결산월 자료 없음", "재무자료 없음", "재무자료 180일 초과", "외화 재무제표", "영업이익 자료 없음", "자본총계 자료 없음", "감사의견 미확인"]


def new_trades(result, start, end=END) -> pd.DataFrame:
    return result.trades[result.trades.entry_date.between(start, end)]


def profits(trades, result, panel, end) -> pd.Series:
    """거래별 비용을 뺀 손익(원). 끝까지 남은 거래는 평가손익이다."""
    fills, market = result.orders[result.orders.status == "filled"], SimpleNamespace(panel=panel)
    return pd.Series([open_pnl(t, fills, market, pd.Timestamp(end)) if pd.isna(t["exit_date"]) else t["pnl"]
                      for t in trades.to_dict("records")], index=trades.index, dtype=float)


def measure(result, costly, panel) -> dict:
    """기준 1~5에 쓰는 값. costly는 비용 0.50%로 계산한 같은 설정이다. 한도 위반은 2022년부터 센다."""
    start, end = period(FINAL)
    nav, high = (r.nav.set_index("date").nav for r in (result, costly))
    values, trades = segment(nav, start, end), new_trades(result, start, end)
    top = profits(trades, result, panel, end).nlargest(3).sum()
    return {"return": total_return(nav, start, end), "halves": [total_return(nav, *HALVES[h]) for h in FINAL],
            "mdd": max_drawdown(nav, start, end), "violations": result.violations,
            "without_top": float((values.iloc[-1] - values.iloc[0] - top) / values.iloc[0]),
            "costly": total_return(high, start, end), "buys": len(trades)}


def judge(m, base) -> dict[str, bool]:
    """기준 1~5의 통과 여부. 같은 값이면 탈락이다."""
    return {"return": m["return"] > EPS and m["return"] > base["return"] + EPS,
            "halves": sum(a > b + EPS for a, b in zip(m["halves"], base["halves"])) >= 3,
            "risk": m["mdd"] <= 0.07 + EPS and m["violations"] == 0,
            "without_top": m["without_top"] > base["without_top"] + EPS,
            "costly": m["costly"] > base["costly"] + EPS,
            "buys": m["buys"] >= 30}


def winner(values, passed) -> Params | None:
    """모두 통과한 설정 중 수익률 1위 하나. 없으면 None."""
    ranked = sorted((p for p, row in passed.items() if all(row.values())), key=lambda p: -values[p]["return"])
    if len(ranked) > 1 and values[ranked[0]]["return"] - values[ranked[1]]["return"] <= EPS:
        raise ValueError("1위 설정의 수익률이 같아 하나를 정할 수 없다")
    return ranked[0] if ranked else None


def evaluate() -> tuple[dict, dict, Params | None]:
    """(설정별 값, 설정별 통과 여부, 1위). 2024년까지만 쓴다."""
    panel = load_panel().cut(pd.Timestamp(END))
    values = {p: measure(run_params(p), run_params(replace(p, roundtrip_cost=HIGH_COST)), panel) for p in (BASELINE, *SETTINGS.values())}
    passed = {p: judge(values[p], values[BASELINE]) for p in SETTINGS.values()}
    return values, passed, winner(values, passed)


def confirm(p) -> dict:
    """기준 6: 1~5를 통과한 1위 하나만 2025년 이후 자료로 한 번 확인한다. 계산하기 전에 기록을 남겨 두 번째 호출을 막는다."""
    if confirm_record().exists():
        raise FileExistsError(f"이미 확인했다: {confirm_record()}")
    if p is None or p != evaluate()[2]:
        raise ValueError("기준 1~5를 통과한 1위 설정만 확인할 수 있다")
    with open(confirm_record(), "x", encoding="utf-8") as f:
        f.write(f'recorded_at = "{pd.Timestamp.now(tz="Asia/Seoul"):%Y-%m-%dT%H:%M:%S%z}"\ncommit = "{commit()}"\n\n{params_toml(p)}')
    cand, base = (total_return(run_params(q, CONFIRM_END).nav.set_index("date").nav, CONFIRM_START, CONFIRM_END) for q in (p, BASELINE))
    return {"return": cand, "base": base, "passed": cand > EPS and cand > base + EPS}


# 보고서


def won(value) -> str:
    return f"{value:+,.0f}원"


def mark(ok) -> str:
    return "○" if ok else "×"


def exit_table(result, panel, start, end) -> list[list]:
    """매도 사유별 건수, 평균 보유일, 평균 손익. 사유가 겹친 거래는 겹친 조합 한 줄에 한 번만 센다."""
    trades = new_trades(result, start, end)
    reason = trades.reason.map(lambda text: " + ".join(name for key, name in EXITS.items() if key in text.split("+")) or "보유 중(평가손익)")
    pnl = profits(trades, result, panel, end)
    ret = pnl / (trades.units * trades.entry_price)
    groups = [(name, reason == name) for name in reason.value_counts().index] + [("합계", reason.notna())]
    return [[name, int(own.sum()), f"{days.mean():.1f}일" if len(days) else "-", won(pnl[own].mean()), pct(ret[own].mean())]
            for name, own in groups for days in [holding_days(trades[own], panel.close.index)]]


def largest(result, panel) -> tuple:
    """2023~2024년에 산 거래 중 가장 많이 번 것: (거래, 손익, 구간 시작 순자산 대비)."""
    start, end = period(FINAL)
    pnl = profits(new_trades(result, start, end), result, panel, end)
    return result.trades.loc[pnl.idxmax()], pnl.max(), pnl.max() / segment(result.nav.set_index("date").nav, start, end).iloc[0]


def no_score(skips, panel, failed) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """'점수 없음'을 겹치지 않게 (자격 미달, 자료가 없어 자격을 판단 못 함, 자격은 있는데 지표 누락)으로 나눈다.

    앞의 둘은 신호별 해당 사유 표다. 확인된 미달 사유가 하나라도 있으면 없는 자료가 있어도 자격 미달로 센다.
    """
    own = skips[skips.reason == "no_score"]
    at = panel.raw_close.index.get_indexer(own.date), panel.raw_close.columns.get_indexer(own.code)
    hit = pd.DataFrame({name: bad[at] for name, bad in failed.items()})
    unknown = hit[[name for name in hit if name in UNKNOWN]]
    short = hit.drop(columns=unknown.columns)
    bad = short.any(axis=1)
    return short[bad], unknown[~bad & unknown.any(axis=1)], int((~hit.any(axis=1)).sum())


def reason_table(hit) -> str:
    first = Counter(hit.idxmax(axis=1)) if len(hit) else {}
    return table(["이유", "해당하는 신호(겹침)", "맨 처음 걸린 이유로만 센 수"],
                 [[name, n, first.get(name, 0)] for name, n in hit.sum().items() if n] + [["합계", "-", len(hit)]])


def trade_changes(base, other, start) -> list[int]:
    """기준안과 견준 거래 수: [새로 산 것, 사지 않은 것, 둘 다 샀지만 매도일이 다른 것, 매도일은 같고 수량만 다른 것]."""
    a, b = (new_trades(r, start).set_index(["entry_date", "code"]) for r in (base, other))
    both = a.index.intersection(b.index)
    moved = a.exit_date[both].fillna(pd.Timestamp.max) != b.exit_date[both].fillna(pd.Timestamp.max)
    resized = (a.units[both] - b.units[both]).abs() > 1e-6
    return [len(b.index.difference(both)), len(a.index.difference(both)), int(moved.sum()), int((resized & ~moved).sum())]


def exact(old, new) -> dict[str, bool]:
    return ({name: getattr(old, name).equals(getattr(new, name)) for name in ("nav", "trades", "orders", "skips")}
            | {"violations": old.violations == new.violations})


def unchanged(folder) -> list[tuple[Params, dict[str, bool]]]:
    """이전 코드로 저장한 결과와 지금 코드의 결과가 정확히 같은지."""
    found = []
    for path in sorted(folder.glob("*.pkl")):
        *values, end = path.stem.split("_")
        a, b, c, *rest = map(float, values)
        p, old = Params((a, b, c), *rest), pickle.loads(path.read_bytes())
        found.append((p, exact(old, run_params(p, end))))
    return found


def outcome(best) -> str:
    if best is None:
        return '기준 1~5를 모두 통과한 설정이 없다. 결과: "수익성 미입증"'
    name = next(name for name, p in SETTINGS.items() if p == best)
    return f"기준 1~5를 모두 통과한 설정 중 수익률 1위는 {name}이다. 6번 확인은 이 설정 하나만 한다(아직 하지 않았다)."


def build() -> str:
    panel, fin, audit, company, *_ = load_inputs(END)
    values, passed, best = evaluate()
    start, end = period(FINAL)
    names = {"기준안": BASELINE} | SETTINGS
    results = {name: run_params(p) for name, p in names.items()}
    base, rules = results["기준안"], load_rules()

    gates = table(["설정", *CRITERIA.values(), "모두 통과"],
                  [[name, *(mark(passed[p][c]) for c in CRITERIA), mark(all(passed[p].values()))] for name, p in SETTINGS.items()])
    rows = []
    for name, p in names.items():
        m = values[p]
        better = "-" if p == BASELINE else f"{sum(a > b + EPS for a, b in zip(m['halves'], values[BASELINE]['halves']))}번"
        rows.append([name, pct(m["return"]), better, pct(m["mdd"]), f"{m['violations']}건", pct(m["without_top"]), pct(m["costly"]), f"{m['buys']}건"])
    numbers = table(["설정", "누적수익률", "기준안보다 높은 반년", "최대낙폭", "한도 위반", "상위 3건을 뺀 수익률", "비용 0.50% 수익률", "신규 매수"], rows)
    halves = table(["설정", *FINAL], [[name, *map(pct, values[p]["halves"])] for name, p in names.items()])
    buys = table(["설정", *HALVES, "2023~2024 합계"], [[name, *entries(r), sum(entries(r)[2:])] for name, r in results.items()])
    tops = []
    for name, p in names.items():
        t, pnl, share = largest(results[name], panel)
        skips = results[name].skips
        blocked = int(((skips.reason == "account") & (skips.date >= start)).sum())
        sold = "보유 중" if pd.isna(t.exit_date) else f"{t.exit_date:%Y-%m-%d}"
        tops.append([name, f"{panel.name.at[t.entry_date, t.code]} ({t.entry_date:%Y-%m-%d} ~ {sold})", won(pnl), pct(share), pct(values[p]["return"]),
                     pct(values[p]["return"] - share), f"{blocked}건"])
    top = table(["설정", "가장 많이 번 거래", "손익", "수익률에서 차지한 몫", "전체 누적수익률", "그 한 건을 뺀 수익률", "계좌 위험 한도로 못 산 신호"], tops)
    changes = table(["설정", "기간", "새로 산 거래", "사지 않은 거래", "매도일이 다른 거래", "수량만 다른 거래", "다른 거래 합계"],
                    [[name, f"{first[:4]}~2024", *row, sum(row)] for name in SETTINGS for first in (START, start)
                     for row in [trade_changes(base, results[name], first)]])
    exits = "\n\n".join(f"### {name}, {first[:4]}~2024년에 산 거래\n\n"
                        + table(["매도 사유", "거래 수", "평균 보유 거래일", "거래당 평균 손익", "거래당 평균 손익률"], exit_table(r, panel, first, end))
                        for name, r in results.items() for first in (START, start))

    short, unknown, missing = no_score(base.skips, panel, failures(panel, fin, audit, company, BASELINE.min_marcap))
    total = int((base.skips.reason == "no_score").sum())
    split = table(["구분", "신호 수", "비율"], [[name, f"{n:,}", pct(n / total, 1)] for name, n in (
        ("거래 자격 미달", len(short)), ("재무·감사 자료가 없어 자격을 판단하지 못함", len(unknown)), ("자격은 있지만 점수 지표가 빠짐", missing),
        ("합계", len(short) + len(unknown) + missing))])

    same = unchanged(ROOT / OLD_RUNS)
    checks = table(["배점", "문턱", "시가총액", "계좌 한도", "비용", "순자산", "거래", "주문", "탈락", "위반 수"],
                   [["·".join(f"{w:.4g}" for w in p.weights), f"{p.cut:g}", f"{p.min_marcap / 1e8:,.0f}억", f"{p.account_risk:.2%}",
                     f"{p.roundtrip_cost:.2%}", *("같음" if ok else "다름" for ok in row.values())] for p, row in same])
    seen = (ROOT / SPEC).read_text(encoding="utf-8").split("## 6번 확인 기간 중 이미 본 기간")[1].strip()

    return f"""# 규칙 변경 시험 보고서

매매 규칙 세 가지를 하나씩, 그리고 모두 켠 네 설정을 과거 자료로 가상 매매해 기준안과 견준 결과다. 규칙과 채택 기준은 계산하기 전에 [고정한 문서](../{SPEC})를 그대로 따랐다. 이 시험에서는 2024년 12월까지만 계산했고 2025년 이후는 계산하지 않았다.

| 설정 | 바꾼 규칙 |
| --- | --- |
| 기준안 | 손절선까지 거리가 8%를 넘으면 사지 않는다. 다음 날 시가가 판단일 종가 이하일 때만 산다. 종가가 60일선 아래로 한 번 내려가면 판다 |
| ① 손절 거리 | 8%를 넘어도 산다. 거리가 멀수록 적게 산다 |
| ② 시가 갭 | 판단일 종가보다 1% 높은 값(호가 단위로 내림)까지 산다 |
| ③ 60일선 매도 | 종가가 이틀 연속 60일선 아래일 때 판다 |
| ①+②+③ | 셋을 모두 켠다 |

## 1. 채택 기준 통과 표 (2023~2024년)

○는 통과, ×는 탈락이다. 하나라도 ×면 탈락이다.

{gates}

### 판단에 쓴 값

{numbers}

- 1번은 수익률이 0%와 기준안보다 모두 높아야 한다. 4번의 두 가지는 각각 기준안의 같은 칸보다 높아야 한다. 같은 값이면 탈락이다.
- 최대낙폭은 계좌가 가장 높았던 때부터 가장 많이 줄어든 비율이다. 한도 위반은 2022년부터 센 수다.
- 상위 3건을 뺀 수익률: 2023~2024년에 새로 산 거래 가운데 비용을 뺀 이익(원)이 가장 큰 3건의 손익을 계좌 손익에서 뺐다. 설정마다 자기 상위 3건을 뺐고, 나머지 거래의 수량은 다시 계산하지 않았다.
- 나머지 칸은 왕복 비용 0.33% 기준이다.

### 반년별 수익률

{halves}

### 수익이 몇 건에서 나왔나 (참고, 채택 기준 아님)

{top}

- 4-가 기준은 상위 3건을 뺀 수익률이 기준안보다 높은지만 본다. 0%보다 높아야 한다는 조건은 없다.
- 보유 종목의 위험은 '지금 주가 − 손절선'으로 세고 손절선은 같은 종목을 더 살 때 말고는 오르지 않는다. 그래서 크게 오른 종목을 들고 있으면 계좌 위험 한도가 차서 다른 종목을 못 산다. 마지막 열은 2023~2024년에 계좌 위험 한도로 못 산 신호를 원인과 상관없이 모두 센 수다.

## 2. 반년별 신규 매수 수

이미 가진 종목을 더 산 것은 세지 않는다. H1은 상반기, H2는 하반기다.

{buys}

## 3. 기준안과 다른 거래

산 날과 종목이 같으면 같은 거래로 보고 견줬다. 앞의 거래가 달라지면 남은 현금과 한도가 달라져 뒤의 거래도 바뀔 수 있다.

{changes}

## 4. 매도 사유

기간은 산 날 기준이다. **사유가 겹친 거래는 '손절선 + 60일선'처럼 겹친 조합의 줄에 한 번만 센다.** 그래서 줄을 모두 더하면 거래 수와 같다. 끝까지 팔지 않은 거래는 마지막 종가로 평가하고 보유일 평균에서는 뺀다. 손익은 비용을 뺀 값이다. ③을 켠 설정의 '60일선'은 이틀 연속 이탈을 뜻한다.

{exits}

## 5. '점수 없음' {total:,}건의 구분 (기준안, 2022~2024년)

기술적 신호가 났지만 점수가 없어 사지 않은 경우다. 겹치지 않게 셋으로 나눴다.

{split}

확인된 미달 사유가 하나라도 있으면, 없는 자료가 함께 있어도 '거래 자격 미달'로 셌다.

### 거래 자격 미달 {len(short):,}건의 이유

{reason_table(short)}

### 자격을 판단하지 못한 {len(unknown):,}건의 이유

{reason_table(unknown) if len(unknown) else "해당 없음"}

- 한 신호가 여러 이유에 해당할 수 있어 가운데 열은 더하면 신호 수보다 많다. 오른쪽 열은 표의 위에서부터 보아 처음 걸린 이유로만 세어 합계가 맞다.
- 다른 통화로 재무제표를 내는 회사는 원화 금액이 없어 '판단하지 못함'에 넣었다.

## 6. 6번 확인 기간 중 이미 본 기간

{seen}

## 7. 이 결과의 한계

- **규칙 세 가지는 2022~2024년의 결과를 보고 만든 것이다.** 같은 기간으로 시험했으므로 좋게 나온 숫자가 있어도 앞으로 통한다는 증거가 되지 못한다.
- **거래가 적다.** 2023~2024년 신규 매수는 기준안 {values[BASELINE]["buys"]}건, 네 설정 {min(values[p]["buys"] for p in SETTINGS.values())}~{max(values[p]["buys"] for p in SETTINGS.values())}건이다. 몇 건의 결과로 순서가 바뀔 수 있다.
- 시가가 지정가 이하이면 시가에 전량 산 것으로 계산했다. 실제로는 일부만 체결되거나 늦게 체결될 수 있다.
- 배당과 LLM 점수 보정은 넣지 않았다. 자료의 한계는 [비교 보고서](비교_보고서.md) 9절과 같다.

## 8. 기준안이 그대로인지 확인

규칙을 넣으면서 코드가 바뀌었으므로, 규칙을 넣기 전에 저장한 {len(same)}개 설정({OLD_RUNS})을 새 코드로 다시 계산해 하나씩 견줬다. 순자산, 거래, 주문, 탈락 기록, 위반 수가 모두 정확히 같은 설정은 {sum(all(row.values()) for _, row in same)}개, 다른 설정은 {sum(not all(row.values()) for _, row in same)}개다.

{checks}

## 9. 재현 정보

- 보고서를 만들 때의 마지막 커밋 {commit()}, 코드·자료 내용으로 만든 판본 {version()}
- 자료 파일을 만든 날 {collected()}, 계산 기간 {base.nav.date.iloc[0]:%Y-%m-%d} ~ {base.nav.date.iloc[-1]:%Y-%m-%d}, 시작 잔고 {rules["start_cash"]:,}원

## 10. 결과

{outcome(best)}
"""


def main() -> None:
    path = ROOT / "results" / "archive" / "규칙_시험_보고서.md"
    path.write_text(build(), encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
