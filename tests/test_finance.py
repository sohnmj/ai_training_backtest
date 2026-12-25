import numpy as np
import pandas as pd
import pytest

from bt.finance import as_of, build, figures, fill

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


def named(*lines):
    """(재무제표, 이름, 당기)만 있는 사업보고서. 표준계정이 있으면 이름 앞에 '계정|'을 붙인다."""
    rows = []
    for sheet, name, now in lines:
        account, _, text = name.rpartition("|")
        rows.append({"sj_div": sheet, "account_id": account or "-표준계정코드 미사용-", "account_nm": text, "thstrm_amount": now, "frmtrm_amount": "1"})
    return figures({"fs": "CFS", "rows": rows}, 4)


@pytest.mark.parametrize("account, sheet, name", [
    ("ni", "IS", "연결당기순이익"), ("ni", "CIS", "VIII. 당기순손익"), ("ni", "CIS", "당기순이익(순손실)"), ("ni", "CIS", "분기연결순손실"),
    ("op", "CIS", "V.영업이익"), ("sales", "IS", "Ⅰ. 매출액"), ("cfo", "CF", "영업활동순현금흐름 합계"), ("cfo", "CF", "영업활동으로부터의 순현금유입"),
    ("cfo", "CF", "영업활동 순현금흐름유입(유출)"), ("cfo", "CF", "ifrs-full_CashFlowsFromUsedInOperations|I. 영업활동으로인한현금흐름"),
    ("int_paid", "CF", "3. 이자의 지급"), ("int_paid", "CF", "이자비용 지급액")])
def test_other_names(account, sheet, name):
    assert named((sheet, name, "7"))[account][0] == 7


@pytest.mark.parametrize("account, sheet, name", [
    ("ni", "IS", "계속영업연결당기순이익"), ("ni", "IS", "연결중단당기순이익"), ("ni", "IS", "지배기업소유주지분순이익"), ("ni", "CIS", "당기총포괄이익"),
    ("ni", "IS", "법인세비용차감전순이익"), ("ni", "CF", "당기순이익"), ("op", "IS", "영업외이익"), ("op", "IS", "계속영업이익"), ("sales", "IS", "영업외수익"),
    ("cfo", "CF", "영업으로부터 창출된 현금흐름"), ("cfo", "CF", "영업활동으로 인한 자산·부채의 변동"), ("int_paid", "CF", "이자의 수취")])
def test_look_alike_names(account, sheet, name):
    assert np.isnan(named((sheet, name, "7"))[account][0])


def test_standard_account_first_and_conflicts():
    both = named(("IS", "ifrs-full_ProfitLoss|당기순이익", "7"), ("IS", "당기순이익", "9"))
    assert both["ni"][0] == 7
    # 손익계산서와 포괄손익계산서에 같은 값이 있으면 하나로, 한쪽이 빈칸이면 있는 쪽을 쓴다
    assert named(("IS", "연결당기순이익", "7"), ("CIS", "당기순이익", "7"))["ni"][0] == 7
    assert named(("IS", "연결당기순이익", ""), ("CIS", "당기순이익", "7"))["ni"][0] == 7
    assert np.isnan(named(("IS", "연결당기순이익", "7"), ("CIS", "당기순이익", "9"))["ni"][0])
    # 이자비용은 손익에 적은 값이 현금흐름표의 조정액보다 먼저다
    expense = named(("CF", "dart_AdjustmentsForInterestExpenses|이자비용", "9"), ("IS", "ifrs-full_InterestExpense|이자비용", "7"))
    assert expense["int_expense"][0] == 7


def test_standard_account_on_wrong_line():
    # 089860: 영업이익 계정을 영업수익 줄에 붙이고 영업이익 줄에는 계정이 없다. 매출은 이름으로 읽는다
    v = named(("IS", "dart_OperatingIncomeLoss|영업수익", "2738"), ("IS", "영업이익", "308"))
    assert (v["op"][0], v["sales"][0]) == (308, 2738)
    assert np.isnan(named(("IS", "dart_OperatingIncomeLoss|I. 영업수익", "2738"))["op"][0])
    # 101530, 084010: 이름이 달라도 영업이익이 맞다
    assert named(("CIS", "dart_OperatingIncomeLoss|계속영업이익", "33"))["op"][0] == 33


