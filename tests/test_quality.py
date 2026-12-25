import numpy as np
import pandas as pd
import pytest

from bt.finance import FINANCE
from bt.panel import failures
from bt.quality import coverage, delisted, finance_detail, joined_finance, missed_corrections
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
    joined = joined_finance(panel, fin)
    row = coverage(panel, failed, joined).loc[2023]
    reasons, blanks = (x.loc[2023] for x in finance_detail(panel, fin, failed))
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
    row = finance_detail(panel, fin, failures(panel, fin, audit, company, 3000e8))[0].loc[2023]
    days = (panel.close.index.year == 2023).sum()
    assert row["정정 대기로 제외"] == days and row["180일 초과로 제외"] == days and row["보고서 없음"] == 0


def test_report_without_any_indicator_is_not_joined():
    panel = make_panel()
    fin, audit, company = make_fin(panel), make_audit(panel), make_company(panel)
    values = ["net_income", *FINANCE[:-1]]
    fin.loc[fin.code == "A0", values] = np.nan
    fin.loc[fin.code == "B0", values[:-1]] = np.nan  # 하나라도 있으면 연결된 것으로 본다
    failed = failures(panel, fin, audit, company, 3000e8)
    assert coverage(panel, failed, joined_finance(panel, fin)).loc[2023, "재무 결합률"] == pytest.approx(1 / 2)
    reasons, blanks = (x.loc[2023] for x in finance_detail(panel, fin, failed))
    assert reasons["지표가 모두 빈 보고서"] == (panel.close.index.year == 2023).sum()
    assert blanks["cash_flow"] == 0 and blanks["roa"] == 1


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
