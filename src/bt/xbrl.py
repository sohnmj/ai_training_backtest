"""정정되기 전 최초 보고서의 재무제표를 XBRL 원본에서 읽기: python -m bt.xbrl

DART 재무제표 API는 정정된 값만 준다. 하루 호출 한도에 걸리면 종료 코드 2로 끝나고, 다시 실행하면 이어받는다.
"""
import io
import json
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from bt.collect_dart import KEEP, KEEP_ID, KEEP_NAME, QUARTER, REPORTS, DailyLimit, NoDocument, call, progress, raw, target_codes
from bt.config import ROOT
from bt.fetch import cached
from bt.finance import ACCOUNTS, INTEREST, figures, first_filings, matches, report_title

XLINK = "{http://www.w3.org/1999/xlink}"
STATEMENT = {"2": "BS", "3": "IS", "4": "CIS", "5": "CF"}  # 역할 번호 D210000, D431410 등의 첫 자리
MEMBER = {"ConsolidatedMember": "CFS", "SeparateMember": "OFS"}
# 옛 형식은 회사가 고치지 않은 이름을 담지 않는다. 이름으로 찾는 계정 가운데 고치지 않고도 이름이 맞는 것
DEFAULT_NAME = {"InterestExpenseFinanceExpense": "이자비용"}


class Unreadable(Exception):
    """값을 확신할 수 없음."""


def tag(element):
    return element.tag.split("}")[-1]


def member(archive, pattern):
    found = [name for name in archive.namelist() if re.search(pattern, name)]
    if len(found) != 1:
        raise Unreadable(f"파일 {pattern} {len(found)}개")
    return ET.fromstring(archive.read(found[0]))


def read_facts(instance):
    """{(계정, 연결·별도, 시작일, 끝일): {(값, 통화)}}와 {계정: 표준이면 접두어}. 부문처럼 다른 축이 붙은 값은 버린다."""
    contexts = {}
    for c in instance:
        if tag(c) != "context":
            continue
        dims = {m.get("dimension", "").split(":")[-1]: (m.text or "").strip().split(":")[-1]
                for m in c.iter() if tag(m) in ("explicitMember", "typedMember")}
        days = {tag(m): (m.text or "").strip()[:10] for m in c.iter() if tag(m) in ("startDate", "endDate", "instant")}
        fs = MEMBER.get(dims.pop("ConsolidatedAndSeparateFinancialStatementsAxis", None))
        if fs and not dims:
            contexts[c.get("id")] = fs, days.get("startDate"), days.get("endDate") or days.get("instant")
    units = {u.get("id"): "/".join((m.text or "").split(":")[-1] for m in u.iter() if tag(m) == "measure")
             for u in instance if tag(u) == "unit"}
    facts, prefix = defaultdict(set), {}
    for e in instance:
        if e.get("contextRef") in contexts and e.get("unitRef") and (e.text or "").strip():
            uri, name = e.tag[1:].split("}")
            facts[name, *contexts[e.get("contextRef")]].add((e.text.strip(), units.get(e.get("unitRef"))))
            prefix[name] = "ifrs-full" if uri.endswith("ifrs-full") else "dart" if uri.endswith("/dart") else None
    return facts, prefix


def arcs(link, kind):
    """{표시: 계정}과 쓰는 선의 목록. 옛 형식은 쓰지 않는 표준 선을 prohibited로 적는다."""
    locs = {x.get(XLINK + "label"): x.get(XLINK + "href").split("#")[-1] for x in link if tag(x) == "loc"}
    return locs, [x for x in link if tag(x) == kind and x.get("use") != "prohibited"]


def read_labels(root):
    labels = defaultdict(dict)
    for link in root.iter():
        if tag(link) == "labelLink":
            locs, links = arcs(link, "labelArc")
            texts = defaultdict(dict)
            for x in link:
                if tag(x) == "label":
                    texts[x.get(XLINK + "label")][x.get(XLINK + "role")] = (x.text or "").strip()
            for x in links:
                labels[locs[x.get(XLINK + "from")]] |= texts[x.get(XLINK + "to")]
    return labels


def read_statements(root):
    """{(연결·별도, 재무제표): [(계정, 이름 종류)]}. 재무제표가 있으면 계정이 없어도 열쇠는 남긴다."""
    result = {}
    for link in root.iter():
        role = re.search(r"role-D([2-5])\d{4}([05])$", link.get(XLINK + "role", "")) if tag(link) == "presentationLink" else None
        if role:
            locs, links = arcs(link, "presentationArc")
            lines = result.setdefault(("CFS" if role[2] == "0" else "OFS", STATEMENT[role[1]]), [])
            lines += dict.fromkeys((locs[x.get(XLINK + "to")], x.get("preferredLabel")) for x in links)
    return result


