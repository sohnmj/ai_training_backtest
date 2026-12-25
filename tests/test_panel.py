import numpy as np
import pandas as pd
import pytest

import bt.panel
from bt.panel import eligible
from conftest import make_audit, make_company, make_fin, make_panel


class Data:
    def __init__(self):
        self.panel = make_panel()
        self.fin, self.audit, self.company = (make(self.panel) for make in (make_fin, make_audit, make_company))

    def run(self, min_marcap=3000e8):
        return eligible(self.panel, self.fin, self.audit, self.company, None, min_marcap)

    def reasons(self, day=-1):
        """그날 A0가 빠진 사유. B0는 언제나 통과해야 한다."""
        ok, counts = self.run()
        day = ok.index[day]
        assert ok.loc[day, "B0"]
        today = counts[counts.date == day].set_index("reason")["count"]
        assert ok.loc[day, "A0"] == today.empty and (today == 1).all()
        return set(today.index)

    def set_last(self, table, value, days=1):
        getattr(self.panel, table).iloc[-days:, 0] = value

    def set_a0(self, table, column, value):
        frame = getattr(self, table)
        frame.loc[frame.code == "A0", column] = value

    def add_audit(self, year, opinion, rcept_no):
        self.audit.loc[len(self.audit)] = ["A0", year, opinion, rcept_no, "api"]


@pytest.fixture
def data():
    return Data()


def test_default_data_passes_from_bar_250(data):
    ok, counts = data.run()
    assert ok.index.equals(data.panel.close.index) and ok.columns.equals(data.panel.close.columns)
    assert not ok.iloc[248].any() and ok.iloc[249:].all().all()
    assert list(counts.columns) == ["date", "reason", "count"]
    assert counts[counts.date >= ok.index[249]].empty


@pytest.mark.parametrize("change, reason", [
    (lambda d: d.set_last("marcap", 3000e8 - 1), "시가총액 미달"),
    (lambda d: d.set_last("turnover", 5e9 - 1, 20), "20일 평균 거래대금 미달"),
    (lambda d: d.set_a0("company", "acc_mt", "06"), "12월 결산 아님"),
    (lambda d: d.set_a0("company", "code", "C0"), "결산월 자료 없음"),
    (lambda d: d.set_last("sector", "기타금융"), "금융 업종"),
    (lambda d: d.set_last("name", "한국리츠"), "리츠·스팩"),
    (lambda d: d.set_last("name", "한국스팩1호"), "리츠·스팩"),
    (lambda d: d.set_a0("fin", "op_income", 0), "영업이익 0 이하"),
    (lambda d: d.set_a0("fin", "op_income", np.nan), "영업이익 자료 없음"),
    (lambda d: d.set_a0("fin", "equity", 0), "자본총계 0 이하"),
    (lambda d: d.set_a0("fin", "equity", np.nan), "자본총계 자료 없음"),
    (lambda d: d.set_a0("fin", "code", "C0"), "재무자료 없음"),
    (lambda d: d.set_a0("audit", "opinion", "한정"), "감사의견 적정 아님"),
    (lambda d: d.set_a0("audit", "opinion", None), "감사의견 미확인"),
    (lambda d: d.set_a0("audit", "code", "C0"), "감사의견 미확인"),
    (lambda d: d.set_last("volume", 0), "거래량 없음"),
    (lambda d: d.set_last("volume", np.nan), "거래량 없음"),
])
def test_one_failing_condition(data, change, reason):
    change(data)
    assert data.reasons() == {reason}


@pytest.mark.parametrize("foreign, reasons", [
    ({}, {"영업이익 자료 없음", "자본총계 자료 없음"}),
    ({"A0": (2022, 4)}, {"외화 재무제표"}),                             # 마지막 날에 쓰는 결산은 2022년 4분기다
    ({"A0": (2023, 1)}, {"영업이익 자료 없음", "자본총계 자료 없음"}),
])
def test_only_known_foreign_reporters_are_labelled_foreign(data, monkeypatch, foreign, reasons):
    monkeypatch.setattr(bt.panel, "FOREIGN", foreign)
    data.set_a0("fin", ["op_income", "equity"], np.nan)
    assert data.reasons() == reasons


def test_limits_are_inclusive(data):
    data.set_last("marcap", 3000e8)
    data.set_last("turnover", 5e9, 20)
    assert data.reasons() == set()


def test_zero_turnover_day_counts_as_zero(data):
    data.set_last("turnover", 5e9 * 20 / 19 - 1, 20)
    data.panel.turnover.iloc[-5, 0] = 0
    assert data.reasons() == {"20일 평균 거래대금 미달"}


@pytest.mark.parametrize("bars, reasons", [(249, {"일봉 250개 미만"}), (250, set())])
def test_valid_bars(data, bars, reasons):
    data.panel.volume.iloc[:300 - bars, 0] = 0
    assert data.reasons() == reasons


def test_old_finance_has_its_own_reason(data):
    data.fin = data.fin[(data.fin.code == "B0") | (data.fin.period_end < "2022-06-01")]
    assert data.reasons() == {"재무자료 180일 초과"}


def test_unlisted_stock_is_neither_eligible_nor_counted(data):
    for table in vars(data.panel).values():
        if isinstance(table, pd.DataFrame):
            table.iloc[-1, 0] = np.nan
    ok, counts = data.run()
    assert not ok.iloc[-1, 0] and counts[counts.date == ok.index[-1]].empty


# 감사의견. 표의 마지막 날은 2023-02-24이고 기본 자료의 최근 사업연도는 2021년이다

