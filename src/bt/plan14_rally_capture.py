"""Attribute the price-index gap in the 85 pre-existing eight-session rally windows."""
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_compare import PERIODS, kospi_regimes, load_cross_check
from bt.plan14_eight_day import settings, write_table
from bt.plan14_five_percent_check import OUTPUT as REFERENCE, candidate_variants
from bt.plan14_trade_attribution import audit_engine, trade_rows

OUTPUT = ROOT / "results" / "diagnostics" / "14차_코스피급등85_원인"
SIDES = ("baseline", "both")
CASH = 100_000_000
COST_FACTOR = 1 - 0.0015
STOP_REASONS = ("시가 손절", "장중 손절")
STRONG = "강한 상승"


def exposure_engine(engine):
    return audit_engine(engine, [
        ("    events = []", "    events = []\n    exposure = []"),
        ("        buy_counts_per_day.append(buys_today)",
         "        buy_counts_per_day.append(buys_today)\n        live_open_value = held_val_open"),
        ("                save_trade(code, pos, td, exit_p, '시가 손절')",
         "                save_trade(code, pos, td, exit_p, '시가 손절')\n"
         "                live_open_value -= pos['qty'] * op"),
        ("        equity_curve.append(eod_nav)",
         "        equity_curve.append(eod_nav)\n"
         "        exposure.append((td, live_open_value, held_val_close, eod_nav))"),
        ("        \"held_at_open\": held_at_open,",
         "        \"held_at_open\": held_at_open,\n        \"exposure\": exposure,"),
    ])


def index_gap(days, market, result, trades):
    """Reconcile index minus account via pre-entry cash, later cash and equal-notional residual."""
    at = market["d2i"]
    base = market["c"][at[days[0][0]]]
    first_buy = min((trade["buy"] for trade in trades.values()), default=None)
    prior_stock = 0.0
    pre_entry, later_cash, matched = 0.0, 0.0, 0.0
    daily = []
    for (signal, day), (record_day, open_stock, close_stock, nav) in zip(days, result["exposure"]):
        assert day == record_day
        prior_close = market["c"][at[signal]]
        open_price, close_price = market["o"][at[day]], market["c"][at[day]]
        market_over = 100 * (open_price - prior_close) / base
        market_intra = 100 * (close_price - open_price) / base
        sleeve_over = prior_stock / CASH * 100 * (open_price / prior_close - 1)
        sleeve_intra = open_stock / CASH * 100 * (close_price / open_price - 1)
        if first_buy is None or day <= first_buy:
            pre_entry += market_over
            assert abs(sleeve_over) < 1e-9
        else:
            later_cash += market_over - sleeve_over
        if first_buy is None or day < first_buy:
            pre_entry += market_intra
            assert abs(sleeve_intra) < 1e-9
        else:
            later_cash += market_intra - sleeve_intra
        matched += sleeve_over + sleeve_intra
        daily.append({
            "date": day, "overnight_stock": prior_stock, "open_stock_after_orders": open_stock,
            "close_stock": close_stock, "close_nav_before_window_end_cost": nav,
            "index_overnight_pp": market_over, "index_intraday_pp": market_intra,
            "matched_index_pp": sleeve_over + sleeve_intra,
        })
        prior_stock = close_stock
    total_market = 100 * (market["c"][at[days[-1][1]]] / base - 1)
    residual = matched - result["cum_ret"]
    assert abs(pre_entry + later_cash + residual - (total_market - result["cum_ret"])) < 1e-8
    return pre_entry, later_cash, residual, matched, daily


def leader_timing(days, market, orders, trades, regimes):
    dates = {date: i for i, (_, date) in enumerate(days, 1)}
    base = market["c"][market["d2i"][days[0][0]]]
    first_leader = min((t["buy"] for t in trades.values() if t["route"] == "주도주"), default=None)
    first_buy = min((t["buy"] for t in trades.values()), default=None)
    first_candidate = next((date for signal, date in days if any(row[1] == "주도주" for row in orders.get(signal, ()))), None)
    before_leader = (market["o"][market["d2i"][first_leader]] if first_leader
                     else market["c"][market["d2i"][days[-1][1]]])
    return {
        "first_buy": first_buy, "first_buy_day": dates.get(first_buy),
        "first_leader_buy": first_leader, "first_leader_day": dates.get(first_leader),
        "first_leader_candidate_day": dates.get(first_candidate),
        "index_before_first_leader_pct": 100 * (before_leader / base - 1),
        "strong_signal_days": sum(regimes[signal] == STRONG for signal, _ in days),
    }


def stop_marks(trades, pre, last_day, names):
    """Mark the sold quantity separately; it does not re-enter the account or alter its budget."""
    stops = []
    for trade in trades.values():
        if trade["exit_reason"] not in STOP_REASONS:
            continue
        stock = pre["series"][trade["code"]]
        at = stock["d2i"]
        day_close = stock["c"][at[trade["sell"]]]
        finish = stock["c"][at[last_day]] if last_day in at else None
        effective = trade["qty"] * COST_FACTOR
        stops.append({
            **trade, "name": names[trade["code"]],
            "stop_day_close": day_close, "last_close": finish,
            "hold_to_stop_day_close_delta": effective * (day_close - trade["exit_price"]),
            "hold_to_end_delta": effective * (finish - trade["exit_price"]) if finish is not None else None,
        })
    return stops


