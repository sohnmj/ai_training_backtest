"""Open DART 공시 목록, 재무제표, 감사의견, 결산월 수집: python -m bt.collect_dart

하루 호출 한도에 걸리면 종료 코드 2로 끝난다. 다시 실행하면 이어받는다.
"""
import html
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from functools import partial
from urllib.parse import urlencode

import pandas as pd

from bt.collect_krx import today
from bt.config import ROOT
from bt.fetch import cached, request

URL = "https://opendart.fss.or.kr/api/"
HEADERS = {"User-Agent": "Mozilla/5.0"}
FINANCIAL = {"금융", "은행", "보험", "증권", "기타금융"}
MIN_MARCAP, MIN_TURNOVER, FIRST_DAY = 200_000_000_000, 5_000_000_000, "2021-12-01"
QUARTER = {1: "11013", 2: "11012", 3: "11014", 4: "11011"}
REPORTS = [(y, q) for y in range(2020, 2027) for q in range(1, 5) if (2020, 2) <= (y, q) <= (2026, 3)]
AUDIT_YEARS = range(2020, 2026)
# 아래 셋은 screening_test에서 복사한 파일과 내용이 같도록 원본의 선별 기준을 그대로 쓴다
KEEP = re.compile("매출|수익|영업|순이익|순손|이자|지배")
KEEP_ID = {"Assets", "Liabilities", "Equity"}
KEEP_NAME = {"자산총계", "부채총계", "자본총계"}
# '적정'으로 인정하는 표기. '적정하지 않음' 같은 문구가 섞이지 않게 실제 자료에서 확인한 형태만 받는다
UNQUALIFIED = re.compile(
    r"(-?((별도|연결|개별)(재무제표)?:)?(적정(의견|함)?|공정\(적정\))"
    r"(\((공정|감사의견|연결,별도|주\d+(,주\d+)*|\*)\))?[.*]?)+(예외사항없음)*"
    r"|((?!않|아니|아닌|없|검토).)*중요성의관점에서(공정|적정)하게표시(하고있(음|습니다))?\.?")
OPINIONS = ["적정", "한정", "부적정", "의견거절"]  # 뒤로 갈수록 나쁘다


class DailyLimit(Exception):
    """하루 호출 한도 초과(상태 020)."""


class NoDocument(Exception):
    """접수번호에 해당하는 원문이 없음."""


