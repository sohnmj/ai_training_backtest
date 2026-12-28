"""Isolate a lower leader cutoff and higher chart weight in the plan-14 eight-day replay."""
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_breakout_gap_ab import OUTPUT as REFERENCE
from bt.plan14_breakout_gap_compare import promote_breakouts, summarize
from bt.plan14_compare import CROSS_CHECK, PERIODS, is_leader, kospi_regimes, load_cross_check
from bt.plan14_eight_day import HORIZONS, STRONG, annual_profit_and_equity_proxy, candidate_tables, settings, write_table
from bt.plan14_trade_attribution import audit_engine, trade_rows

OUTPUT = ROOT / "results" / "comparisons" / "14차_5퍼_차트비중"
CASES = {
    "baseline": (65, (40, 30, 30)),
    "cutoff": (60, (40, 30, 30)),
    "chart": (65, (30, 40, 30)),
    "both": (60, (30, 40, 30)),
}
TARGET = 5.0


def candidate_variants(engine, pre, regimes, financials, financial_year):
    """Only the leader route receives modified scores or cutoff."""
    current = candidate_tables(engine, pre, regimes, {}, financials, financial_year)[0]["current"]
    variants = {name: {} for name in CASES}
    base_scores = {}
    actual_scores = {name: {} for name in CASES}
    for day, eligible in pre["daily_raw"].items():
        existing = current.get(day, [])
        if regimes[day] != STRONG:
            for name in CASES:
                variants[name][day] = existing
                actual_scores[name][day] = {}
            base_scores[day] = {}
            continue

        old_scores = engine.score_day(eligible, CROSS_CHECK)
        chart_scores = engine.score_day(eligible, {**CROSS_CHECK, "weights": (30.0, 40.0, 30.0)})
        base_scores[day] = old_scores
        base_pullbacks = [row for row in existing if row[1] == "눌림"]
        taken = {row[0] for row in base_pullbacks}
        leaders = [
            code for code, info in eligible.items()
            if code not in taken and info["long_trend"]
            and annual_profit_and_equity_proxy(financials, code, financial_year) is None
            and is_leader(pre, day, code)
        ]
        for name, (cutoff, weights) in CASES.items():
            leader_scores = chart_scores if weights[1] == 40 else old_scores
            effective_scores = {code: old_scores[code] for code in taken}
            effective_scores.update({code: leader_scores[code] for code in leaders if code in leader_scores})
            candidates = base_pullbacks + [(code, "주도주", 0) for code in leaders if leader_scores.get(code, -1) >= cutoff]
            candidates.sort(key=lambda row: (-effective_scores[row[0]], -eligible[row[0]]["amt20"], row[0]))
            variants[name][day] = candidates
            actual_scores[name][day] = effective_scores
        assert variants["baseline"][day] == existing

    return ({name: promote_breakouts(orders, pre, regimes)[0] for name, orders in variants.items()},
            base_scores, actual_scores)


def summarize_case(rows):
    last = summarize(rows, 8)
    last.update({f"median_ret{n}": summarize(rows, n)["median_return"] for n in HORIZONS[:2]})
    values = [row["ret8"] for row in rows]
    last["best_return"] = max(values)
    last["best_start"] = max(rows, key=lambda row: row["ret8"])["start"]
    last["target_count"] = sum(ret >= TARGET for ret in values)
    last["target_pct"] = 100 * last["target_count"] / len(rows)
    last["avg_stock"] = mean(row["avg_stock"] for row in rows)
    nonoverlap = [row for row in rows if row["nonoverlap"]]
    last["nonoverlap_count"] = len(nonoverlap)
    last["nonoverlap_median"] = median(row["ret8"] for row in nonoverlap)
    last["nonoverlap_target_count"] = sum(row["ret8"] >= TARGET for row in nonoverlap)
    return last


