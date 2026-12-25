import numpy as np
import pandas as pd
import pytest

from bt.earnings import EarningsCalendar
from bt.finance import FINANCE
from bt.panel import failures
from bt.quality import coverage, delisted, finance_days, finance_detail, finance_rates, late_releases, missed_corrections
from conftest import make_audit, make_company, make_fin, make_panel


def test_coverage_uses_stocks_passing_marcap_turnover_and_sector():
    panel = make_panel(codes=("A0", "B0", "C0", "D0"))
    fin, audit, company = make_fin(panel), make_audit(panel), make_company(panel)
    panel.sector["D0"] = "은행"
    panel.close["D0"] = np.nan                                        # 기준 밖이라 세지 않는다
    days_2023 = panel.close.index.year == 2023
    panel.close.loc[panel.close.index[days_2023][:3], "A0"] = np.nan  # 일봉 3일 누락
    audit.loc[audit.code == "B0", "opinion"] = None
    fin.loc[fin.code == "B0", "roa"] = np.nan
    fin = fin[(fin.code != "C0")]
    failed = failures(panel, fin, audit, company, 3000e8)
    days = finance_days(panel, fin)
    row = coverage(panel, failed, days).loc[2023]
    reasons, blanks = (x.loc[2023] for x in finance_detail(panel, days, failed))
    total = 3 * days_2023.sum()
    assert reasons["기준 통과 종목·날짜"] == total
    assert row["일봉 누락률"] == pytest.approx(3 / total)
    assert row["재무 결합률"] == pytest.approx(2 / 3)
    assert row["감사의견 확보율"] == pytest.approx(2 / 3)
    assert blanks["roa"] == pytest.approx(1 / 2) and blanks["earnings_yield"] == 0
    assert reasons["보고서 없음"] == days_2023.sum()


def test_coverage_separates_correction_wait_from_expiry():
    panel = make_panel(codes=("A0", "B0", "C0"))
    fin, audit, company = make_fin(panel), make_audit(panel), make_company(panel)
    last = fin.period_end == "2022-09-30"
    old = fin.period_end < "2022-06-01"
    fin = fin[(fin.code == "B0") | last & (fin.code == "A0") | old].copy()
    fin.loc[(fin.code == "A0") & last, "usable_after"] = pd.Timestamp("2024-01-01")  # 최신 분기가 정정 대기
    row = finance_detail(panel, finance_days(panel, fin), failures(panel, fin, audit, company, 3000e8))[0].loc[2023]
    days = (panel.close.index.year == 2023).sum()
    assert row["정정 대기로 제외"] == days and row["180일 초과로 제외"] == days and row["보고서 없음"] == 0


def test_report_without_any_indicator_is_not_joined():
    panel = make_panel()
    fin, audit, company = make_fin(panel), make_audit(panel), make_company(panel)
    values = ["net_income", *FINANCE[:-1]]
    fin.loc[fin.code == "A0", values] = np.nan
    fin.loc[fin.code == "B0", values[:-1]] = np.nan  # 하나라도 있으면 연결된 것으로 본다
    failed = failures(panel, fin, audit, company, 3000e8)
    days = finance_days(panel, fin)
    assert coverage(panel, failed, days).loc[2023, "재무 결합률"] == pytest.approx(1 / 2)
    reasons, blanks = (x.loc[2023] for x in finance_detail(panel, days, failed))
    assert reasons["지표가 모두 빈 보고서"] == (panel.close.index.year == 2023).sum()
    assert blanks["cash_flow"] == 0 and blanks["roa"] == 1


def test_finance_rates_show_joined_and_complete_side_by_side():
    panel = make_panel(codes=("A0", "B0", "C0", "D0"))
    fin, audit, company = make_fin(panel), make_audit(panel), make_company(panel)
    fin.loc[fin.code == "A0", "roa"] = np.nan          # 결합은 됐지만 점수를 낼 수 없다
    fin.loc[fin.code == "B0", "net_income"] = np.nan
    fin.loc[fin.code == "C0", "interest_cover"] = np.inf  # 무이자는 값이 있는 것이다
    late = (fin.code == "D0") & (fin.period_end == "2022-12-31")
    first = fin[late].assign(roa=np.nan, usable_after=pd.Timestamp("2023-02-14"))  # 같은 결산의 정정 전 판본
    fin.loc[late, "usable_after"] = pd.Timestamp("2023-02-20")
    fin = pd.concat([fin, first])
    row = finance_rates(panel, finance_days(panel, fin), failures(panel, fin, audit, company, 3000e8)).loc[2023]
    days = panel.close.index[panel.close.index.year == 2023]
    blank = ((days > "2023-02-14") & (days <= "2023-02-20")).sum()
    assert row["결합 평균"] == row["결합 최저일"] == 1
    assert row["지표 완비 평균"] == pytest.approx(1 / 2 - blank / len(days) / 4)
    assert row["지표 완비 최저일"] == pytest.approx(1 / 4)


