"""국면별 매매 시험: python -m bt.regime_test -> results/archive/국면_시험_보고서.md

규칙과 채택 기준은 docs/superpowers/specs/2026-12-26-regime-rules.md에 시험 전에 고정했다.
"""
from dataclasses import replace

import pandas as pd

from bt.config import PREVIOUS, REGIME, ROOT, load_rules
from bt.experiment import HIGH_COST, START, TREND_END, build_market, collected, commit, run_params, version
from bt.ledger import Account
from bt.metrics import max_drawdown, total_return
from bt.panel import load_panel
from bt.regime import ORDER, market_modes
from bt.report import pct, table
from bt.rule_test import EXITS, mark, winner, won
from bt.trend_test import (HALVES, JUDGED, LIMITS, SKIPPED, WHOLE, gap_over, judge, lower, measure, nav_of, own_trades, trade_table,
                           unchanged, without_top)

SPEC = "docs/superpowers/specs/2026-12-26-regime-rules.md"
OLD_RUNS = "results/runs/323a73f84c53-ba2d368c2033"  # 국면별 규칙을 넣기 전 코드로 계산한 결과
CRITERIA = {"return": "1. 두 기간 모두 R′보다 높음", "without_top": "2. 상위 3건을 빼도 두 기간 모두 R′보다 높음", "risk": "3. 낙폭 15% 이하, 위반 0건"}
YEARS = {str(year): (f"{year}-01-01", min(f"{year}-12-31", TREND_END)) for year in range(2022, 2027)}
PERIODS = {**YEARS, **JUDGED, **WHOLE}
MODES = ORDER[::-1]
SKIPS = SKIPPED | {"cut": "점수 문턱 미달", "holding_corr": "보유 종목과 상관이 높음", "holding_unknown": "보유 종목과의 상관을 계산할 수 없음",
                   "candidate_corr": "먼저 고른 후보와 상관이 높음", "candidate_unknown": "먼저 고른 후보와의 상관을 계산할 수 없음",
                   "mode": "방어 모드", "size": "중립 모드의 101위 밖", "cyclical": "중립 모드의 민감(기타)", "hot": "종목 과열", "hot_sector": "업종 과열"}


def by_mode(result, panel, mode) -> tuple[list[list], list[list]]:
    """(산 날의 모드별 거래 성적, 판 날의 모드별 매도 사유). 모드는 주문을 정한 전 거래일의 것이다."""
    t = own_trades(result, panel, START, TREND_END)
    before = mode.shift()
    t = t.assign(bought=t.entry_date.map(before), sold=t.exit_date.map(before),
                 why=t.reason.map(lambda text: " + ".join(name for key, name in EXITS.items() if key in text.split("+"))))
    entries = [[m, f"{len(own)}건", pct((own.gain > 0).mean(), 1), pct(own.ret.mean()), pct(own.ret.median()), won(own.gain.sum())]
               for m in MODES for own in [t[t.bought == m]] if len(own)]
    exits = [[m, why, f"{len(own)}건", pct(own.ret.mean()), won(own.gain.sum())]
             for m in MODES for why, own in sorted(t[t.sold == m].groupby("why"), key=lambda x: -len(x[1]))]
    left = t[t.exit_date.isna()]
    if len(left):
        exits.append(["-", "보유 중(평가손익)", f"{len(left)}건", pct(left.ret.mean()), won(left.gain.sum())])
    return entries, exits