def place(facts, prefix, statements, fs):
    """옛 형식은 표준 계정이 어느 재무제표에 있는지 적지 않는 대신 주석 숫자가 없다. 모든 값을 이름으로 나눈다."""
    placed = {}
    for sheet in STATEMENT.values():
        for account, role in statements.get((fs, sheet), []):
            placed.setdefault(account.split("_", 1)[-1], (sheet, account, role))
    profit = "IS" if (fs, "IS") in statements else "CIS"
    result = defaultdict(list)
    for name in sorted({k[0] for k in facts if k[1] == fs}):
        if name not in placed:
            instant = all(k[2] is None for k in facts if k[:2] == (name, fs))
            cash = re.search("udf_CF|CashFlow|Activities|^Adjustments|InterestPaid|InterestReceived", name)
            placed[name] = "BS" if instant else "CF" if cash else profit, f"{prefix[name]}_{name}", None
        sheet, account, role = placed[name]
        result[fs, sheet].append((account, role))
    return result


def read(archive, year, q):
    facts, prefix = read_facts(member(archive, r"\.xbrl$"))
    labels = read_labels(member(archive, r"(^|/)lab_[^/]*-ko_[^/]*$|_lab-ko\.xml$"))
    statements = read_statements(member(archive, r"(^|/)pre_[^/]*$|_pre\.xml$"))
    fs = next((x for x in ("CFS", "OFS") if any(k[1] == x and k[2] for k in facts)), None)
    if any("entry_point" in name for name in archive.namelist()):
        statements = place(facts, prefix, statements, fs)

    def day(y, month, last=False):
        return str((pd.Timestamp(y, month, 1) + pd.offsets.MonthEnd(0) if last else pd.Timestamp(y, month, 1)).date())

    end, last_end = day(year, q * 3, True), day(year - 1, q * 3, True)
    total, last_total = (day(year, 1), end), (day(year - 1, 1), last_end)
    quarter, last_quarter = (day(year, q * 3 - 2), end), (day(year - 1, q * 3 - 2), last_end)
    stock = {"thstrm_amount": (None, end), "frmtrm_amount": (None, day(year - 1, 12, True))}
    if q == 4:
        profit = cash = {"thstrm_amount": total, "frmtrm_amount": last_total}
    else:
        profit = {"thstrm_amount": quarter, "thstrm_add_amount": total, "frmtrm_q_amount": last_quarter, "frmtrm_add_amount": last_total}
        cash = {"thstrm_amount": total, "frmtrm_q_amount": last_total, "frmtrm_amount": last_total}

    rows, currencies = [], set()
    for sheet in STATEMENT.values():
        columns = {"BS": stock, "CF": cash}.get(sheet, profit)
        for account, role in statements.get((fs, sheet), []):
            name, texts = account.split("_", 1)[-1], labels.get(account, {})
            text = (texts.get(role) or texts.get("http://www.xbrl.org/2003/role/label") or next(iter(texts.values()), "")
                    or DEFAULT_NAME.get(name, ""))
            if text and not (KEEP.search(text) or name in KEEP_ID or re.sub(r"\s", "", text) in KEEP_NAME):
                continue
            found = {column: facts.get((name, fs, *span), set()) for column, span in columns.items()}
            if not any(found.values()):
                continue
            if any(len({float(value) for value, _ in cell}) > 1 for cell in found.values()):
                raise Unreadable(f"{account} 값이 여럿")
            currencies |= {unit for cell in found.values() for _, unit in cell if unit and "shares" not in unit and unit != "pure"}
            rows.append({"sj_div": sheet, "account_id": account if prefix.get(name) else "-표준계정코드 미사용-", "account_nm": text}
                        | {column: min(cell)[0] if cell else "" for column, cell in found.items()})
    if len(currencies) > 1:
        raise Unreadable("통화가 섞임")
    if not {r["sj_div"] for r in rows if r.get("thstrm_add_amount" if q != 4 else "thstrm_amount")} & {"IS", "CIS"}:
        raise Unreadable("요청한 기간의 손익이 없음")
    for name, spec in {**ACCOUNTS, "int_expense": INTEREST["int_expense"]}.items():
        hit = [{k: float(v) for k, v in r.items() if k.endswith("amount") and v} for r in matches(rows, spec)
               if name != "owner_ni" or r["account_id"].endswith("ToOwnersOfParent")]  # 이름으로 찾은 지배 몫이 여럿이면 그 계정만 결측이 된다
        if any(a[k] != b[k] for a in hit for b in hit for k in a.keys() & b.keys()):
            raise Unreadable(f"{name} 줄이 여럿")
    return {"fs": fs, "rcept_no": None, "rows": rows}


def parse(zip_bytes: bytes, year: int, q: int) -> dict | None:
    """API와 같은 형식의 재무제표. 확실하지 않으면 None. 접수번호는 원본에 없어 비워 둔다."""
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            return read(archive, year, q)
    except (Unreadable, zipfile.BadZipFile, ET.ParseError, ValueError, KeyError):
        return None


def doubt(original, api, q):
    """정정본과 견줘 원본을 잘못 읽은 것으로 의심되는 까닭."""
    a, b = figures(original, q), figures(api, q)
    lost = [k for k in a if k != "fs" and np.isnan(a[k][0]) and not np.isnan(b[k][0])]
    if lost and a["fs"] == b["fs"]:
        return "정정본에만 있는 계정"
    x, y = a["assets"][0], b["assets"][0]
    return "자산 규모가 다름" if x and y and not 0.1 <= x / y <= 10 and not np.isnan(x / y) else None


