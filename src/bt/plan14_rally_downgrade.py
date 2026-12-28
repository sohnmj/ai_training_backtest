"""Replay stronger rally budgets and opening risk reductions on a downgrade."""
import csv
import json
import math
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_compare import PERIODS, kospi_regimes, load_cross_check
from bt.plan14_eight_day import CROSS_CHECK, STRONG, instrument_engine, settings, write_table
from bt.plan14_five_percent_check import candidate_variants
from bt.plan14_rally_account_cap import INITIAL_CASH, defense_rate, summarize as base_summary
from bt.plan14_rally_regime_cap import OUTPUT as REFERENCE
from bt.plan14_rally_sizing import short_stop_order

OUTPUT = ROOT / "results" / "comparisons" / "14차_강한상승10_국면종료감액"
BASE = "고정 3% · 거래 0.5%"
SIX = "강한 상승 6% · 거래 0.5% · 감액 없음"
POLICIES = {
    BASE: (0.03, 0.005, False),
    SIX: (0.06, 0.005, False),
    "강한 상승 6% · 거래 0.5% · 감액": (0.06, 0.005, True),
    "강한 상승 10% · 거래 0.5% · 감액": (0.10, 0.005, True),
    "강한 상승 6% · 거래 0.7% · 감액": (0.06, 0.007, True),
    "강한 상승 10% · 거래 0.7% · 감액": (0.10, 0.007, True),
}


def reduce_positions(positions, series, trade_day, cash, cost_rate, scores, reduce_individual):
    """Sell whole shares at the opening price before new orders; retain existing stop prices."""
    opens, marks = {}, {}
    for code, pos in positions.items():
        stock = series[code]
        idx = stock["d2i"].get(trade_day)
        marks[code] = stock["o"][idx] if idx is not None else pos["entry_price"]
        if idx is not None and stock["o"][idx] > 0 and stock["v"][idx] > 0:
            opens[code] = stock["o"][idx]
    # The conservative equity floor includes fees even if all remaining shares were sold.
    closeout_nav = cash + sum(pos["qty"] * marks[code] * (1 - cost_rate) for code, pos in positions.items())
    account_target = closeout_nav * 0.03
    individual_target = closeout_nav * 0.005
    risk_left = sum(pos["planned_risk"] for pos in positions.values())
    sales = []

    def sell_shares(code, budget_excess, reason):
        nonlocal cash, risk_left
        if budget_excess <= 1e-8:
            return
        position = positions[code]
        per_share = position["planned_risk"] / position["qty"]
        if per_share <= 0:
            return
        qty = min(position["qty"], math.ceil(budget_excess / per_share - 1e-10))
        if not qty:
            return
        price = opens[code]
        freed = qty * per_share
        cash += qty * price * (1 - cost_rate)
        risk_left -= freed
        position["qty"] -= qty
        position["planned_risk"] = position["qty"] * per_share
        full_exit = position["qty"] == 0
        sales.append((code, qty, price, freed, reason, full_exit,
                      price * (1 - cost_rate) > position["entry_price"] * (1 + cost_rate)))
        if full_exit:
            del positions[code]

    ranked = sorted(opens, key=lambda code: (scores.get(code, -1), code))
    if reduce_individual:
        for code in ranked:
            sell_shares(code, positions[code]["planned_risk"] - individual_target, "거래당 0.5% 복귀")
    for code in ranked:
        if risk_left <= account_target + 1e-8:
            break
        if code in positions:
            sell_shares(code, risk_left - account_target, "계좌 3% 복귀")
    return cash, sales