def summarize(windows, stops):
    count = len(windows)
    available = [row["hold_to_end_delta"] for row in stops if row["hold_to_end_delta"] is not None]
    before_leaders = [row["index_before_first_leader_pct"] for row in windows if row["first_leader_buy"]]
    leader_days = [row["first_leader_day"] for row in windows if row["first_leader_buy"]]
    return {
        "count": count,
        **{f"mean_{key}": mean(row[key] for row in windows) for key in
           ("index", "ret8", "avg_stock", "pre_entry_gap", "later_cash_gap", "same_exposure_gap", "sleeve_index")},
        "median_index": median(row["index"] for row in windows),
        "median_strategy": median(row["ret8"] for row in windows),
        "strategy_ahead": sum(row["ret8"] > row["index"] for row in windows),
        "mean_first_open_gap": mean(row["first_open_gap"] for row in windows),
        "no_strong_signal": sum(row["strong_signal_days"] == 0 for row in windows),
        "median_first_buy_day": median(row["first_buy_day"] for row in windows if row["first_buy"]),
        "first_day_buy": sum(row["first_buy_day"] == 1 for row in windows),
        "median_first_leader_day": median(leader_days) if leader_days else None,
        "first_day_leader": sum(row["first_leader_day"] == 1 for row in windows),
        "no_leader_buy": sum(row["first_leader_buy"] is None for row in windows),
        "no_leader_candidate": sum(row["first_leader_candidate_day"] is None for row in windows),
        "mean_index_before_leader_when_bought": mean(before_leaders) if before_leaders else None,
        "median_index_before_leader_when_bought": median(before_leaders) if before_leaders else None,
        "stops": len(stops), "stop_windows": sum(row["stops"] > 0 for row in windows),
        "leaders_stopped": sum(row["route"] == "주도주" for row in stops),
        "stop_exit_pnl": sum(row["pnl"] for row in stops),
        "daily_recoveries": sum(row["hold_to_stop_day_close_delta"] > 0 for row in stops),
        "daily_mark_delta_pp": sum(row["hold_to_stop_day_close_delta"] for row in stops) / CASH * 100 / count,
        "marked_at_end": len(available),
        "end_recoveries": sum(x > 0 for x in available),
        "end_worse": sum(x < 0 for x in available),
        "end_mark_delta_pp": sum(available) / CASH * 100 / count,
        "end_mark_delta_win_sum": sum(x for x in available if x > 0),
        "end_mark_delta_loss_sum": sum(x for x in available if x < 0),
    }


def compare():
    engine = load_cross_check()
    reference_path = REFERENCE / "구간별_성과.csv"
    saved = json.loads((REFERENCE / "검산.json").read_text(encoding="utf-8"))
    with reference_path.open(encoding="utf-8-sig", newline="") as file:
        source_rows = [row for row in csv.DictReader(file)
                       if row["side"] in SIDES and float(row["kospi_ret8"]) > 5]
    assert Counter(row["side"] for row in source_rows) == {"baseline": 85, "both": 85}
    paths = [Path(engine.__file__)]
    paths.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    assert all(saved["input_sha256"][name] == h for name, h in hashes.items())
    hashes["선행_구간별_성과.csv"] = sha256(reference_path.read_bytes()).hexdigest()
    source = engine.load_data()
    names = {row["code"]: row["name"] for row in source[0]}
    market = engine.precompute_series(source[1]["KOSPI"])
    regimes = kospi_regimes(market)
    run = exposure_engine(engine)
    config = {**settings("current"), "candidate_cap": 20, "position_cap": 10}
    windows, stop_ledger, daily_ledger = [], [], []

    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        variants = candidate_variants(engine, pre, regimes, source[3], fin_year)[0]
        starts = {trade: i for i, (_, trade) in enumerate(pre["sig_days"])}
        for prior in (row for row in source_rows if row["year"] == year):
            side, seed = prior["side"], prior["start"]
            first = starts[seed]
            days = pre["sig_days"][first:first + 8]
            assert len(days) == 8 and days[-1][1] == prior["end"]
            orders = variants[side]
            result = run({**pre, "candidate_days": orders, "sig_days": days}, config)
            assert float(prior["ret8"]) == result["cum_ret"]
            assert float(prior["mdd8"]) == -result["mdd"]
            assert int(prior["buys8"]) == result["buys"]
            assert float(prior["avg_stock"]) == result["avg_w"]
            trades = trade_rows(result)
            pre_entry, later_cash, residual, matched, daily = index_gap(days, market, result, trades)
            timing = leader_timing(days, market, orders, trades, regimes)
            mark = stop_marks(trades, pre, days[-1][1], names)
            meta = {"year": year, "side": side, "start": seed, "end": prior["end"],
                    "nonoverlap": int(prior["nonoverlap"])}
            windows.append({
                **meta, "index": float(prior["kospi_ret8"]), "ret8": result["cum_ret"], "avg_stock": result["avg_w"],
                "pre_entry_gap": pre_entry, "later_cash_gap": later_cash,
                "same_exposure_gap": residual, "sleeve_index": matched,
                "first_open_gap": daily[0]["index_overnight_pp"], "stops": len(mark), **timing,
            })
            stop_ledger.extend({**meta, **row} for row in mark)
            daily_ledger.extend({**meta, **row} for row in daily)
        print(f"{year}: selected reference results and each window attribution reconciled.", flush=True)

    summary = {}
    for group in ("2025", "2026", "전체"):
        summary[group] = {}
        for side in SIDES:
            sample = [row for row in windows if row["side"] == side and (row["year"] == group or group == "전체")]
            stops = [row for row in stop_ledger if row["side"] == side and (row["year"] == group or group == "전체")]
            summary[group][side] = summarize(sample, stops)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "구간별_격차분해.csv", windows)
    write_table(OUTPUT / "일별_노출_원장.csv", daily_ledger)
    write_table(OUTPUT / "손절거래_종가대조.csv", stop_ledger)
    (OUTPUT / "검산.json").write_text(json.dumps({"summary": summary, "input_sha256": hashes},
                                               ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    compare()
