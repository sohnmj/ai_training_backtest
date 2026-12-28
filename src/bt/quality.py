"""자료 품질 표: python -m bt.quality -> results/archive/자료_품질.md"""
import numpy as np
import pandas as pd

from bt.collect_dart import AUDIT_YEARS, MIN_MARCAP, MIN_TURNOVER
from bt.config import BASELINE, ROOT, load_rules
from bt.earnings import BLOCK_DAYS, load_calendar, notice_coverage, signal_pairs
from bt.finance import FINANCE, as_of
from bt.panel import failures, judge, load_audit, load_panel, too_small

FIRST_YEAR = 2022  # 그 전은 준비 자료라 매매하지 않는다
MARCAPS = (2000e8, 3000e8, 5000e8)
SCOPE = ("시가총액 미달", "20일 평균 거래대금 미달", "금융 업종", "리츠·스팩")
FROM_KOSDAQ = ["022100", "030190", "034230", "066970", "090460", "097520", "100090", "108320", "178920"]
LIMITS = [  # 설계 10절과 수집 때 확인한 사실
    "일봉만 쓰므로 부분 체결, 취소 지연, 하한가에서 팔리지 않는 상황은 확인할 수 없다.",
    "관리종목·투자경고 등 지정 이력을 복원하지 못했다. 해당 종목이 적격 종목에 섞일 수 있다.",
    "이전 2026년 테스트에서는 설정을 바꿔도 효과가 확인되지 않았다. 진입 규칙이 달라 다시 재지만, 이번에도 차이가 없을 수 있다.",
    "계속기업 불확실성은 공시 원문을 읽어야 해서 이 비교 실험에서는 확인하지 않는다.",
    "결산월은 현재 값만 알 수 있어 과거에 바뀐 결산월은 반영하지 못한다.",
    "대회의 실제 매매 기간, 원금, 거래 가능 시장은 소개 페이지에 없다.",
    "업종은 그날의 거래소 분류를 쓰지만, 기간 중 업종 이름이 바뀐 경우가 있어 같은 회사의 업종이 달라질 수 있다.",
]


def in_scope(panel, failed) -> pd.DataFrame:
    """시총, 거래대금, 업종 조건을 통과한 종목·날짜. 매매하는 연도만 남긴다."""
    ok = panel.raw_close.notna() & ~np.logical_or.reduce([failed[reason] for reason in SCOPE])
    return ok[ok.index.year >= FIRST_YEAR]


def finance_days(panel, fin) -> dict[str, pd.DataFrame]:
    """날짜×종목 재무 상태. as_of를 하루 한 번만 불러 재무 수치를 모두 여기서 계산한다.

    지표 이름: 값이 있는지(earnings_yield는 순이익이 있어야 나온다). connected: 쓸 수 있는 보고서가 있는지.
    published: 공개된 보고서가 있는지. waiting: 최신 분기가 공개됐지만 아직 쓸 수 없는지.
    """
    days, codes = panel.close.index[panel.close.index.year >= FIRST_YEAR], panel.close.columns
    fin = fin[fin.code.isin(codes)].assign(earnings_yield=lambda x: x.net_income)
    periods = fin.groupby(["code", "period_end"], as_index=False).agg(first_pub=("first_pub", "min"), usable=("usable_after", "min"))
    periods = periods.sort_values("period_end")
    out = {name: np.zeros((len(days), len(codes)), dtype=bool) for name in (*FINANCE, "connected", "published", "waiting")}
    for i, day in enumerate(days):
        now = as_of(fin, day)
        j = codes.get_indexer(now.code)
        out["connected"][i, j] = True
        for name in FINANCE:
            out[name][i, j] = now[name].notna()
        newest = periods[periods.first_pub < day].drop_duplicates("code", keep="last")
        j = codes.get_indexer(newest.code)
        out["published"][i, j], out["waiting"][i, j] = True, newest.usable >= day
    return {name: pd.DataFrame(x, index=days, columns=codes) for name, x in out.items()}


def joined(finance) -> pd.DataFrame:
    """지표가 모두 빈 보고서는 결합으로 보지 않는다."""
    return pd.DataFrame(np.logical_or.reduce([finance[x] for x in FINANCE]), *finance["connected"].axes)


