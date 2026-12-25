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


def table(reports=None, extra=(), code="000001", filings=FILINGS, established="2000-01-01", originals=None):
    files = {key: report(no) for key, no in NOS.items()} | (reports or {})
    files = {key: rec for key, rec in files.items() if rec}
    return build({code: files}, pd.DataFrame([*filings, *extra]).assign(stock_code=code), {code: pd.Timestamp(established)}, {code: originals or {}})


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


def test_later_of_list_and_number_dates():
    # 정정본인데 목록에는 최초 접수일로 올라온 공시가 있다. 제목에 정정 표시도 없고 최초 접수분은 목록에 없다
    late = "20240701000009"
    listed = [f for f in FILINGS if f["rcept_no"] != NOS[2024, 1]] + [filing(late, 2024, 1, date="20240515")]
    first = row(table({(2024, 1): report(late)}, filings=listed), "2024-03-31")
    assert (first.first_pub, first.usable_after) == (pd.Timestamp("2024-05-15"), pd.Timestamp("2024-07-01"))
    assert first.corrected


def test_deadline_extension_is_not_first_filing():
    notice = {"stock_code": "000001", "report_nm": "분기보고서제출기한연장신고서 (2024.03)", "rcept_no": "20240510000001", "rcept_dt": "20240510"}
    first = row(table(extra=[notice]), "2024-03-31")
    assert first.first_pub == pd.Timestamp("2024-05-15") and not first.corrected


def test_ttm():
    fin = table({(2023, 4): report(NOS[2023, 4], sales=(100, 80), op=(10, 4), ni=(8, 8), cfo=(9, 9)),
                 (2024, 1): report(NOS[2024, 1], sales=(40, 30), op=(6, 5), ni=(7, 4), cfo=(5, 3), assets=(240, 200), debt=(60, 50), equity=(180, 150)),
                 (2023, 1): report(NOS[2023, 1], sales=(30, 20), op=(5, 4), ni=(4, 8), cfo=(3, 9), assets=(160, 150))})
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


def paid_line(activity, now, before, name="이자의 지급", account=None):
    return {"sj_div": "CF", "account_id": account or f"ifrs-full_InterestPaidClassifiedAs{activity}Activities", "account_nm": name,
            "thstrm_amount": now, "frmtrm_amount": before}


def with_lines(no, *lines, **amounts):
    rec = report(no, **{"expense": None} | amounts)
    rec["rows"] += lines
    return rec


def test_interest_paid_sums_lines():
    # 2023년 4+(-1)+3=8, 2024년 1분기 0+2=2, 전년 1분기 1+빈칸=1 → 8+2-1=9. 영업이익 10+10-10=10
    # 같은 줄이 두 번 나오면 한 번만, 표준계정이 이자지급으로 잘못 붙은 이자수취는 더하지 않는다
    fin = table({
        (2023, 4): with_lines(NOS[2023, 4], paid_line("Operating", "4", "4"), paid_line("Investing", "-1", ""),
                              paid_line("", "3", "3", account="-표준계정코드 미사용-"), paid_line("Operating", "4", "4"),
                              paid_line("Operating", "50", "50", name="이자수취")),
        (2024, 1): with_lines(NOS[2024, 1], paid_line("Investing", "0", "1"), paid_line("Financing", "2", "")),
        (2023, 1): report(NOS[2023, 1], expense=None, paid=(1, 1))})
    assert row(fin, "2023-12-31").interest_cover == pytest.approx(10 / 8)
    assert row(fin, "2024-03-31").interest_cover == pytest.approx(10 / 9)


def test_interest_signs():
    # 보고서마다 부호가 달라도 각각 절댓값으로 바꿔 더한다: 5+3-2=6
    fin = table({(2023, 4): report(NOS[2023, 4], expense=(-5, 5)), (2024, 1): report(NOS[2024, 1], expense=(3, -2))})
    assert row(fin, "2024-03-31").interest_cover == pytest.approx(10 / 6)


def test_negative_interest_total_is_missing():
    # 이자비용 1+1-4=-2는 쓸 수 없다. 이자지급 5+5-5=5가 있으면 그것을 쓴다
    broken = {(2023, 4): report(NOS[2023, 4], expense=(1, 1)), (2024, 1): report(NOS[2024, 1], expense=(1, 4)),
              (2023, 1): report(NOS[2023, 1], expense=(4, 4))}
    r = row(table(broken), "2024-03-31")
    assert np.isnan(r.interest_cover) and pd.isna(r.interest_source)
    paid = {key: report(NOS[key], expense=rec, paid=(5, 5)) 
            for key, rec in {(2023, 4): (1, 1), (2024, 1): (1, 4), (2023, 1): (4, 4)}.items()}
    r = row(table(paid), "2024-03-31")
    assert r.interest_cover == pytest.approx(10 / 5) and r.interest_source == "int_paid"


