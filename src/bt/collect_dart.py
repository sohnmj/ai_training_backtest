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


class DailyLimit(Exception):
    """하루 호출 한도 초과(상태 020)."""


class NoDocument(Exception):
    """접수번호에 해당하는 원문이 없음."""


def api_key() -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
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


def opinion_years(labels: dict[int, list[str]]) -> dict[int, list[int | None]]:
    """한 회사의 {요청 사업연도: ['제51기\\n(전기)', ...]}를 의견이 속한 사업연도로 바꾼다. 모르면 None.

    당기·전기를 잘못 적은 응답이 많아 기수를 먼저 쓴다.
    """
    def term(label):
        found = re.search(r"제\s*(\d+)", label)
        return int(found[1]) if found else None

    def back(label):
        return 2 if "전전" in label else 1 if "전" in label else 0 if "당" in label else None

    base = {}  # 요청 연도별 (사업연도 - 기수)
    for year, texts in labels.items():
        top = max((x for x in texts if term(x) is not None), key=term, default=None)
        if top is not None and back(top) is not None:
            base[year] = year - back(top) - term(top)
    common = max(base.values(), key=list(base.values()).count, default=None)

    result = {}
    for year, texts in labels.items():
        terms = [term(x) for x in texts if term(x) is not None]
        shift = base.get(year, common)
        if shift is None and terms:
            shift = year - max(terms)
        result[year] = []
        for label in texts:
            by_term = term(label) + shift if term(label) is not None else None
            stated = set(re.findall(r"20\d\d", label))
            if by_term is not None and year - 2 <= by_term <= year:
                result[year].append(by_term)
            elif len(stated) == 1:
                result[year].append(int(stated.pop()))
            else:
                result[year].append(year - back(label) if back(label) is not None else None)
    return result


def collect_audit(codes) -> None:
    jobs = with_corp(codes)
    rows = []
    for code, corp in progress(jobs, "감사의견"):
        found = {year: cached_call(f"audit/{code}_{year}.json", "accnutAdtorNmNdAdtOpinion.json",
                                   corp_code=corp, bsns_year=year, reprt_code="11011").get("list", [])
                 for year in AUDIT_YEARS}
        years = opinion_years({y: [r.get("bsns_year") or "" for r in found[y]] for y in found})
        rows += [(code, year, r.get("adt_opinion"), r["rcept_no"])
                 for y in found for year, r in zip(years[y], found[y])]
    df = pd.DataFrame(rows, columns=["code", "year", "opinion", "rcept_no"])
    unknown = df[df.year.isna()]
    print(f"연도를 알 수 없는 감사의견 {len(unknown)}줄, 그중 의견이 적힌 것 {unknown.opinion.notna().sum()}줄")
    df = df.dropna(subset="year").astype({"year": int}).drop_duplicates()
    df.to_parquet(ROOT / "data" / "audit.parquet", index=False)


def collect_company(codes) -> None:
    rows = [(code, corp, cached_call(f"company/{code}.json", "company.json", corp_code=corp)["acc_mt"])
            for code, corp in progress(with_corp(codes), "회사 개황")]
    pd.DataFrame(rows, columns=["code", "corp_code", "acc_mt"]).to_parquet(ROOT / "data" / "company.parquet", index=False)


def document(rcept_no: str) -> str:
    """공시 원문의 글자만. 첨부된 감사보고서도 이어 붙인다."""
    body = cached(raw() / "doc" / f"{rcept_no}.zip", lambda: call("document.xml", rcept_no=rcept_no))
    texts = []
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        for name in sorted(z.namelist()):
            data = z.read(name)
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp949", errors="replace")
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