@pytest.mark.parametrize("releases, late, guessed", [
    ([("2024-05-07", "2024-03-31")], 0, 0),                                # 주문일 4거래일 뒤
    ([("2024-05-03", "2024-03-31")], 1, 0),                                # 3거래일 뒤
    ([("2024-04-30", "2024-03-31")], 1, 0),                                # 주문일 당일
    ([("2024-04-29", "2024-03-31")], 0, 0),                                # 판단일
    ([("2024-04-20", "2024-03-31"), ("2024-05-02", "2024-03-31")], 0, 0),  # 이미 발표한 분기의 보고서
    ([("2024-04-20", None), ("2024-05-02", "2024-03-31")], 0, 0),          # 기간을 읽지 않은 잠정실적
    ([("2024-05-02", None)], 1, 1),
    ([("2024-05-02", None), ("2024-05-02", "2024-03-31")], 1, 0),          # 같은 날 정기보고서로 분기를 안다
    ([("2024-05-02", None), ("2024-05-03", "2024-03-31")], 1, 1),          # 처음 나온 것이 어림이다
])
def test_late_releases_counts_first_announcement_near_the_order(releases, late, guessed):
    days = pd.bdate_range("2024-01-01", "2024-06-28").drop("2024-05-01")
    notices = pd.DataFrame(columns=["code", "rcept_no", "date", "end", "due"])
    releases = pd.DataFrame([("A0", pd.Timestamp(date), pd.Timestamp(end)) for date, end in releases], columns=["code", "date", "end"])
    pairs = [("A0", pd.Timestamp("2024-04-29")), ("B0", pd.Timestamp("2024-04-29"))]
    assert late_releases(pairs, EarningsCalendar(days, notices, releases)) == (2, late, guessed)


def test_late_releases_skips_blocked_signals():
    days = pd.bdate_range("2024-01-01", "2024-06-28")
    end, date = pd.Timestamp("2024-03-31"), pd.Timestamp("2024-05-02")
    notices = pd.DataFrame({"code": ["A0"], "rcept_no": ["1"], "date": [pd.Timestamp("2024-04-15")], "end": [end], "due": [date]})
    releases = pd.DataFrame({"code": ["A0"], "date": [date], "end": [end]})
    assert late_releases([("A0", pd.Timestamp("2024-04-29"))], EarningsCalendar(days, notices, releases)) == (0, 0, 0)


def test_missed_corrections_counts_uncollected_annual_reports():
    names = ["사업보고서 (2021.12)", "[기재정정]사업보고서 (2021.12)", "[첨부정정]사업보고서 (2021.12)",
             "[기재정정]사업보고서 (2019.12)", "[기재정정]분기보고서 (2021.03)", "[기재정정]사업보고서 (2021.12)"]
    filings = pd.DataFrame({"stock_code": ["A0"] * 5 + ["Z0"], "report_nm": names, "rcept_no": list("123456")})
    audit = pd.DataFrame({"rcept_no": ["1"]})
    assert missed_corrections(filings, audit, ["A0"]).to_dict() == {"기재정정": 1, "첨부정정": 1}


def test_delisted_bar_coverage_by_last_year():
    panel = make_panel(codes=("A0", "B0"))
    panel.raw_close.loc["2022-12-01":, "A0"] = np.nan
    panel.close.loc["2022-12-01":, "A0"] = np.nan
    panel.close.iloc[0, 0] = np.nan
    row = delisted(panel, 3000e8).loc[2022]
    listed = panel.raw_close["A0"].notna().sum()
    assert row["폐지 종목"] == 1 and row["기준을 통과한 적 있는 종목"] == 1
    assert row["일봉 확보율"] == pytest.approx((listed - 1) / listed)
