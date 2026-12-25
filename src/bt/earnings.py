"""실적 발표 예고로 매수를 쉬는 기간을 판정한다: python -m bt.earnings

신호가 난 종목의 예고와 잠정실적 원문만 받아 data/earnings.parquet에 둔다.
하루 호출 한도에 걸리면 종료 코드 2로 끝난다. 다시 실행하면 이어받는다.
"""
import re
import time

import pandas as pd

from bt.collect_dart import FINANCIAL, MIN_MARCAP, MIN_TURNOVER, DailyLimit, NoDocument, document, progress, raw
from bt.config import ROOT
from bt.panel import load_panel
from bt.signals import signals

BLOCK_DAYS = 3
FIRST_DAY = "2022-01-01"
NOTICE = "결산실적공시예고"
RESULT = r"영업\(잠정\)실적"
OTHER = "자회사|월별|monthly"  # 이 회사의 분기 실적이 아니다
PERIODIC = r"^(?:\[[^\]]*\])?(?:사업|반기|분기)보고서 \((\d{4}\.\d\d)\)"
DATE = r"(\d{4}-\d\d-\d\d)"
# 정정 공시는 앞에 정정 전후 표가 있어, 항목이 차례로 이어지는 본문에서만 읽는다
NOTICE_BODY = re.compile(rf"결산대상기간\n시작일\n.*\n종료일\n{DATE}\n3\. 결산실적 공시예정일\n(.*)")
RESULT_PERIOD = re.compile(rf"당기실적\s*{DATE}\s*~\s*{DATE}")
# 옛 서식은 기간을 열 제목에 적는다: (22년 2분기), ('22.4Q ), (4Q 2022), (2022년), ('22년12월)
RESULT_LABEL = re.compile(
    r"전년동기대비증감율\(%\)\s*\(?\s*'?(?:(?:20)?(?P<year>\d\d)(?:\D{0,3}(?P<quarter>[1-4])\s*(?:Q|분기)|년\s*(?P<month>\d+)월|년\s*\))"
    r"|(?P<quarter2>[1-4])Q\s*'?20(?P<year2>\d\d))")


class EarningsCalendar:
    """notices: code, rcept_no, date(접수일), end(결산 기간 끝), due(예정일). releases: code, date, end.

    읽지 못한 값은 결측이다.
    """

    def __init__(self, days, notices, releases):
        after = pd.bdate_range(days[-1] + pd.Timedelta(days=1), days[-1] + pd.DateOffset(years=1))
        self.days = days.append(after)
        self.notices = dict(tuple(notices.sort_values(["date", "rcept_no"]).groupby("code")))
        self.releases = dict(tuple(releases.groupby("code")))
        self.no_release = releases.iloc[:0]

    def released(self, code, decision) -> pd.DataFrame:
        """decision 전날까지 접수된 발표."""
        found = self.releases.get(code, self.no_release)
        return found[found.date < decision]

    def pending(self, code, decision):
        """decision 전날까지 접수된 마지막 예고. 그 분기를 이미 발표했거나 예고가 없으면 None."""
        notice = newest_notice(self.notices, code, decision)
        if notice is None or (self.released(code, decision).end >= notice.end).any():
            return None
        return notice

    def status(self, code, decision, order) -> str:
        """decision 전날까지 접수된 공시로 order에 매수해도 되는지: ok, blocked, unknown."""
        notice = self.pending(code, decision)
        if notice is None:
            return "ok"
        if pd.isna(notice.due):
            return "unknown"
        left = self.days.searchsorted(notice.due) - self.days.searchsorted(order)
        if left > BLOCK_DAYS:
            return "ok"
        released = self.released(code, decision)
        if order > notice.due and (released.end.isna() & (released.date > notice.end)).any():
            return "unknown"
        return "blocked"


def day_or_nat(text) -> pd.Timestamp:
    return pd.to_datetime(text, format="%Y-%m-%d", errors="coerce")


def read_notice(text, received) -> tuple[pd.Timestamp, pd.Timestamp]:
    """(결산 기간 끝, 예정일). 접수일보다 앞선 예정일은 오타로 보고 비운다."""
    found = NOTICE_BODY.findall(text)
    if not found:
        return pd.NaT, pd.NaT
    end, due = map(day_or_nat, found[-1])
    return end, due if due >= received else pd.NaT


def read_release(text) -> tuple[pd.Timestamp, bool]:
    """(당기 끝, 분기 이상인지). 월간 판매실적도 제목이 같다."""
    if found := RESULT_PERIOD.search(text):
        start, end = map(day_or_nat, found.groups())
        return end, bool((end - start).days > 80)
    if found := RESULT_LABEL.search(text):
        year, quarter = found["year"] or found["year2"], found["quarter"] or found["quarter2"]
        month = int(found["month"] or 3 * int(quarter or 4))
        return day_or_nat(f"20{year}-{month:02d}-01") + pd.offsets.MonthEnd(), not found["month"]
    return pd.NaT, False


def filings(kind) -> pd.DataFrame:
    df = pd.read_parquet(ROOT / "data" / f"filings_{kind}.parquet", columns=["stock_code", "report_nm", "rcept_no", "rcept_dt"])
    df = df.rename(columns={"stock_code": "code", "report_nm": "title"}).sort_values("rcept_no")
    return df.assign(date=pd.to_datetime(df.rcept_dt, format="%Y%m%d"))