OWNER, MINORITY = "ifrs-full_ProfitLossAttributableToOwnersOfParent", "ifrs-full_ProfitLossAttributableToNoncontrollingInterests"


def shares(*lines, total=("915", "623")):
    """순이익 합계와 (이름, 당기, 전기) 줄이 있는 사업보고서에서 읽은 지배 몫. 금액은 십억원."""
    rows = []
    for name, now, before in (("ifrs-full_ProfitLoss|당기순이익", *total), *lines):
        account, _, text = name.rpartition("|")
        amounts = {"thstrm_amount": now and now + "0" * 9, "frmtrm_amount": before and before + "0" * 9}
        rows.append({"sj_div": "CIS", "account_id": account or "-표준계정코드 미사용-", "account_nm": text} | amounts)
    v = figures({"fs": "CFS", "rows": rows}, 4)
    return tuple(None if np.isnan(x) else x / 1e9 for x in v["net"]), v["whole"]


COMPREHENSIVE = "ifrs-full_ComprehensiveIncomeAttributableToOwnersOfParent"


def test_owner_profit_contradicting_total():
    # 009150 2021년: 계속영업의 지배 몫에 계정이 붙었다. 1055+22는 915가 아니고, 이름으로 찾은 892+23만 합계와 맞는다
    wrong = (f"{OWNER}|지배기업소유주지분", "1055", "604"), (f"{MINORITY}|비지배지분", "22", "19")
    named_pair = ("지배기업소유주지분", "892", "604"), ("비지배지분", "23", "19")
    comprehensive = (f"{COMPREHENSIVE}|지배기업소유주지분", "893", "1"), ("지배기업 소유주지분 기본주당이익", "893", "1")
    assert shares(*wrong, *named_pair, *comprehensive) == ((892, 604), False)
    # 맞는 쌍이 없으면 그 칸만 결측이다. 합계로 대신하지 않는다
    assert shares(*wrong) == ((None, 604), False)
    # 부호 오류(298000)도 같다
    assert shares((f"{OWNER}|지배기업의소유주지분", "73", "82"), (f"{MINORITY}|비지배지분", "0", "0"), total=("-73", "-82")) == ((None, None), False)


def test_owner_profit_within_five_percent_is_used():
    # 합계 1000의 5%인 50까지 쓴다
    line = lambda owner: ((f"{OWNER}|지배기업소유주지분", owner, "900"), (f"{MINORITY}|비지배지분", "100", "100"))
    assert shares(*line("950"), total=("1000", "1000")) == ((950, 900), False)
    assert shares(*line("951"), total=("1000", "1000")) == ((None, 900), False)
    # 견줄 비지배 줄이 없거나 비었으면 그대로 쓴다
    assert shares((f"{OWNER}|지배기업소유주지분", "700", "600")) == ((700, 600), False)
    assert shares((f"{OWNER}|지배기업소유주지분", "700", "600"), (f"{MINORITY}|비지배지분", "", "")) == ((700, 600), False)


def test_owner_profit_without_standard_account():
    net, other = (("지배기업소유주지분", "900", "600"), ("비지배지분", "15", "23")), (("지배기업소유주지분", "800", "500"), ("비지배지분", "25", "33"))
    assert shares(*net, *other) == ((900, 600), False)
    assert shares(*net, *other, *net) == ((900, 600), False)  # 같은 값이 두 번 나오면 하나로 본다
    # 합계와 맞는 쌍이 둘이면 정할 수 없다. 전기는 하나뿐이라 쓴다
    assert shares(*net, ("지배기업소유주지분", "880", "500"), ("비지배지분", "35", "33")) == ((None, 600), False)
    # 비지배 줄이나 합계와 다른 지배 줄만 있어도 합계로 대신하지 않는다
    assert shares(("비지배지분", "15", "23")) == ((None, None), False)
    assert shares(("지배기업소유주지분", "900", "600")) == ((None, None), False)
    assert shares(("지배기업의 소유주에게 귀속되는 계속영업이익", "900", "600"), ("비지배지분", "15", "23")) == ((None, None), False)


