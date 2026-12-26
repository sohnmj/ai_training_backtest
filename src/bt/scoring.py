"""100점 점수. 영역별 점수(0~1)를 한 번 계산해 두고 배점만 바꿔 쓴다."""
import numpy as np
import pandas as pd

from bt.finance import FINANCE, as_of

SHARE = {
    "finance": dict.fromkeys(FINANCE, 1 / 8),
    "trend": {"ma_gap": 1 / 3, "mid_slope": 1 / 6, "rel_strength": 1 / 3, "vol_ratio": 1 / 6},
    "risk": {"downside_vol": 1 / 3, "max_drawdown": 1 / 3, "abs_beta": 1 / 6, "liquidity": 1 / 6},
}
LOWER_IS_BETTER = ["debt_ratio", "downside_vol", "max_drawdown", "abs_beta"]
MIN_GROUP = 10  # 그룹 안 순위를 쓰는 최소 종목 수
LOOKBACK = 120  # 베타에 일수익률 120개가 필요하다


def indicators(panel, fin, i, stocks) -> pd.DataFrame:
    """i번째 거래일의 종목 × 지표. stocks는 열 번호. 계산 기간에 빈칸이 있으면 결측이다."""
    close = panel.close.iloc[i - LOOKBACK : i + 1].to_numpy()[:, stocks]
    volume = panel.volume.iloc[i - 20 : i + 1].to_numpy()[:, stocks]
    turnover = panel.turnover.iloc[i - 19 : i + 1].to_numpy()[:, stocks]
    kospi = panel.kospi.iloc[i - LOOKBACK : i + 1].to_numpy()

    codes = panel.close.columns[stocks]
    now = as_of(fin, panel.close.index[i]).set_index("code").reindex(codes)
    out = {k: now[k].to_numpy() for k in FINANCE[:-1]}
    out["earnings_yield"] = now.net_income.to_numpy() / panel.marcap.iloc[i].to_numpy()[stocks]

    ma60 = close[-60:].mean(axis=0)
    out["ma_gap"] = close[-20:].mean(axis=0) / ma60 - 1
    out["mid_slope"] = ma60 / close[-80:-20].mean(axis=0) - 1
    out["rel_strength"] = close[-1] / close[-61] - kospi[-1] / kospi[-61]
    usual = volume[:-1].mean(axis=0)
    out["vol_ratio"] = volume[-1] / np.where(usual > 0, usual, np.nan)

    ret, market = close[1:] / close[:-1] - 1, kospi[1:] / kospi[:-1] - 1
    out["downside_vol"] = np.sqrt((np.minimum(ret[-60:], 0) ** 2).mean(axis=0))
    out["max_drawdown"] = (1 - close[-120:] / np.maximum.accumulate(close[-120:])).max(axis=0)
    market = market - market.mean()
    variance = (market**2).mean()
    out["abs_beta"] = np.abs(market @ ret / len(ret) / (variance if variance > 0 else np.nan))
    out["liquidity"] = turnover.mean(axis=0)
    return pd.DataFrame(out, index=codes)


def rank_points(values):
    """가장 좋은 값 1, 가장 나쁜 값 0. 동점은 평균 순위, 비교 대상이 하나면 결측."""
    n = len(values)
    return (values.rank() - 1) / (n - 1 if n > 1 else np.nan)


def points(table, group=None) -> pd.DataFrame:
    """지표가 모두 있는 종목들의 지표별 점수(0~1). group(종목별 그룹)이 있으면 재무 지표는 전체 순위와 그룹 안 순위의 평균이다."""
    better = table.assign(**{k: -table[k] for k in LOWER_IS_BETTER})
    out = rank_points(better)
    if group is not None:
        for _, own in better[FINANCE].groupby(group):
            if len(own) >= MIN_GROUP:
                out.loc[own.index, FINANCE] = (out.loc[own.index, FINANCE] + rank_points(own)) / 2
    out["earnings_yield"] = out.earnings_yield.mask(table.earnings_yield <= 0, 0)
    # 무이자는 동점이 여럿이어도 영업흑자면 만점, 아니면 0점이다
    out["interest_cover"] = out.interest_cover.mask(table.interest_cover == np.inf, 1).mask(table.interest_cover == -np.inf, 0)
    return out


def area_scores(panel, fin, eligible, groups=None) -> pd.DataFrame:
    """date, code, finance, trend, risk(각 0~1). 지표가 하나라도 없는 종목은 순위를 매기기 전에 뺀다. groups는 날짜×종목 그룹."""
    ok, found = eligible.to_numpy(), []
    for i in range(LOOKBACK, len(ok)):
        if ok[i].sum() < 2:
            continue
        table = indicators(panel, fin, i, np.flatnonzero(ok[i])).dropna()
        if len(table) < 2:
            continue
        p = points(table, None if groups is None else groups.iloc[i].loc[table.index].to_numpy())
        areas = {area: p[list(share)].to_numpy() @ list(share.values()) for area, share in SHARE.items()}
        found.append(pd.DataFrame({"date": eligible.index[i], "code": table.index, **areas}))
    if not found:
        return pd.DataFrame(columns=["date", "code", *SHARE])
    return pd.concat(found, ignore_index=True)


def total(areas: pd.DataFrame, weights) -> pd.Series:
    """0~100. 반올림하지 않는다. weights는 배점 하나 또는 줄마다의 배점."""
    weights = np.asarray(weights, dtype=float)
    return areas[list(SHARE)] @ weights if weights.ndim == 1 else (areas[list(SHARE)] * weights).sum(axis=1)