def api_key() -> str:
    path = ROOT / ".env"
    for line in path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []:
        if line.startswith("DART_API_KEY="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(".env에 DART_API_KEY가 없습니다")


def call(path: str, **params) -> dict | bytes:
    status = None

    def check(body):
        nonlocal status
        if path.endswith(".xml"):  # 정상이면 zip, 오류면 XML이 온다
            if body.startswith(b"PK"):
                try:
                    zipfile.ZipFile(io.BytesIO(body)).testzip()
                except zipfile.BadZipFile as error:
                    raise ValueError("깨진 zip") from error
                return
            found = re.search(rb"<status>(\d+)</status>", body)
            status = found[1].decode() if found else None
            if status in ("013", "014"):
                raise NoDocument(f"원문 없음: {path} {params.get('rcept_no', '')}")
        else:
            data = json.loads(body)
            status = data.get("status") if isinstance(data, dict) else None
            if status in ("000", "013"):  # 013은 해당 자료 없음
                return
        if status == "020":
            raise DailyLimit("DART 하루 호출 한도 초과")
        raise ValueError("DART 오류 응답")

    body = None
    try:
        body = request(f"{URL}{path}?{urlencode({'crtfc_key': api_key(), **params})}", headers=HEADERS, check=check, gap=0.1)
    except RuntimeError:
        pass  # 원래 예외에는 키가 든 주소가 있어, except 밖에서 연결 없이 새로 낸다
    if body is None:
        raise RuntimeError(f"DART 응답 실패: {path} 상태 {status}")
    return body if path.endswith(".xml") else json.loads(body)


def raw():
    return ROOT / "data" / "raw" / "dart"


def cached_call(name: str, path: str, **params) -> dict:
    return json.loads(cached(raw() / name, lambda: json.dumps(call(path, **params), ensure_ascii=False).encode()))


def progress(items, label):
    for i, item in enumerate(items, 1):
        yield item
        if i % 100 == 0 or i == len(items):
            print(f"{label} {i}/{len(items)}", flush=True)


def corp_codes() -> dict[str, str]:
    body = cached(raw() / "corpCode.zip", lambda: call("corpCode.xml"))
    root = ET.fromstring(zipfile.ZipFile(io.BytesIO(body)).read("CORPCODE.xml"))
    return {e.findtext("stock_code").strip(): e.findtext("corp_code")
            for e in root.iter("list") if e.findtext("stock_code").strip()}


def with_corp(codes) -> list[tuple[str, str]]:
    corp = corp_codes()
    return [(code, corp[code]) for code in codes if code in corp]


def target_codes() -> list[str]:
    df = pd.read_parquet(ROOT / "data" / "krx.parquet", columns=["date", "code", "name", "sector", "turnover", "marcap"])
    df = df.sort_values(["code", "date"], ignore_index=True)
    average = df.groupby("code").turnover.rolling(20).mean().droplevel(0)
    ok = ((df.date >= FIRST_DAY) & (df.marcap >= MIN_MARCAP) & (average >= MIN_TURNOVER)
          & ~df.sector.isin(FINANCIAL) & ~df.name.str.contains("스팩|리츠"))
    return sorted(df.code[ok].unique())


def collect_filings(kind: str, start: str, end: str) -> None:
    # 회사를 지정하지 않으면 한 번에 3개월까지만 조회된다. 오늘 목록은 아직 늘 수 있어 뺀다
    last = min(pd.Timestamp(end), today() - pd.Timedelta(days=1))
    rows = []
    for a in progress(pd.date_range(start, last, freq="3MS"), f"공시 목록 {kind}"):
        b = min(a + pd.DateOffset(months=3) - pd.Timedelta(days=1), last)
        a, b = a.strftime("%Y%m%d"), b.strftime("%Y%m%d")
        found, page, pages = [], 1, 1
        while page <= pages:
            data = cached_call(f"list/{kind}_{a}_{b}_{page}.json", "list.json", bgn_de=a, end_de=b, pblntf_ty=kind,
                               last_reprt_at="N", page_count=100, page_no=page)
            pages = data.get("total_page", 0)
            found += data.get("list", [])
            page += 1
        if len({r["rcept_no"] for r in found}) != data.get("total_count", 0):
            raise RuntimeError(f"공시 목록 {kind} {a}~{b}: 건수가 다름. raw/dart/list의 해당 파일을 지우고 다시 실행")
        rows += found
    pd.DataFrame(rows).to_parquet(ROOT / "data" / f"filings_{kind}.parquet", index=False)


def download_financial(corp: str, year: int, q: int) -> bytes:
    rec = {"fs": None, "rcept_no": None, "rows": []}
    for fs in ("CFS", "OFS"):  # 연결 우선, 없으면 별도
        data = call("fnlttSinglAcntAll.json", corp_code=corp, bsns_year=year, reprt_code=QUARTER[q], fs_div=fs)
        if data["status"] == "000":
            rows = [{k: v for k, v in r.items() if k in ("sj_div", "account_id", "account_nm") or k.endswith("amount")}
                    for r in data["list"]
                    if r["sj_div"] != "SCE" and (KEEP.search(r["account_nm"])
                                                 or r["account_id"].split("_", 1)[-1] in KEEP_ID
                                                 or re.sub(r"\s", "", r["account_nm"]) in KEEP_NAME)]
            rec = {"fs": fs, "rcept_no": data["list"][0]["rcept_no"], "rows": rows}
            break
    return json.dumps(rec, ensure_ascii=False).encode()


def collect_financials(codes) -> None:
    jobs = [(code, corp, y, q) for code, corp in with_corp(codes) for y, q in REPORTS]
    for code, corp, y, q in progress(jobs, "재무제표"):
        cached(raw() / "fin" / f"{code}_{y}_{q}.json", partial(download_financial, corp, y, q))


def term(label: str) -> int | None:
    """'제51기(전기)' -> 51"""
    found = re.search(r"제\s*(\d+)|(\d+)\s*기", label)
    return int(found[1] or found[2]) if found else None


def opinion_years(labels: dict[tuple, list[str]]) -> dict[tuple, list[int | None]]:
    """한 회사의 {(요청 사업연도, 접수번호): ['제51기\\n(전기)', ...]}를 의견이 속한 사업연도로 바꾼다. 모르면 None.

    당기·전기를 잘못 적은 보고서가 많아 기수를 먼저 쓰고, 기수와 연도의 차이는 회사 전체에서 가장 흔한 값을 쓴다.
    """
    def back(label):
        return 2 if "전전" in label else 1 if "전" in label else 0 if "당" in label else None

    shifts = []  # 보고서별 (사업연도 - 기수)
    for (year, *_), texts in labels.items():
        top = max((x for x in texts if term(x) is not None), key=term, default=None)
        if top is not None and back(top) is not None:
            shifts.append(year - back(top) - term(top))
    common = max(shifts, key=shifts.count, default=None)

    result = {}
    for key, texts in labels.items():
        year = key[0]
        terms = [term(x) for x in texts if term(x) is not None]
        shift = year - max(terms) if common is None and terms else common
        result[key] = []
        for label in texts:
            by_term = term(label) + shift if term(label) is not None else None
            by_word = year - back(label) if back(label) is not None else None
            stated = set(re.findall(r"20\d\d", label))
            # 같은 기수에 당기와 전기가 함께 있으면 기수가 오타다
            clash = len({back(x) for x in texts if term(x) == term(label)}) > 1
            if by_term is not None and year - 3 <= by_term <= year and not (clash and by_word is not None):
                result[key].append(by_term)
            elif len(stated) == 1:
                result[key].append(int(stated.pop()))
            else:
                result[key].append(by_word)
    return result


def opinion_kind(text) -> str | None:
    """감사의견 문구를 OPINIONS 가운데 하나로 바꾼다. 여러 의견이 있으면 나쁜 쪽, 확실하지 않으면 None."""
    text = re.sub(r"\s", "", text) if isinstance(text, str) else ""  # parquet의 빈 값은 nan이다
    if "내부회계" in text:  # 재무제표에 대한 의견이 아니다
        return None
    if re.search("의견거절|의견을표명하지|의견표명을거절", text):
        return "의견거절"
    if re.search("부적정|공정하게표시하고있지않", text):
        return "부적정"
    if re.search("(?<!비)한정|제외하고는.*공정하게", text):
        return "한정"
    return "적정" if UNQUALIFIED.fullmatch(text) else None


def audit_table(rcept_no: str) -> list[tuple[str, str]]:
    """사업보고서 감사의견 표의 (사업연도, 감사의견). 별도와 연결 표가 나뉘어 있으면 모두 담는다."""
    def clean(cell):
        return re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]*>|&cr;", " ", cell))).strip()

    rows = []
    for table in re.split(r"(?i)<TABLE\b", document_parts(rcept_no).get(f"{rcept_no}.xml", ""))[1:]:
        table = re.split(r"(?i)</TABLE>", table)[0]
        if not re.search("강조|특기", table):
            continue
        found = []
        columns, spans = None, {}  # spans: 열 -> (남은 행 수, 값)
        for tr in re.split(r"(?i)<TR\b", table)[1:]:
            cells = [(m[1], clean(m[2])) for m in re.finditer(r"(?is)<T[DHEU]\b([^>]*)>(.*?)</T[DHEU]>", tr)]
            row = []
            while cells or len(row) in spans:
                if len(row) in spans:
                    left, value = spans.pop(len(row))
                    if left > 1:
                        spans[len(row)] = left - 1, value
                    row.append(value)
                    continue
                attributes, value = cells.pop(0)
                size = {k.upper(): int(n) for k, n in re.findall(r"""(?i)\b(ROWSPAN|COLSPAN)=["']?(\d+)""", attributes)}
                for _ in range(size.get("COLSPAN", 1)):
                    if size.get("ROWSPAN", 1) > 1:
                        spans[len(row)] = size["ROWSPAN"] - 1, value
                    row.append(value)
            names = [x.replace(" ", "") for x in row]
            if columns is None:
                year = next((i for i, x in enumerate(names) if x == "사업연도"), None)
                view = next((i for i, x in enumerate(names) if "감사의견" in x), None)
                # 내부회계관리제도 의견 표에는 강조사항(옛 서식은 특기사항) 열이 없다
                if year is not None and view is not None and any("강조사항" in x or "특기사항" in x for x in names):
                    columns = year, view
            elif len(row) > max(columns):
                found.append((row[columns[0]], row[columns[1]]))
        # 뒤에 종속회사의 의견 표가 오기도 한다. 첫 표와 겹치는 기수가 없으면 다른 회사다
        if not rows or {term(x) for x, _ in rows} & {term(x) for x, _ in found}:
            rows += found
    return rows


