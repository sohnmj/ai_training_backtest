import io
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from bt import xbrl
from bt.collect_dart import NoDocument
from bt.finance import ACCOUNTS, INTEREST, figures, fill

AXIS = "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"
HEAD = ('<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:link="http://www.xbrl.org/2003/linkbase"'
        ' xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:ifrs-full="http://xbrl.ifrs.org/taxonomy/2023/ifrs-full"'
        ' xmlns:dart="http://dart.fss.or.kr/taxonomy/2023/ifrs/dart" xmlns:entity1="http://dart.fss.or.kr/taxonomy/2023/entity1">')
SPANS = {"end": "2023-06-30", "last_end": "2022-12-31", "sum": "2023-01-01 2023-06-30", "last_sum": "2022-01-01 2022-06-30",
         "quarter": "2023-04-01 2023-06-30", "last_quarter": "2022-04-01 2022-06-30"}
LABEL = "http://www.xbrl.org/2003/role/label"


def context(name, span, *members):
    days = span.split()
    period = f"<instant>{days[0]}</instant>" if len(days) == 1 else f"<startDate>{days[0]}</startDate><endDate>{days[1]}</endDate>"
    dims = "".join(f'<xbrldi:explicitMember dimension="{axis}">{member}</xbrldi:explicitMember>' for axis, member in members)
    return f'<context id="{name}"><entity><identifier/><segment>{dims}</segment></entity><period>{period}</period></context>'


CONTEXTS = "".join(context(f"{fs}_{key}", span, (AXIS, f"ifrs-full:{member}")) for key, span in SPANS.items()
                   for fs, member in (("C", "ConsolidatedMember"), ("S", "SeparateMember")))
CONTEXTS += context("C_segment", SPANS["sum"], (AXIS, "ifrs-full:ConsolidatedMember"), ("ifrs-full:SegmentsAxis", "entity1:AMember"))
UNITS = '<unit id="KRW"><measure>iso4217:KRW</measure></unit><unit id="USD"><measure>iso4217:USD</measure></unit>'


def fact(concept, ctx, value, unit="KRW"):
    return f'<{concept} contextRef="{ctx}" unitRef="{unit}" decimals="-3">{value}</{concept}>'


def flow(concept, *values, fs="C"):
    return "".join(fact(concept, f"{fs}_{key}", v) for key, v in zip(("sum", "last_sum", "quarter", "last_quarter"), values))


def stock(concept, *values, fs="C"):
    return "".join(fact(concept, f"{fs}_{key}", v) for key, v in zip(("end", "last_end"), values))


def statement(code, *concepts):
    """concepts는 'ifrs-full_Revenue'나 (이름, preferredLabel)."""
    out = ""
    for concept in concepts:
        out += (f'<link:loc xlink:href="a.xsd#{concept}" xlink:label="L_{concept}"/>'
                f'<link:presentationArc xlink:from="root" xlink:to="L_{concept}" use="optional"/>')
    return f'<link:presentationLink xlink:role="http://dart.fss.or.kr/role/ifrs/dart_2023_role-D{code}">{out}</link:presentationLink>'


def names(labels):
    return "".join(f'<link:loc xlink:href="a.xsd#{c}" xlink:label="L_{c}"/><link:label xlink:label="T_{c}" xlink:role="{LABEL}">{text}</link:label>'
                   f'<link:labelArc xlink:from="L_{c}" xlink:to="T_{c}"/>' for c, text in labels.items())


BASE = (stock("ifrs-full:Assets", 200, 190) + stock("ifrs-full:Liabilities", 50, 45) + stock("ifrs-full:Equity", 150, 145)
        + flow("ifrs-full:Revenue", 100, 90, 60, 50) + flow("ifrs-full:ProfitLoss", -8, 7, -5, 4)
        + flow("ifrs-full:InterestPaidClassifiedAsOperatingActivities", 3, 2))
