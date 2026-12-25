import pandas as pd
import pytest

from bt import earnings
from bt.collect_dart import DailyLimit, NoDocument
from bt.earnings import EarningsCalendar, collect_notices, load_calendar, notice_coverage, read_notice, read_release

DAYS = pd.bdate_range("2024-01-01", "2024-06-28").drop("2024-05-01")  # 5월 1일은 휴장
D = pd.Timestamp


def notice(received="2024-04-15", due="2024-05-07", end="2024-03-31", code="A0", no=None):
    return code, no or received.replace("-", "") + "800001", D(received), D(end), D(due)


def release(received, end="2024-03-31", code="A0"):
    return code, D(received), D(end)


def calendar(notices=(), releases=()):
    return EarningsCalendar(DAYS, pd.DataFrame(notices, columns=["code", "rcept_no", "date", "end", "due"]),
                            pd.DataFrame(releases, columns=["code", "date", "end"]))


def ask(cal, order, decision=None, code="A0"):
    """decision을 비우면 주문일 직전 거래일이다."""
    order = D(order)
    return cal.status(code, D(decision) if decision else DAYS[DAYS < order][-1], order)


@pytest.mark.parametrize("order, expected", [
    ("2024-04-30", "ok"),        # 4거래일 전. 5월 1일 휴장을 빼고 센다
    ("2024-05-02", "blocked"),   # 3거래일 전
    ("2024-05-06", "blocked"),
    ("2024-05-07", "blocked"),   # 발표일
    ("2024-05-08", "blocked"),   # 지났지만 발표 접수가 없다
    ("2024-06-20", "blocked"),
])
def test_window(order, expected):
    assert ask(calendar([notice()]), order) == expected


def test_ok_from_the_day_after_release():
    cal = calendar([notice()], [release("2024-05-07")])
    assert ask(cal, "2024-05-08") == "blocked"   # 판단일이 접수 당일
    assert ask(cal, "2024-05-09") == "ok"
    early = calendar([notice()], [release("2024-04-30")])
    assert ask(early, "2024-05-03") == "ok"      # 예정일보다 먼저 발표


def test_release_of_another_quarter_does_not_count():
    assert ask(calendar([notice()], [release("2024-05-08", end="2023-12-31")]), "2024-05-20") == "blocked"
    assert ask(calendar([notice()], [release("2024-05-08", code="B0")]), "2024-05-20") == "blocked"


def test_no_notice_is_ok():
    assert ask(calendar([notice(code="B0")]), "2024-05-07") == "ok"


def test_unreadable_is_unknown():
    cal = calendar([notice(end="NaT", due="NaT")])
    assert ask(cal, "2024-04-16") == "ok"        # 접수일에는 아직 모른다
    assert ask(cal, "2024-04-17") == "unknown"
    # 발표일이 지났는데 읽지 못한 실적 공시가 있으면 발표했는지 알 수 없다
    unread = calendar([notice()], [release("2024-05-07", end="NaT")])
    assert ask(unread, "2024-04-29") == "ok"
    assert ask(unread, "2024-05-07") == "blocked"
    assert ask(unread, "2024-05-20") == "unknown"


def test_notice_received_on_decision_day_is_not_used():
    cal = calendar([notice("2024-05-03", due="2024-05-07")])
    assert ask(cal, "2024-05-06", "2024-05-03") == "ok"
    assert ask(cal, "2024-05-07", "2024-05-06") == "blocked"


def test_newest_usable_notice_applies():
    cal = calendar([notice("2024-04-18", due="2024-05-20", no="20240418800009"), notice(due="2024-05-07"),
                    notice("2024-04-18", due="2024-05-16", no="20240418800002")])
    assert ask(cal, "2024-05-07") == "ok"
    assert ask(cal, "2024-05-14") == "ok"        # 같은 날이면 접수번호가 큰 쪽
    assert ask(cal, "2024-05-16") == "blocked"
    assert ask(cal, "2024-04-18", "2024-04-17") == "ok"


def test_weekdays_after_the_last_known_day():
    cal = calendar([notice("2024-06-25", due="2024-07-05", end="2024-06-30")])
    last = "2024-06-28"
    assert cal.status("A0", D(last), D("2024-07-01")) == "ok"
    assert cal.status("A0", D(last), D("2024-07-02")) == "blocked"


NOTICE = """결산실적공시 예고(안내공시)
1. 회사명
가나다(주)
2. 결산대상기간
시작일
2024-01-01
종료일
2024-03-31
3. 결산실적 공시예정일
{}
4. 기타 투자판단과 관련한 중요사항
- 상기 결산실적 공시예정일은 2024-05-30까지 변경될 수 있습니다."""
CORRECTION = """정정신고(보고)
정정일자
2024-04-25
2. 정정관련 공시서류제출일
2024-04-15
4. 정정사항
3. 결산실적 공시예정일
2024-05-07
2024-05-10
-
"""