def read_opinion(year: int, rcept_no: str, labels: dict[tuple, list[str]]) -> str | None:
    """사업보고서 원문의 당기 감사의견. labels는 같은 회사의 다른 응답이고 기수를 맞추는 데 쓴다."""
    try:
        rows = audit_table(rcept_no)
    except NoDocument:
        return None
    key = (year, rcept_no, "document")
    years = opinion_years({**labels, key: [label for label, _ in rows]})[key]
    texts = [text for y, (_, text) in zip(years, rows) if y == year and re.sub(r"\s", "", text) not in ("", "-", "해당사항없음")]
    kinds = {opinion_kind(text) for text in texts}
    return max(kinds, key=OPINIONS.index) if kinds and None not in kinds else None


def first_annual_reports() -> dict[tuple[str, int], str]:
    """(종목, 사업연도)별로 가장 먼저 접수된 사업보고서. 제출기한연장신고서는 사업보고서가 아니다."""
    df = pd.read_parquet(ROOT / "data" / "filings_A.parquet", columns=["stock_code", "report_nm", "rcept_no"])
    df["year"] = df.report_nm.str.extract(r"^(?:\[[^\]]*\])?사업보고서 \((\d{4})\.\d\d\)")[0]
    df = df.dropna(subset="year").sort_values("rcept_no").drop_duplicates(["stock_code", "year"])
    return {(code, int(year)): no for code, year, no in zip(df.stock_code, df.year, df.rcept_no)}