def download(rcept_no, q):
    def get():
        time.sleep(0.2)  # 다른 수집과 겹쳐도 호출이 몰리지 않게 한다
        return call("fnlttXbrl.xml", rcept_no=rcept_no, reprt_code=QUARTER[q])
    return cached(raw() / "xbrl" / f"{rcept_no}.zip", get)


def jobs():
    """API의 값이 정정본이거나, 접수번호는 최초인데 뒤에 정정이 있는 보고서의 (종목, 연도, 분기, 최초 접수번호, API 응답)."""
    _, first, fixed = first_filings(pd.read_parquet(ROOT / "data" / "filings_A.parquet"))
    for code in target_codes():
        for year, q in REPORTS:
            path = raw() / "fin" / f"{code}_{year}_{q}.json"
            key = code, report_title(year, q)
            if key in first and path.exists():
                api = json.loads(path.read_text(encoding="utf-8"))
                if api["fs"] and (api["rcept_no"] != first[key][0] or key in fixed):
                    yield code, year, q, first[key][0], api


def lacking(values):
    """API 응답에서 비어 있는 주요 계정. 전기만 빈 것도 합산에 필요해 넣는다. 자산과 부채를 0으로 적은 응답도 빈 것이다."""
    keys = [k for k in ("sales", "op", "ni", "cfo", "assets", "debt", "equity") if np.isnan(values[k][0])]
    keys += [k for k in ("sales", "op", "ni", "cfo") if np.isnan(values[k][1]) and k not in keys]
    keys += [k for k in ("assets", "debt") if values[k][0] == 0]
    # 지배 몫은 따로 적지 않는 회사가 많아 한쪽만 비었을 때만 넣는다
    keys += ["owner_ni"] if np.isnan(values["owner_ni"][0]) != np.isnan(values["owner_ni"][1]) else []
    if any(not np.isnan(values[k]).any() for k in INTEREST):
        return keys
    return keys + ([k for k in INTEREST if not np.isnan(values[k][0])] or list(INTEREST))


def blank_rows(rec, api, q):
    """API에서 비어 있던 계정의 줄. 둘 다 있는 값이 하나라도 다르면 None."""
    a, b = figures(api, q), figures(rec, q)
    empty = lacking(a)
    if a["fs"] != b["fs"] or any(x != y and not np.isnan(x) and not np.isnan(y) for k in a if k != "fs" and k not in empty for x, y in zip(a[k], b[k])):
        return None
    if any(x != y and x and not np.isnan(x) and not np.isnan(y) for k in empty for x, y in zip(a[k], b[k])):
        return None
    rows = []
    for k in empty:
        if np.isnan(a[k][0]) > np.isnan(b[k][0]) or np.isnan(a[k][1]) > np.isnan(b[k][1]) or a[k][0] == 0 != b[k][0]:
            rows += [r for r in matches(rec["rows"], {**ACCOUNTS, **INTEREST}[k]) if r not in rows]
    return rows


def collect_blanks() -> None:
    """API 응답에서 빈 주요 계정을 같은 접수번호의 원본으로 채운다."""
    files = []
    for code in target_codes():
        for year, q in REPORTS:
            path = raw() / "fin" / f"{code}_{year}_{q}.json"
            api = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"fs": None}
            if api["fs"] and lacking(figures(api, q)):
                files.append((code, year, q, api))
    reasons = Counter()
    for code, year, q, api in progress(files, "빈 계정"):
        path = raw() / "fin_filled" / f"{code}_{year}_{q}.json"
        if path.exists():
            continue
        try:
            rec = parse(download(api["rcept_no"], q), year, q)
            rows = blank_rows(rec, api, q) if rec else None
            reason = "해석 불가" if rec is None else "다른 값이 있음" if rows is None else "채움" if rows else "원본에도 없음"
        except NoDocument:
            rows, reason = None, "원본 없음"
        reasons[reason] += 1
        saved = {"fs": api["fs"] if rows else None, "rcept_no": api["rcept_no"], "rows": rows or []}
        cached(path, lambda: json.dumps(saved, ensure_ascii=False).encode())
    print(dict(reasons))


def collect_originals() -> None:
    reasons = Counter()
    for code, year, q, no, api in progress(list(jobs()), "최초 보고서"):
        path = raw() / "fin_original" / f"{code}_{year}_{q}.json"
        if path.exists():
            continue
        try:
            rec = parse(download(no, q), year, q)
            reason = "해석 불가" if rec is None else doubt(rec, api, q)
        except NoDocument:
            reason = "원본 없음"
        reasons[reason or "읽음"] += 1
        rec = {"fs": None, "rcept_no": no, "rows": []} if reason else rec | {"rcept_no": no}
        cached(path, lambda: json.dumps(rec, ensure_ascii=False).encode())
    print(dict(reasons))


def main() -> None:
    try:
        collect_originals()
        collect_blanks()
    except DailyLimit as error:
        print(f"{error}. 내일 다시 실행하면 이어받습니다", flush=True)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
