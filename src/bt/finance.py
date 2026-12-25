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
# (재무제표, 표준계정, 표준계정이 없을 때 쓸 이름). 이름은 실제 보고서에서 본 것만 적었고 label로 다듬은 뒤 견준다
ACCOUNTS = {
    "sales": (PL, {"Revenue"}, r"^(매출액|매출|수익\(매출액\)|영업수익)$"),
    "op": (PL, {"OperatingIncomeLoss"}, r"^영업(이익|손실|손익|이익\(손실\)|손실\(이익\))$"),
    "ni": (PL, {"ProfitLoss"}, r"^(당기|분기|반기)순(이익|손익|손실|이익\(순?손실\)|손실\(순?이익\))$"),
    "owner_ni": (PL, {"ProfitLossAttributableToOwnersOfParent"}, None),
    "cfo": (CF, {"CashFlowsFromUsedInOperatingActivities"}, r"^영업활동((으로인한|으로부터의)?순?현금흐름|순현금흐름합계|순현금흐름유입\(유출\)|으로부터의순현금유입)$"),
    "assets": (BS, {"Assets"}, r"^자산총계$"),
    "debt": (BS, {"Liabilities"}, r"^부채총계$"),
    "equity": (BS, {"Equity"}, r"^자본총계$"),
}
# 표준계정을 다른 계정의 줄에 붙인 보고서가 있다. 이름이 이러면 그 줄을 버리고 이름으로 찾는다.
# 분기순이익(지배 몫)이나 계속영업이익처럼 이름만 다르고 값은 맞는 줄이 있어, 값이 틀린 것을 확인한 이름만 적는다
WRONG = {"OperatingIncomeLoss": r"^영업수익", "ProfitLossAttributableToOwnersOfParent": r"^(비지배|계속영업)"}
# 지배 몫과 비지배 몫. 총포괄이익에도 같은 이름을 쓰고 표준계정이 틀린 줄에 붙기도 해, 둘의 합이 순이익과 맞는지 본다
MINORITY = (PL, {"ProfitLossAttributableToNoncontrollingInterests"}, None)
OWNER_NAME, MINORITY_NAME = r"^지배(기업|회사|주주|지분)(?!.*(계속|중단))", r"^비지배(?!.*(계속|중단))"
# 이자비용은 회사마다 적는 곳이 다르다. 비용으로 적은 값을 먼저 쓰고, 없으면 실제 낸 이자로 대신한다
INTEREST = {
    "int_expense": (PL + CF, {"InterestExpense", "AdjustmentsForInterestExpenses", "AdjustmentsForInterestExpense"}, r"^이자비용$"),
    "int_paid": (CF, {"InterestPaidClassifiedAsOperatingActivities", "InterestPaidClassifiedAsFinancingActivities", "InterestPaidClassifiedAsInvestingActivities"}, r"^이자(비용)?의?(지급|납부)액?$"),
}


def number(row, *fields):
    for k in fields:
        v = str(row.get(k) or "").replace(",", "").strip()
        if v not in ("", "-"):
            return float(v)
    return np.nan


def label(row):
    """빈칸, 앞 번호(VIII. / 1. / (3)), '연결'을 뺀 이름"""
    name = re.sub(r"\s", "", row["account_nm"])
    return re.sub(r"^(\(\d+\)|([IVXⅠ-Ⅻ]+|\d+|[가-하])\.)", "", name).replace("연결", "")


def matches(rows, spec):
    sheets, ids, name = spec
    pool = [r for r in rows if r["sj_div"] in sheets]
    standard = [r for r in pool if r["account_id"].split("_", 1)[-1] in ids]
    hit = [r for r in standard if not re.match(WRONG.get(r["account_id"].split("_", 1)[-1], "(?!)"), label(r))]
    if not hit and name:
        hit = [r for r in pool if re.match(name, label(r)) and not r["account_id"].endswith("ToOwnersOfParent")]
    return [r for r in hit if r["sj_div"] in PL] or hit