def test_owner_equal_to_total_without_minority():
    # 003410: 비지배 몫이 없는 회사. 비지배를 0으로 보면 합계와 맞는 한 쌍이다
    owner = "지배기업소유주지분", "915", "623"
    assert shares(owner) == shares(owner, owner) == shares(owner, ("비지배지분", "", "")) == ((915, 623), False)
    assert shares(owner, (f"{MINORITY}|비지배주주지분", "", "")) == ((915, 623), False)
    # 칸마다 본다. 전기에는 비지배 값이 있는데 합이 맞지 않는다
    assert shares(owner, ("비지배지분", "", "23")) == ((915, None), False)
    assert shares(owner, (f"{MINORITY}|소수주주지분", "15", "23")) == ((None, None), False)
    # 003620: 계정 없는 총포괄이익 줄이 같은 이름으로 있어도 합계와 같은 값을 쓴다
    second = "지배기업소유주지분", "930", "640"
    assert shares(owner, second) == ((915, 623), False)
    # 합계와 같은 값이 없으면 정하지 않는다. 비지배 값이 있으면 합이 맞는 쌍이 있어야 한다
    assert shares(("지배기업소유주지분", "914", "623"), second) == ((None, 623), False)
    assert shares(owner, second, ("비지배지분", "15", "23")) == ((None, None), False)


def test_total_profit_only_when_no_owner_line():
    # 총포괄손익, 주당이익, 공동지배기업 줄은 지배 몫을 적은 것이 아니다
    other = (f"{COMPREHENSIVE}|지배기업소유주지분", "9", "9"), ("지배기업 기본주당이익", "9", "9"), ("관계기업및공동지배기업투자손익", "9", "9")
    assert shares() == shares(*other) == ((None, None), True)


def test_owner_profit_with_swapped_accounts():
    # 009070: 지배와 비지배 계정이 서로 바뀌었다
    swapped = (f"{MINORITY}|지배기업의 소유주지분", "897", "600"), (f"{OWNER}|비지배지분", "18", "23")
    assert shares(*swapped, (f"{COMPREHENSIVE}|지배기업의 소유주지분", "897", "9")) == ((897, 600), False)
    # 101530: 계속영업 합계에 계정이 붙었다. 당기는 중단영업이 없어 계속영업의 지배 몫이 합계와 맞고, 전기는 맞는 쌍이 없다
    split = (f"{OWNER}|계속영업", "915", "700"), ("지배기업소유주지분", "900", "690"), ("비지배지분", "15", "10"), ("지배기업소유주지분", "", "-77")
    assert shares(*split) == ((900, None), False)


@pytest.mark.parametrize("name", ["분기순이익", "지배기업의 소유주에게 귀속되는 계속영업이익", "지배기업지분포괄이익", "보통주분기순이익", ""])
def test_owner_profit_label_that_must_keep_working(name):
    # 005930, 084010, 001060, 005490. 이름은 달라도 값은 지배 몫이다
    assert shares((f"{OWNER}|{name}", "900", "600"), (f"{MINORITY}|비지배지분", "15", "23")) == ((900, 600), False)


def test_net_income_keeps_one_basis():
    """최근 4분기 = 직전 연간 + 당기 누적 − 전년 누적. 세 값이 모두 지배 몫이거나 모두 합계여야 한다.

    전년 누적은 당기 보고서의 전기 칸이고, 전년 보고서는 다시 적었는지 견주는 데만 쓴다.
    """
    def first_quarter(annual, now, before):
        def with_owner(key, owner):
            rec = report(NOS[key])
            if owner:
                rec["rows"].append({"sj_div": "IS", "account_id": OWNER, "account_nm": "지배기업소유주지분", "thstrm_amount": str(owner[0]),
                                    "frmtrm_amount": str(owner[1]), "thstrm_add_amount": str(owner[0]), "frmtrm_add_amount": str(owner[1])})
            return rec
        fin = table({key: with_owner(key, owner) for key, owner in {(2023, 4): annual, (2024, 1): now, (2023, 1): before}.items()})
        return row(fin, "2024-03-31").net_income
    assert first_quarter(None, None, None) == 8  # 합계 8+8-8
    assert first_quarter((7, 7), (5, 4), (4, 4)) == 8  # 지배 몫 7+5-4
    assert first_quarter((7, 7), (5, 4), None) == first_quarter(None, None, (4, 4)) == 8
    for mixed in ((None, (5, 4), (4, 4)), ((7, 7), None, (4, 4)), ((7, 7), None, None)):
        assert np.isnan(first_quarter(*mixed))


