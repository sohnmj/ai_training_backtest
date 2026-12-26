"""시장 모드, 경기 민감도 그룹, 규모 순위, 과열. 판단일 종가까지의 값만 쓴다."""
import numpy as np
import pandas as pd

from bt.config import GROUPS
from bt.signals import above, at_least

ORDER = ["방어", "중립", "공격"]  # 나쁜 쪽부터


def daily_modes(panel) -> pd.Series:
    """그날 자료만 본 판정 (docs/시장국면과_종목분류.md 1.1과 공포). 이동평균이 없는 날은 중립이다."""
    k = panel.kospi
    ma20, ma60, ma120 = (k.rolling(n).mean() for n in (20, 60, 120))
    drop = 1 - k / k.rolling(60).max()
    down20, down60, down120 = above(ma20.shift(5), ma20), above(ma60.shift(5), ma60), above(ma120.shift(20), ma120)
    up20, up60, up120 = above(ma20, ma20.shift(5)), above(ma60, ma60.shift(5)), above(ma120, ma120.shift(20))

    crash = above(ma20, k) & above(ma60, k) & down20 & down60 & ((above(ma120, ma60) & down120) | at_least(drop, 0.15))
    fall = (above(ma20, k) & (down20 | at_least(drop, 0.05))) | (above(ma60, k) & (down60 | at_least(drop, 0.10)))
    surge = above(k, ma20) & above(ma20, ma60) & above(ma60, ma120) & up20 & up60 & up120 & above(0.05, drop)
    rise = above(k, ma60) & up60 & (above(k, ma20) | above(k, ma120))

    average = panel.close.rolling(60).mean()
    known = panel.raw_close.notna() & average.notna()
    breadth = (above(panel.close, average) & known).sum(axis=1) / known.sum(axis=1)
    fear = at_least(drop, 0.10).astype(int) + above(0.30, breadth) + at_least(1 - k / k.shift(), 0.03) >= 2

    mode = np.select([ma120.shift(20).isna(), crash | fear, fall, surge | rise], ["중립", "방어", "중립", "공격"], "중립")
    return pd.Series(mode, index=k.index)


def confirm(daily) -> list[str]:
    """나빠지면 그날 바꾸고, 좋아지면 지금 모드보다 좋은 날이 3거래일 이어진 셋째 날의 판정으로 바꾼다. 중립에서 시작한다."""
    now, better, out = "중립", 0, []
    for mode in daily:
        better = better + 1 if ORDER.index(mode) > ORDER.index(now) else 0
        if better == 3 or ORDER.index(mode) < ORDER.index(now):
            now, better = mode, 0
        out.append(now)
    return out


def market_modes(panel) -> pd.Series:
    daily = daily_modes(panel)
    return pd.Series(confirm(daily), index=daily.index)


def cyclicality(panel) -> pd.DataFrame:
    """날짜×종목 경기 민감도 그룹. 그날의 거래소 업종으로 정한다."""
    names = {sector: name for name, (_, sectors) in GROUPS.items() for sector in sectors}
    return panel.sector.apply(lambda column: column.map(names)).astype(object).fillna("혼합")


def size_ranks(panel) -> pd.DataFrame:
    """보통주의 시가총액 순위. 3월과 9월 첫 거래일에 그날 상장된 종목을 앞선 3개 달의 일평균으로 매기고 다음 변경일까지 쓴다."""
    days, marcap = panel.marcap.index, panel.marcap.loc[:, panel.marcap.columns.str.endswith("0")]
    out = pd.DataFrame(np.nan, index=days, columns=marcap.columns)
    for month in pd.period_range(days[0], days[-1], freq="M"):
        i = days.searchsorted(month.start_time)
        before = marcap[month.start_time - pd.DateOffset(months=3) : month.start_time - pd.Timedelta(days=1)]
        if month.month in (3, 9) and len(before):
            out.iloc[i:] = before.mean().where(marcap.iloc[i].notna()).rank(ascending=False).to_numpy()
    return out.reindex(columns=panel.marcap.columns)


def overheated(panel) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(종목 과열, 업종 과열). 25거래일 안에 거래가 없는 날이 있는 종목은 유효 종목이 아니다."""
    rate = panel.turnover / panel.marcap  # 액면분할의 영향이 없는 회전율
    recent, usual = rate.rolling(5).mean(), rate.shift(5).rolling(20).mean()
    before = panel.close.shift(20)
    valid = ((panel.volume > 0).rolling(25).sum() == 25) & recent.notna() & usual.notna() & before.notna()
    hot = valid & at_least(recent, 2 * usual) & at_least(panel.close / before - 1, 0.20)
    sectors = {}
    for day in hot.index:
        sector = panel.sector.loc[day]
        count, total = (table.loc[day].groupby(sector).transform("sum") for table in (hot, valid))
        sectors[day] = (total >= 5) & (count >= 3) & at_least(count, 0.2 * total)
    return hot, pd.DataFrame.from_dict(sectors, orient="index")