def downgrade_runner(engine):
    engine.reduce_positions = reduce_positions
    return instrument_engine(engine, [
        ("    equity_curve = []", "    equity_curve = []\n    trim_trace = []\n    daily_risk = []\n    seen_strong = False"),
        ("        # 3. Compute start-of-day equity (at today's open for held positions)",
         "        strong = pre['regimes'][sd] == '강한 상승'\n"
         "        account_cap = cfg['strong_cap'] if strong else 0.03\n"
         "        trade_cap = cfg['strong_trade_risk'] if strong else 0.005\n"
         "        reducing = cfg['trim'] and seen_strong and not strong\n"
         "        seen_strong |= strong\n"
         "        reserved_before_trim = sum(p['planned_risk'] for p in positions.values())\n"
         "        if reducing:\n"
         "            cash, reduced = reduce_positions(positions, series, td, cash, cost_rate, pre['trim_scores'][sd],\n"
         "                                             cfg['strong_trade_risk'] > 0.005)\n"
         "            for code, qty, price, freed, reason, full, win in reduced:\n"
         "                trim_trace.append((td, code, qty, price, freed, reason))\n"
         "                total_closed += full\n"
         "                total_wins += full and win\n"
         "        # 3. Compute start-of-day equity (at today's open for held positions)"),
        ("        used_risk = sum(p[\"planned_risk\"] for p in positions.values())",
         "        used_risk = sum(p[\"planned_risk\"] for p in positions.values())\n        reserved_after_trim = used_risk\n"
         "        largest_after_trim = max((p['planned_risk'] for p in positions.values()), default=0.0)"),
        ("            rem_acct_risk = max(0.0, nav * 0.03 - used_risk)",
         "            rem_acct_risk = max(0.0, nav * account_cap - used_risk)"),
        ("trade_risk_lim = min(nav * cfg['trade_risk'], rem_acct_risk)",
         "trade_risk_lim = min(nav * trade_cap, rem_acct_risk)"),
        ("rem_acct_risk < nav * cfg['trade_risk']", "rem_acct_risk < nav * trade_cap"),
        ("        buy_counts_per_day.append(buys_today)",
         "        buy_counts_per_day.append(buys_today)\n"
         "        daily_risk.append((td, account_cap, trade_cap, reducing, reserved_before_trim / nav,\n"
         "                           reserved_after_trim / nav, largest_after_trim / nav, used_risk / nav, buys_today))"),
        ("        \"events\": events,", "        \"events\": events,\n        \"equity_curve\": equity_curve,\n"
         "        \"trim_trace\": trim_trace,\n        \"daily_risk\": daily_risk,"),
    ])


def summarize(windows, daily):
    summary, paired, defense, trims = {}, {}, {}, {}
    for band in ("상승", "하락"):
        summary[band], paired[band], defense[band], trims[band] = {}, {}, {}, {}
        for year in ("2025", "2026", "전체"):
            rows = [r for r in windows if r["band"] == band and (r["year"] == year or year == "전체")]
            base = {r["start"]: r["ret8"] for r in rows if r["policy"] == BASE}
            summary[band][year], paired[band][year] = {}, {}
            for name in POLICIES:
                pool = [r for r in rows if r["policy"] == name]
                summary[band][year][name] = base_summary(pool, band == "하락")
                delta = [r["ret8"] - base[r["start"]] for r in pool]
                counts = Counter(1 if value > 1e-9 else -1 if value < -1e-9 else 0 for value in delta)
                paired[band][year][name] = {
                    "ahead": counts[1], "behind": counts[-1], "ties": counts[0],
                    "mean_delta_pp": mean(delta), "median_delta_pp": median(delta),
                }
        for name in POLICIES:
            sample = [row for row in daily if row["band"] == band and row["policy"] == name]
            losses = [row for row in sample if row["index_pct"] < 0]
            strat, index = ([row[key] for row in losses] for key in ("strategy_pct", "index_pct"))
            defense[band][name] = {"count": len(losses), "strategy_mean": mean(strat), "index_mean": mean(index),
                                   "defense_rate": defense_rate(strat, index)}
            trims[band][name] = {
                "days_with_reduction": sum(row["trim_orders"] > 0 for row in sample),
                "reduction_orders": sum(row["trim_orders"] for row in sample),
                "at_3pct_after_trim_still_over": sum(
                    row["reducing"] and row["reserved_after_trim_pct"] > 3.0000001 for row in sample),
                "at_0_5pct_after_trim_still_over": sum(
                    POLICIES[name][1] > 0.005 and row["reducing"] and row["largest_after_trim_pct"] > 0.5000001
                    for row in sample),
            }
    return summary, paired, defense, trims