def finance_rates(panel, finance, failed) -> pd.DataFrame:
    """연도별 재무 결합률과, 점수에 필요한 지표가 모두 있는 비율. 최저일은 하루 비율의 최솟값이다."""
    scope = in_scope(panel, failed)
    years, total = scope.index.year, scope.sum(axis=1)
    out = {}
    for name, combine in (("결합", np.logical_or), ("지표 완비", np.logical_and)):
        good = (scope & combine.reduce([finance[x] for x in FINANCE])).sum(axis=1)
        out[f"{name} 평균"] = good.groupby(years).sum() / total.groupby(years).sum()
        out[f"{name} 최저일"] = (good / total).groupby(years).min()
    return pd.DataFrame(out)


def late_releases(pairs, calendar) -> tuple[int, int, int]:
    """(실적 일정을 통과한 신호 수, 그중 주문일 당일부터 3거래일 뒤까지 새 분기 실적이 처음 접수된 수,
    그중 분기를 읽지 않고 어림한 접수만 있는 수)."""
    first = {}
    for code, x in calendar.releases.items():
        # 원문을 읽지 않은 잠정실적은 접수일 직전 분기의 실적으로 본다
        x = x.assign(guess=x.end.isna(), end=x.end.fillna(x.date - pd.offsets.QuarterEnd()))
        first[code] = x.sort_values(["date", "guess"]).drop_duplicates("end")
    passed = late = guessed = 0
    for code, day in pairs:
        i = calendar.days.searchsorted(day, side="right")
        if calendar.status(code, day, calendar.days[i]) != "ok":
            continue
        passed += 1
        if code in first:
            left = calendar.days.searchsorted(first[code].date) - i
            near = first[code].guess[(left >= 0) & (left <= BLOCK_DAYS)]
            late += len(near) > 0
            guessed += len(near) > 0 and bool(near.all())
    return passed, late, guessed


def missed_corrections(filings, audit, codes) -> pd.Series:
    """감사의견을 모으지 않은 사업보고서 정정본 수. 최초본과 마지막 정정본 사이의 것이다."""
    parts = filings.report_nm.str.extract(r"^\[([^\]]*)\]사업보고서 \((\d{4})\.\d\d\)")
    missed = filings.stock_code.isin(codes) & parts[1].astype(float).isin(AUDIT_YEARS) & ~filings.rcept_no.isin(audit.rcept_no)
    return parts[0][missed].value_counts()


def coverage(panel, failed, finance) -> pd.DataFrame:
    """연도별 확보율. 분모는 in_scope다."""
    scope = in_scope(panel, failed)
    years = scope.index.year
    total = scope.sum(axis=1).groupby(years).sum()

    def rate(good):
        return (scope & good.loc[scope.index]).sum(axis=1).groupby(years).sum() / total

    return pd.DataFrame({
        "일봉 누락률": rate(panel.close.isna()),
        "재무 결합률": rate(joined(finance)),
        "감사의견 확보율": rate(pd.DataFrame(~failed["감사의견 미확인"], *panel.close.axes)),
    })


def finance_detail(panel, finance, failed) -> tuple[pd.DataFrame, pd.DataFrame]:
    """연도별 (재무자료가 빠진 이유별 종목·날짜 수, 재무가 연결된 종목·날짜의 지표별 결측률)."""
    scope, found, used = in_scope(panel, failed), finance["connected"], joined(finance)
    published, waiting = finance["published"], finance["waiting"]

    def count(mask):
        return (scope & mask).sum(axis=1).groupby(scope.index.year).sum()

    reasons = pd.DataFrame({
        "기준 통과 종목·날짜": count(scope),
        "180일 초과로 제외": count(~found & published & ~waiting),
        "정정 대기로 제외": count(~found & waiting),
        "보고서 없음": count(~found & ~published),
        "지표가 모두 빈 보고서": count(found & ~used),
        "정정 대기로 직전 분기 사용": count(used & waiting),
    })
    return reasons, pd.DataFrame({x: count(used & ~finance[x]) / count(used) for x in FINANCE})


def delisted(panel, min_marcap) -> pd.DataFrame:
    """KOSPI 목록에서 사라진 종목을 마지막 거래 연도별로 센다. 다른 시장으로 옮긴 종목도 들어간다."""
    listed = panel.raw_close.notna()
    last = listed.iloc[::-1].idxmax()
    gone = last[(last < listed.index[-1]) & (last.dt.year >= FIRST_YEAR)]
    big = gone[(panel.marcap[gone.index] >= min_marcap).any()]
    days = listed[big.index].sum()
    bars = (panel.close[big.index].notna() & listed[big.index]).sum()
    return pd.DataFrame({
        "폐지 종목": gone.groupby(gone.dt.year).size(),
        "기준을 통과한 적 있는 종목": big.groupby(big.dt.year).size(),
        "일봉 확보율": bars.groupby(big.dt.year).sum() / days.groupby(big.dt.year).sum(),
    }).rename_axis("연도")