STATEMENTS = (statement("210000", "ifrs-full_Assets", "ifrs-full_Liabilities", "ifrs-full_Equity")
              + statement("431410", "ifrs-full_Revenue", "ifrs-full_ProfitLoss")
              + statement("520000", "ifrs-full_InterestPaidClassifiedAsOperatingActivities"))
LABELS = {"ifrs-full_Assets": "자산총계", "ifrs-full_Revenue": "매출액", "ifrs-full_ProfitLoss": "반기순이익",
          "ifrs-full_InterestPaidClassifiedAsOperatingActivities": "이자의 지급"}


def package(facts=BASE, statements=STATEMENTS, labels=LABELS, old=False):
    files = ({"1_2012.xbrl": "x", "1_entry_point_2012.xsd": "", "ifrs/pre_ifrs_for_1.xml": "p", "labels/lab_1-ko_2012.xml": "l", "labels/lab_1-en_2012.xml": "e"}
             if old else {"entity1.xbrl": "x", "entity1.xsd": "", "entity1_pre.xml": "p", "entity1_lab-ko.xml": "l", "entity1_lab-en.xml": "e"})
    bodies = {"x": HEAD + CONTEXTS + UNITS + facts + "</xbrl>", "p": HEAD + statements + "</xbrl>",
              "l": HEAD + f"<link:labelLink>{names(labels)}</link:labelLink></xbrl>", "e": HEAD + "</xbrl>", "": ""}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, body in files.items():
            z.writestr(name, bodies[body])
    return out.getvalue()


def line(rec, account):
    found = [r for r in rec["rows"] if r["account_id"] == account]
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize("old", [False, True])
def test_columns(old):
    # 옛 형식에는 표준 계정의 위치가 없고 회사가 고친 계정만 있다
    rec = xbrl.parse(package(old=old, statements=statement("431410") if old else STATEMENTS), 2023, 2)
    assert rec["fs"] == "CFS"
    assert line(rec, "ifrs-full_Assets") == {"sj_div": "BS", "account_id": "ifrs-full_Assets", "account_nm": "자산총계",
                                             "thstrm_amount": "200", "frmtrm_amount": "190"}
    assert line(rec, "ifrs-full_ProfitLoss") == {
        "sj_div": "CIS", "account_id": "ifrs-full_ProfitLoss", "account_nm": "반기순이익",
        "thstrm_amount": "-5", "thstrm_add_amount": "-8", "frmtrm_q_amount": "4", "frmtrm_add_amount": "7"}
    paid = line(rec, "ifrs-full_InterestPaidClassifiedAsOperatingActivities")
    assert (paid["sj_div"], paid["thstrm_amount"], paid["frmtrm_amount"]) == ("CF", "3", "2")


def test_segment_values_are_ignored():
    rec = xbrl.parse(package(BASE + fact("ifrs-full:Revenue", "C_segment", 77)), 2023, 2)
    assert line(rec, "ifrs-full_Revenue")["thstrm_add_amount"] == "100"


def test_consolidated_first_then_separate():
    separate = BASE.replace('"C_', '"S_')
    both = xbrl.parse(package(BASE + separate.replace(">100<", ">70<")), 2023, 2)
    assert both["fs"] == "CFS" and line(both, "ifrs-full_Revenue")["thstrm_add_amount"] == "100"
    only = xbrl.parse(package(separate, STATEMENTS.replace('0">', '5">')), 2023, 2)
    assert only["fs"] == "OFS" and line(only, "ifrs-full_Revenue")["thstrm_add_amount"] == "100"


def test_notes_are_not_statements():
    # 새 형식에는 주석 숫자도 같은 기간으로 들어 있다. 재무제표에 놓인 계정만 읽는다
    rec = xbrl.parse(package(BASE + flow("ifrs-full:InterestExpense", 5, 4)), 2023, 2)
    assert not [r for r in rec["rows"] if r["account_id"] == "ifrs-full_InterestExpense"]