def audit_responses(code: str, corp: str) -> dict[tuple, list[dict]]:
    """(요청 사업연도, 접수번호) -> 응답 줄. 결산월을 바꾼 회사는 한 응답에 두 보고서가 온다."""
    found = {}
    for year in AUDIT_YEARS:
        data = cached_call(f"audit/{code}_{year}.json", "accnutAdtorNmNdAdtOpinion.json",
                           corp_code=corp, bsns_year=year, reprt_code="11011")
        for r in data.get("list", []):
            found.setdefault((year, r["rcept_no"]), []).append(r)
    return found


def has_consolidated(code: str, year: int) -> bool:
    return json.loads((raw() / "fin" / f"{code}_{year}_4.json").read_text(encoding="utf-8"))["fs"] == "CFS"


def collect_audit(codes) -> None:
    """API는 마지막 정정본만 주므로, 최초 사업보고서의 의견이 아니면 그 원문에서 읽은 줄을 더한다."""
    first = first_annual_reports()
    rows, unread = [], []
    for code, corp in progress(with_corp(codes), "감사의견"):
        found = audit_responses(code, corp)
        labels = {key: [r.get("bsns_year") or "" for r in group] for key, group in found.items()}
        years = opinion_years(labels)
        api = [(code, year, r.get("adt_opinion"), r["rcept_no"], "api")
               for key, group in found.items() for year, r in zip(years[key], group)]
        rows += api
        for year in AUDIT_YEARS:
            no = first.get((code, year))
            if no is None:
                continue
            kinds = [opinion_kind(text) for _, y, text, n, _ in api if (y, n) == (year, no)]
            # 별도만 있는 회사는 연결 칸이 비는 것이 정상이다
            if any(kinds) and (all(kinds) or not has_consolidated(code, year)):
                continue
            opinion = read_opinion(year, no, labels)
            if opinion:
                rows.append((code, year, opinion, no, "document"))
            else:
                unread.append(f"{code} {year} {no}")
    df = pd.DataFrame(rows, columns=["code", "year", "opinion", "rcept_no", "source"])
    unknown = df[df.year.isna()]
    print(f"연도를 알 수 없는 감사의견 {len(unknown)}줄, 그중 의견이 적힌 것 {unknown.opinion.notna().sum()}줄")
    df = df.dropna(subset="year").astype({"year": int}).drop_duplicates()
    df.to_parquet(ROOT / "data" / "audit.parquet", index=False)
    (ROOT / "data" / "audit_unread.txt").write_text("".join(f"{x}\n" for x in unread), encoding="utf-8")
    print(f"원문에서 읽은 의견 {(df.source == 'document').sum()}건, 읽지 못함 {len(unread)}건")