def markdown(table, percent=()) -> str:
    def cell(column, x):
        if pd.isna(x):
            return "-"
        return f"{x:.2%}" if column in percent else f"{x:,.1f}" if x % 1 else f"{x:,.0f}"

    lines = [["연도", *map(str, table.columns)], ["---"] * (len(table.columns) + 1)]
    lines += [[str(i), *(cell(c, x) for c, x in row.items())] for i, row in table.iterrows()]
    return "\n".join("| " + " | ".join(line) + " |" for line in lines)


def report(panel, fin, audit, company, mismatch, filings, pairs) -> str:
    base = BASELINE.min_marcap
    failed = failures(panel, fin, audit, company, base)
    finance = finance_days(panel, fin)
    rates, daily = {}, {}
    for m in MARCAPS:
        now = {**failed, "시가총액 미달": too_small(panel, m)}
        unit = f"({m / 1e8:,.0f}억)"
        for column, rate in coverage(panel, now, finance).items():
            rates[f"{column} {unit}"] = rate
        number = judge(panel, now)[0].sum(axis=1).loc[str(FIRST_YEAR):]
        by_year = number.groupby(number.index.year)
        daily[f"평균 {unit}"], daily[f"최소 {unit}"] = by_year.mean(), by_year.min()
    rates = pd.DataFrame(rates)
    rates = rates[sorted(rates, key=lambda c: c.split(" (")[0], reverse=True)]
    counts, missing = finance_detail(panel, finance, failed)
    complete = finance_rates(panel, finance, failed)
    gone = delisted(panel, base)
    reasons = judge(panel, failed)[1]
    reasons = reasons[reasons.date.dt.year >= FIRST_YEAR]
    excluded = reasons.pivot_table(index="reason", columns=reasons.date.dt.year, values="count", aggfunc="sum", fill_value=0)
    years = [str(y) for y in excluded.columns]
    excluded = excluded.sort_values(excluded.columns[-1], ascending=False)

    min_bars = load_rules()["min_bars"]
    valid = (panel.volume[FROM_KOSDAQ] > 0).cumsum() >= min_bars
    names = panel.name.ffill().iloc[-1]
    moved = "\n".join(
        f"  - {code} {names[code]}: KOSPI 자료 {panel.raw_close[code].first_valid_index():%Y-%m-%d}부터, "
        + (f"일봉 조건 충족 {valid.index[valid[code]][0]:%Y-%m-%d}" if valid[code].any() else f"아직 {min_bars}개 미만") for code in FROM_KOSDAQ)
    prices = "\n".join(f"  - {r.code} {r.name}: {r.rows}일 ({r.first} ~ {r.last})" for r in mismatch.itertuples(index=False))
    calendar = load_calendar(panel.close.index)
    notices = notice_coverage(pairs, calendar)
    passed, late, guessed = late_releases(pairs, calendar)
    missed = missed_corrections(filings, audit, company.code)
    limits = "\n".join(f"- {x}" for x in LIMITS)
    return f"""# 자료 품질

자료 기간 {panel.close.index[0]:%Y-%m-%d} ~ {panel.close.index[-1]:%Y-%m-%d}. 매매하는 {FIRST_YEAR}년부터 센다.

"기준 통과"는 시가총액, 20일 평균 거래대금, 업종(금융·리츠·스팩 제외)을 통과한 종목·날짜다. 따로 적지 않으면 시가총액 하한은 {base / 1e8:,.0f}억 원이다.

## 확보율

{markdown(rates, rates.columns)}

- 일봉 누락률 0%는 일봉과 종목 목록을 같은 거래소 자료로 만든 결과다. 가격이 정확하다는 근거는 아니다.
- 지정 이력(관리종목·투자경고): 과거 이력을 복원하지 못해 확보율은 0%다.

## 재무자료 확보율

분모는 "기준 통과" 종목·날짜다. "결합"은 쓸 수 있는 보고서에 점수용 재무 지표가 하나라도 있는 비율이고, "지표 완비"는 8개가 모두 있는 비율이다. 8개는 재무 비율 7개와 순이익이며, 순이익은 아래 지표별 결측률 표에 earnings_yield로 적었다. 평균은 그해 종목·날짜 전체로 계산하고, 최저일은 하루 비율이 가장 낮은 날의 값이다.

{markdown(complete, complete.columns)}

## 실적 예고

대상은 시가총액 {MIN_MARCAP / 1e8:,.0f}억 원 이상, 20일 평균 거래대금 {MIN_TURNOVER / 1e8:,.0f}억 원 이상, 금융 업종 제외 조건을 통과한 기술적 신호다. 재무·감사 자격은 보지 않았다.

{markdown(notices)}

- 남은 예고 있음: 판단일 전날까지 접수된 마지막 예고가 있고, 그 예고의 분기 실적이 판단일 전날까지 접수되지 않은 신호다.
- 남은 예고 없음: 예고가 없었거나 예고한 분기를 이미 발표한 신호다. 정상이며 자료 누락이 아니다.
- 못 읽음: 마지막 예고의 분기나 예정일을 읽지 못한 신호다. 이것만 수집 실패다.

## 재무자료가 빠진 이유

단위는 종목·날짜다. 정정 대기는 최신 분기가 공개됐지만 정정 전 숫자를 읽지 못해 정정본을 기다리는 경우다.

{markdown(counts)}

## 재무 지표별 결측률

재무자료가 연결된 종목·날짜 기준이다.

{markdown(missing, missing.columns)}

## KOSPI 목록에서 사라진 종목

마지막 거래 연도 기준이며 다른 시장으로 옮긴 종목도 포함한다. "기준"은 하루라도 시가총액 하한을 넘은 것이고, 확보율은 상장돼 있던 날 중 일봉이 있는 비율이다.

{markdown(gone, ["일봉 확보율"])}

## 하루 적격 종목 수

{markdown(pd.DataFrame(daily))}

## 제외 사유

단위는 종목·날짜다. 그날 상장된 모든 보통주를 대상으로 하며, 한 종목을 여러 사유에 셀 수 있다. 일봉은 시가총액 2,000억 원을 넘은 적이 있는 종목만, 재무·감사·결산월은 거래대금 조건까지 넘은 적이 있는 비금융 종목만 수집했다. 나머지 종목은 자료 없음, 거래량 없음, 일봉 미만에 들어간다. "재무자료 180일 초과"에는 정정본을 기다리는 동안 이전 분기 자료가 오래된 경우도 들어간다.

{markdown(excluded.set_axis(years, axis=1)).replace("| 연도 |", "| 사유 |", 1)}

## 알려진 한계

{limits}
- 사업보고서의 중간 정정본 {missed.sum()}건({", ".join(f"{k} {n}건" for k, n in missed.items())}, {AUDIT_YEARS[0]}~{AUDIT_YEARS[-1]}년)은 감사의견을 모으지 않았다. 마지막 정정본이 접수될 때까지 이전 접수분의 의견을 쓴다.
- 실적 일정 판정은 예고가 없는 발표를 막지 못한다. 시가총액 {MIN_MARCAP / 1e8:,.0f}억 원 이상 기준이며 재무·감사 자격을 보지 않은 신호("실적 예고" 절과 같은 대상) 중 실적 일정을 통과한 것은 {passed:,}건이다. 이 가운데 {late:,}건은 주문일 당일부터 {BLOCK_DAYS}거래일 뒤까지 새 분기 실적(잠정실적 또는 정기보고서)이 처음 접수됐다. {late:,}건 중 {guessed:,}건은 잠정실적 원문을 읽지 않아 접수일 직전 분기의 실적으로 어림했으며, 월간 실적이 섞였을 수 있다.
- KOSDAQ에서 옮겨 온 종목은 KOSPI 일봉이 {min_bars}개 쌓인 뒤에야 자격이 생긴다.
{moved}
- 수정주가가 대조용 네이버 일봉과 1% 넘게 다른 종목이 {len(mismatch)}개 있다.
{prices}
"""


def main() -> None:
    fin, company, filings = (pd.read_parquet(ROOT / "data" / f"{name}.parquet") for name in ("finance", "company", "filings_A"))
    mismatch = pd.read_csv(ROOT / "data" / "price_mismatch.csv", dtype={"code": str})
    panel = load_panel()
    text = report(panel, fin, load_audit(), company, mismatch, filings, signal_pairs(panel))
    path = ROOT / "results" / "archive" / "자료_품질.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