def pick(rows, quarter, spec):
    """(당기 누적, 전기 누적). 맞는 줄들의 값이 서로 다르면 어느 쪽인지 알 수 없어 결측으로 둔다."""
    columns = [{x for x in column if not np.isnan(x)} for column in zip(*(amounts(r, quarter) for r in matches(rows, spec)))]
    if not columns or any(len(column) > 1 for column in columns):
        return np.nan, np.nan
    return tuple(column.pop() if column else np.nan for column in columns)


def amounts(r, quarter):
    if r["sj_div"] == "BS" or quarter == 4:
        return number(r, "thstrm_amount"), number(r, "frmtrm_amount")
    if r["sj_div"] == "CF":  # 현금흐름표는 분기 보고서도 누적으로 적는다
        return number(r, "thstrm_amount"), number(r, "frmtrm_amount", "frmtrm_q_amount")
    if quarter == 1:
        return number(r, "thstrm_add_amount", "thstrm_amount"), number(r, "frmtrm_add_amount", "frmtrm_q_amount")
    return number(r, "thstrm_add_amount"), number(r, "frmtrm_add_amount")


def pick_owner(rows, quarter, total):
    """((당기, 전기) 지배 몫, 지배·비지배 줄이 하나도 없는지). 합계와 어긋나면 이름으로 찾은 한 쌍만 믿는다."""
    lines = [r for r in rows if r["sj_div"] in PL and "Comprehensive" not in r["account_id"] and not re.search("주당|포괄", label(r))]
    owner, minority = matches(rows, ACCOUNTS["owner_ni"]), matches(rows, MINORITY)
    named = [[r for r in lines if re.match(name, label(r))] for name in (OWNER_NAME, MINORITY_NAME)]
    result = []
    for i in (0, 1):
        own, other, named_own, named_other = ({x for r in group for x in [amounts(r, quarter)[i]] if not np.isnan(x)} for group in (owner, minority, *named))
        wrong = len(own) != 1 or len(other) == 1 and abs(sum(own) + sum(other) - total[i]) > 0.05 * abs(total[i])
        if wrong:
            if not other and not named_other and len(named_own) == 1:
                named_other = {0}  # 비지배 몫이 없는 회사
            own = {a for a in named_own for b in named_other if abs(a + b - total[i]) <= max(2000, abs(total[i]) / 10000)}  # 원 단위 반올림
        result.append(own.pop() if len(own) == 1 else np.nan)
    shown = owner or minority or any(re.search("(?<!공동)지배(기업|회사|주주|지분)", label(r)) for r in lines)
    return tuple(result), not shown


def pick_interest(rows, quarter, spec):
    """이자는 보고서마다 부호가 달라 절댓값으로 읽는다. 이자지급은 영업·재무·투자에 나눠 적기도 해 모두 더한다."""
    if spec is INTEREST["int_expense"]:
        return tuple(map(abs, pick(rows, quarter, spec)))
    _, ids, name = spec
    lines = []
    for r in rows:
        if (r["sj_div"] == "CF" and (r["account_id"].split("_", 1)[-1] in ids or re.match(name, label(r)))
                and "수취" not in label(r) and r not in lines):  # 이자수취에 이자지급 계정을 붙인 보고서가 있다
            lines.append(r)
    pairs = pd.DataFrame([amounts(r, quarter) for r in lines], columns=["now", "before"], dtype=float).abs()
    return tuple(pairs.sum(min_count=1))  # 한 줄만 빈칸이면 0으로 본다


def figures(rec, quarter):
    """재무제표 하나에서 쓰는 {계정: (당기 누적, 전기 누적)}. net은 확인한 지배 몫, whole은 지배 몫을 따로 적지 않은 보고서."""
    rows = rec["rows"]
    values = {k: pick(rows, quarter, spec) for k, spec in ACCOUNTS.items()} | {k: pick_interest(rows, quarter, spec) for k, spec in INTEREST.items()}
    net, whole = pick_owner(rows, quarter, values["ni"])
    return values | {"net": net, "whole": whole, "fs": rec["fs"]}