def test_company_account_uses_label():
    rec = xbrl.parse(package(BASE + flow("entity1:udf_IS_1", 6, 5), STATEMENTS + statement("431410", "entity1_udf_IS_1"),
                             LABELS | {"entity1_udf_IS_1": "이자비용"}, old=True), 2023, 2)
    r = line(rec, "-표준계정코드 미사용-")
    assert (r["sj_div"], r["account_nm"], r["thstrm_add_amount"]) == ("CIS", "이자비용", "6")


def test_default_label_missing_in_old_format():
    rec = xbrl.parse(package(BASE + flow("dart:InterestExpenseFinanceExpense", 6, 5), old=True), 2023, 2)
    assert line(rec, "dart_InterestExpenseFinanceExpense")["account_nm"] == "이자비용"


def test_unreadable():
    assert xbrl.parse(b"not a zip", 2023, 2) is None
    assert xbrl.parse(package(), 2023, 3) is None  # 요청한 기간의 숫자가 없다
    assert xbrl.parse(package(BASE + fact("ifrs-full:Revenue", "C_sum", 999)), 2023, 2) is None  # 같은 칸에 다른 값
    assert xbrl.parse(package(BASE.replace('unitRef="KRW"', 'unitRef="USD"', 1)), 2023, 2) is None  # 통화가 섞임
    # 이름으로 찾은 이자비용이 둘이고 값이 다르면 어느 쪽인지 알 수 없다
    two = {"entity1_udf_IS_1": "이자비용", "entity1_udf_IS_2": "이자비용"}
    facts = BASE + flow("entity1:udf_IS_1", 6, 5) + flow("entity1:udf_IS_2", 7, 5)
    assert xbrl.parse(package(facts, STATEMENTS + statement("431410", *two), LABELS | two), 2023, 2) is None


def test_same_value_twice_is_fine():
    assert xbrl.parse(package(BASE + fact("ifrs-full:Revenue", "C_sum", "100.0")), 2023, 2)["fs"] == "CFS"


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(xbrl, "ROOT", tmp_path)
    monkeypatch.setattr("bt.collect_dart.ROOT", tmp_path)
    monkeypatch.setattr(xbrl, "target_codes", lambda: ["000001"])
    monkeypatch.setattr(xbrl.time, "sleep", lambda _: None)
    (tmp_path / "data/raw/dart/fin").mkdir(parents=True)

    def prepare(api_no, *filings, api=None):
        pd.DataFrame([("000001", name, no, no[:8]) for name, no in filings],
                     columns=["stock_code", "report_nm", "rcept_no", "rcept_dt"]).to_parquet(tmp_path / "data/filings_A.parquet")
        rec = xbrl.parse(package(), 2023, 2) | {"rcept_no": api_no} | (api or {})
        (tmp_path / "data/raw/dart/fin/000001_2023_2.json").write_text(json.dumps(rec), encoding="utf-8")

    prepare.saved = lambda: {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "data/raw/dart/fin_original").glob("*")}
    return prepare


FIRST, FIXED = ("반기보고서 (2023.06)", "20230814000001"), ("[기재정정]반기보고서 (2023.06)", "20230901000002")


def test_collect_corrected_only(workspace, monkeypatch):
    calls = []
    monkeypatch.setattr(xbrl, "call", lambda path, **params: calls.append((path, params)) or package())
    workspace(FIRST[1], FIRST)
    xbrl.collect_originals()
    assert calls == [] and workspace.saved() == {}
    workspace(FIXED[1], FIRST, FIXED)
    xbrl.collect_originals()
    xbrl.collect_originals()  # 받은 것은 다시 부르지 않는다
    assert calls == [("fnlttXbrl.xml", {"rcept_no": FIRST[1], "reprt_code": "11012"})]
    saved = workspace.saved()["000001_2023_2.json"]
    assert saved["rcept_no"] == FIRST[1] and line(saved, "ifrs-full_Revenue")["thstrm_add_amount"] == "100"


def test_collect_when_api_keeps_first_receipt_after_correction(workspace, monkeypatch):
    monkeypatch.setattr(xbrl, "call", lambda path, **params: package())
    workspace(FIRST[1], FIRST, FIXED)
    xbrl.collect_originals()
    assert list(workspace.saved()) == ["000001_2023_2.json"]


