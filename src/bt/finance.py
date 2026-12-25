"""시점을 맞춘 최근 4분기 재무 지표: python -m bt.finance

최근 4개 분기 = 직전 사업연도 + 당기 누적 − 전년 동기 누적
"""
import json
import re

import numpy as np
import pandas as pd

from bt.collect_dart import target_codes
from bt.config import ROOT

FINANCE = ["roa", "op_margin", "rev_growth", "margin_change", "debt_ratio", "interest_cover", "cash_flow", "earnings_yield"]
KIND = {1: "분기", 2: "반기", 3: "분기", 4: "사업"}
VALID_DAYS = 180
# 원화가 아닌 통화로 적는 회사와 시작 분기. 받아 둔 파일에 통화가 없어 자산 규모로 찾아 적었다
FOREIGN = {"008700": (2020, 1), "900140": (2020, 1), "241560": (2023, 4)}

PL, CF, BS = ("IS", "CIS"), ("CF",), ("BS",)
# (재무제표, 표준계정, 표준계정이 없을 때 쓸 이름)
ACCOUNTS = {
    "sales": (PL, {"Revenue"}, r"^(매출액|매출|수익\(매출액\)|영업수익)$"),
    "op": (PL, {"OperatingIncomeLoss"}, r"^영업(이익|손실|손익|이익\(손실\)|손실\(이익\))$"),
    "ni": (PL, {"ProfitLoss"}, r"^(당기|분기|반기)순(이익|손익|손실|이익\(손실\)|손실\(이익\))$"),
    "owner_ni": (PL, {"ProfitLossAttributableToOwnersOfParent"}, None),
    "cfo": (CF, {"CashFlowsFromUsedInOperatingActivities"}, r"^영업활동(으로인한|으로부터의)?(순)?현금흐름$"),
    "assets": (BS, {"Assets"}, r"^자산총계$"),
    "debt": (BS, {"Liabilities"}, r"^부채총계$"),
    "equity": (BS, {"Equity"}, r"^자본총계$"),
}
# 이자비용은 회사마다 적는 곳이 다르다. 비용으로 적은 값을 먼저 쓰고, 없으면 실제 낸 이자로 대신한다
INTEREST = {
    "int_expense": (PL + CF, {"InterestExpense", "AdjustmentsForInterestExpenses", "AdjustmentsForInterestExpense"}, r"^이자비용$"),
    "int_paid": (CF, {"InterestPaidClassifiedAsOperatingActivities", "InterestPaidClassifiedAsFinancingActivities", "InterestPaidClassifiedAsInvestingActivities"}, r"^이자(의)?(지급|납부)$"),
}


def number(row, *fields):
    for k in fields:
        v = str(row.get(k) or "").replace(",", "").strip()
        if v not in ("", "-"):
            return float(v)
    return np.nan


def pick(rows, quarter, spec):
    """(당기 누적, 전기 누적)"""
    sheets, ids, name = spec
    pool = [r for r in rows if r["sj_div"] in sheets]
    hit = [r for r in pool if r["account_id"].split("_", 1)[-1] in ids]
    if not hit and name:
        hit = [r for r in pool if re.match(name, re.sub(r"\s", "", r["account_nm"]))]
    return amounts(hit[0], quarter) if hit else (np.nan, np.nan)


def amounts(r, quarter):
    if r["sj_div"] == "BS" or quarter == 4:
        return number(r, "thstrm_amount"), number(r, "frmtrm_amount")
    if r["sj_div"] == "CF":  # 현금흐름표는 분기 보고서도 누적으로 적는다
        return number(r, "thstrm_amount"), number(r, "frmtrm_amount", "frmtrm_q_amount")
    if quarter == 1:
        return number(r, "thstrm_add_amount", "thstrm_amount"), number(r, "frmtrm_add_amount", "frmtrm_q_amount")
    return number(r, "thstrm_add_amount"), number(r, "frmtrm_add_amount")