def fill(rec, extra):
    """extra에 있는 계정만 그 줄로 바꾼다."""
    rows, added = rec["rows"], []
    for spec in (*ACCOUNTS.values(), *INTEREST.values()):
        found = matches(extra["rows"], spec)
        if found:
            old = matches(rows, spec)
            rows = [r for r in rows if r not in old]
            added += [r for r in found if r not in added]
    return rec | {"rows": rows + added}


def ttm(now, full=None, before=None):
    """(최근 4개 분기 합계, 그 전년 동기 합계). full은 직전 사업연도, before는 전년 같은 분기 보고서의 값."""
    if full is None:
        return now
    if abs(now[1] - before[0]) * 20 > abs(full[0]):  # 전년 동기를 5% 넘게 다시 적었으면 직전 연도와 기준이 다르다
        return np.nan, np.nan
    return full[0] + now[0] - now[1], full[1] + now[1] - before[1]


def needed(year, q):
    return [(year, q)] if q == 4 else [(year, q), (year - 1, 4), (year - 1, q)]


def metrics(now, full=None, before=None):
    """figures 세 개로 지표를 낸다. 사업보고서면 now만 쓴다."""
    v = {k: ttm(now[k], full and full[k], before and before[k]) for k in now if k not in ("fs", "whole", "assets", "debt", "equity")}
    # 분기 재무상태표의 전기는 작년 말이라, 1년 전 자산은 작년 같은 분기 보고서에서 읽는다
    assets, last_year_assets = now["assets"][0], before["assets"][0] if before else now["assets"][1]
    debt, equity = now["debt"][0], now["equity"][0]
    if assets == 0:  # 자산과 부채 총계를 0으로 적은 보고서가 있다
        assets = debt = np.nan
    # 합계가 음수면 보고서끼리 기준이 달라 쓸 수 없다
    interest, source = next(((v[k][0], k) for k in INTEREST if v[k][0] >= 0), (np.nan, None))
    sales, prev_sales = (x if x > 0 else np.nan for x in v["sales"])
    op, prev_op = v["op"]
    if interest == 0:
        cover = np.nan if np.isnan(op) else np.inf if op > 0 else -np.inf
    else:
        cover = op / interest
    ni = v["ni"][0]
    # 지배 몫과 순이익 합계를 한 합산에 섞지 않는다. 전년 누적은 당기 보고서의 전기 칸이라 두 보고서만 본다
    whole = now["whole"] and (not full or full["whole"])
    return {
        "roa": ni / ((assets + last_year_assets) / 2),
        "op_margin": op / sales,
        "rev_growth": sales / prev_sales - 1,
        "margin_change": op / sales - prev_op / prev_sales,
        "debt_ratio": debt / equity if equity > 0 else np.nan,  # 완전 자본잠식은 점수를 내지 않는다
        "interest_cover": cover,
        "cash_flow": v["cfo"][0] / assets,
        "net_income": ni if whole else v["net"][0],
        "op_income": op,
        "equity": equity,
        "interest_source": source,
    }


def report_title(year, q):
    return f"{KIND[q]}보고서 ({year}.{q * 3:02d})"