def compare():
    engine = load_cross_check()
    earlier = json.loads((REFERENCE / "검산.json").read_text(encoding="utf-8"))
    paths = [Path(engine.__file__)]
    paths.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    assert all(digest == earlier["input_sha256"][name] for name, digest in hashes.items())
    reference = REFERENCE / "상승·하락_구간별_성과.csv"
    hashes["선행_상승하락_구간별_성과.csv"] = sha256(reference.read_bytes()).hexdigest()
    with reference.open(encoding="utf-8-sig", newline="") as file:
        previous = {(row["start"], row["policy"]): row for row in csv.DictReader(file) if row["policy"] != "고정 6%"}
    seeds = [row for row in previous.values() if row["policy"] == "고정 3%"]
    assert Counter(row["band"] for row in seeds) == {"상승": 85, "하락": 56}
    source = engine.load_data()
    market = engine.precompute_series(source[1]["KOSPI"])
    regimes = kospi_regimes(market)
    run = downgrade_runner(engine)
    names = {row["code"]: row["name"] for row in source[0]}
    windows, daily, reductions = [], [], []
    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        base = candidate_variants(engine, pre, regimes, source[3], fin_year)[0]["baseline"]
        orders = short_stop_order(pre, base)
        trim_scores = {signal: engine.score_day(pre["daily_raw"].get(signal, {}), CROSS_CHECK)
                       for signal, _ in pre["sig_days"]}
        offsets = {trade: i for i, (_, trade) in enumerate(pre["sig_days"])}
        for ref in (row for row in seeds if row["year"] == year):
            seed = ref["start"]
            days = pre["sig_days"][offsets[seed]:offsets[seed] + 8]
            assert len(days) == 8 and days[-1][1] == ref["end"]
            sliced = {**pre, "candidate_days": orders, "sig_days": days, "regimes": regimes, "trim_scores": trim_scores}
            for name, (strong_cap, strong_trade_risk, trim) in POLICIES.items():
                outcome = run(sliced, {**settings("current"), "strong_cap": strong_cap,
                                       "strong_trade_risk": strong_trade_risk, "trim": trim})
                meta = {"year": year, "start": seed, "end": ref["end"], "band": ref["band"], "policy": name}
                row = {**meta, "index": float(ref["index"]), "ret8": outcome["cum_ret"], "mdd": -outcome["mdd"],
                       "avg_stock": outcome["avg_w"], "buys": outcome["buys"], "trims": len(outcome["trim_trace"]),
                       "account_blocks": outcome["reasons"].get("계좌위험 잔여 부족", 0)}
                source_policy = "강한 상승에만 6%" if name == SIX else name
                expected = previous.get((seed, source_policy))
                if expected:
                    for key in ("ret8", "mdd", "avg_stock", "buys", "account_blocks"):
                        assert row[key] == float(expected[key]), (seed, name, key)
                windows.append(row)
                date_counts = Counter(trace[0] for trace in outcome["trim_trace"])
                for day, code, qty, price, released, reason in outcome["trim_trace"]:
                    reductions.append({**meta, "date": day, "code": code, "name": names[code], "qty": qty,
                                       "sell_open": price, "reserved_risk_released": released, "reason": reason})
                prior_nav = INITIAL_CASH
                for (signal, date), nav, trace in zip(days, outcome["equity_curve"], outcome["daily_risk"], strict=True):
                    trace_date, cap, trade_cap, reducing, before, after, largest, reserved, buys = trace
                    assert date == trace_date
                    index_ret = 100 * (market["c"][market["d2i"][date]] / market["c"][market["d2i"][signal]] - 1)
                    daily.append({**meta, "date": date, "signal_mode": regimes[signal],
                                  "index_pct": index_ret, "strategy_pct": 100 * (nav / prior_nav - 1),
                                  "account_cap_pct": 100 * cap, "trade_cap_pct": 100 * trade_cap, "reducing": reducing,
                                  "reserved_before_pct": 100 * before, "reserved_after_trim_pct": 100 * after,
                                  "largest_after_trim_pct": 100 * largest, "reserved_after_orders_pct": 100 * reserved, "buys": buys, "trim_orders": date_counts[date]})
                    prior_nav = nav
        print(f"{year}: fixed 3% and original 6% switch reproduced; downgrade variants finished.", flush=True)

    statistics, paired, defense, trims = summarize(windows, daily)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "상승·하락_구간별_성과.csv", windows)
    write_table(OUTPUT / "일별_한도와_위험.csv", daily)
    if reductions:
        write_table(OUTPUT / "국면종료_감액체결.csv", reductions)
    payload = {"windows": statistics, "paired": paired, "down_index_days": defense, "reductions": trims, "input_sha256": hashes}
    (OUTPUT / "검산.json").write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                                     encoding="utf-8")
    print(json.dumps({"up": statistics["상승"]["전체"], "down": statistics["하락"]["전체"], "reductions": trims},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    compare()