def pick_interest(rows, quarter, spec):
    """이자는 보고서마다 부호가 달라 절댓값으로 읽는다. 이자지급은 영업·재무·투자에 나눠 적기도 해 모두 더한다."""
    if spec is INTEREST["int_expense"]:
        return tuple(map(abs, pick(rows, quarter, spec)))
    _, ids, name = spec
    lines = []
    for r in rows:
        label = re.sub(r"\s", "", r["account_nm"])
        if (r["sj_div"] == "CF" and (r["account_id"].split("_", 1)[-1] in ids or re.match(name, label))
                and "수취" not in label and r not in lines):  # 이자수취에 이자지급 계정을 붙인 보고서가 있다
            lines.append(r)
    pairs = pd.DataFrame([amounts(r, quarter) for r in lines], columns=["now", "before"], dtype=float).abs()
    return tuple(pairs.sum(min_count=1))  # 한 줄만 빈칸이면 0으로 본다


def ttm(reports, year, q, spec, read=pick):
    """(최근 4개 분기 합계, 그 전년 동기 합계)"""
    now = read(reports[year, q]["rows"], q, spec)
    if q == 4:
        return now
    full = read(reports[year - 1, 4]["rows"], 4, spec)
    before = read(reports[year - 1, q]["rows"], q, spec)
    return full[0] + now[0] - now[1], full[1] + now[1] - before[1]


def needed(year, q):
    return [(year, q)] if q == 4 else [(year, q), (year - 1, 4), (year - 1, q)]


def metrics(reports, year, q):
    v = {k: ttm(reports, year, q, s) for k, s in ACCOUNTS.items() if s[0] != BS}
    rows = reports[year, q]["rows"]
    assets, last_year_assets = pick(rows, q, ACCOUNTS["assets"])
    if q != 4:  # 분기 재무상태표의 전기는 작년 말이라, 1년 전 자산은 작년 같은 분기 보고서에서 읽는다
        last_year_assets = pick(reports[year - 1, q]["rows"], q, ACCOUNTS["assets"])[0]
    debt, equity = pick(rows, q, ACCOUNTS["debt"])[0], pick(rows, q, ACCOUNTS["equity"])[0]
    if assets == 0:  # 자산과 부채 총계를 0으로 적은 보고서가 있다
        assets = debt = np.nan
    interest, source = np.nan, None
    for name, spec in INTEREST.items():
        x = ttm(reports, year, q, spec, pick_interest)[0]
        if x >= 0:  # 합계가 음수면 보고서끼리 기준이 달라 쓸 수 없다
            interest, source = x, name
            break
    sales, prev_sales = (x if x > 0 else np.nan for x in v["sales"])
    op, prev_op = v["op"]
    if interest == 0:
        cover = np.nan if np.isnan(op) else np.inf if op > 0 else -np.inf
    else:
        cover = op / interest
    ni = v["ni"][0]
    return {
        "roa": ni / ((assets + last_year_assets) / 2),
        "op_margin": op / sales,
        "rev_growth": sales / prev_sales - 1,
        "margin_change": op / sales - prev_op / prev_sales,
        "debt_ratio": debt / equity if equity > 0 else np.nan,  # 완전 자본잠식은 점수를 내지 않는다
        "interest_cover": cover,
        "cash_flow": v["cfo"][0] / assets,
        "net_income": v["owner_ni"][0] if not np.isnan(v["owner_ni"][0]) else ni,
        "op_income": op,
        "equity": equity,
        "interest_source": source,
    }


