"""자료 품질 표: python -m bt.quality -> results/자료_품질.md"""
import numpy as np
import pandas as pd

from bt.collect_dart import AUDIT_YEARS
from bt.config import BASELINE, ROOT, load_rules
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


def has_indicator(now) -> pd.Series:
    """점수에 쓰는 지표가 하나라도 있는 줄. earnings_yield는 순이익이 있어야 나온다."""
    return now[["net_income", *FINANCE[:-1]]].notna().any(axis=1)


def joined_finance(panel, fin) -> pd.DataFrame:
    """날짜×종목 재무 결합 여부. 지표가 모두 빈 보고서는 결합으로 보지 않는다."""
    joined = pd.DataFrame(False, index=panel.close.index, columns=panel.close.columns)
    for day in joined.index[joined.index.year >= FIRST_YEAR]:
        now = as_of(fin, day)
        joined.loc[day] = joined.columns.isin(now.code[has_indicator(now)])
    return joined


def missed_corrections(filings, audit, codes) -> pd.Series:
    """감사의견을 모으지 않은 사업보고서 정정본 수. 최초본과 마지막 정정본 사이의 것이다."""
    parts = filings.report_nm.str.extract(r"^\[([^\]]*)\]사업보고서 \((\d{4})\.\d\d\)")
    missed = filings.stock_code.isin(codes) & parts[1].astype(float).isin(AUDIT_YEARS) & ~filings.rcept_no.isin(audit.rcept_no)
    return parts[0][missed].value_counts()


def coverage(panel, failed, joined) -> pd.DataFrame:
    """연도별 확보율. 분모는 in_scope다."""
    scope = in_scope(panel, failed)
    years = scope.index.year
    total = scope.sum(axis=1).groupby(years).sum()

    def rate(good):
        return (scope & good.loc[scope.index]).sum(axis=1).groupby(years).sum() / total

    return pd.DataFrame({
        "일봉 누락률": rate(panel.close.isna()),
        "재무 결합률": rate(joined),
        "감사의견 확보율": rate(pd.DataFrame(~failed["감사의견 미확인"], index=joined.index, columns=joined.columns)),
    })


def finance_detail(panel, fin, failed) -> tuple[pd.DataFrame, pd.DataFrame]:
    """연도별 (재무자료가 빠진 이유별 종목·날짜 수, 재무가 연결된 종목·날짜의 지표별 결측률)."""
    scope = in_scope(panel, failed)
    periods = fin.groupby(["code", "period_end"], as_index=False).agg(first_pub=("first_pub", "min"), usable=("usable_after", "min"))
    fin = fin.assign(earnings_yield=fin.net_income)  # 시가총액은 늘 있어 순이익이 없을 때만 결측이다
    reasons, blanks = [], []
    for day, today in scope.iterrows():
        codes = today.index[today]
        now = as_of(fin, day).set_index("code")
        found, missing = now.loc[codes.intersection(now.index)], codes.difference(now.index)
        joined = found.index[has_indicator(found)]
        newest = periods[periods.first_pub < day].sort_values("period_end").drop_duplicates("code", keep="last").set_index("code")
        waiting = newest.index[newest.usable >= day]
        reasons.append({
            "기준 통과 종목·날짜": len(codes),
            "180일 초과로 제외": len(missing.intersection(newest.index).difference(waiting)),
            "정정 대기로 제외": len(missing.intersection(waiting)),
            "보고서 없음": len(missing.difference(newest.index)),
            "지표가 모두 빈 보고서": len(found) - len(joined),
            "정정 대기로 직전 분기 사용": len(joined.intersection(waiting)),
        })
        blanks.append(now.loc[joined, FINANCE].isna().sum())
    reasons, blanks = (pd.DataFrame(x).set_index(scope.index).groupby(scope.index.year).sum() for x in (reasons, blanks))
    joined = reasons["기준 통과 종목·날짜"] - reasons.iloc[:, 1:5].sum(axis=1)
    return reasons, blanks.div(joined, axis=0)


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


def report(panel, fin, audit, company, mismatch, filings) -> str:
    base = BASELINE.min_marcap
    failed = failures(panel, fin, audit, company, base)
    joined = joined_finance(panel, fin)
    rates, daily = {}, {}
    for m in MARCAPS:
        now = {**failed, "시가총액 미달": too_small(panel, m)}
        unit = f"({m / 1e8:,.0f}억)"
        for column, rate in coverage(panel, now, joined).items():
            rates[f"{column} {unit}"] = rate
        number = judge(panel, now)[0].sum(axis=1).loc[str(FIRST_YEAR):]
        by_year = number.groupby(number.index.year)
        daily[f"평균 {unit}"], daily[f"최소 {unit}"] = by_year.mean(), by_year.min()
    rates = pd.DataFrame(rates)
    rates = rates[sorted(rates, key=lambda c: c.split(" (")[0], reverse=True)]
    counts, missing = finance_detail(panel, fin, failed)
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
    missed = missed_corrections(filings, audit, company.code)
    limits = "\n".join(f"- {x}" for x in LIMITS)
    return f"""# 자료 품질

자료 기간 {panel.close.index[0]:%Y-%m-%d} ~ {panel.close.index[-1]:%Y-%m-%d}. 매매하는 {FIRST_YEAR}년부터 센다.

"기준 통과"는 시가총액, 20일 평균 거래대금, 업종(금융·리츠·스팩 제외)을 통과한 종목·날짜다. 따로 적지 않으면 시가총액 하한은 {base / 1e8:,.0f}억 원이다.

## 확보율

{markdown(rates, rates.columns)}

- 일봉 누락률 0%는 일봉과 종목 목록을 같은 거래소 자료로 만든 결과다. 가격이 정확하다는 근거는 아니다.
- 실적 예고: 기술적 신호가 난 종목만 조사하므로 아직 확인하지 않았다.
- 지정 이력(관리종목·투자경고): 과거 이력을 복원하지 못해 확보율은 0%다.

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
- KOSDAQ에서 옮겨 온 종목은 KOSPI 일봉이 {min_bars}개 쌓인 뒤에야 자격이 생긴다.
{moved}
- 수정주가가 대조용 네이버 일봉과 1% 넘게 다른 종목이 {len(mismatch)}개 있다.
{prices}
"""


def main() -> None:
    fin, company, filings = (pd.read_parquet(ROOT / "data" / f"{name}.parquet") for name in ("finance", "company", "filings_A"))
    mismatch = pd.read_csv(ROOT / "data" / "price_mismatch.csv", dtype={"code": str})
    text = report(load_panel(), fin, load_audit(), company, mismatch, filings)
    path = ROOT / "results" / "자료_품질.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