def test_partial_first_year():
    def growth_missing(established):
        fin = table(established=established)
        missing = fin.rev_growth.isna()
        assert (missing == fin.margin_change.isna()).all() and fin[["roa", "op_margin"]].notna().all().all()
        return dict(zip(fin.period_end.dt.strftime("%Y-%m"), missing))

    # 2023년 결산의 전년은 2022.01부터, 2024년 2분기의 전년은 2022.07부터
    assert growth_missing("2022-01-05") == {"2023-12": False, "2024-03": False, "2024-06": False}
    assert growth_missing("2022-01-06") == {"2023-12": True, "2024-03": False, "2024-06": False}
    assert growth_missing("2022-05-02") == {"2023-12": True, "2024-03": True, "2024-06": False}
    assert growth_missing("2023-01-05") == {"2023-12": True, "2024-03": True, "2024-06": True}
    # 최근 4분기가 설립 전에서 시작하면 줄이 없다
    assert growth_missing("2023-01-06") == {"2024-03": True, "2024-06": True}
    assert growth_missing("2023-05-02") == {"2024-06": True}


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
    fin = table({(2023, 3): report(NOS[2023, 3], sales=(90000, 90000))}, code="241560")  # 3분기까지는 원화
    assert list(fin.period_end.dt.strftime("%Y-%m")) == ["2023-12"]
    r = fin.iloc[0]
    assert r.op_margin == pytest.approx(0.1) and r[["net_income", "op_income", "equity"]].isna().all()


def test_original_used_until_correction():
    # 1분기 누적 매출이 최초 100, 정정 90. 최근 4분기는 100+100-100=100과 100+90-100=90이고 영업이익은 10이다
    fin = table({(2024, 1): report(CORRECTED, sales=(90, 100))}, [filing(CORRECTED, 2024, 1, "[기재정정]")],
                originals={(2024, 1): report(NOS[2024, 1])})
    margin = lambda day: as_of(fin, pd.Timestamp(day))[["period_end", "op_margin", "corrected"]].iloc[0].tolist()
    quarter = pd.Timestamp("2024-03-31")
    assert margin("2024-05-15")[0] == pd.Timestamp("2023-12-31")
    assert margin("2024-05-16") == [quarter, pytest.approx(0.1), False]
    assert margin("2024-06-20") == [quarter, pytest.approx(0.1), False]
    assert margin("2024-06-21") == [quarter, pytest.approx(10 / 90), True]
    rows = fin[fin.period_end == quarter]
    assert rows.usable_after.tolist() == [pd.Timestamp("2024-05-15"), pd.Timestamp("2024-06-20")]
    assert (rows.first_pub == pd.Timestamp("2024-05-15")).all()  # 정정이 유효기간을 늘리지 않는다


def test_unreadable_original_keeps_old_rule():
    fin = table({(2024, 1): report(CORRECTED)}, [filing(CORRECTED, 2024, 1, "[기재정정]")],
                originals={(2024, 1): {"fs": None, "rcept_no": NOS[2024, 1], "rows": []}})
    assert picked(fin, "2024-06-20") == "2023-12"
    assert picked(fin, "2024-06-21") == "2024-03"


def test_same_values_make_one_row():
    fin = table({(2024, 1): report(CORRECTED)}, [filing(CORRECTED, 2024, 1, "[기재정정]")], originals={(2024, 1): report(NOS[2024, 1])})
    assert fin[fin.period_end == "2024-03-31"].usable_after.tolist() == [pd.Timestamp("2024-05-15")]


def test_annual_correction_changes_next_year_ttm_only_after_its_date():
    # 2023년 매출이 최초 100, 7/1 정정 120. 2024년 1분기 합산은 7/1까지 100+100-100=100, 7/2부터 120+100-100=120
    late = "20240701000009"
    fin = table({(2023, 4): report(late, sales=(120, 100))}, [filing(late, 2023, 4, "[기재정정]")], originals={(2023, 4): report(NOS[2023, 4])})
    margin = lambda day: as_of(fin, pd.Timestamp(day)).op_margin.iloc[0]
    assert picked(fin, "2024-07-01") == picked(fin, "2024-07-02") == "2024-03"
    assert margin("2024-07-01") == pytest.approx(10 / 100)
    assert margin("2024-07-02") == pytest.approx(10 / 120)


def test_first_receipt_with_corrected_values():
    # API가 정정된 값을 최초 접수번호로 준다. 원본과 다르므로 정정본 접수일 뒤에만 쓴다
    fin = table({(2024, 1): report(NOS[2024, 1], sales=(90, 100))}, [filing(CORRECTED, 2024, 1, "[기재정정]")],
                originals={(2024, 1): report(NOS[2024, 1])})
    rows = fin[fin.period_end == "2024-03-31"]
    assert rows.usable_after.tolist() == [pd.Timestamp("2024-05-15"), pd.Timestamp("2024-06-20")]
    assert rows.op_margin.tolist() == [pytest.approx(10 / 100), pytest.approx(10 / 90)]


