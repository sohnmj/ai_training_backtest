"""한 구간의 계좌 지표와 거래 지표. 값을 낼 자료가 없으면 None이다."""
import pandas as pd

# 원장 결과에서 쓰는 열. 원장의 이름이 바뀌면 여기만 고친다
CODE, KIND, ENTRY, EXIT, EXIT_PRICE, PNL, REASON = "code", "kind", "entry_date", "exit_date", "exit_price", "pnl", "reason"
UNITS, ENTRY_PRICE = "units", "entry_price"  # 증액을 포함한 수량과 평균 매수가
O_DATE, O_CODE, O_ADD, O_UNITS, O_PRICE, O_COST, O_STATUS = "date", "code", "add", "units", "price", "cost", "status"

WINDOW = 10
EARLY_DAYS = 5
STOP_REASONS = {"stop", "open_below_stop"}  # 여러 사유는 "+"로 이어져 있다


def known(value) -> float | None:
    return None if pd.isna(value) else float(value)


def tail_mean(values: pd.Series, divisor: int) -> float:
    """가장 낮은 1/divisor의 평균. 개수는 올림한다. 값이 없으면 결측."""
    return values.nsmallest(-(-len(values) // divisor)).mean()


def segment(nav: pd.Series, start, end) -> pd.Series:
    """구간의 순자산에 구간 직전 거래일의 값을 앞에 붙인 것."""
    first = nav.index.searchsorted(pd.Timestamp(start))
    last = nav.index.searchsorted(pd.Timestamp(end), side="right")
    if first == last:
        raise ValueError(f"순자산이 없는 구간: {start} ~ {end}")
    return nav.iloc[max(first - 1, 0):last]


def windows(nav: pd.Series, start, end, n=WINDOW) -> pd.Series:
    """하루씩 옮긴 n거래일 창의 수익률: n번째 날 순자산 ÷ 창 직전 순자산 - 1. 구간 안에서 완결된 창만, 끝나는 날짜로 표시."""
    values = segment(nav, start, end)
    return (values / values.shift(n) - 1).iloc[n:]


def total_return(nav: pd.Series, start, end) -> float:
    values = segment(nav, start, end)
    return float(values.iloc[-1] / values.iloc[0] - 1)


def max_drawdown(nav: pd.Series, start, end) -> float:
    """최대낙폭의 크기(양수). 구간 직전 순자산부터 고점을 잰다."""
    values = segment(nav, start, end)
    return float((1 - values / values.cummax()).max())


def account_metrics(result, start, end) -> dict:
    """계좌 지표. 비율은 소수다.

    win_*: 하루씩 옮긴 10거래일 창의 중앙값, 양수 비율, 하위 10% 평균(개수 올림), 신규 매수(증액 제외)가 없는 창의 비율
    win_median_separate: 구간 첫날부터 겹치지 않게 자른 창의 중앙값. 보조 지표라 채택 판정에 쓰지 않는다
    avg_stock: 매일 주식 평가액 ÷ 순자산의 평균
    turnover: (매수 + 매도 체결대금) ÷ 2 ÷ 평균 순자산. 연율로 바꾸지 않는다
    fills: 증액을 포함한 매수 체결 건수. violations: 구간이 아니라 실행 전체의 한도 위반 건수
    """
    table = result.nav.set_index("date")
    nav = table.nav
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    wins = windows(nav, start, end)
    daily = table.loc[start:end]
    orders, trades = result.orders, result.trades
    buys = orders[(orders[O_STATUS] == "filled") & orders[O_DATE].between(start, end)]
    sells = trades[trades[EXIT].between(start, end)]
    traded = (buys[O_UNITS] * buys[O_PRICE]).sum() + (sells[UNITS] * sells[EXIT_PRICE]).sum()
    new_days = buys[O_DATE][~buys[O_ADD].astype(bool)]
    bought = pd.Series(nav.index.isin(new_days), index=nav.index).astype(int)
    nobuy = bought.rolling(WINDOW).sum()[wins.index] == 0
    return {
        "total_return": total_return(nav, start, end),
        "mdd": max_drawdown(nav, start, end),
        "win_median": known(wins.median()),
        "win_positive": known((wins > 0).mean()),
        "win_low10": known(tail_mean(wins, 10)),
        "win_nobuy": known(nobuy.mean()),
        "win_median_separate": known(wins.iloc[::WINDOW].median()),
        "avg_stock": float((daily.stock / daily.nav).mean()),
        "turnover": float(traded / 2 / daily.nav.mean()),
        "fills": len(buys),
        "violations": result.violations,
    }


def trade_metrics(result, market, start, end) -> pd.DataFrame:
    """눌림 유형("20", "60")별 거래 지표. 구간 안에서 진입한 거래만 본다.

    completed: 구간 안에서 청산까지 끝난 거래 수
    unfinished, unfinished_share: 끝나지 않은 거래의 수와 비율
    unfinished_pnl: 그 거래의 구간 마지막 종가 평가손익(원, 매수 비용 차감)
    mean_return, payoff, low5: 완료 거래의 손익률(비용 후 손익 ÷ 매수금액) 평균,
        평균 이익률 ÷ 평균 손실률의 크기, 하위 5% 평균(개수 올림)
    early_stop: 완료 거래 중 진입일을 1일째로 세어 5거래일 안에 손절선 때문에 청산한 비율
    ret10_*, ret5_*: 첫 체결가로 사서 10(5)거래일째 종가까지의 비용 후 수익률. 증액은 빼고, 중간에 청산하면 현금으로 두며,
        매도 비용은 팔았을 때만 뺀다. 그날이 구간을 넘으면 제외한다. by_date는 신호일별 평균의 평균이다
    excess10_*, excess5_*: 위 수익률 - 코스피 수익률(판단일 종가부터 같은 날 종가까지)
    """
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    days = market.panel.close.index
    final = days.searchsorted(end, side="right") - 1
    fills = result.orders[result.orders[O_STATUS] == "filled"]
    trades = result.trades[result.trades[ENTRY].between(start, end)]
    rows = {}
    for kind in ("20", "60"):
        mine = trades[trades[KIND] == kind]
        inside = mine[EXIT] <= end
        done, left = mine[inside], mine[~inside]
        returns = (done[PNL] / (done[UNITS] * done[ENTRY_PRICE])).astype(float)
        early = [bool(STOP_REASONS & set(reason.split("+"))) and days.get_loc(b) - days.get_loc(a) < EARLY_DAYS
                 for a, b, reason in zip(done[ENTRY], done[EXIT], done[REASON])]
        rows[kind] = {
            "completed": len(done),
            "unfinished": len(left),
            "unfinished_share": known(len(left) / len(mine)) if len(mine) else None,
            "unfinished_pnl": float(sum(open_pnl(t, fills, market, days[final]) for t in left.to_dict("records"))),
            "mean_return": known(returns.mean()),
            "payoff": known(returns[returns > 0].mean() / -returns[returns < 0].mean()),
            "low5": known(tail_mean(returns, 20)),
            "early_stop": sum(early) / len(early) if early else None,
        }
        for n in (WINDOW, 5):
            held = [holding_return(t, fills, market, n) for t in mine.to_dict("records") if days.get_loc(t[ENTRY]) + n - 1 <= final]
            held = pd.DataFrame(held, columns=["date", "ret", "excess"]).astype({"ret": float, "excess": float})
            rows[kind] |= {
                f"ret{n}_count": len(held),
                f"ret{n}_mean": known(held.ret.mean()),
                f"ret{n}_median": known(held.ret.median()),
                f"ret{n}_by_date": known(held.groupby("date").ret.mean().mean()),
                f"excess{n}_mean": known(held.excess.mean()),
                f"excess{n}_median": known(held.excess.median()),
            }
    return pd.DataFrame.from_dict(rows, orient="index", dtype=object)


def open_pnl(trade, fills, market, day) -> float:
    # 구간 뒤의 증액이 섞이지 않게 거래표 대신 그날까지의 체결로 계산한다
    own = fills[(fills[O_CODE] == trade[CODE]) & fills[O_DATE].between(trade[ENTRY], day)]
    close = market.panel.close[trade[CODE]].loc[:day].ffill().iloc[-1]
    return own[O_UNITS].sum() * close - (own[O_UNITS] * own[O_PRICE] + own[O_COST]).sum()


def holding_return(trade, fills, market, n) -> tuple:
    """(진입일, 수익률, 코스피 대비). 신호일은 항상 진입일의 직전 거래일이라 진입일로 묶어도 같다."""
    days, kospi = market.panel.close.index, market.panel.kospi
    first = fills[(fills[O_CODE] == trade[CODE]) & (fills[O_DATE] == trade[ENTRY])].iloc[0]
    price, cost = first[O_PRICE], first[O_COST] / (first[O_UNITS] * first[O_PRICE])
    i = days.get_loc(trade[ENTRY])
    last = days[i + n - 1]
    if trade[EXIT] <= last:
        value = trade[EXIT_PRICE] / price * (1 - cost)
    else:
        value = market.panel.close[trade[CODE]].loc[:last].ffill().iloc[-1] / price
    ret = value - 1 - cost
    return trade[ENTRY], ret, ret - (kospi[last] / kospi.iloc[i - 1] - 1)