def test_owner_line_is_not_total_profit():
    assert np.isnan(named(("IS", f"{OWNER}|분기순이익", "80"))["ni"][0])
    # 298690은 순이익 줄에 총포괄이익 계정을 붙였지만 값은 순이익이다
    assert named(("CIS", "ifrs-full_ComprehensiveIncome|분기순손익", "22"))["ni"][0] == 22


def test_fill_blank_accounts():
    rec = report(NOS[2023, 4], ni=("", ""), assets=(0, 200), sales=(100, 100))
    extra = report(NOS[2023, 4], assets=(240, 200), sales=None, op=None, cfo=None, expense=None, debt=None, equity=None)
    v = figures(fill(rec, extra), 4)
    assert v["ni"] == (8, 8) and v["assets"] == (240, 200) and v["sales"] == (100, 100) and v["debt"] == (50, 50)


def test_prior_year_sum_with_mixed_bases():
    # 2024년 1분기의 전년 합계 = 2023년 보고서의 2022년 연간 + 올해 보고서의 전년 1분기 - 작년 1분기 보고서의 2022년 1분기
    numbers = {(2022, 1): "20220515000001", (2022, 4): "20230320000001"}
    listed = [filing(no, *key) for key, no in numbers.items()]

    def first_quarter(own_quarter=100, own_year=100, stated_quarter=100, stated_year=100, account="sales", fs="CFS", extra=(), originals=None, no=numbers[2022, 1]):
        fin = table({(2022, 1): report(no, fs, **{account: (own_quarter, 100)}), (2022, 4): report(numbers[2022, 4], fs, **{account: (own_year, 100)}),
                     (2023, 1): report(NOS[2023, 1], **{account: (100, stated_quarter)}),
                     (2023, 4): report(NOS[2023, 4], **{account: (100, stated_year)})}, [*listed, *extra], originals=originals)
        return fin[fin.period_end == "2024-03-31"]

    growth = ["rev_growth", "margin_change"]
    kept = ["op_margin", "roa", "interest_cover", "cash_flow"]
    assert first_quarter(stated_quarter=95)[growth].notna().all().all()  # 정확히 5%
    for case in ({"stated_quarter": 94}, {"stated_year": 106}):
        r = first_quarter(**case)
        assert r[growth].isna().all().all() and r[kept].notna().all().all()
    r = first_quarter(own_quarter=10, own_year=10, stated_quarter=9, stated_year=10, account="op")
    assert r.rev_growth.notna().all() and r.margin_change.isna().all()
    assert first_quarter(stated_quarter=94, fs="OFS")[growth].notna().all().all()  # 연결과 별도는 견주지 않는다
    # 2022년 1분기가 7/1에 94로 정정되면 그 뒤로는 기준이 같다
    late = "20240701000009"
    r = first_quarter(94, stated_quarter=94, extra=[filing(late, 2022, 1, "[기재정정]")], no=late, originals={(2022, 1): report(numbers[2022, 1])})
    assert r.usable_after.tolist() == [pd.Timestamp("2024-05-15"), pd.Timestamp("2024-07-01")]
    assert r.rev_growth.isna().tolist() == [True, False]


def test_prior_year_cumulative_above_its_full_year():
    # 025560 2021년 3분기(억 원). 2019년 보고서는 받지 않았지만 누적 443.3이 연간 276.9보다 크면 기준이 다르다
    numbers = {(2020, 3): "20201116000001", (2020, 4): "20210318000001", (2021, 3): "20211115000001"}
    fin = table({key: None for key in NOS} | {
        (2020, 3): report(numbers[2020, 3], sales=(248.9, 443.3)), (2020, 4): report(numbers[2020, 4], sales=(415.6, 276.9)),
        (2021, 3): report(numbers[2021, 3], sales=(368.2, 248.9))}, [filing(no, *key) for key, no in numbers.items()])
    r = row(fin, "2021-09-30")
    assert np.isnan(r.rev_growth) and np.isnan(r.margin_change) and r.op_margin == pytest.approx(10 / 534.9)