def build(reports, filings, established) -> pd.DataFrame:
    """reports는 {종목: {(연도, 분기): 재무제표 json}}, filings는 정기공시 목록, established는 {종목: 설립일}."""
    f = filings[["stock_code", "report_nm", "rcept_no"]].copy()
    f["date"] = pd.to_datetime(filings["rcept_dt"])
    f["period"] = f["report_nm"].str.extract(r"^(?:\[[^\]]*\])?((?:사업|반기|분기)보고서 \(\d{4}\.\d\d\))")[0]
    f = f.dropna(subset="period").sort_values(["date", "rcept_no"])
    # 정정본을 최초 접수일로 올려 둔 목록이 있어, 접수번호의 날짜가 더 늦으면 그날로 본다
    filed = {no: (period, max(date, pd.Timestamp(no[:8]))) for no, period, date in zip(f.rcept_no, f.period, f.date)}
    f = f.drop_duplicates(["stock_code", "period"])
    first = {(code, period): (no, date) for code, period, no, date in zip(f.stock_code, f.period, f.rcept_no, f.date)}

    out, mismatched = [], []
    for code, files in reports.items():
        good, info, odd_years = {}, {}, set()
        for (year, q), rec in files.items():
            if not rec["fs"]:
                continue
            no, end = rec["rcept_no"], pd.Timestamp(year, q * 3, 1) + pd.offsets.MonthEnd(0)
            want = f"{KIND[q]}보고서 ({year}.{q * 3:02d})"
            period, date = filed.get(no, (None, pd.Timestamp(no[:8])))
            if period != want if period else date <= end:
                mismatched.append(code)
                odd_years.add(year)
                continue
            first_no, first_date = first.get((code, want), (no, date))
            good[year, q] = rec
            info[year, q] = end, first_date, date, no != first_no or date > first_date
        for year, q in sorted(good):
            need = needed(year, q)
            if any(k not in good for k in need) or len({good[k]["fs"] for k in need}) > 1:
                continue  # 보고서가 없거나 연결·별도가 섞이면 계산하지 않는다
            if odd_years & set(range(year - (1 if q == 4 else 2), year + 1)):
                continue  # 결산월을 바꾼 해는 사업보고서가 12개월이 아니라 합계와 전년 비교가 틀린다
            foreign = {k >= FOREIGN.get(code, (9999, 1)) for k in need}
            if len(foreign) > 1:
                continue
            # 설립 첫해는 12개월이 아니다. 1월 초에 세운 회사는 그해 전체로 본다
            begin = info[year, q][0] + pd.Timedelta(days=1) - pd.DateOffset(years=1)
            whole_from = established[code] - pd.Timedelta(days=4)
            if whole_from > begin:
                continue
            m = metrics(good, year, q)
            if whole_from > begin - pd.DateOffset(years=1):
                m |= {"rev_growth": np.nan, "margin_change": np.nan}
            if foreign == {True}:  # 비율은 맞지만 금액은 원화가 아니다
                m |= {"net_income": np.nan, "op_income": np.nan, "equity": np.nan}
            end, first_pub = info[year, q][:2]
            out.append({"code": code, "period_end": end, "first_pub": first_pub,
                        "usable_after": max(info[k][2] for k in need), **m, "corrected": any(info[k][3] for k in need)})
    print(f"기간이 맞지 않아 버린 보고서 {len(mismatched)}건: {pd.Series(mismatched, dtype=object).value_counts().to_dict()}")
    columns = ["code", "period_end", "first_pub", "usable_after", *FINANCE[:-1],
               "net_income", "op_income", "equity", "interest_source", "corrected"]
    return pd.DataFrame(out, columns=columns)


def as_of(fin: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    """day에 쓸 수 있는 가장 최근 결산의 줄. 그 결산이 오래됐으면 이전 결산으로 돌아가지 않고 뺀다."""
    newest = fin[fin.usable_after < day].sort_values(["code", "period_end"]).drop_duplicates("code", keep="last")
    return newest[newest.first_pub + pd.Timedelta(days=VALID_DAYS) >= day].reset_index(drop=True)


def main() -> None:
    reports = {code: {} for code in target_codes()}
    for path in (ROOT / "data" / "raw" / "dart" / "fin").glob("*.json"):
        code, year, q = path.stem.split("_")
        if code in reports:
            reports[code][int(year), int(q)] = json.loads(path.read_text(encoding="utf-8"))
    company = ROOT / "data" / "raw" / "dart" / "company"
    established = {code: pd.Timestamp(json.loads((company / f"{code}.json").read_text(encoding="utf-8"))["est_dt"]) for code in reports}
    fin = build(reports, pd.read_parquet(ROOT / "data" / "filings_A.parquet"), established)
    fin.to_parquet(ROOT / "data" / "finance.parquet", index=False)
    print(f"{fin.code.nunique()}종목, {len(fin)}줄")


if __name__ == "__main__":
    main()