def first_filings(filings):
    """접수번호 → (제목, 공개일), (종목, 제목) → 최초 접수분, (종목, 제목) → 최초보다 늦은 마지막 기재정정. 뒤의 둘은 (접수번호, 날짜)."""
    f = filings[["stock_code", "report_nm", "rcept_no"]].copy()
    f["date"] = pd.to_datetime(filings["rcept_dt"])
    f["title"] = f["report_nm"].str.extract(r"^(?:\[[^\]]*\])?((?:사업|반기|분기)보고서 \(\d{4}\.\d\d\))")[0]
    f = f.dropna(subset="title").sort_values(["date", "rcept_no"])
    # 정정본을 최초 접수일로 올려 둔 목록이 있어, 접수번호의 날짜가 더 늦으면 그날로 본다
    f["public"] = np.maximum(f["date"], pd.to_datetime(f["rcept_no"].str[:8]))
    filed = {no: (title, public) for no, title, public in zip(f.rcept_no, f.title, f.public)}
    first, fixed = {}, {}
    for code, title, name, no, date, public in zip(f.stock_code, f.title, f.report_nm, f.rcept_no, f.date, f.public):
        if first.setdefault((code, title), (no, date))[0] != no and name.startswith("[기재정정]"):
            fixed[code, title] = no, public
    return filed, first, fixed


def restated(public, year, q, account):
    """year년 보고서(분기와 연간)에 적힌 전년 값이 전년 보고서와 5% 넘게 다르거나, 전년 누적이 전년 연간보다 큰 매출이면 참."""
    full, before = public[year, 4], public[year, q]
    if account == "sales" and before[account][1] > full[account][1]:
        return True
    own_full = public.get((year - 1, 4))
    for k in (4, q):
        own = public.get((year - 1, k))
        if (own and own_full and own["fs"] == own_full["fs"] == full["fs"]
                and abs(public[year, k][account][1] - own[account][0]) * 20 > abs(own_full[account][0])):
            return True
    return False


def short_year(public, year):
    """사업보고서의 매출이 같은 해 3분기 누적보다 작으면 두 보고서의 기준이 다르다."""
    annual, nine = public.get((year, 4)), public.get((year, 3))
    return bool(annual and nine and annual["fs"] == nine["fs"] and annual["sales"][0] < nine["sales"][0])