def build() -> str:
    panel, rules = load_panel().cut(pd.Timestamp(TREND_END)), load_rules()
    base = REGIME["R′"]
    results = {name: run_params(p, TREND_END) for name, p in REGIME.items()}
    values = {p: measure(results[name], panel) for name, p in REGIME.items()}
    new = {name: p for name, p in REGIME.items() if p != base}
    passed = {p: judge(values[p], values[base]) for p in new.values()}
    best = winner(values, passed)
    mode, kospi, days, codes = market_modes(panel), panel.kospi, panel.close.index, panel.close.columns
    old = nav_of(run_params(PREVIOUS, TREND_END))
    lines = {**{name: nav_of(r) for name, r in results.items()}, "R(거래정지 수정 전)": old, "코스피 보유": kospi}

    def grid(value, rows=lines):
        return table(["설정", *PERIODS], [[name, *(pct(value(x, *p)) for p in PERIODS.values())] for name, x in rows.items()])

    gates = table(["설정", *CRITERIA.values(), "모두 통과"],
                  [[name, *(mark(passed[p][c]) for c in CRITERIA), mark(all(passed[p].values()))] for name, p in new.items()])
    numbers = table(["설정", *(f"{name} 수익률" for name in JUDGED), *(f"{name} 상위 3건 제외" for name in JUDGED), "2022~2026 최대낙폭", "한도 위반", "2022~2026 수익률"],
                    [[name, *map(pct, m["returns"]), *map(pct, m["without_top"]), pct(m["mdd"]), f"{m['violations']}건", pct(m["return"])]
                     for name, p in REGIME.items() for m in [values[p]]]
                    + [["코스피 보유", *(pct(total_return(kospi, *p)) for p in JUDGED.values()), "-", "-",
                        pct(max_drawdown(kospi, START, TREND_END)), "-", pct(total_return(kospi, START, TREND_END))]])
    returns = {name: {label: total_return(nav, *p) for label, p in PERIODS.items()} for name, nav in lines.items()}
    worse = "\n".join(f"- **{name}**: 코스피보다 낮은 기간은 {lower(returns[name], returns['코스피 보유'])}."
                      + ("" if name == "R′" else f" R′보다 낮은 기간은 {lower(returns[name], returns['R′'])}.") for name in REGIME)
    by_half = table(["반년", *lines], [[label, *(pct(total_return(nav, *p)) for nav in lines.values())] for label, p in HALVES.items()])
    share = {name: (r.nav.stock / r.nav.nav).set_axis(r.nav.date) for name, r in results.items()}
    now = mode[START:]
    changed = (mode != mode.shift())[START:]
    mode_days = table(["연도", *MODES, "모드가 바뀐 횟수"], [[y, *(f"{int((now[y] == m).sum())}일" for m in MODES), f"{int(changed[y].sum())}번"] for y in YEARS])
    mode_weight = table(["설정", *MODES], [[name, *(pct(s[now == m].mean(), 1) for m in MODES)] for name, s in share.items()])
    daily = {name: nav.pct_change().reindex(now.index).fillna(0) for name, nav in lines.items()}
    held = mode.shift()[START:]  # 그날 쓰는 모드는 전날 종가로 정한 것이다
    mode_return = table(["설정", *MODES], [[name, *(pct((1 + d[held == m]).prod() - 1) for m in MODES)] for name, d in daily.items()])

    modes = {name: by_mode(r, panel, mode) for name, r in results.items()}
    entries = table(["설정", "산 모드", "거래 수", "이익 난 비율", "거래당 평균 손익률", "거래당 중앙값", "손익 합계"], [[name, *row] for name, (rows, _) in modes.items() for row in rows])
    exits = "\n\n".join(f"### {name}\n\n" + table(["판 모드", "매도 사유", "거래 수", "거래당 평균 손익률", "손익 합계"], rows) for name, (_, rows) in modes.items())

    sizes, fates, overs = [], [], []
    for name, r in results.items():
        at = r.sizes.decided.map(mode)
        for m in MODES:
            for label, own in (("강한 추세", r.sizes[(at == m) & r.sizes.strong.astype(bool)]), ("그 밖", r.sizes[(at == m) & ~r.sizes.strong.astype(bool)])):
                if len(own):
                    sizes.append([name, m, label if name != "R′" else "전체", len(own), *(int((own.limit == key).sum()) for key in LIMITS)])
        status, filled = r.orders.status.value_counts(), r.orders.status == "filled"
        cut = int((r.orders.shares[filled] < r.sizes.shares[filled]).sum())
        fates.append([name, len(r.orders), *(int(status.get(s, 0)) for s in ("filled", "gap", "limit_up", "cash", "untradable")), cut])
        account = Account(build_market(REGIME[name].min_marcap, TREND_END, REGIME[name].groups), REGIME[name], rules)
        limits = lambda day, code, strong: account.limits(days.get_loc(day), codes.get_loc(code), strong)
        overs.append([name, *gap_over(r, panel, REGIME[name], limits).values()])
    counts = {name: r.skips.reason.value_counts() for name, r in results.items()}
    skips = table(["막힌 이유", *results], [[label, *(int(c.get(key, 0)) for c in counts.values())] for key, label in SKIPS.items()
                                       if key == "holding_unknown" or any(key in c for c in counts.values())])
    trades = "\n\n".join(f"### {label}에 산 거래\n\n{trade_table(results, panel, *p)}" for label, p in (WHOLE | JUDGED).items())
    same_as_old = "R′의 순자산은 수정 전 R과 매일 같다. 거래정지 수정은 이 기간의 R에 영향을 주지 않았다." if old.equals(lines["R′"]) else "거래정지 수정으로 R의 결과가 바뀌었다."
    unknown = sum(int(c.get("holding_unknown", 0)) for c in counts.values())
    hot_sales = int(results["G3"].trades.reason.str.contains("hot").sum())
    whole, tops = WHOLE["2022~2026 전체"], {}
    for name, r in results.items():
        t = own_trades(r, panel, *whole)
        tops[name] = f"{t.gain.nlargest(3).sum() / rules['start_cash']:.2%}p"
    summary = "\n".join(f"- **{name}**: 전체 수익률은 R′보다 {pct(abs(m['return'] - b['return']))}p {'높고' if m['return'] > b['return'] else '낮고'}, "
                        f"코스피 보유보다 {pct(abs(m['return'] - k))}p {'높다' if m['return'] > k else '낮다'}. 최대낙폭은 {pct(m['mdd'])}로 R′({pct(b['mdd'])})의 {m['mdd'] / b['mdd']:.1f}배다. "
                        f"가장 많이 번 3건이 {tops[name]}를 벌었고, 이를 빼면 전체 수익률은 {pct(without_top(results[name], panel, *whole))}다."
                        for name, p in new.items() for m, b, k in [(values[p], values[base], total_return(kospi, *whole))])
    r = results["R′"]
    summary += (f"\n- **후보인 R′도 몇 종목에 기댄다.** 가장 많이 번 3건이 {tops['R′']}를 벌었고, 이를 빼면 전체 수익률은 {pct(without_top(r, panel, *whole))}, "
                f"2023~2024년은 {pct(without_top(r, panel, *JUDGED['2023~2024']))}다. 평균 주식 비중이 {pct((r.nav.stock / r.nav.nav).mean())}뿐이라 낙폭이 작은 데는 현금이 많은 영향도 있다. "
                f"전체 수익률은 코스피 보유보다 {pct(total_return(kospi, *whole) - values[base]['return'])}p 낮다.")
    costly = {name: nav_of(run_params(replace(p, roundtrip_cost=HIGH_COST), TREND_END)) for name, p in REGIME.items()}
    same = unchanged(ROOT / OLD_RUNS)
    ok = sum(all(row.values()) for *_, row in same)
    if best is None:
        verdict = "**기준을 모두 통과한 설정이 없다.** 미리 정한 대로 과거 자료로 더 시험하지 않고 R′를 대회 설정 후보로 한다. 고정은 사용자 승인을 따로 받는다."
    else:
        name = next(name for name, p in REGIME.items() if p == best)
        verdict = f"**기준을 모두 통과한 것 중 2022~2026년 수익률 1위는 {name}이다.** 설정 고정은 사용자 승인을 따로 받는다."

    return f"""# 국면별 매매 시험 보고서

시장 모드, 경기 민감도와 규모, 과열 규칙을 하나씩 더한 세 설정(G1~G3)을 2022년 첫 거래일부터 {TREND_END}까지 가상으로 매매한 결과다. 규칙과 채택 기준은 계산하기 전에 [고정한 문서](../{SPEC})를 따랐다.

| 설정 | 내용 |
| --- | --- |
| R′ | 비교 기준. 지금 1위 설정(①+②+③)에서 거래정지 중인 보유 종목을 상관계수 비교에서 뺀 것 |
| G1 | R′ + 시장 모드(공격·중립·방어)별 매수와 매도 |
| G2 | G1 + 경기 민감도와 기업 규모별 배점, 한도, 매도 |
| G3 | G2 + 종목과 업종 과열 |

## 1. 결과

{verdict}

{summary}
- {same_as_old}

○는 통과, ×는 탈락이다. 하나라도 ×면 탈락이고, 같은 값도 탈락이다.

{gates}

### 판단에 쓴 값

{numbers}

- 상위 3건 제외: 그 기간에 새로 산 거래 중 가장 많이 번 3건의 손익을 계좌 손익에서 뺐다. 설정마다 자기 상위 3건을 뺐고, 기간 끝에 남은 거래는 마지막 종가로 평가했다.
- 한도 위반은 주문을 정한 시점의 금액을 그날 모드와 그룹의 한도와 견줘 센다.

## 2. 코스피나 R′보다 나쁜 기간

{worse}

## 3. 기간별 수익률

{grid(total_return)}

### 반년별

{by_half}

2026년은 {TREND_END}까지다. 코스피는 지수 등락률이고 배당과 비용은 넣지 않았다.

### 기간별 최대낙폭

{grid(max_drawdown)}

### 평균 주식 비중

{grid(lambda s, a, b: s[a:b].mean(), share)}

나머지는 현금이고 이자는 넣지 않았다.

## 4. 시장 모드

{mode_days}

### 모드별 누적 수익률

전날 종가로 정한 모드에 따라 나눈 하루 수익률을 이어 곱했다.

{mode_return}

### 모드별 평균 주식 비중

{mode_weight}

## 5. 거래 성적

손익은 비용을 뺀 값이고, 기간 끝에 남은 거래는 마지막 종가로 평가했다. 증액은 신규 매수로 세지 않는다.

{trades}

### 산 날의 모드별 (2022~2026년)

R′는 모드를 쓰지 않는다. 견주려고 같은 날의 모드로 나눴다.

{entries}

## 6. 판 날의 모드와 매도 사유 (2022~2026년)

모드는 판 날의 전 거래일 종가로 정한 것이다. 사유가 겹친 거래는 겹친 조합 한 줄에 한 번만 센다. '60일선'의 연속 이탈 일수는 모드와 그룹에 따라 2, 3, 5일이다.

{exits}

과열 종목을 20일선 이탈 첫날 파는 규칙(G3)으로 판 거래는 {hot_sales}건이다.

## 7. 주문 금액을 정한 한도

여러 한도 중 가장 작은 금액이 주문 금액이 된다. 증액 주문도 센다.

{table(["설정", "모드", "구분", "주문 수", *LIMITS.values()], sizes)}

### 주문 결과

{table(["설정", "주문 수", "체결", "시가가 비싸 못 삼", "상한가로 못 삼", "현금 부족으로 못 삼", "거래정지 등", "현금이 모자라 줄여 산 것"], fates)}

### 신호가 났지만 주문하지 않은 이유 (신호 수)

이유가 여럿이면 맨 처음 걸린 것만 센다. 검사 순서는 점수 없음, 모드·규모·업종, 과열, 실적 발표, 점수, 상관, 한도다.

{skips}

보유 종목과의 상관을 계산할 수 없어 막힌 신호는 네 설정을 합쳐 {unknown}건이다.

### 시가가 올라 체결 뒤 한도를 넘은 매수

주문할 때는 한도 안이었지만 시가가 비싸서 체결 금액으로는 한도를 넘은 건수다. 채택 기준의 위반에는 넣지 않는다.

{table(["설정", "종목 한도", "업종 한도", "계좌 위험 한도", "거래당 위험 한도", "합계(중복 제외)"], overs)}

### 큰 낙폭의 원인 (독립 검토에서 확인)

- **G1:** 2026-02-27의 2억 2,320만 원에서 10-14의 1억 6,220만 원까지 줄었고 2026-12-24까지 회복하지 못했다. 고점에서 주식이 95%였고 삼성전기 28.7%, 셀트리온 21.8%, 한솔케미칼 20.1%, 한미반도체 16.8%였다. 3월 3일과 4일 코스피가 7.2%, 12.1% 내릴 때 계좌는 7.8%, 10.1% 내렸다. 두 날 모두 공격 모드였고 방어 모드는 4일 종가에 켜져 5일부터 팔았다.
- **그 뒤의 재매수:** 반등으로 공격 모드가 네 번 다시 켜졌지만 곧 방어 모드로 돌아갔다. 고점 뒤에 산 20건 중 4건만 이익이었고 합쳐서 3,810만 원을 잃었다.
- **G2:** 2026-02-26의 1억 6,980만 원에서 07-20의 1억 1,820만 원까지 줄었고 모습이 같다. 고점 뒤에 산 29건 중 5건만 이익이었고 합쳐서 3,720만 원을 잃었다. G3도 거의 같다.

## 8. 비용을 0.50%로 높였을 때 (참고, 채택 기준 아님)

{grid(total_return, costly)}

## 9. 이 결과의 한계

- **이미 본 자료로 만든 규칙이다.** 통과해도 과거에 맞춘 결과일 수 있다. 독립 검증은 2027-01-14부터의 새 자료로만 한다.
- **모드의 예측력은 확인되지 않았다.** 방어 모드였던 날 다음의 코스피 누적 수익률은 2022~24년 -13.6%, 2025~26년 +36.5%였다.
- 규칙의 근거로 쓴 신호별 60일 수익률은 계좌를 돌린 결과가 아니다. 평균은 몇 종목이 끌어올렸고 중앙값은 훨씬 낮다.
- 과열 규칙은 매수에 거의 영향이 없다. 상승장의 60점 이상 신호 약 490건 중 종목 과열은 6건뿐이다.
- 문서에 있지만 쓰지 않은 것: 유동성·실적 장세와 선행 PER·EPS, VKOSPI와 반대매매, WICS 중분류와 38개 재무 유형, 테마 과열(과거 자료가 없거나 받지 않음), 실적 국면·투자 스타일·주도력·쏠림(규칙을 더 늘리지 않으려고 뺌).
- 일봉은 기간 중 한 번이라도 시총 2,000억 원을 넘은 종목만 모았다. 나중에 커진 종목이 시장 폭과 업종 계산에 일부 섞인다. 그날까지 넘은 종목만 쓰면 모드가 하루 달라지고, 판정은 같다(독립 검토에서 확인).
- 경기 민감도는 거래소 업종으로 대신했다. 반도체가 따로 없어 전기·전자로 묶었다.
- 시가에 주문 수량이 모두 체결된다고 가정했다. 유동성 한도를 0.2%로 늘린 공격 모드에서는 실제 체결이 더 나쁠 수 있다. 상한가 여부는 시가가 전날 종가보다 29.5% 이상 높은지로만 봤다.
- 배당, 현금 이자, LLM 점수 보정은 넣지 않았다.

## 10. 기존 설정이 그대로인지 확인

새 규칙을 넣기 전에 저장한 결과 {len(same)}개({OLD_RUNS})를 새 코드로 다시 계산해 견줬다. 순자산, 거래, 주문, 탈락, 위반 수가 정확히 같은 것은 **{ok}개**, 다른 것은 {len(same) - ok}개다.

## 11. 지침에 없어 구현하며 정한 해석

- **강한 추세 종목의 증액:** 직전 추세 시험처럼 새 손절선이 더 낮아도 산다. 실제로 쓰인 것은 G1, G2, G3에서 한 번씩이다.
- **규모 순위:** 변경일에 이미 상장폐지된 종목은 순위에서 뺀다. 2023년 3월에는 씨에스윈드, 2026년 3월에는 엔씨소프트가 이 때문에 100위가 됐다. 씨에스윈드는 60점 이상 신호가 없었고, 엔씨소프트는 G2와 G3에서 주문이 두 번 있어 금액이 달라졌을 수 있다.
- **시가가 손절선 이하일 때의 매도:** 산 날 종가로 정한 모드를 쓴다. 해당 거래는 설정마다 한 건이고 전날과 모드가 같아 차이가 없다.

독립 검토에서 앞의 두 가지를 다르게 정해 다시 계산했다. 세 설정 모두 여전히 탈락한다(전체 수익률 / 최대낙폭).

| 다르게 정한 것 | G1 | G2 | G3 |
| --- | ---: | ---: | ---: |
| 손절선이 낮아지는 증액 금지 | 63.06% / 26.99% | 18.55% / 30.37% | 20.09% / 30.56% |
| 상장폐지 종목도 순위에 포함 | 62.19% / 27.32% | 18.91% / 30.13% | 20.50% / 30.27% |
| 둘 다 | 63.06% / 26.99% | 19.02% / 30.09% | 20.63% / 30.25% |

## 12. 재현 정보

- 보고서를 만들 때의 마지막 커밋 {commit()}, 코드·자료 내용으로 만든 판본 {version()}
- 자료 파일을 만든 날 {collected()}, 계산 기간 {lines["R′"].index[0]:%Y-%m-%d} ~ {lines["R′"].index[-1]:%Y-%m-%d}, 시작 잔고 {rules["start_cash"]:,}원
"""


def main() -> None:
    path = ROOT / "results" / "archive" / "국면_시험_보고서.md"
    path.write_text(build(), encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
