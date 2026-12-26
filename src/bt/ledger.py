"""계좌 원장. 하루 순서: 시가 청산·체결 → 종가 검사와 평가 → 마감 후 다음 날 주문 (설계 5절)."""
import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from pandas import Timestamp

from bt.config import GROUPS, MODES, Params
from bt.earnings import EarningsCalendar
from bt.panel import Panel
from bt.regime import cyclicality, market_modes, overheated, size_ranks
from bt.scoring import total
from bt.signals import above, at_least, atr, bull, strong_sectors, strong_trend, traded
from bt.sizing import buy_amount, limit_price, shares

FINAL_CUT = 60  # 점수 보정 뒤 매수 심사 문턱 (계획 ④, 고정)
TOLERANCE = 1e-9  # 점수와 상관계수 비교의 절대 오차
UPPER = 1.295     # 시가가 전일 종가의 이 배수 이상이면 상한가로 보고 못 산 것으로 한다


@dataclass(frozen=True)
class Candidate:
    code: str
    score: float
    turnover: float
    kind: str  # "20" | "60"


@dataclass(frozen=True)
class Review:
    hold: bool
    adjust: float


class PendingReview(Exception):
    """review 함수가 채점이 없는 후보를 만났을 때 던진다. 원장은 잡지 않는다."""

    def __init__(self, day: Timestamp, candidates: list[Candidate]):
        super().__init__(day, candidates)
        self.day, self.candidates = day, candidates


@dataclass
class Market:
    """원장 입력을 한 번만 계산해 묶은 것."""
    panel: Panel
    areas: pd.DataFrame
    sig20: pd.DataFrame
    sig60: pd.DataFrame
    stop: pd.DataFrame
    earnings: EarningsCalendar


@dataclass
class Result:
    nav: pd.DataFrame     # date, nav, cash, stock, planned_risk, positions
    trades: pd.DataFrame  # 종목별 진입~청산 한 줄. 미청산은 exit_date와 pnl이 비어 있다
    orders: pd.DataFrame  # filled | gap | untradable | limit_up | cash
    skips: pd.DataFrame   # date, code, reason
    violations: int
    sizes: pd.DataFrame | None = None  # 주문마다 판단일에 정한 것: 강한 추세 구분, 수량을 정한 한도, 줄이기 전 주식 수


NAV = ["date", "nav", "cash", "stock", "planned_risk", "positions"]
TRADES = ["code", "kind", "entry_date", "exit_date", "units", "entry_price", "exit_price", "cost", "planned_loss", "pnl", "reason"]
# decided는 판단일, date는 주문일. shares는 판단일 실제 주식 수, 나머지 가격과 units는 수정주가 기준
ORDERS = ["decided", "date", "code", "kind", "add", "shares", "units", "limit", "stop", "price", "cost", "status"]
SKIPS = ["date", "code", "reason"]
SIZES = ["decided", "code", "strong", "limit", "shares"]


@dataclass
class Position:
    kind: str
    entry: int  # 진입일의 행 번호
    stop: float
    strong: bool = False  # 신규 매수 판단일에 정한 강한 추세 구분
    high: float = 0       # 매수 뒤 최고 종가
    units: float = 0  # 수정주가 단위 수량
    bought: float = 0
    cost: float = 0
    planned: float = 0
    reclaimed: bool = False  # 20일선 위로 올라온 적이 있는지
    below: int = 0           # 20일선 연속 이탈 일수
    below60: int = 0         # 60일선 연속 이탈 일수
    low_open: bool = False   # 오늘 산 시가가 손절선 이하인지
    exits: list[str] = field(default_factory=list)  # 청산 예약 사유


@dataclass
class Order:
    j: int
    kind: str
    add: bool
    shares: int
    units: float
    limit: float
    stop: float
    strong: bool
    floor: float  # 위험을 재는 가격. 강한 추세는 60일선, 나머지는 손절선
    any_gap: bool  # 갭과 상관없이 시가에 산다


