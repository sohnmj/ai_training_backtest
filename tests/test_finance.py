import numpy as np
import pandas as pd
import pytest

from bt.finance import as_of, build

NAMES = {1: "분기보고서 ({}.03)", 2: "반기보고서 ({}.06)", 3: "분기보고서 ({}.09)", 4: "사업보고서 ({}.12)"}
FLOW = {"sales": ("IS", "ifrs-full_Revenue"), "op": ("IS", "dart_OperatingIncomeLoss"), "ni": ("IS", "ifrs-full_ProfitLoss"),
        "cfo": ("CF", "ifrs-full_CashFlowsFromUsedInOperatingActivities"),
        "expense": ("IS", "ifrs-full_InterestExpense"), "paid": ("CF", "ifrs-full_InterestPaidClassifiedAsOperatingActivities")}
STOCK = {"assets": "ifrs-full_Assets", "debt": "ifrs-full_Liabilities", "equity": "ifrs-full_Equity"}


def report(no, fs="CFS", **amounts):
    """금액은 (당기 누적, 전기 누적). 재무상태표는 (당기 말, 전기 말)."""
    values = {"sales": (100, 100), "op": (10, 10), "ni": (8, 8), "cfo": (9, 9), "expense": (2, 2),
              "assets": (200, 200), "debt": (50, 50), "equity": (150, 150)} | amounts
    rows = []
    for name, value in values.items():
        if value is None:
            continue
        now, before = map(str, value)
        if name in STOCK:
            rows.append({"sj_div": "BS", "account_id": STOCK[name], "account_nm": "", "thstrm_amount": now, "frmtrm_amount": before})
        else:
            sheet, account = FLOW[name]
            rows.append({"sj_div": sheet, "account_id": account, "account_nm": "", "thstrm_amount": now, "frmtrm_amount": before,
                         "thstrm_add_amount": now, "frmtrm_add_amount": before})
    return {"fs": fs, "rcept_no": no, "rows": rows}


def filing(no, year, q, tag="", date=None):
    return {"stock_code": "000001", "report_nm": tag + NAMES[q].format(year), "rcept_no": no, "rcept_dt": date or no[:8]}


# 2023년 1분기부터 2024년 2분기까지 정정 없이 접수된 회사
NOS = {(2023, 1): "20230515000001", (2023, 2): "20230814000001", (2023, 3): "20231114000001",
       (2023, 4): "20240320000001", (2024, 1): "20240515000001", (2024, 2): "20240814000001"}
FILINGS = [filing(no, *key) for key, no in NOS.items()]


def table(reports=None, extra=(), code="000001", filings=FILINGS):
    files = {key: report(no) for key, no in NOS.items()} | (reports or {})
    files = {key: rec for key, rec in files.items() if rec}
    return build({code: files}, pd.DataFrame([*filings, *extra]).assign(stock_code=code))


def picked(fin, day):
    rows = as_of(fin, pd.Timestamp(day))
    assert len(rows) <= 1
    return rows.period_end.iloc[0].strftime("%Y-%m") if len(rows) else None


def row(fin, period):
    return fin.set_index("period_end").loc[period]


def test_not_usable_on_filing_day():
    fin = table()
    assert picked(fin, "2024-05-15") == "2023-12"
    assert picked(fin, "2024-05-16") == "2024-03"


CORRECTED = "20240620000007"


def test_correction_delays_use():
    fin = table({(2024, 1): report(CORRECTED)}, [filing(CORRECTED, 2024, 1, "[기재정정]")])
    assert picked(fin, "2024-05-16") == "2023-12"
    assert picked(fin, "2024-06-20") == "2023-12"
    assert picked(fin, "2024-06-21") == "2024-03"
    first = row(fin, "2024-03-31")
    assert first.first_pub == pd.Timestamp("2024-05-15")
    assert first.usable_after == pd.Timestamp("2024-06-20")
    assert first.corrected and not row(fin, "2023-12-31").corrected


def test_correction_of_any_used_report_delays_use():
    # 전년 1분기 정정본이 가장 늦게 접수되면 올해 1분기 합산도 그때부터 쓴다
    late = "20240701000009"
    fin = table({(2023, 1): report(late)}, [filing(late, 2023, 1, "[기재정정]")])
    first = row(fin, "2024-03-31")
    assert (first.first_pub, first.usable_after) == (pd.Timestamp("2024-05-15"), pd.Timestamp("2024-07-01"))
    assert first.corrected


def test_late_correction_does_not_replace_newer_period():
    late = "20240901000003"
    fin = table({(2024, 1): report(late)}, [filing(late, 2024, 1, "[기재정정]")])
    assert picked(fin, "2024-08-14") == "2023-12"
    assert picked(fin, "2024-08-15") == "2024-06"
    assert picked(fin, "2024-09-02") == "2024-06"


def test_stale_after_180_days():
    fin = table()
    last = pd.Timestamp("2024-08-14") + pd.Timedelta(days=180)
    assert picked(fin, last) == "2024-06"
    assert picked(fin, last + pd.Timedelta(days=1)) is None


def test_stale_newest_does_not_fall_back():
    # 2분기 최초 공개가 5/1이면 10/28까지다. 1분기(5/15 공개)는 11/11까지 유효하지만 돌아가지 않는다
    early = [f for f in FILINGS if f["rcept_no"] != NOS[2024, 2]] + [filing("20240501000001", 2024, 2)]
    fin = table({(2024, 2): report("20240501000001")}, filings=early)
    assert picked(fin, "2024-10-28") == "2024-06"
    assert picked(fin, "2024-10-29") is None


