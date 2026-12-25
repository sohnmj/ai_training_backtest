"""날짜×종목 일별 표와 거래 자격."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from bt.collect_dart import FINANCIAL, OPINIONS, opinion_kind
from bt.config import ROOT, load_rules
from bt.finance import FOREIGN, as_of


@dataclass
class Panel:
    """모두 날짜×종목 표. open~volume은 수정주가 기준이고, 자료가 없는 칸은 결측이다."""
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame
    raw_close: pd.DataFrame
    turnover: pd.DataFrame
    marcap: pd.DataFrame
    sector: pd.DataFrame
    name: pd.DataFrame
    kospi: pd.Series

    def cut(self, last: pd.Timestamp) -> "Panel":
        """last까지의 표. 한쪽을 고쳐도 다른 쪽은 그대로다."""
        return Panel(**{name: table.loc[:last].copy() for name, table in vars(self).items()})


def load_panel() -> Panel:
    krx, bars, kospi = (pd.read_parquet(ROOT / "data" / f"{name}.parquet") for name in ("krx", "bars", "kospi"))
    krx = krx.astype({"sector": object, "name": object})  # 문자열 전용 열은 넓은 표에서 느리다
    tables = {c: krx.pivot(index="date", columns="code", values=c) for c in ("raw_close", "turnover", "marcap", "sector", "name")}
    listed = tables["raw_close"]
    for c in ("open", "high", "low", "close", "volume"):
        tables[c] = bars.pivot(index="date", columns="code", values=c).reindex(index=listed.index, columns=listed.columns)
    return Panel(**tables, kospi=kospi.set_index("date").close.reindex(listed.index))


def load_audit() -> pd.DataFrame:
    """감사의견. 읽지 못한 사업보고서도 의견이 빈 줄로 넣어 이전 연도 의견을 대신 쓰지 않게 한다."""
    audit = pd.read_parquet(ROOT / "data" / "audit.parquet")
    lines = (ROOT / "data" / "audit_unread.txt").read_text(encoding="utf-8").splitlines()
    unread = [(code, int(year), None, no, "unread") for code, year, no in map(str.split, lines)]
    return pd.concat([audit, pd.DataFrame(unread, columns=audit.columns).astype(audit.dtypes)], ignore_index=True)


def latest_opinions(audit, days, codes) -> np.ndarray:
    """날짜×종목 감사의견. 전날까지 접수된 가장 최근 사업연도의 마지막 접수분이고, 알 수 없으면 None."""
    out = np.full((len(days), len(codes)), None, dtype=object)
    column = {code: j for j, code in enumerate(codes)}
    audit = audit[audit.code.isin(column)]
    audit = audit.assign(rank=audit.opinion.map(opinion_kind).map(OPINIONS.index, na_action="ignore").astype(float))
    # 한 접수번호의 연결·별도 의견은 나쁜 쪽을 쓴다. 빈 줄은 max에서 빠진다
    receipts = audit.assign(unread=audit.source == "unread").groupby(["code", "rcept_no", "year"])[["rank", "unread"]].max().reset_index()
    receipts["rank"] = receipts["rank"].mask(receipts.unread)  # 일부만 읽힌 보고서는 알 수 없음으로 둔다
    receipts = receipts.drop_duplicates(["code", "rcept_no"], keep="last")  # 그 보고서의 당기
    receipts = receipts[receipts.year >= receipts.groupby("code").year.cummax()]  # 지난 연도 정정본은 쓰지 않는다
    start = days.searchsorted(pd.to_datetime(receipts.rcept_no.str[:8]), side="right")
    for code, rank, i in zip(receipts.code, receipts["rank"], start):
        out[i:, column[code]] = None if np.isnan(rank) else OPINIONS[int(rank)]
    return out


def too_small(panel, min_marcap) -> np.ndarray:
    return ~(panel.marcap >= min_marcap).to_numpy()


def failures(panel, fin, audit, company, min_marcap) -> dict[str, np.ndarray]:
    """제외 사유 -> 날짜×종목 해당 여부. 상장되지 않은 날의 값은 의미가 없다."""
    rules = load_rules()
    days, codes = panel.raw_close.index, panel.raw_close.columns

    # 다른 통화로 공시하는 회사는 원화 금액이 비어 있다
    start = {code: pd.Timestamp(year, q * 3, 1) for code, (year, q) in FOREIGN.items()}
    fin = fin[fin.code.isin(codes)]
    fin = fin.assign(foreign=fin.period_end >= pd.to_datetime(fin.code.map(start)))
    known, foreign = (np.zeros((len(days), len(codes)), dtype=bool) for _ in range(2))
    op, equity = np.full(known.shape, np.nan), np.full(known.shape, np.nan)
    for i, day in enumerate(days):
        now = as_of(fin, day)
        j = codes.get_indexer(now.code)
        known[i, j], foreign[i, j], op[i, j], equity[i, j] = True, now.foreign, now.op_income, now.equity
    expired = ~known & np.logical_or.accumulate(known)

    opinion = latest_opinions(audit, days, codes)
    unknown = opinion == None  # noqa: E711  칸마다 비교한다
    month = codes.map(company.set_index("code").acc_mt)
    trust = [x for x in pd.unique(panel.name.to_numpy().ravel()) if isinstance(x, str) and ("스팩" in x or "리츠" in x.replace("메리츠", ""))]
    return {
        "시가총액 미달": too_small(panel, min_marcap),
        "20일 평균 거래대금 미달": ~(panel.turnover.rolling(20).mean() >= rules["min_turnover"]).to_numpy(),
        f"일봉 {rules['min_bars']}개 미만": ((panel.volume > 0).cumsum() < rules["min_bars"]).to_numpy(),
        "거래량 없음": ~(panel.volume > 0).to_numpy(),
        "금융 업종": panel.sector.isin(FINANCIAL).to_numpy(),
        "리츠·스팩": panel.name.isin(trust).to_numpy(),
        "결산월 자료 없음": np.broadcast_to(month.isna(), known.shape),
        "12월 결산 아님": np.broadcast_to(month.notna() & (month != "12"), known.shape),
        "재무자료 없음": ~known & ~expired,
        "재무자료 180일 초과": expired,
        "외화 재무제표": foreign,
        "영업이익 자료 없음": known & np.isnan(op) & ~foreign,
        "영업이익 0 이하": op <= 0,
        "자본총계 자료 없음": known & np.isnan(equity) & ~foreign,
        "자본총계 0 이하": equity <= 0,
        "감사의견 미확인": unknown,
        "감사의견 적정 아님": ~unknown & (opinion != "적정"),
    }


def judge(panel, failed) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(거래 자격 표, 제외 사유 건수: date, reason, count). 한 종목이 여러 사유에 셀 수 있다."""
    listed = panel.raw_close.notna()
    ok = listed & ~np.logical_or.reduce(list(failed.values()))
    counts = pd.DataFrame({reason: (bad & listed.to_numpy()).sum(axis=1) for reason, bad in failed.items()}, index=listed.index)
    counts = counts.rename_axis("date").rename_axis(columns="reason").stack().rename("count").reset_index()
    return ok, counts[counts["count"] > 0].reset_index(drop=True)


def eligible(panel, fin, audit, company, designation, min_marcap) -> tuple[pd.DataFrame, pd.DataFrame]:
    """judge의 결과. audit는 load_audit()로 읽는다. designation(관리종목 등)은 과거 이력이 없어 쓰지 않는다."""
    return judge(panel, failures(panel, fin, audit, company, min_marcap))