def compare():
    engine = load_cross_check()
    saved = json.loads((REFERENCE / "검산.json").read_text(encoding="utf-8"))
    ref_path = REFERENCE / "구간별_성과.csv"
    paths = [Path(engine.__file__)]
    paths.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    if any(saved["input_sha256"][key] != value for key, value in hashes.items()):
        raise RuntimeError("The original engine, prices or financial inputs changed.")
    hashes["갭유지_선행_구간별성과.csv"] = sha256(ref_path.read_bytes()).hexdigest()
    with ref_path.open(encoding="utf-8-sig", newline="") as file:
        reference = [row for row in csv.DictReader(file) if row["side"] == "capped"]
    assert len(reference) == 319
    source = engine.load_data()
    names = {row["code"]: row["name"] for row in source[0]}
    market = engine.precompute_series(source[1]["KOSPI"])
    regimes = kospi_regimes(market)
    run = audit_engine(engine)
    config = {**settings("current"), "candidate_cap": 20, "position_cap": 10}

    windows, fills = [], []
    activity = {}
    for year, start, end, financial_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, financial_year)
        orders, base_scores, actual_scores = candidate_variants(engine, pre, regimes, source[3], financial_year)
        index = {trade: i for i, (_, trade) in enumerate(pre["sig_days"])}
        activity[year] = {
            name: {
                "candidate_signals": sum(len(rows) for rows in by_day.values()),
                "changed_order_days": sum(rows != orders["baseline"][day] for day, rows in by_day.items()),
            }
            for name, by_day in orders.items()
        }
        for ordinal, ref in enumerate(row for row in reference if row["year"] == year):
            first = index[ref["start"]]
            days = pre["sig_days"][first:first + 8]
            assert len(days) == 8 and days[-1][1] == ref["end"]
            signal_by_buy = {buy: signal for signal, buy in days}
            index_origin = market["c"][market["d2i"][days[0][0]]]
            closes = [market["c"][market["d2i"][buy]] for _, buy in days]
            for name, by_day in orders.items():
                stats = {}
                row = {"year": year, "start": ref["start"], "end": ref["end"], "side": name,
                       "nonoverlap": int(ordinal % 8 == 0)}
                for horizon in HORIZONS:
                    stats = run({**pre, "candidate_days": by_day, "sig_days": days[:horizon]}, config)
                    peak, drawdown = index_origin, 0.0
                    for price in closes[:horizon]:
                        peak = max(peak, price)
                        drawdown = max(drawdown, 1 - price / peak)
                    row.update({f"ret{horizon}": stats["cum_ret"], f"mdd{horizon}": -stats["mdd"],
                                f"buys{horizon}": stats["buys"],
                                f"kospi_ret{horizon}": 100 * (closes[horizon - 1] / index_origin - 1),
                                f"kospi_mdd{horizon}": 100 * drawdown})
                    if name == "baseline":
                        for metric in ("ret", "mdd", "buys"):
                            key = f"{metric}{horizon}"
                            assert row[key] == float(ref[key])
                row["avg_stock"] = stats["avg_w"]
                windows.append(row)
                for (date, code), trade in trade_rows(stats).items():
                    if trade["route"] != "주도주":
                        continue
                    signal = signal_by_buy[date]
                    fills.append({"year": year, "start": ref["start"], "side": name, "signal": signal,
                                  "buy": date, "code": code, "name": names[code], "sell": trade["sell"],
                                  "base_score": base_scores[signal].get(code), "score": actual_scores[name][signal][code],
                                  "entry_price": trade["entry_price"], "qty": trade["qty"],
                                  "paid": trade["paid"], "pnl": trade["pnl"], "exit_reason": trade["exit_reason"]})
        print(f"{year}: matching starts and baseline reproduced.", flush=True)

    summary, paired, lower_score, benchmark = {}, {}, {}, {}
    for year in ("2025", "2026", "전체"):
        scoped = [row for row in windows if row["year"] == year or year == "전체"]
        summary[year] = {name: summarize_case([row for row in scoped if row["side"] == name]) for name in CASES}
        paired[year], lower_score[year] = {}, {}
        index_sample = [row for row in scoped if row["side"] == "baseline"]
        baseline = {row["start"]: row["ret8"] for row in index_sample}
        benchmark[year] = {
            "count": len(index_sample),
            **{f"median_ret{n}": median(row[f"kospi_ret{n}"] for row in index_sample) for n in HORIZONS},
            "mean_return": mean(row["kospi_ret8"] for row in index_sample),
            "best_return": max(row["kospi_ret8"] for row in index_sample),
            "median_mdd": median(row["kospi_mdd8"] for row in index_sample),
            "worst_mdd": max(row["kospi_mdd8"] for row in index_sample),
            "target_count": sum(row["kospi_ret8"] >= TARGET for row in index_sample),
            "nonoverlap_target_count": sum(row["kospi_ret8"] >= TARGET and row["nonoverlap"] for row in index_sample),
        }
        for name in CASES:
            sample = [row for row in scoped if row["side"] == name]
            diffs = [row["ret8"] - baseline[row["start"]] for row in sample]
            counts = Counter(1 if diff > 1e-9 else -1 if diff < -1e-9 else 0 for diff in diffs)
            paired[year][name] = {"ahead": counts[1], "behind": counts[-1], "ties": counts[0],
                                  "mean_delta_pp": mean(diffs),
                                  "ahead_vs_kospi": sum(row["ret8"] > row["kospi_ret8"] + 1e-9 for row in sample),
                                  "median_excess_vs_kospi": median(row["ret8"] - row["kospi_ret8"] for row in sample)}
            trades = [trade for trade in fills if trade["side"] == name and (trade["year"] == year or year == "전체")
                      and (trade["base_score"] is None or trade["base_score"] < 65)]
            lower_score[year][name] = {"buys": len(trades), "pnl": sum(trade["pnl"] for trade in trades),
                                       "wins": sum(trade["pnl"] > 0 for trade in trades)}
    payload = {"summary": summary, "paired": paired, "activity": activity, "kospi": benchmark,
               "leader_trades_below_original_65": lower_score, "input_sha256": hashes}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "구간별_성과.csv", windows)
    write_table(OUTPUT / "주도주_거래별_손익.csv", fills)
    (OUTPUT / "검산.json").write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                                     encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    compare()
