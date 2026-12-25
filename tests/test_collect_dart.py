import io
import json
import traceback
import urllib.error
import zipfile
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest

from bt import collect_dart, fetch

NO_DATA = {"status": "013", "message": "조회된 데이타가 없습니다."}


def zipped(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, body in files.items():
            z.writestr(name + ".xml", body)
    return out.getvalue()


def corp_zip(**codes):
    items = "".join(f"<list><corp_code>{corp}</corp_code><stock_code>{stock}</stock_code></list>"
                    for stock, corp in codes.items())
    return zipped(CORPCODE=f"<result><list><corp_code>9</corp_code><stock_code> </stock_code></list>{items}</result>")


@pytest.fixture
def dart(tmp_path, monkeypatch):
    """answer(path, params)가 응답을 정한다. 보낸 요청은 asked에 쌓인다."""
    fake = SimpleNamespace(asked=[], answer=None)

    def send(request, timeout):
        url = urlsplit(request.full_url)
        assert url.scheme == "https" and url.hostname == "opendart.fss.or.kr"
        path = url.path.rsplit("/", 1)[1]
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        assert params.pop("crtfc_key") == "SECRET"
        fake.asked.append((path, params))
        body = fake.answer(path, params)
        if isinstance(body, Exception):
            raise body
        return body if isinstance(body, bytes) else json.dumps(body).encode()

    (tmp_path / ".env").write_text("DART_API_KEY=SECRET\n", encoding="utf-8")
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(collect_dart, "ROOT", tmp_path)
    monkeypatch.setattr(fetch, "_send", send)
    monkeypatch.setattr(fetch.time, "sleep", lambda seconds: None)
    return fake


@pytest.mark.parametrize("bad", [
    urllib.error.URLError("crtfc_key=SECRET"), b"<html>SECRET</html>", b"[]", {"status": "900"}])
@pytest.mark.parametrize("path", ["list.json", "document.xml"])
def test_key_not_in_error(dart, bad, path):
    dart.answer = lambda *a: bad
    with pytest.raises(RuntimeError) as caught:
        collect_dart.call(path)
    assert "SECRET" not in str(caught.value)
    assert "SECRET" not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__cause__ is None and caught.value.__context__ is None


def test_requests_are_a_tenth_second_apart(dart, monkeypatch):
    now, waits = [100.0], []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(fetch.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(fetch.time, "sleep", sleep)
    monkeypatch.setattr(fetch, "_last", 0.0)
    dart.answer = lambda *a: NO_DATA
    collect_dart.call("list.json")
    collect_dart.call("list.json")
    assert waits == [pytest.approx(0.1)]


@pytest.mark.parametrize("path,body", [
    ("list.json", {"status": "020"}),
    ("document.xml", b"<result><status>020</status></result>")])
def test_daily_limit_stops_at_once(dart, path, body):
    dart.answer = lambda *a: body
    with pytest.raises(collect_dart.DailyLimit):
        collect_dart.call(path)
    assert len(dart.asked) == 1


def test_main_exits_2_on_daily_limit(monkeypatch):
    def limited():
        raise collect_dart.DailyLimit

    monkeypatch.setattr(collect_dart, "collect", limited)
    with pytest.raises(SystemExit) as caught:
        collect_dart.main()
    assert caught.value.code == 2


def krx(rows):
    """rows: (code, name, sector, marcap, turnover)가 2021-11-02부터 이어지는 평일에 같은 값으로 반복."""
    days = pd.bdate_range("2021-11-02", "2021-12-03")
    return pd.DataFrame([(d, *r) for r in rows for d in days],
                        columns=["date", "code", "name", "sector", "marcap", "turnover"])


def test_target_codes(dart, tmp_path):
    ok = (200_000_000_000, 5_000_000_000)
    df = krx([("000010", "가", "화학", *ok), ("000020", "나", "화학", ok[0] - 1, ok[1]),
              ("000030", "다", "화학", ok[0], ok[1] - 1), ("000040", "라", "기타금융", *ok),
              ("000050", "마스팩1호", "화학", *ok), ("000060", "바리츠", "부동산", *ok),
              ("000070", "사", "화학", *ok), ("000080", "아", "화학", *ok), ("000090", "자", "화학", *ok)])
    before = df.date < "2021-12-01"
    df.loc[(df.code == "000070") & ~before, "marcap"] = 1           # 12월 전에만 통과
    df = df[~((df.code == "000080") & (df.date < "2021-11-10"))]    # 거래일 20일이 안 됨
    last = df.date == df.date.max()
    df.loc[(df.code == "000090") & ~last, "marcap"] = 1             # 마지막 하루만 통과
    df.to_parquet(tmp_path / "data" / "krx.parquet")
    assert collect_dart.target_codes() == ["000010", "000090"]


def filing(no, stock="000010"):
    return {"corp_code": "1", "corp_name": "가", "stock_code": stock, "corp_cls": "E", "report_nm": "분기보고서 (2020.09)",
            "rcept_no": no, "flr_nm": "가", "rcept_dt": no[:8], "rm": ""}


def test_filings_windows_pages_and_resume(dart, tmp_path):
    def answer(path, p):
        if p["bgn_de"] != "20200701":
            return NO_DATA
        return {"status": "000", "total_page": 2, "total_count": 2, "list": [filing(f"2020081400000{p['page_no']}")]}

    dart.answer = answer
    collect_dart.collect_filings("A", "20200701", "20201115")
    asked = [(p["bgn_de"], p["end_de"], p["page_no"]) for _, p in dart.asked]
    assert asked == [("20200701", "20200930", "1"), ("20200701", "20200930", "2"), ("20201001", "20201115", "1")]
    assert all(p["pblntf_ty"] == "A" and p["last_reprt_at"] == "N" and "corp_cls" not in p for _, p in dart.asked)
    df = pd.read_parquet(tmp_path / "data" / "filings_A.parquet")
    assert {"corp_code", "stock_code", "corp_name", "report_nm", "rcept_no", "rcept_dt"} <= set(df.columns)
    assert list(df.rcept_no) == ["20200814000001", "20200814000002"] and df.corp_code[0] == "1"

    collect_dart.collect_filings("A", "20200701", "20201115")
    assert len(dart.asked) == 3


def test_filings_count_mismatch_is_an_error(dart, tmp_path):
    dart.answer = lambda *a: {"status": "000", "total_page": 1, "total_count": 2, "list": [filing("20200814000001")]}
    with pytest.raises(RuntimeError):
        collect_dart.collect_filings("A", "20200701", "20200930")
    assert not (tmp_path / "data" / "filings_A.parquet").exists()


def account(name="자산총계", account_id="ifrs-full_Assets", sheet="BS"):
    return {"rcept_no": "20201113000001", "sj_div": sheet, "account_id": account_id, "account_nm": name,
            "thstrm_nm": "제1기", "thstrm_amount": "10", "frmtrm_amount": "9"}


def test_financials_prefer_consolidated_then_separate(dart, tmp_path, monkeypatch):
    monkeypatch.setattr(collect_dart, "REPORTS", [(2020, 2), (2020, 3), (2020, 4)])
    fin = tmp_path / "data" / "raw" / "dart" / "fin"
    fin.mkdir(parents=True)
    (fin / "000010_2020_4.json").write_text("{}")  # 복사해 둔 파일은 다시 받지 않는다

    def answer(path, p):
        if path == "corpCode.xml":
            return corp_zip(**{"000010": "11"})
        assert p["corp_code"] == "11"
        if p["reprt_code"] == "11012" or p["fs_div"] == "OFS":
            return {"status": "000", "list": [account(), account(sheet="SCE"), account("기타", "x_Other")]}
        return NO_DATA

    dart.answer = answer
    collect_dart.collect_financials(["000010", "000020"])  # 000020은 고유번호 없음
    first, second = (json.loads((fin / f"000010_2020_{q}.json").read_text(encoding="utf-8")) for q in (2, 3))
    assert first == {"fs": "CFS", "rcept_no": "20201113000001", "rows": [
        {"sj_div": "BS", "account_id": "ifrs-full_Assets", "account_nm": "자산총계",
         "thstrm_amount": "10", "frmtrm_amount": "9"}]}
    assert second["fs"] == "OFS"
    assert [(p["reprt_code"], p["fs_div"]) for path, p in dart.asked if path != "corpCode.xml"] == [
        ("11012", "CFS"), ("11014", "CFS"), ("11014", "OFS")]


def test_financials_without_data_are_recorded_and_limit_keeps_saved(dart, tmp_path, monkeypatch):
    monkeypatch.setattr(collect_dart, "REPORTS", [(2020, 2), (2020, 3)])
    dart.answer = lambda path, p: (corp_zip(**{"000010": "11"}) if path == "corpCode.xml" else
                                   NO_DATA if p["reprt_code"] == "11012" else {"status": "020"})
    with pytest.raises(collect_dart.DailyLimit):
        collect_dart.collect_financials(["000010"])
    files = list((tmp_path / "data" / "raw" / "dart" / "fin").iterdir())
    assert [f.name for f in files] == ["000010_2020_2.json"]
    assert json.loads(files[0].read_text()) == {"fs": None, "rcept_no": None, "rows": []}


def test_reports_are_26_quarters():
    assert len(collect_dart.REPORTS) == 26
    assert collect_dart.REPORTS[0] == (2020, 2) and collect_dart.REPORTS[-1] == (2026, 3)


def opinion(year, value="적정", no="20210309000744"):
    # 삼성전자 2020·2025년 응답의 필드와 표기
    return {"rcept_no": no, "corp_cls": "Y", "corp_code": "11", "corp_name": "삼성전자", "bsns_year": year,
            "adtor": "안진회계법인", "adt_opinion": value, "adt_reprt_spcmnt_matter": "-",
            "emphs_matter": "해당사항 없음", "core_adt_matter": "-", "stlm_dt": "2020-12-31"}


@pytest.mark.parametrize("labels,years", [
    (["제 58 기 (당) 기", "제 57기 (전) 기", "제 56 기 (전전) 기"], [2022, 2021, 2020]),
    (["제76기(당기)", "제75기(당기)", "제74기(전기)"], [2022, 2021, 2020]),  # 구분을 잘못 적은 회사가 많아 기수가 먼저다
    (["제48기(전기)", "제47기(전전기)", "-"], [2021, 2020, None]),            # 당기 줄이 빠진 응답
    (["제55기", "제54기", "제53기"], [2022, 2021, 2020]),                    # 구분 없음, 가장 큰 기수가 당기
    (["2022년", "2021년", "2020년"], [2022, 2021, 2020]),
    (["당기", "전기", "전전기"], [2022, 2021, 2020]),
    (["제61기(당분기)", "60기(당기)", "제59기(전기)"], [2022, 2021, 2020]),   # 003560
    (["제22기(당기)", "제2기(전기)"], [2022, 2021]),                          # 기수 오타
])
def test_opinion_years(labels, years):
    assert collect_dart.opinion_years({(2022, "a"): labels})[2022, "a"] == years


def test_opinion_years_without_current_row_follow_other_responses():
    years = collect_dart.opinion_years({(2020, "a"): ["제65기", "제64기"], (2021, "b"): ["제67기(당기)", "제66기(전기)"]})
    assert years[2020, "a"] == [2019, 2018]


def test_opinion_years_mistyped_term_008970():
    years = collect_dart.opinion_years({
        (2020, "a"): ["제48기(당기)", "제48기(전기)", "제47기(전전기)"],  # 당기는 제49기여야 한다
        (2021, "b"): ["제50기(당기)", "제49기(전기)", "제48기(전전기)"],
        (2022, "c"): ["제51기(당기)", "제50기(전기)", "제49기(전전기)"]})
    assert years[2020, "a"] == [2020, 2019, 2018]


def test_opinion_years_two_reports_after_fiscal_year_change_000970():
    years = collect_dart.opinion_years({
        (2020, "20200629000304"): ["제68기(당기)", "제67기(전기)", "제66기(전전기)"],
        (2020, "20210317000600"): ["제69기(당기)", "제68기(전기)", "제67기(전전기)"],
        (2021, "20220317000790"): ["제70기(당기)", "제69기(전기)", "제68기(전전기)"]})
    assert years[2020, "20200629000304"] == [2019, 2018, 2017]
    assert years[2020, "20210317000600"] == [2020, 2019, 2018]


@pytest.mark.parametrize("text,kind", [
    ("적 정", "적정"), ("적정(공정)", "적정"), ("연결 : 적정\n별도 : 한정", "한정"), ("부적정의견", "부적정"),
    ("(별도)의견거절(주1)", "의견거절"), ("별첨된 재무제표는 중요성의 관점에서 공정하게 표시하고 있습니다", "적정"),
    ("한정의견근거 단락에서 언급된 사항을 제외하고는 공정하게 표시하고 있습니다", "한정"),
    ("근거 문단의 영향을 제외하고는 공정하게 표시하고 있습니다", "한정"),
    ("공정하게 표시하고 있지 않습니다", "부적정"), ("의견을 표명하지 않습니다", "의견거절"),
    ("〃", None), (float("nan"), None), ("한영회계법인", None), ("-", None), (None, None), ("비한정 무형자산 평가의 적정성", None),
    ("위배되어 작성되었다는 점이 발견되지 아니함", None), ("내부회계관리제도 적정의견", None)])
def test_opinion_kind(text, kind):
    assert collect_dart.opinion_kind(text) == kind


@pytest.mark.parametrize("text", [
    "적정의견이 아닌 의견", "적정하지 않음", "적정의견을 표명할 수 없음", "공정하게 표시하지 않음",
    "공정하게 표시하고 있지 아니합니다", "비적정", "적정 검토", "적정성 검토",
    "중요성의 관점에서 공정하게 표시하지 않은 사항이 발견되지 아니하였습니다",  # 037560 2021년
    "재무제표는 적정하다고 볼 수 없으며 중요성의 관점에서 공정하게 표시하고 있습니다"])
def test_negated_or_review_wording_is_not_unqualified(text):
    assert collect_dart.opinion_kind(text) is None


@pytest.mark.parametrize("text", [  # 모두 실제 자료에 나온 표기
    "적정", "적정의견", "적정함", "적정.", "적정*", "적정(*)", "적정(공정)", "공정(적정)", "적정 (감사의견)", "적정(연결,별도)",
    "적정(주1)", "적정(주1, 주2)", "개별 : 적정", "연결 : 적정\n별도 : 적정", "- 연결: 적정\n- 별도: 적정",
    "연결재무제표 : 적정\n별도재무제표 : 적정", "적정 예외사항 없음 예외사항 없음 예외사항 없음",
    "한국채택국제회계기준에 따라 중요성의 관점에서 적정하게 표시", "중요성의 관점에서 \n공정하게 표시하고 있음",
    "한국채택국제회계기준에 따라 중요성의 관점에서 공정하게 표시하고 있음.",
    "우리의 의견으로는 별첨된 회사의 재무제표는 회사의 2021년 12월 31일과 2020년 12월 31일 현재의 재무상태와 동일로 종료되는 "
    "양 보고기간의 재무성과 및 현금흐름을 한국채택국제회계기준에 따라, 중요성의 관점에서 공정하게 표시하고 있습니다."])
def test_known_unqualified_wording(text):
    assert collect_dart.opinion_kind(text) == "적정"


@pytest.mark.parametrize("fs,asked", [("CFS", 1), ("OFS", 0)])
def test_blank_opinion_beside_readable_one_checks_original_only_if_consolidated(dart, tmp_path, monkeypatch, fs, asked):
    monkeypatch.setattr(collect_dart, "AUDIT_YEARS", [2024])
    no = "20250320001058"  # 014580
    pd.DataFrame([{"stock_code": "014580", "report_nm": "사업보고서 (2024.12)", "rcept_no": no}]).to_parquet(
        tmp_path / "data" / "filings_A.parquet")
    fin = tmp_path / "data" / "raw" / "dart" / "fin"
    fin.mkdir(parents=True)
    (fin / "014580_2024_4.json").write_text(json.dumps({"fs": fs}))

    def answer(path, p):
        if path == "corpCode.xml":
            return corp_zip(**{"014580": "11"})
        if path == "document.xml":
            return zipped(**{no: table(["제45기(당기)", "가", "적정의견", "", ""], ["제45기(당기)", "나", "한정의견", "", ""])})
        return {"status": "000", "list": [opinion("제45기(당기)", "적정의견", no), opinion("제45기(당기)", None, no)]}

    dart.answer = answer
    collect_dart.collect_audit(["014580"])
    df = pd.read_parquet(tmp_path / "data" / "audit.parquet")
    assert df[df.source == "document"].opinion.tolist() == ["한정"] * asked
    assert sum(path == "document.xml" for path, _ in dart.asked) == asked


HEAD = "<TR><TH>사업연도</TH><TH>감사인</TH><TH>감사의견</TH><TH>강조사항 등</TH><TH>핵심감사사항</TH></TR>"


def table(*rows, head=HEAD):
    cells = "".join("<TR>" + "".join(f"<TE>{c}</TE>" for c in r) + "</TR>" for r in rows)
    return f"<TABLE><THEAD>{head}</THEAD><TBODY>{cells}</TBODY></TABLE>"


def test_audit_table_reads_only_audit_opinions(dart):
    control = "<TR><TH>사업연도</TH><TH>감사인</TH><TH>감사의견</TH><TH>지적사항</TH></TR>"
    body = (table(["제2기(당기)", "가", "<P>적 정</P>", "-", "-"], ["제1기(전기)", "가", "한정", "-", "-"])
            + table(["제2기", "가", "부적정", "-"], head=control))
    dart.answer = lambda *a: zipped(**{"20210316000001": body, "20210316000001_00760": table(["제2기", "가", "한정", "", ""])})
    assert collect_dart.audit_table("20210316000001") == [("제2기(당기)", "적 정"), ("제1기(전기)", "한정")]


def test_audit_table_old_form(dart):  # 009410·329180의 2020년 사업보고서
    head = "<TR><TH>사업연도</TH><TH>감사인</TH><TH>감사의견</TH><TH>감사보고서 특기사항</TH></TR>"
    dart.answer = lambda *a: zipped(**{"20210401000001": table(["제2기(2020년)", "가", "적정", "-"], head=head)})
    assert collect_dart.audit_table("20210401000001") == [("제2기(2020년)", "적정")]


def test_audit_table_skips_subsidiaries(dart):  # 003000의 2022년 사업보고서
    body = (table(["제63기(당기)", "가", "적정", "", ""]) + table(["제63기", "가", "적정의견", "", ""])
            + table(["제13기(당기)", "나", "한정", "", ""]))
    dart.answer = lambda *a: zipped(**{"20230320001067": body})
    assert collect_dart.audit_table("20230320001067") == [("제63기(당기)", "적정"), ("제63기", "적정의견")]


def test_audit_table_with_merged_cells(dart):
    head = "<TR><TH>사업연도</TH><TH>구분</TH><TH>감사인</TH><TH>감사의견</TH><TH>강조사항</TH></TR>"
    body = (f"<TABLE>{head}<TR><TE ROWSPAN='2'>제2기(당기)</TE><TD>감사보고서</TD><TE>가</TE><TU>한정의견</TU><TE>-</TE></TR>"
            '<TR><TD>연결감사보고서</TD><TE COLSPAN="1">가</TE><TU>적정의견</TU><TE>-</TE></TR></TABLE>')
    dart.answer = lambda *a: zipped(**{"20260316000001": body})
    assert collect_dart.audit_table("20260316000001") == [("제2기(당기)", "한정의견"), ("제2기(당기)", "적정의견")]


def test_audit_uses_first_annual_report(dart, tmp_path, monkeypatch):
    monkeypatch.setattr(collect_dart, "AUDIT_YEARS", range(2020, 2026))
    first = {y: f"{y + 1}0316000001" for y in range(2020, 2026)}
    names = [("사업보고서제출기한연장신고서 (2020.12)", "20210301000001"), ("[기재정정]사업보고서 (2020.12)", "20220217000001"),
             *((f"사업보고서 ({y}.12)", no) for y, no in first.items())]
    pd.DataFrame([{"stock_code": "000010", "report_nm": n, "rcept_no": no} for n, no in names]).to_parquet(
        tmp_path / "data" / "filings_A.parquet")
    api = {2020: ("적정", "20220217000001"), 2021: ("적정", first[2021]), 2022: ("-", first[2022]),
           2023: ("한영회계법인", first[2023]), 2024: ("-", first[2024])}  # 2025년은 자료 없음
    documents = {first[2020]: table(["제1기(당기)", "가", "한정", "", ""]) + table(["제1기(당기)", "가", "적정", "", ""]),
                 first[2022]: table(["제3기(당기)", "가", "적정", "", ""], ["제2기(전기)", "가", "의견거절", "", ""]),
                 first[2023]: table(["제4기(당기)", "가", "한영회계법인", "", ""]),  # 읽을 수 없음
                 first[2024]: "<P>표 없음</P>"}

    def answer(path, p):
        if path == "corpCode.xml":
            return corp_zip(**{"000010": "11"})
        if path == "document.xml":
            if p["rcept_no"] not in documents:
                return b"<result><status>014</status></result>"
            return zipped(**{p["rcept_no"]: documents[p["rcept_no"]]})
        y = int(p["bsns_year"])
        return {"status": "000", "list": [opinion(f"제{y - 2019}기(당기)", *api[y])]} if y in api else NO_DATA

    dart.answer = answer
    collect_dart.collect_audit(["000010"])
    df = pd.read_parquet(tmp_path / "data" / "audit.parquet")
    assert list(df.columns) == ["code", "year", "opinion", "rcept_no", "source"]
    assert df[df.source == "api"].year.tolist() == [2020, 2021, 2022, 2023, 2024]
    assert df[df.source == "document"].values.tolist() == [
        ["000010", 2020, "한정", first[2020], "document"], ["000010", 2022, "적정", first[2022], "document"]]
    unread = (tmp_path / "data" / "audit_unread.txt").read_text(encoding="utf-8").splitlines()
    assert unread == [f"000010 {y} {first[y]}" for y in (2023, 2024, 2025)]
    asked = [p["rcept_no"] for path, p in dart.asked if path == "document.xml"]
    assert asked == [first[y] for y in (2020, 2022, 2023, 2024, 2025)]


def test_missing_env_and_company_have_clear_messages(dart, tmp_path):
    dart.answer = lambda path, p: corp_zip(**{"000010": "11"}) if path == "corpCode.xml" else NO_DATA
    with pytest.raises(RuntimeError, match="000010.*회사 개황"):
        collect_dart.collect_company(["000010"])
    (tmp_path / ".env").unlink()
    with pytest.raises(SystemExit, match="DART_API_KEY"):
        collect_dart.api_key()


def test_company(dart, tmp_path):
    dart.answer = lambda path, p: (corp_zip(**{"000010": "11"}) if path == "corpCode.xml"
                                   else {"status": "000", "corp_code": "11", "acc_mt": "03"})
    collect_dart.collect_company(["000010", "000020"])
    df = pd.read_parquet(tmp_path / "data" / "company.parquet")
    assert df.to_dict("records") == [{"code": "000010", "corp_code": "11", "acc_mt": "03"}]


@pytest.mark.parametrize("encoding", ["utf-8", "euc-kr"])
def test_document_text(dart, tmp_path, encoding):
    body = ("<?xml version='1.0'?><!-- 숨김 --><style>.a{color:red}</style><P>사업의 내용</P>"
            "<TR><TD>예정일</TD><TD>2024&amp;01</TD></TR><P>주<1> 참고 <주1></P>").encode(encoding)
    dart.answer = lambda *a: zipped(a=body, b="<P>감사보고서</P>".encode(encoding))
    text = collect_dart.document("20240101000001")
    assert [line for line in text.splitlines() if line.strip()] == [
        "사업의 내용", "예정일 2024&01", "주<1> 참고 <주1>", "감사보고서"]
    assert collect_dart.document("20240101000001") == text and len(dart.asked) == 1
    assert (tmp_path / "data" / "raw" / "dart" / "doc" / "20240101000001.zip").exists()


@pytest.mark.parametrize("status", ["013", "014"])
def test_missing_document_is_not_cached_or_retried(dart, tmp_path, status):
    dart.answer = lambda *a: f"<result><status>{status}</status></result>".encode()
    with pytest.raises(collect_dart.NoDocument):
        collect_dart.document("20240101000001")
    assert len(dart.asked) == 1 and not list((tmp_path / "data").rglob("*.zip"))