def test_restated_prior_year_is_missing():
    # 직전 연도 매출이 100이므로 차이 5까지 쓴다. 매출 95+100-100=95(전년 동기를 105로 고치면 100+100-105)
    def first_quarter(**now):
        return row(table({(2024, 1): report(NOS[2024, 1], **now)}), "2024-03-31")
    r = first_quarter(sales=(100, 105))
    assert r.op_margin == pytest.approx(10 / 95) and r.rev_growth == pytest.approx(95 / 105 - 1)
    r = first_quarter(sales=(100, 106))
    assert r[["op_margin", "rev_growth", "margin_change"]].isna().all()
    assert r[["roa", "cash_flow", "interest_cover", "op_income"]].notna().all()
    r = first_quarter(op=(10, 9))
    assert r[["op_margin", "margin_change", "interest_cover", "op_income"]].isna().all() and r.rev_growth == 0
    r = first_quarter(ni=(8, 7))
    assert r[["roa", "net_income"]].isna().all() and r.op_margin == pytest.approx(0.1)
    assert np.isnan(first_quarter(cfo=(9, 8)).cash_flow)
    r = first_quarter(expense=(2, 1))
    assert np.isnan(r.interest_cover) and pd.isna(r.interest_source)


def test_restated_with_zero_or_negative_full_year():
    def first_quarter(full, before):
        fin = table({(2023, 4): report(NOS[2023, 4], op=(full, 10)), (2024, 1): report(NOS[2024, 1], op=(10, before))})
        return row(fin, "2024-03-31").op_income
    assert np.isnan(first_quarter(0, 9)) and first_quarter(0, 10) == 0
    assert first_quarter(-20, 9) == -19 and np.isnan(first_quarter(-19, 9))


def test_restatement_compares_public_version():
    # 올해 1분기 보고서는 전년 동기를 80으로 적었다. 작년 1분기는 최초 100이고 7/1에야 80으로 정정됐다
    late = "20240701000009"
    fin = table({(2023, 1): report(late, sales=(80, 100)), (2024, 1): report(NOS[2024, 1], sales=(100, 80))},
                [filing(late, 2023, 1, "[기재정정]")], originals={(2023, 1): report(NOS[2023, 1])})
    margin = lambda day: as_of(fin, pd.Timestamp(day)).op_margin.iloc[0]
    assert picked(fin, "2024-07-01") == picked(fin, "2024-07-02") == "2024-03"
    assert np.isnan(margin("2024-07-01"))
    assert margin("2024-07-02") == pytest.approx(10 / 120)  # 100+100-80


def test_annual_sales_below_nine_months():
    # 2023년 매출 99가 3분기 누적 100보다 작다. 그 사업보고서가 들어간 합계는 모두 쓸 수 없고 재무상태표 지표만 남는다
    fin = table({(2023, 4): report(NOS[2023, 4], sales=(99, 100))})
    assert len(fin) == 3
    flows = ["roa", "op_margin", "rev_growth", "margin_change", "interest_cover", "cash_flow", "net_income", "op_income", "interest_source"]
    assert fin[flows].isna().all().all() and fin[["debt_ratio", "equity"]].notna().all().all()
    # 연결과 별도는 견주지 않는다
    fin = table({(2023, 4): report(NOS[2023, 4], fs="OFS", sales=(99, 100))})
    assert row(fin, "2023-12-31").op_margin == pytest.approx(10 / 99)


def test_annual_sales_below_nine_months_spoils_next_growth():
    numbers = {(2024, 3): "20241114000001", (2024, 4): "20250320000001"}
    fin = table({(2023, 4): report(NOS[2023, 4], sales=(99, 100))} | {key: report(no) for key, no in numbers.items()},
                [filing(no, *key) for key, no in numbers.items()])
    r = row(fin, "2024-12-31")
    assert np.isnan(r.rev_growth) and np.isnan(r.margin_change) and r.op_margin == pytest.approx(0.1)


def test_row_without_any_value_is_not_made():
    # 응답의 금액이 모두 빈칸이면 줄을 만들지 않아 직전 분기가 180일까지 계속 쓰인다
    blank = {name: ("", "") for name in ("sales", "op", "ni", "cfo", "expense", "assets", "debt", "equity")}
    fin = table({(2024, 1): report(NOS[2024, 1], **blank)})
    assert picked(fin, "2024-05-16") == "2023-12"
    # 하나라도 있으면 남긴다
    fin = table({(2024, 1): report(NOS[2024, 1], **blank | {"debt": (50, 50), "equity": (150, 150)})})
    assert picked(fin, "2024-05-16") == "2024-03"