def test_opinion_is_used_from_the_day_after_receipt(data):
    day = data.panel.close.index[-2]
    data.add_audit(2022, "의견거절", f"{day:%Y%m%d}000001")
    assert data.reasons(-2) == set()
    assert data.reasons(-1) == {"감사의견 적정 아님"}


def test_newest_receipt_of_the_year_wins(data):
    data.add_audit(2021, "한정", "20220901000001")
    data.add_audit(2021, "적정", "20230102000001")
    ok, _ = data.run()
    assert ok.loc["2023-01-03", "A0"] and not ok.loc["2023-01-02", "A0"]


def test_correction_of_an_older_year_is_ignored(data):
    data.add_audit(2020, "의견거절", "20230102000001")
    assert data.reasons() == set()


@pytest.mark.parametrize("opinions, reasons", [
    (["적정", "한정"], {"감사의견 적정 아님"}),
    (["한정", "적정"], {"감사의견 적정 아님"}),
    (["적정", None], set()),
    ([None, "적정"], set()),
    ([None, None], {"감사의견 미확인"}),   # 2021년 적정으로 돌아가지 않는다
])
def test_two_opinions_in_one_receipt(data, opinions, reasons):
    for opinion in opinions:
        data.add_audit(2022, opinion, "20230110000001")
    assert data.reasons() == reasons


def test_unread_reports_are_added_as_blank_opinions(data, tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    data.audit.to_parquet(tmp_path / "data" / "audit.parquet")
    (tmp_path / "data" / "audit_unread.txt").write_text("A0 2022 20230110000001\n", encoding="utf-8")
    monkeypatch.setattr(bt.panel, "ROOT", tmp_path)
    data.audit = bt.panel.load_audit()
    assert data.reasons() == {"감사의견 미확인"}
    data.add_audit(2022, "적정", "20230201000001")  # 나중에 읽을 수 있는 정정본이 나오면 쓴다
    assert data.reasons() == set()


@pytest.mark.parametrize("source, reasons", [("unread", {"감사의견 미확인"}), ("api", set())])
def test_unread_receipt_is_unknown_even_if_half_is_readable(data, source, reasons):
    data.add_audit(2022, "적정", "20230110000001")
    data.add_audit(2022, None, "20230110000001")
    data.audit.loc[len(data.audit)] = ["A0", 2022, None, "20230110000001", source]
    assert data.reasons() == reasons


# 미래 자료 차단

def test_later_data_does_not_change_earlier_eligibility(data):
    before, counts = data.run()
    day = before.index[270]
    p = data.panel
    after = p.close.index > day
    for name in ("open", "high", "low", "close", "volume", "raw_close", "turnover", "marcap"):
        getattr(p, name).loc[after] = 0
    p.sector.loc[after], p.name.loc[after] = "은행", "리츠"
    late = data.fin.usable_after >= day
    assert late.any()
    data.fin.loc[late, ["op_income", "equity"]] = -1
    extra = data.fin.drop_duplicates("code").assign(period_end=day, first_pub=day, usable_after=day, op_income=-1)
    data.fin = pd.concat([data.fin, extra])
    data.add_audit(2022, "의견거절", f"{day:%Y%m%d}000001")
    changed, new_counts = data.run()
    pd.testing.assert_frame_equal(changed.loc[:day], before.loc[:day])
    pd.testing.assert_frame_equal(new_counts[new_counts.date <= day], counts[counts.date <= day])
    assert not changed.loc[after].any().any()

    data.panel = p.cut(day)
    pd.testing.assert_frame_equal(data.run()[0], before.loc[:day], check_freq=False)


def test_cut_is_independent_of_the_original(data):
    day = data.panel.close.index[9]
    part = data.panel.cut(day)
    for name, table in vars(part).items():
        assert len(table) == 10 and table.index[-1] == day, name
        original = getattr(data.panel, name).copy()
        table.iloc[0] = 0
        pd.testing.assert_index_equal(getattr(data.panel, name).index, original.index)
        assert (getattr(data.panel, name) == original).all(axis=None), name
    data.panel.close.iloc[1] = 7
    assert (part.close.iloc[1] == 10_000).all()


def test_load_panel(tmp_path, monkeypatch):
    days = pd.to_datetime(["2022-01-03", "2022-01-04"])
    (tmp_path / "data").mkdir()
    krx = pd.DataFrame({"date": [*days, days[1]], "code": ["A0", "A0", "B0"], "name": ["가", "나", "다"],
                        "sector": ["화학", "금속", "화학"], "raw_close": [100, 110, 50], "turnover": 1, "marcap": 2, "shares": 3})
    bars = pd.DataFrame({"date": days, "code": "A0", "open": 1.0, "high": 2.0, "low": 0.5, "close": [1.0, 1.1], "volume": 9.0})
    krx.to_parquet(tmp_path / "data" / "krx.parquet")
    bars.to_parquet(tmp_path / "data" / "bars.parquet")
    pd.DataFrame({"date": days, "close": [2500.0, 2510.0]}).to_parquet(tmp_path / "data" / "kospi.parquet")
    monkeypatch.setattr(bt.panel, "ROOT", tmp_path)
    p = bt.panel.load_panel()
    for name, table in vars(p).items():
        assert list(table.index) == list(days), name
        if name != "kospi":
            assert list(table.columns) == ["A0", "B0"], name
    assert p.sector["A0"].tolist() == ["화학", "금속"] and p.name.loc[days[1], "B0"] == "다"
    assert np.isnan(p.raw_close.loc[days[0], "B0"]) and p.close["B0"].isna().all()
    assert p.close.loc[days[1], "A0"] == 1.1 and p.kospi.loc[days[1]] == 2510