def build(reports, filings, established, originals={}) -> pd.DataFrame:
    """reports는 {종목: {(연도, 분기): 재무제표 json}}, filings는 정기공시 목록, established는 {종목: 설립일}.

    originals는 reports와 같은 꼴의 최초 보고서다. 공개돼 있던 판본이 바뀌는 날마다 한 줄을 만든다.
    """
    filed, first, fixed = first_filings(filings)
    out, mismatched = [], []
    for code, files in reports.items():
        versions, info, odd_years = {}, {}, set()  # versions: (연도, 분기) -> [(공개일, 정정본인지, figures)]
        for (year, q), rec in files.items():
            if not rec["fs"]:
                continue
            no, end = rec["rcept_no"], pd.Timestamp(year, q * 3, 1) + pd.offsets.MonthEnd(0)
            key = code, report_title(year, q)
            title, date = filed.get(no, (None, pd.Timestamp(no[:8])))
            if title != key[1] if title else date <= end:
                mismatched.append(code)
                odd_years.add(year)
                continue
            first_no, first_date = first.get(key, (no, date))
            info[year, q] = end, first_date
            versions[year, q] = [(date, no != first_no or date > first_date, figures(rec, q))]
            original = originals.get(code, {}).get((year, q))
            if original and original["fs"]:
                if no == first_no:  # 값은 정정됐는데 접수번호는 최초인 응답이 있다. 정정본 접수일에 공개된 것으로 본다
                    versions[year, q] = [(fixed[key][1], True, figures(rec, q))]
                versions[year, q].insert(0, (filed[first_no][1], False, figures(original, q)))
        for year, q in sorted(versions):
            need = needed(year, q)
            if any(k not in versions for k in need):
                continue
            if odd_years & set(range(year - (1 if q == 4 else 2), year + 1)):
                continue  # 결산월을 바꾼 해는 사업보고서가 12개월이 아니라 합계와 전년 비교가 틀린다
            foreign = {k >= FOREIGN.get(code, (9999, 1)) for k in need}
            if len(foreign) > 1:
                continue
            # 설립 첫해는 12개월이 아니다. 1월 초에 세운 회사는 그해 전체로 본다
            end, first_pub = info[year, q]
            begin = end + pd.Timedelta(days=1) - pd.DateOffset(years=1)
            whole_from = established[code] - pd.Timedelta(days=4)
            if whole_from > begin:
                continue
            last_annual = year if q == 4 else year - 1
            used = {*need, *((y, k) for y in (last_annual, last_annual - 1) for k in (3, 4)), (year - 2, q)} & versions.keys()
            used = {k for k in used if (k >= FOREIGN.get(code, (9999, 1))) in foreign}
            start = max(versions[k][0][0] for k in need)
            previous = None
            for day in sorted({start} | {v[0] for k in used for v in versions[k] if v[0] > start}):
                chosen = {k: [v for v in versions[k] if v[0] <= day][-1] for k in used if versions[k][0][0] <= day}
                public = {k: v[2] for k, v in chosen.items()}
                if len({public[k]["fs"] for k in need}) > 1:
                    continue  # 연결·별도가 섞이면 계산하지 않는다
                m = metrics(*(public[k] for k in need))
                if short_year(public, last_annual):
                    m |= {k: np.nan for k in m if k not in ("debt_ratio", "equity")} | {"interest_source": None}
                if q != 4 and restated(public, year - 1, q, "op"):
                    m["margin_change"] = np.nan
                if q != 4 and restated(public, year - 1, q, "sales") or short_year(public, last_annual - 1) or whole_from > begin - pd.DateOffset(years=1):
                    m |= {"rev_growth": np.nan, "margin_change": np.nan}
                if foreign == {True}:  # 비율은 맞지만 금액은 원화가 아니다
                    m |= {"net_income": np.nan, "op_income": np.nan, "equity": np.nan}
                if all(v is None or np.isnan(v) for v in m.values()):
                    continue  # 빈 줄이 있으면 as_of가 쓸 수 있는 직전 분기 대신 고른다
                if repr(m) != previous:
                    out.append({"code": code, "period_end": end, "first_pub": first_pub, "usable_after": day, **m,
                                "corrected": any(chosen[k][1] for k in need)})
                previous = repr(m)
    print(f"기간이 맞지 않아 버린 보고서 {len(mismatched)}건: {pd.Series(mismatched, dtype=object).value_counts().to_dict()}")
    columns = ["code", "period_end", "first_pub", "usable_after", *FINANCE[:-1],
               "net_income", "op_income", "equity", "interest_source", "corrected"]
    return pd.DataFrame(out, columns=columns)


def as_of(fin: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    """day에 쓸 수 있는 가장 최근 결산의 마지막 판본. 그 결산이 오래됐으면 이전 결산으로 돌아가지 않고 뺀다."""
    newest = fin[fin.usable_after < day].sort_values(["code", "period_end", "usable_after"]).drop_duplicates("code", keep="last")
    return newest[newest.first_pub + pd.Timedelta(days=VALID_DAYS) >= day].reset_index(drop=True)


def main() -> None:
    codes = target_codes()
    reports, originals, blanks = ({code: {} for code in codes} for _ in range(3))
    for folder, result in (("fin", reports), ("fin_original", originals), ("fin_filled", blanks)):
        for path in (ROOT / "data" / "raw" / "dart" / folder).glob("*.json"):
            code, year, q = path.stem.split("_")
            if code in result:
                result[code][int(year), int(q)] = json.loads(path.read_text(encoding="utf-8"))
    for code, found in blanks.items():
        for key, extra in found.items():
            reports[code][key] = fill(reports[code][key], extra)
    company = ROOT / "data" / "raw" / "dart" / "company"
    established = {code: pd.Timestamp(json.loads((company / f"{code}.json").read_text(encoding="utf-8"))["est_dt"]) for code in reports}
    fin = build(reports, pd.read_parquet(ROOT / "data" / "filings_A.parquet"), established, originals)
    fin.to_parquet(ROOT / "data" / "finance.parquet", index=False)
    print(f"{fin.code.nunique()}종목, {len(fin)}줄")


if __name__ == "__main__":
    main()