def test_collect_unreadable(workspace, monkeypatch):
    def none(path, **params):
        raise NoDocument("원문 없음")
    monkeypatch.setattr(xbrl, "call", none)
    workspace(FIXED[1], FIRST, FIXED)
    xbrl.collect_originals()
    assert workspace.saved()["000001_2023_2.json"] == {"fs": None, "rcept_no": FIRST[1], "rows": []}


def test_collect_suspicious_original(workspace, monkeypatch):
    # 정정본에 있는 계정이 원본에서 안 읽히거나 자산 규모가 10배 넘게 다르면 믿지 않는다
    monkeypatch.setattr(xbrl, "call", lambda path, **params: package(BASE.replace(">200<", ">2100<")))
    workspace(FIXED[1], FIRST, FIXED)
    xbrl.collect_originals()
    assert workspace.saved()["000001_2023_2.json"]["fs"] is None


def blank(no, **changes):
    """매출만 있고 순이익과 자산이 빈 API 응답"""
    rec = xbrl.parse(package(), 2023, 2)
    for r in rec["rows"]:
        if r["account_id"] in ("ifrs-full_Assets", "ifrs-full_ProfitLoss"):
            r |= {k: "" for k in r if k.endswith("amount")}
        r |= changes.get(r["account_id"].split("_")[-1], {})
    return rec | {"rcept_no": no}


def filled(tmp_path):
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "data/raw/dart/fin_filled").glob("*")}


