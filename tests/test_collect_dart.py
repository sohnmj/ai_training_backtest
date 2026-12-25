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


def test_audit_keeps_year_and_receipt_of_each_opinion(dart, tmp_path, monkeypatch):
    monkeypatch.setattr(collect_dart, "AUDIT_YEARS", [2020, 2021])

    def answer(path, p):
        if path == "corpCode.xml":
            return corp_zip(**{"000010": "11"})
        assert p["reprt_code"] == "11011"
        if p["bsns_year"] == "2021":
            return NO_DATA
        return {"status": "000", "list": [opinion("제52기\n(당기)"), opinion("제52기\n(당기)"),
                                          opinion("제51기\n(전기)", "한정"), opinion("제50기 \n(전전기)", "적정의견")]}

    dart.answer = answer
    collect_dart.collect_audit(["000010"])
    df = pd.read_parquet(tmp_path / "data" / "audit.parquet")
    assert list(df.columns) == ["code", "year", "opinion", "rcept_no"]
    assert df.values.tolist() == [["000010", 2020, "적정", "20210309000744"], ["000010", 2019, "한정", "20210309000744"],
                                  ["000010", 2018, "적정의견", "20210309000744"]]


@pytest.mark.parametrize("labels,years", [
    (["제 58 기 (당) 기", "제 57기 (전) 기", "제 56 기 (전전) 기"], [2022, 2021, 2020]),
    (["제76기(당기)", "제75기(당기)", "제74기(전기)"], [2022, 2021, 2020]),  # 구분을 잘못 적은 회사가 많아 기수가 먼저다
    (["제48기(전기)", "제47기(전전기)", "-"], [2021, 2020, None]),            # 당기 줄이 빠진 응답
    (["제55기", "제54기", "제53기"], [2022, 2021, 2020]),                    # 구분 없음, 가장 큰 기수가 당기
    (["2022년", "2021년", "2020년"], [2022, 2021, 2020]),
    (["당기", "전기", "전전기"], [2022, 2021, 2020]),
    (["제22기(당기)", "제2기(전기)"], [2022, 2021]),                          # 기수 오타
])
def test_opinion_years(labels, years):
    assert collect_dart.opinion_years({2022: labels})[2022] == years


def test_opinion_years_without_current_row_follow_other_responses():
    years = collect_dart.opinion_years({2020: ["제65기", "제64기"], 2021: ["제67기(당기)", "제66기(전기)"]})
    assert years[2020] == [2019, 2018]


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