class Account:
    def __init__(self, market, params, rules):
        panel = market.panel
        if params.far_stop:
            rules = {**rules, "max_stop_distance": math.inf}
        if params.trend:
            rules = {**rules, "name_limit": 0.20, "sector_limit": 0.40}
        self.params, self.earnings = params, market.earnings
        self.rules = {**rules, "cut": params.cut, "account_risk": params.account_risk}
        days, codes = panel.close.index, panel.close.columns
        self.days, self.codes = list(days), list(codes)  # 하루 단위 반복에서 색인보다 빠르다
        # 종가가 없는 날은 마지막 종가로 평가한다
        self.close, self.open, self.raw = panel.close.ffill().to_numpy(), panel.open.to_numpy(), panel.raw_close.to_numpy()
        self.listed = ~np.isnan(self.raw)
        self.tradable = (panel.volume > 0).to_numpy() & (self.open > 0)
        self.ma20, self.ma60 = (panel.close.rolling(n).mean().to_numpy() for n in rules["ma_days"][:2])
        self.floor60 = pd.DataFrame(self.ma60).ffill().to_numpy()  # 종가처럼 마지막 값으로 위험을 잰다
        self.strong, self.rising = (table.to_numpy() for table in strong_trend(panel))
        if params.regime or params.modes:
            self.bull, self.strong_sector, self.atr = (table.to_numpy() for table in (bull(panel), strong_sectors(panel), atr(panel)))
        if params.modes:
            self.mode, self.small = market_modes(panel).to_numpy(), ~(size_ranks(panel) <= 100).to_numpy()  # 순위가 없으면 101위 밖
        if params.groups:
            self.group = cyclicality(panel).to_numpy()
        if params.overheat:
            self.hot, self.hot_sector = (table.to_numpy() for table in overheated(panel))
        self.halted = (panel.volume == 0).to_numpy()
        self.sector, self.stop = panel.sector.to_numpy(), market.stop.to_numpy()
        self.turnover = panel.turnover.rolling(20).mean().to_numpy()
        self.median_turnover = traded(panel, "turnover").shift().rolling(20).median().to_numpy()  # T일 제외
        self.on20 = market.sig20.to_numpy()
        self.signal = self.on20 | market.sig60.to_numpy()
        self.score = np.full(self.close.shape, np.nan)
        areas = market.areas
        at, weights = (days.get_indexer(areas.date), codes.get_indexer(areas.code)), params.weights
        if params.groups:  # 101위부터는 재무 배점 10점을 위험 배점으로 옮긴다
            weights = np.array([GROUPS[name][0] for name in self.group[at]]).reshape(-1, 3) + self.small[at][:, None] * [-10, 0, 10]
        self.score[at] = total(areas, weights)

        self.cash = float(rules["start_cash"])
        self.cost = params.roundtrip_cost / 2
        self.held: dict[int, Position] = {}
        self.pending: list[Order] = []
        self.violations = 0
        self.nav, self.trades, self.orders, self.skips, self.sizes = [], [], [], [], []

    def sell(self, i, j, price, reason):
        p = self.held.pop(j)
        proceeds, cost = p.units * price, p.units * price * self.cost
        self.cash += proceeds - cost
        self.trades.append((self.codes[j], p.kind, self.days[p.entry], self.days[i], p.units, p.bought / p.units, price,
                            p.cost + cost, p.planned, proceeds - p.bought - p.cost - cost, reason))

    def buy(self, i, order, cash):
        """체결하고 쓴 돈을 돌려준다. cash는 그날 시가에 판 돈을 뺀 현금이다."""
        j, price = order.j, np.nan
        if not self.tradable[i, j]:
            status = "untradable"
        elif order.any_gap and at_least(self.open[i, j], order.limit * UPPER):
            status = "limit_up"
        elif order.any_gap:  # 현금이 모자라면 살 수 있는 만큼으로 줄인다
            unit = order.units / order.shares
            count = min(order.shares, shares(cash / (1 + self.cost), self.open[i, j] * unit))
            status = "filled" if count else "cash"
            if count:
                price, order.shares, order.units = self.open[i, j], count, count * unit
        elif above(self.open[i, j], order.limit):
            status = "gap"
        else:
            status, price = "filled", min(self.open[i, j], order.limit)
        amount = order.units * price
        self.orders.append((self.days[i - 1], self.days[i], self.codes[j], order.kind, order.add, order.shares, order.units,
                            order.limit, order.stop, price, amount * self.cost, status))
        if status != "filled":
            return 0
        p = self.held.setdefault(j, Position(order.kind, i, order.stop, order.strong))
        self.cash -= amount * (1 + self.cost)
        p.units += order.units
        p.bought += amount
        p.cost += amount * self.cost
        p.planned += order.units * (order.limit - order.floor)
        p.stop = order.stop
        p.low_open = at_least(p.stop, price)
        return amount * (1 + self.cost)

    def only_ma60(self, p) -> bool:
        """손절선과 20일선 규칙을 쓰지 않는 보유분 (B~D)."""
        return p.strong and self.params.trend_days > 0

    def at_open(self, i):
        cash = self.cash
        for j, p in list(self.held.items()):
            if not self.listed[i, j]:
                self.sell(i, j, self.close[i, j], "delisted")
            elif p.exits and self.tradable[i, j]:
                self.sell(i, j, self.open[i, j], "+".join(p.exits))
        for order in self.pending:
            cash -= self.buy(i, order, cash)
        self.pending = []

    def at_close(self, i):
        for j, p in self.held.items():
            close = self.close[i, j]
            p.reclaimed |= at_least(close, self.ma20[i, j])
            p.below = p.below + 1 if above(self.ma20[i, j], close) and (p.kind == "20" or p.reclaimed) else 0
            p.below60 = p.below60 + 1 if above(self.ma60[i, j], close) else 0
            p.high = max(p.high, close)
            found = {"open_below_stop": p.low_open,
                     "stop": at_least(p.stop, close),
                     "ma60": p.below60 >= (2 if self.params.ma60_twice else 1),
                     "ma20": p.below >= 2}
            if self.only_ma60(p):
                wait = self.params.trend_days if self.rising[i, j] else 2  # 장기선이 오를 때만 더 기다린다
                found = {"ma60": p.below60 >= wait}
            if self.params.regime and p.strong:
                found["ma20"] = p.below >= 2 and (found.get("ma20", False) or not self.bull[i] or not self.strong_sector[i, j])
                found["trail"] = not self.bull[i] and at_least(p.high - 3 * self.atr[i, j], close)
            if self.params.modes:
                found = self.mode_exits(i, j, p, found)
            if self.params.overheat:
                found["hot"] = self.hot[i, j] and above(self.ma20[i, j], close)
            p.low_open = False
            p.exits += [reason for reason, hit in found.items() if hit and reason not in p.exits]
        stock = sum(self.value(i, j) for j in self.held)
        risk = sum(self.risk(i, j) for j in self.held)
        self.nav.append((self.days[i], self.cash + stock, self.cash, stock, risk, len(self.held)))

    def mode_exits(self, i, j, p, basic) -> dict[str, bool]:
        """그날 모드의 매도 규칙. basic은 R의 매도 규칙을 판정한 것이다."""
        mode, group = self.mode[i], self.group[i, j] if self.params.groups else None
        if mode == "방어":
            return {**basic, "trail": at_least(p.high - 3 * self.atr[i, j], self.close[i, j])}
        if not p.strong or (mode == "공격" and group == "혼합"):
            return basic
        if mode == "중립":
            return {"ma60": p.below60 >= 2, "ma20": p.below >= 2 and not self.strong_sector[i, j]}
        wait = (5 if group == "민감(전기전자)" else 3) if self.rising[i, j] else 2
        return {"ma60": p.below60 >= wait}

    def limits(self, i, j, strong) -> dict:
        """판단일에 그 종목에 쓰는 문턱과 한도."""
        attack = self.params.modes and self.mode[i] == "공격"
        rules = {**self.rules, **MODES[self.mode[i]]} if self.params.modes else dict(self.rules)
        if attack and self.params.groups:
            if self.group[i, j] == "방어":
                rules["name_limit"] = 0.15
            if self.small[i, j]:
                rules["name_limit"] /= 2
        if strong and (self.params.trend or attack):
            rules["trade_risk"] = math.inf
        return rules

    def barred(self, i, j) -> str | None:
        """모드, 규모, 업종, 과열 때문에 사지 않는 이유."""
        if self.params.modes:
            if self.mode[i] == "방어":
                return "mode"
            if self.mode[i] == "중립" and self.small[i, j]:
                return "size"
            if self.mode[i] == "중립" and self.params.groups and self.group[i, j] == "민감(기타)":
                return "cyclical"
        if self.params.overheat:
            if self.hot[i, j]:
                return "hot"
            if self.hot_sector[i, j]:
                return "hot_sector"

    def value(self, i, j):
        return self.held[j].units * self.close[i, j]

    def risk(self, i, j):
        floor = self.floor60[i, j] if self.held[j].strong else self.held[j].stop
        return self.held[j].units * max(self.close[i, j] - floor, 0)

    def decide(self, i, review):
        found = self.screen(i)
        final = {j: c.score for j, c in found.items()}
        if review and found:
            answers = review(self.days[i], list(found.values()))
            for j, c in found.items():
                final[j] = min(max(c.score + answers[c.code].adjust, 0), 100)
                if answers[c.code].hold:
                    self.skip(i, j, "review_hold")
                    del final[j]
                elif final[j] < FINAL_CUT - TOLERANCE:
                    self.skip(i, j, "final_score")
                    del final[j]
        self.place(i, [(j, found[j].kind) for j in self.ranked(i, final)])

    def screen(self, i) -> dict[int, Candidate]:
        """심사할 후보. 기본점수 순이다."""
        passed, new = {}, 0
        others = [k for k in self.held if not (self.params.halt_fix and self.halted[i, k])]
        for j in np.flatnonzero(self.signal[i]):
            score = self.score[i, j]
            if np.isnan(score):
                self.skip(i, j, "no_score")
            elif reason := self.barred(i, j):
                self.skip(i, j, reason)
            elif (status := self.earnings.status(self.codes[j], self.days[i], self.days[i + 1])) != "ok":
                self.skip(i, j, f"earnings_{status}")
            elif score < self.limits(i, j, False)["cut"] - TOLERANCE:
                self.skip(i, j, "cut")
            elif j not in self.held and (reason := self.too_close(i, j, others)):  # 증액은 상관을 보지 않는다 (계획 ③)
                self.skip(i, j, "holding_" + reason)
            else:
                passed[j] = score
        found = {}
        for j in self.ranked(i, passed):
            new += j not in self.held
            if j not in self.held and new > self.rules["daily_candidates"]:
                self.skip(i, j, "daily_cap")
            else:
                found[j] = Candidate(self.codes[j], float(passed[j]), float(self.turnover[i, j]), "20" if self.on20[i, j] else "60")
        return found

    def ranked(self, i, scores) -> list[int]:
        # 소수 오차가 동점을 깨지 않게 점수를 반올림해 비교한다
        return sorted(scores, key=lambda j: (-round(scores[j], 9), -self.turnover[i, j], self.codes[j]))

    def skip(self, i, j, reason):
        self.skips.append((self.days[i], self.codes[j], reason))

    def too_close(self, i, j, others) -> str | None:
        """한 종목이라도 상관계수가 한도 이상이면 corr, 그런 종목은 없지만 계산할 수 없는 종목이 있으면 unknown(halt_fix가 꺼져 있으면 corr)."""
        unknown = "unknown" if self.params.halt_fix else "corr"
        n = self.rules["corr_days"]
        if not others:
            return None
        if i < n:
            return unknown
        close = self.close[i - n : i + 1, [j, *others]]
        ret = close[1:] / close[:-1] - 1
        ret = ret - ret.mean(axis=0)
        size = np.sqrt((ret**2).sum(axis=0))
        size[size < 1e-12] = np.nan  # 움직이지 않은 종목
        corr = ret[:, 0] @ ret[:, 1:] / (size[0] * size[1:])
        if (corr >= self.rules["corr_limit"] - TOLERANCE).any():
            return "corr"
        return unknown if np.isnan(corr).any() else None

    def place(self, i, ranked):
        """순위대로 한도와 현금을 예약하며 다음 날 주문을 만든다."""
        nav, cash = self.nav[-1][1], self.cash
        risk = sum(self.risk(i, j) for j in self.held)
        sectors = defaultdict(float)
        for j in self.held:
            sectors[self.sector[i, j]] += self.value(i, j)
        attack = self.params.modes and self.mode[i] == "공격"
        any_gap = self.params.trend or attack
        chosen = []  # 이날 먼저 주문한 신규 종목
        for j, kind in ranked:
            held, limit, stop, raw = self.held.get(j), self.close[i, j], self.stop[i, j], self.raw[i, j]
            if attack:
                stop -= self.atr[i, j]  # 5일 최저가 - 1.5 ATR
            if self.params.limit_up and not any_gap:
                price = limit_price(raw, self.days[i + 1])
                limit, raw = limit * price / raw, price
            if held is None and (reason := self.too_close(i, j, chosen)):
                self.skip(i, j, "candidate_" + reason)
                continue
            if held and (reason := self.cannot_add(i, j, stop)):
                self.skip(i, j, reason)
                continue
            strong = held.strong if held else bool((self.params.trend or self.params.modes) and self.strong[i, j])
            floor = self.ma60[i, j] if strong else stop
            distance = (limit - floor) / limit
            rules = self.limits(i, j, strong)
            # 증액이 체결되지 않을 수 있어 기존 물량의 위험은 지금 손절선으로 잰다
            amount, reason = buy_amount(
                nav, distance, rules["account_risk"], self.risk(i, j) if held else 0, risk,
                self.value(i, j) if held else 0, sectors[self.sector[i, j]], self.median_turnover[i, j], cash, self.cost, rules)
            count = shares(amount, raw)
            if not count:
                self.skip(i, j, reason)
                continue
            amount = count * raw
            cash -= amount * (1 + self.cost)
            risk += amount * distance
            sectors[self.sector[i, j]] += amount
            if held is None:
                chosen.append(j)
            self.pending.append(Order(j, kind, held is not None, count, amount / limit, limit, stop, strong, floor, any_gap))
            self.sizes.append((self.days[i], self.codes[j], strong, reason, count))
        self.violations += self.exceeded(i)

    def cannot_add(self, i, j, stop) -> str | None:
        p = self.held[j]
        if p.exits:
            return "pending_exit"
        if self.value(i, j) * (1 - self.cost) < p.bought + p.cost:
            return "loss"
        if not p.strong and not at_least(stop, p.stop):
            return "lower_stop"

    def exceeded(self, i) -> int:
        """주문 때문에 넘은 한도의 수. 수량 계산에 쓴 누계를 쓰지 않고 보유분과 주문에서 다시 더한다."""
        if not self.pending:
            return 0
        slack = 0.01  # 원
        name, sector, risk = defaultdict(float), defaultdict(float), defaultdict(float)
        nav = self.cash
        for j, p in self.held.items():
            amount = p.units * self.close[i, j]
            nav += amount
            name[j] += amount
            sector[self.sector[i, j]] += amount
            risk[j] += p.units * max(self.close[i, j] - (self.floor60[i, j] if p.strong else p.stop), 0)
        for o in self.pending:
            amount = o.units * o.limit
            name[o.j] += amount
            sector[self.sector[i, o.j]] += amount
            risk[o.j] += o.units * (o.limit - o.floor)
        limits = {o.j: self.limits(i, o.j, o.strong) for o in self.pending}  # 주문이 없는 종목·업종은 주가가 올라 넘은 것이다
        sectors = {self.sector[i, j]: rules["sector_limit"] for j, rules in limits.items()}
        return int(sum(risk[j] > nav * rules["trade_risk"] + slack for j, rules in limits.items())
                   + (sum(risk.values()) > nav * next(iter(limits.values()))["account_risk"] + slack)
                   + sum(name[j] > nav * rules["name_limit"] + slack for j, rules in limits.items())
                   + sum(sector[s] > nav * limit + slack for s, limit in sectors.items()))

    def result(self) -> Result:
        still = [(self.codes[j], p.kind, self.days[p.entry], pd.NaT, p.units, p.bought / p.units, np.nan,
                  p.cost, p.planned, np.nan, "") for j, p in self.held.items()]
        trades = pd.DataFrame(self.trades + still, columns=TRADES)
        return Result(pd.DataFrame(self.nav, columns=NAV), trades, pd.DataFrame(self.orders, columns=ORDERS),
                      pd.DataFrame(self.skips, columns=SKIPS), self.violations, pd.DataFrame(self.sizes, columns=SIZES))


def run(market: Market, params: Params, rules: dict, start, end,
        review: Callable[[Timestamp, list[Candidate]], dict[str, Review]] | None = None) -> Result:
    account = Account(market, params, rules)
    days = market.panel.close.index
    first, last = days.searchsorted(Timestamp(start)), days.searchsorted(Timestamp(end), side="right") - 1
    for i in range(first, last + 1):
        account.at_open(i)
        account.at_close(i)
        if i < last:
            account.decide(i, review)
    return account.result()