def lists() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(예고, 잠정실적, 정기보고서) 목록. 정기보고서의 end는 제목의 결산월이다."""
    exchange, periodic = filings("I"), filings("A")
    month = pd.to_datetime(periodic.title.str.extract(PERIODIC)[0], format="%Y.%m")
    return (exchange[exchange.title.str.contains(NOTICE, regex=False)],
            exchange[exchange.title.str.contains(RESULT) & ~exchange.title.str.contains(OTHER)],
            periodic.assign(end=month + pd.offsets.MonthEnd(0)).dropna(subset="end"))


def fetch_text(rcept_no) -> str:
    if not (raw() / "doc" / f"{rcept_no}.zip").exists():
        time.sleep(0.3)
    try:
        return document(rcept_no)
    except NoDocument:
        return ""


def newest_notice(notices, code, day):
    """day 전날까지 접수된 마지막 예고. 없으면 None. notices는 접수 순서다."""
    known = notices.get(code)
    known = known[known.date < day] if known is not None else ()
    return known.iloc[-1] if len(known) else None


def collect_notices(pairs: list[tuple[str, pd.Timestamp]]) -> None:
    """(종목, 판단일)마다 그때 유효한 예고를 읽고, 정기보고서가 아직 없으면 같은 분기의 잠정실적을 찾는다."""
    notices, results, reports = (dict(tuple(x.groupby("code"))) for x in lists())
    rows = {}

    def read(r, kind):
        if r.rcept_no not in rows:
            text = fetch_text(r.rcept_no)
            if kind == "notice":
                end, due = read_notice(text, r.date)
            else:
                (end, quarterly), due = read_release(text), pd.NaT
                kind = kind if quarterly or pd.isna(end) else "monthly"
            rows[r.rcept_no] = (r.rcept_no, kind, end, due)
        return rows[r.rcept_no]

    for code, day in progress(sorted(pairs, key=lambda x: (x[1], x[0])), "실적 일정"):
        notice = newest_notice(notices, code, day)
        if notice is None:
            continue
        end = read(notice, "notice")[2]
        report = reports.get(code)
        if pd.isna(end) or report is not None and ((report.end >= end) & (report.date < day)).any():
            continue
        found = results.get(code)
        for r in found[(found.date > end) & (found.date < day)].itertuples() if found is not None else ():
            _, kind, period, _ = read(r, "release")
            if kind == "release" and period >= end:
                break

    path = ROOT / "data" / "earnings.parquet"
    df = pd.DataFrame(rows.values(), columns=["rcept_no", "kind", "end", "due"])
    df = df.astype({"end": "datetime64[ns]", "due": "datetime64[ns]"})
    if path.exists():
        df = pd.concat([pd.read_parquet(path), df]).drop_duplicates("rcept_no", keep="last")
    df.sort_values("rcept_no").to_parquet(path, index=False)


def load_calendar(days) -> EarningsCalendar:
    """days는 거래일. 원문을 받지 않은 예고와 잠정실적은 읽지 못한 것으로 둔다."""
    notices, results, reports = lists()
    read = pd.read_parquet(ROOT / "data" / "earnings.parquet")
    results = results.merge(read, on="rcept_no", how="left")
    releases = pd.concat([results[results.kind != "monthly"], reports])
    return EarningsCalendar(days, notices.merge(read, on="rcept_no", how="left"), releases[["code", "date", "end"]])


def notice_coverage(pairs, calendar) -> pd.DataFrame:
    """판단 연도별 신호 수와, 판단일에 아직 발표하지 않은 분기의 예고가 있는지. 셋 중 하나에만 센다.

    마지막 예고의 분기나 예정일을 읽지 못했으면 발표가 끝났는지와 상관없이 못 읽음이다.
    """
    rows = []
    for code, day in pairs:
        newest = newest_notice(calendar.notices, code, day)
        unread = newest is not None and (pd.isna(newest.end) or pd.isna(newest.due))
        pending = not unread and calendar.pending(code, day) is not None
        rows.append((day.year, True, not unread and not pending, pending, unread))
    return pd.DataFrame(rows, columns=["연도", "신호", "남은 예고 없음", "남은 예고 있음", "못 읽음"]).groupby("연도").sum().astype(int)


def signal_pairs(panel) -> list[tuple[str, pd.Timestamp]]:
    """시총 비교의 최저 기준과 거래대금, 업종을 통과한 신호. 재무 자료가 바뀌어도 다시 받지 않게 재무 자격은 보지 않는다."""
    on20, on60 = signals(panel)
    ok = ((on20 | on60) & (panel.marcap >= MIN_MARCAP) & (panel.turnover.rolling(20).mean() >= MIN_TURNOVER)
          & ~panel.sector.isin(FINANCIAL)).loc[FIRST_DAY:].stack()
    return [(code, day) for day, code in ok[ok].index]


def main() -> None:
    panel = load_panel()
    pairs = signal_pairs(panel)
    try:
        collect_notices(pairs)
    except DailyLimit as error:
        print(f"{error}. 내일 다시 실행하면 이어받습니다", flush=True)
        raise SystemExit(2)
    print(notice_coverage(pairs, load_calendar(panel.close.index)).to_string())


if __name__ == "__main__":
    main()