def test_fill_blanks_from_same_receipt(workspace, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(xbrl, "call", lambda path, **params: calls.append(params) or package())
    workspace(FIXED[1], FIRST, FIXED, api=blank(FIXED[1]))
    xbrl.collect_blanks()
    xbrl.collect_blanks()
    assert calls == [{"rcept_no": FIXED[1], "reprt_code": "11012"}]
    saved = filled(tmp_path)["000001_2023_2.json"]
    assert saved["rcept_no"] == FIXED[1]
    # 비어 있던 계정만 담는다
    assert sorted(r["account_id"] for r in saved["rows"]) == ["ifrs-full_Assets", "ifrs-full_ProfitLoss"]


def test_no_fill_when_complete_or_different(workspace, monkeypatch, tmp_path):
    monkeypatch.setattr(xbrl, "call", lambda path, **params: package())
    # 다른 값이 서로 다르면 원본을 믿지 않는다
    workspace(FIRST[1], FIRST, api=blank(FIRST[1], Revenue={"thstrm_add_amount": "101"}))
    xbrl.collect_blanks()
    assert filled(tmp_path)["000001_2023_2.json"]["fs"] is None


OWNER = "ifrs-full_ProfitLossAttributableToOwnersOfParent"
PAID = "ifrs-full_InterestPaidClassifiedAsOperatingActivities"


def test_fill_prior_year_of_owner_profit_and_interest(workspace, monkeypatch, tmp_path):
    # 000210 2024년 2분기: API는 당기만 주고 원본에는 전년 값도 있다
    def original(facts=BASE):
        return package(facts + flow(OWNER.replace("_", ":"), -9, 6, -5, 4), STATEMENTS + statement("431420", OWNER), LABELS | {OWNER: "지배기업 소유주지분"})

    def api():
        rec = xbrl.parse(original(), 2023, 2) | {"rcept_no": FIRST[1]}
        for r in rec["rows"]:
            if r["account_id"] in (OWNER, PAID):
                r |= {k: "" for k in r if k.startswith("frmtrm")}
        return rec

    path = tmp_path / "data/raw/dart/fin_filled/000001_2023_2.json"
    monkeypatch.setattr(xbrl, "call", lambda path, **params: original())
    workspace(FIRST[1], FIRST, api=api())
    xbrl.collect_blanks()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert {r["account_id"] for r in saved["rows"]} == {OWNER, PAID}
    v = figures(fill(api(), saved), 2)
    assert v["owner_ni"] == (-9, 6) and v["int_paid"] == (3, 2) and v["ni"] == (-8, 7)

    # 원본에도 없으면 빈 채로 둔다
    path.unlink()
    (tmp_path / f"data/raw/dart/xbrl/{FIRST[1]}.zip").unlink()
    blank = BASE.replace(fact("ifrs-full:InterestPaidClassifiedAsOperatingActivities", "C_last_sum", 2), "")
    monkeypatch.setattr(xbrl, "call", lambda path, **params: package(blank))
    xbrl.collect_blanks()
    assert json.loads(path.read_text(encoding="utf-8")) == {"fs": None, "rcept_no": FIRST[1], "rows": []}


def test_owner_account_absent_is_not_blank():
    # 지배 몫을 따로 적지 않는 회사가 많다. 한쪽만 비었을 때만 원본을 찾는다
    values = {k: (1.0, 1.0) for k in (*ACCOUNTS, *INTEREST)}
    assert xbrl.lacking(values) == []
    assert xbrl.lacking(values | {"owner_ni": (np.nan, np.nan)}) == []
    assert xbrl.lacking(values | {"owner_ni": (1.0, np.nan)}) == ["owner_ni"]
    # 이자는 두 계정 가운데 하나만 온전하면 된다
    assert xbrl.lacking(values | {"int_expense": (1.0, np.nan)}) == []
    assert xbrl.lacking(values | {"int_expense": (np.nan, np.nan), "int_paid": (1.0, np.nan)}) == ["int_paid"]


def test_wrong_line_is_read_the_same_way_from_xbrl():
    # 원본의 영업이익 계정이 영업수익 줄에 붙어 있어도 이름으로 영업이익을 읽는다
    op, own = "dart_OperatingIncomeLoss", "entity1_OperatingProfit"
    facts = BASE + flow(op.replace("_", ":"), 100, 90, 60, 50) + flow(own.replace("_", ":"), 12, 11, 6, 5)
    rec = xbrl.parse(package(facts, STATEMENTS + statement("431420", op, own), LABELS | {op: "영업수익", own: "영업이익"}), 2023, 2)
    assert figures(rec, 2)["op"] == (12, 11)


def test_split_owner_lines_do_not_spoil_the_original():
    # 101530: 이름으로 찾은 지배 몫이 여럿이어도 나머지 계정은 쓴다
    ids = {OWNER: "계속영업", "entity1_A": "지배기업소유주지분", "entity1_B": "지배기업소유주지분"}
    facts = BASE + "".join(flow(k.replace("_", ":"), v, v, v, v) for k, v in zip(ids, (9, 8, 1)))
    v = figures(xbrl.parse(package(facts, STATEMENTS + statement("431420", *ids), LABELS | ids), 2023, 2), 2)
    assert v["ni"] == (-8, 7) and np.isnan(v["owner_ni"][0]) and not v["whole"]


def test_owner_pair_is_read_the_same_way_from_xbrl():
    # 009150: 계정이 붙은 줄은 합계와 어긋나고 이름으로 찾은 한 쌍만 맞는다
    minority = "ifrs-full_ProfitLossAttributableToNoncontrollingInterests"
    lines = {OWNER: ("지배기업소유주지분", 1055), minority: ("비지배지분", 22), "entity1_A": ("지배기업소유주지분", 892), "entity1_B": ("비지배지분", 23),
             "ifrs-full_ProfitLoss": ("반기순이익", 915)}
    big = lambda v: v * 10 ** 9
    facts = BASE.replace(flow("ifrs-full:ProfitLoss", -8, 7, -5, 4), "") + "".join(flow(k.replace("_", ":"), *[big(v)] * 4) for k, (_, v) in lines.items())
    rec = xbrl.parse(package(facts, STATEMENTS + statement("431420", *lines), LABELS | {k: name for k, (name, _) in lines.items()}), 2023, 2)
    assert figures(rec, 2)["net"] == (big(892), big(892))