def test_receipt_date_from_list_then_number():
    # 접수번호의 날짜보다 접수일이 늦은 공시가 있다. 목록에 없으면 번호의 날짜를 쓴다
    listed = [f | {"rcept_dt": "20240516"} if f["rcept_no"] == NOS[2024, 1] else f for f in FILINGS]
    assert row(table(filings=listed), "2024-03-31").usable_after == pd.Timestamp("2024-05-16")
    unlisted = [f for f in FILINGS if f["rcept_no"] != NOS[2024, 1]]
    assert row(table(filings=unlisted), "2024-03-31").usable_after == pd.Timestamp("2024-05-15")


def test_deadline_extension_is_not_first_filing():
    notice = {"stock_code": "000001", "report_nm": "분기보고서제출기한연장신고서 (2024.03)", "rcept_no": "20240510000001", "rcept_dt": "20240510"}
    first = row(table(extra=[notice]), "2024-03-31")
    assert first.first_pub == pd.Timestamp("2024-05-15") and not first.corrected


def test_ttm():
    fin = table({(2023, 4): report(NOS[2023, 4], sales=(100, 80), op=(10, 4), ni=(8, 8), cfo=(9, 9)),
                 (2024, 1): report(NOS[2024, 1], sales=(40, 30), op=(6, 5), ni=(7, 4), cfo=(5, 3), assets=(240, 200), debt=(60, 50), equity=(180, 150)),
                 (2023, 1): report(NOS[2023, 1], sales=(30, 20), op=(5, 4), assets=(160, 150))})
    r = row(fin, "2024-03-31")
    # 매출 100+40-30=110, 전년 80+30-20=90. 영업이익 10+6-5=11, 전년 4+5-4=5. 순이익 8+7-4=11. 현금흐름 9+5-3=11
    assert r.rev_growth == pytest.approx(110 / 90 - 1)
    assert r.op_margin == pytest.approx(11 / 110)
    assert r.margin_change == pytest.approx(11 / 110 - 5 / 90)
    assert r.roa == pytest.approx(11 / 200)  # 자산은 올해와 작년 1분기 말 평균 (240+160)/2
    assert r.debt_ratio == pytest.approx(60 / 180)
    assert r.cash_flow == pytest.approx(11 / 240)
    assert r.interest_cover == pytest.approx(11 / 2)
    assert (r.net_income, r.op_income, r.equity) == (11, 11, 180)


def test_interest_paid_fallback():
    r = row(table({(2023, 4): report(NOS[2023, 4], expense=None, paid=(5, 5))}), "2023-12-31")
    assert r.interest_cover == pytest.approx(10 / 5) and r.interest_source == "int_paid"
    r = row(table({(2023, 4): report(NOS[2023, 4], paid=(5, 5))}), "2023-12-31")
    assert r.interest_cover == pytest.approx(10 / 2) and r.interest_source == "int_expense"
    r = row(table({(2023, 4): report(NOS[2023, 4], expense=None)}), "2023-12-31")
    assert np.isnan(r.interest_cover) and pd.isna(r.interest_source)


@pytest.mark.parametrize("op, cover", [((10, 10), np.inf), ((0, 10), -np.inf), ((-1, 10), -np.inf), (None, np.nan)])
def test_zero_interest(op, cover):
    r = row(table({(2023, 4): report(NOS[2023, 4], op=op, expense=(0, 0))}), "2023-12-31")
    assert r.interest_cover == pytest.approx(cover, nan_ok=True)


def test_no_row_when_report_missing_or_mixed():
    periods = lambda fin: list(fin.period_end.dt.strftime("%Y-%m"))
    assert periods(table()) == ["2023-12", "2024-03", "2024-06"]
    assert periods(table({(2023, 1): None})) == ["2023-12", "2024-06"]
    assert periods(table({(2023, 1): report(NOS[2023, 1], fs="OFS")})) == ["2023-12", "2024-06"]
    assert periods(table({(2023, 1): {"fs": None, "rcept_no": None, "rows": []}})) == ["2023-12", "2024-06"]


def test_period_mismatch_is_discarded(capsys):
    # 결산월을 바꿔 2023년 2분기로 받은 파일이 2023.09 반기보고서면 버린다.
    # 그해 사업보고서는 12개월이 아니므로 2023년이 들어간 합산도 만들지 않는다
    odd = [f | {"report_nm": "반기보고서 (2023.09)"} if f["rcept_no"] == NOS[2023, 2] else f for f in FILINGS]
    assert table(filings=odd).empty
    assert "1건" in capsys.readouterr().out


def test_unlisted_receipt_before_period_end_is_discarded(capsys):
    fin = table({(2023, 1): report("20230315000001")})
    assert fin.empty and "1건" in capsys.readouterr().out


def test_zero_total_assets_is_missing():
    # 자산과 부채를 0으로 적은 보고서가 있다. 그대로 쓰면 부채비율 0으로 가장 좋은 점수를 받는다
    r = row(table({(2023, 4): report(NOS[2023, 4], assets=(0, 200), debt=(0, 50))}), "2023-12-31")
    assert r[["roa", "cash_flow", "debt_ratio"]].isna().all() and r.equity == 150


def test_foreign_currency():
    # 두산밥캣은 2023년 사업보고서부터 달러로 적는다
    fin = table(code="241560")
    assert list(fin.period_end.dt.strftime("%Y-%m")) == ["2023-12"]
    r = fin.iloc[0]
    assert r.op_margin == pytest.approx(0.1) and r[["net_income", "op_income", "equity"]].isna().all()