def collect_company(codes) -> None:
    rows = []
    for code, corp in progress(with_corp(codes), "회사 개황"):
        data = cached_call(f"company/{code}.json", "company.json", corp_code=corp)
        if "acc_mt" not in data:
            raise RuntimeError(f"{code}: 회사 개황 자료 없음(상태 {data['status']})")
        rows.append((code, corp, data["acc_mt"]))
    pd.DataFrame(rows, columns=["code", "corp_code", "acc_mt"]).to_parquet(ROOT / "data" / "company.parquet", index=False)


def document_parts(rcept_no: str) -> dict[str, str]:
    """파일 이름 -> 태그가 남은 원문."""
    body = cached(raw() / "doc" / f"{rcept_no}.zip", lambda: call("document.xml", rcept_no=rcept_no))
    parts = {}
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        for name in sorted(z.namelist()):
            data = z.read(name)
            try:
                parts[name] = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                parts[name] = data.decode("cp949", errors="replace")
    return parts


def document(rcept_no: str) -> str:
    """공시 원문의 글자만. 첨부된 감사보고서도 이어 붙인다."""
    texts = []
    for text in document_parts(rcept_no).values():
        text = re.sub(r"(?is)<(style|script)\b.*?</\1>|<!.*?>|<\?.*?>", "", text)
        text = re.sub(r"(?i)</?(span|a|b|i|u|font)\b[^>]*>", "", text)
        text = re.sub(r"(?i)</?(td|th|te|tu)\b[^>]*>", " ", text)
        text = re.sub(r"</?[A-Za-z][^>]*>", "\n", text)  # 본문의 '<주1>' 같은 표기는 남긴다
        text = html.unescape(text).replace("&cr;", "\n")
        lines = (re.sub(r"\s+", " ", line).strip() for line in text.split("\n"))
        texts.append("\n".join(line for line in lines if line))
    return "\n".join(texts)


def collect() -> None:
    codes = target_codes()
    known = {code for code, _ in with_corp(codes)}
    print(f"대상 {len(codes)}종목, 고유번호 없음 {[c for c in codes if c not in known]}", flush=True)
    collect_company(codes)
    collect_filings("A", "20200701", "20261224")
    collect_filings("I", "20211001", "20261224")
    collect_financials(codes)
    collect_audit(codes)


def main() -> None:
    try:
        collect()
    except DailyLimit as error:
        print(f"{error}. 내일 다시 실행하면 이어받습니다", flush=True)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