def test_read_notice():
    end = D("2024-03-31")
    received = D("2024-04-15")
    assert read_notice(NOTICE.format("2024-05-07"), received) == (end, D("2024-05-07"))
    assert read_notice(CORRECTION + NOTICE.format("2024-05-10"), received) == (end, D("2024-05-10"))
    for bad in ("-", "미정", "2024-13-07", "2024-04-14"):   # 접수일보다 앞선 예정일은 오타다
        assert pd.isna(read_notice(NOTICE.format(bad), received)[1])
    assert read_notice(CORRECTION, received) == (pd.NaT, pd.NaT)   # 정정 표의 날짜로 짐작하지 않는다


def results(start, end):
    return f"영업(잠정)실적(공정공시)\n실적기간\n당기실적\n{start}\n~\n{end}\n전기실적\n2023-10-01\n~\n2023-12-31\n"


def test_read_release():
    assert read_release(results("2024-01-01", "2024-03-31")) == (D("2024-03-31"), True)
    assert read_release(results("2024-03-01", "2024-03-31")) == (D("2024-03-31"), False)   # 월간 판매실적
    assert read_release(results("-", "-")) == (pd.NaT, False)


@pytest.mark.parametrize("label, expected", [
    ("(22년 2분기)", ("2022-06-30", True)), ("(2022.2Q)", ("2022-06-30", True)), ("('22.4Q )", ("2022-12-31", True)),
    ("( 2023-4Q )", ("2023-12-31", True)), ("('23 4Q)", ("2023-12-31", True)), ("(4Q 2022)", ("2022-12-31", True)),
    ("(2023년\n4분기)", ("2023-12-31", True)), ("2022년 4분기", ("2022-12-31", True)), ("(24.4분기)", ("2024-12-31", True)),
    ("(2022년)", ("2022-12-31", True)),
    ("('22년12월)", ("2022-12-31", False)), ("('23년2월)", ("2023-02-28", False)),
    ("(-)", ("NaT", False)), ("(22년 13월)", ("NaT", False)), ("(1~3분기)", ("NaT", False)),
])
def test_read_release_of_old_form(label, expected):
    """2025년까지의 서식은 기간을 날짜가 아니라 열 제목으로 적는다."""
    text = ("1. 연결실적내용\n단위 : 백만원, %\n구분\n당기실적\n전기실적\n전기대비증감율(%)\n전년동기실적\n전년동기대비증감율(%)\n"
            f"{label}\n(22년 1분기)\n(21년 2분기)\n매출액\n당해실적\n172,031\n")
    end, quarterly = read_release(text)
    assert quarterly == expected[1] and (end == D(expected[0]) or pd.isna(end) and expected[0] == "NaT")


@pytest.fixture
def data(tmp_path, monkeypatch):
    """공시 목록과 원문을 넣는다. 읽은 접수번호는 asked에 쌓인다."""
    (tmp_path / "data").mkdir()
    docs, asked = {}, []

    def fake_document(no):
        asked.append(no)
        if isinstance(docs[no], Exception):
            raise docs[no]
        return docs[no]

    def write(kind, rows):
        frame = pd.DataFrame(rows, columns=["stock_code", "report_nm", "rcept_no"])
        frame.assign(rcept_dt=frame.rcept_no.str[:8]).to_parquet(tmp_path / "data" / f"filings_{kind}.parquet")

    monkeypatch.setattr(earnings, "ROOT", tmp_path)
    monkeypatch.setattr(earnings, "document", fake_document)
    monkeypatch.setattr(earnings.time, "sleep", lambda s: None)
    write("A", [])
    return type("Data", (), {"docs": docs, "asked": asked, "write": staticmethod(write)})


NAME = "결산실적공시예고(안내공시)              "
RESULT = "연결재무제표기준영업(잠정)실적(공정공시)"


def test_collect_reads_only_what_the_signal_needs(data):
    data.write("I", [
        ("A0", NAME, "20240115800001"), ("A0", NAME, "20240415800001"), ("A0", NAME, "20240603800001"),
        ("A0", "불성실공시법인지정예고(공시번복)", "20240420800001"),
        ("A0", RESULT + "(자회사의 주요경영사항)", "20240502800001"),
        ("A0", RESULT + "(월별)", "20240502800002"),
        ("A0", "연결재무제표기준영업실적등에대한전망(공정공시)", "20240502800003"),
        ("A0", "영업(잠정)실적(공정공시)", "20240502800004"),
        ("A0", "[기재정정]" + RESULT, "20240507800001"),
        ("B0", NAME, "20240415800002")])
    data.docs.update({"20240415800001": NOTICE.format("2024-05-07"),
                      "20240502800004": results("2024-04-01", "2024-04-30"),
                      "20240507800001": results("2024-01-01", "2024-03-31")})
    collect_notices([("A0", D("2024-05-20")), ("A0", D("2024-05-10")), ("C0", D("2024-05-10"))])
    assert data.asked == ["20240415800001", "20240502800004", "20240507800001"]
    cal = load_calendar(DAYS)
    assert ask(cal, "2024-05-07") == "blocked"    # 4월 판매실적은 1분기 발표가 아니다
    assert ask(cal, "2024-05-09") == "ok"
    assert ask(cal, "2024-06-10") == "unknown"    # 받지 않은 새 예고
    assert ask(cal, "2024-05-07", code="B0") == "unknown"
    assert ask(cal, "2024-05-07", code="C0") == "ok"


def test_periodic_report_is_a_release(data):
    data.write("I", [("A0", NAME, "20240415800001"), ("A0", RESULT, "20240520800001")])
    data.write("A", [("A0", "[기재정정]사업보고서 (2023.12)", "20240508000001"),
                     ("A0", "분기보고서제출기한연장신고서 (2024.03)", "20240509000001"),
                     ("A0", "분기보고서 (2024.03)", "20240514000001")])
    data.docs["20240415800001"] = NOTICE.format("2024-05-07")
    collect_notices([("A0", D("2024-05-28"))])
    assert data.asked == ["20240415800001"]       # 정기보고서로 확인되면 실적 공시는 읽지 않는다
    cal = load_calendar(DAYS)
    assert ask(cal, "2024-05-14") == "blocked"
    assert ask(cal, "2024-05-16") == "ok"


def test_missing_document_is_unknown_and_counted(data):
    data.write("I", [("A0", NAME, "20240415800001"), ("B0", NAME, "20240415800002")])
    data.docs.update({"20240415800001": NoDocument("원문 없음"), "20240415800002": NOTICE.format("2024-05-07")})
    pairs = [("A0", D("2024-04-22")), ("B0", D("2024-04-22")), ("C0", D("2024-04-22")), ("C0", D("2023-04-21"))]
    collect_notices(pairs)
    assert ask(load_calendar(DAYS), "2024-04-23") == "unknown"
    table = notice_coverage(pairs, load_calendar(DAYS))
    assert table.loc[2024].to_dict() == {"신호": 3, "남은 예고 없음": 1, "남은 예고 있음": 1, "못 읽음": 1}
    assert table.loc[2023].to_dict() == {"신호": 1, "남은 예고 없음": 1, "남은 예고 있음": 0, "못 읽음": 0}


@pytest.mark.parametrize("due, end, released, column", [
    ("2024-05-07", "2024-03-31", None, "남은 예고 있음"),
    ("2024-05-07", "2024-03-31", "2024-05-03", "남은 예고 있음"),   # 판단일 당일 접수는 아직 모른다
    ("2024-05-07", "2024-03-31", "2024-05-02", "남은 예고 없음"),   # 이미 발표한 분기의 예고
    ("NaT", "NaT", "2024-05-02", "못 읽음"),
    ("NaT", "2024-03-31", "2024-05-02", "못 읽음"),               # 발표가 끝난 분기여도 못 읽은 예고는 드러낸다
])
def test_notice_coverage_counts_only_pending_notices(due, end, released, column):
    cal = calendar([notice(due=due, end=end)], [release(released)] if released else [])
    row = notice_coverage([("A0", D("2024-05-03"))], cal).loc[2024]
    assert row[row > 0].index.tolist() == ["신호", column]


def test_second_collection_keeps_earlier_rows(data):
    data.write("I", [("A0", NAME, "20240415800001"), ("B0", NAME, "20240415800002")])
    data.docs.update({f"2024041580000{i}": NOTICE.format("2024-05-07") for i in (1, 2)})
    collect_notices([("A0", D("2024-04-22"))])
    collect_notices([("B0", D("2024-04-22"))])
    cal = load_calendar(DAYS)
    assert [ask(cal, "2024-05-07", code=c) for c in ("A0", "B0")] == ["blocked", "blocked"]


def test_daily_limit_exits_with_2(monkeypatch):
    def limit(pairs):
        raise DailyLimit("DART 하루 호출 한도 초과")

    monkeypatch.setattr(earnings, "signal_pairs", lambda panel: [])
    monkeypatch.setattr(earnings, "load_panel", lambda: None)
    monkeypatch.setattr(earnings, "collect_notices", limit)
    with pytest.raises(SystemExit) as stop:
        earnings.main()
    assert stop.value.code == 2
