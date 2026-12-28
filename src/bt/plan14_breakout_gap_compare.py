"""Replay only plan 14 and its breakout priority with the upper opening-gap screen off."""
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_compare import PERIODS, kospi_regimes, load_cross_check
from bt.plan14_eight_day import HORIZONS, STRONG, candidate_tables, instrument_engine, settings, write_table

REFERENCE = ROOT / "results" / "comparisons" / "14차_8거래일_검산"
OUTPUT = ROOT / "results" / "comparisons" / "14차_신고가우선_갭제한해제"
ARMS = ("current", "breakout_priority")


def qualifies(stock, signal_day):
    at = stock["d2i"][signal_day]
    if at < 20:
        return False
    highs = stock["h"][at - 20:at]
    if stock["c"][at] <= max(highs):
        return False
    values = [stock["c"][i] * stock["v"][i] for i in range(at - 20, at)]
    return stock["c"][at] * stock["v"][at] > mean(values)


def promote_breakouts(probable, pre, regimes):
    """Sort the leader subsequence stably, leaving every pullback slot in place."""
    ordered, breakout_by_day = {}, {}
    for day, rows in probable.items():
        leaders = [row for row in rows if row[1] == "주도주"]
        flagged = {code for code, _, _ in leaders if regimes[day] == STRONG and qualifies(pre["series"][code], day)}
        ordered_leaders = iter(sorted(leaders, key=lambda row: row[0] not in flagged))
        ordered[day] = [next(ordered_leaders) if row[1] == "주도주" else row for row in rows]
        assert {row[0] for row in ordered[day]} == {row[0] for row in rows}
        assert [row[0] for row in ordered[day] if row[1] == "눌림"] == [row[0] for row in rows if row[1] == "눌림"]
        breakout_by_day[day] = flagged
    return ordered, breakout_by_day


def gap_open_engine(engine):
    # Only drop the positive price-gap screening. Preserve the 60-day and sizing checks.
    upper_gap_block = (
        "            if open_p > prev_c * 1.03:\n"
        "                counters['상승 갭 +3% 초과'] += 1\n"
        "                continue\n"
    )
    return instrument_engine(engine, [(upper_gap_block, "")])


def summarize(sample, n):
    returns = [row[f"ret{n}"] for row in sample]
    mdds = [row[f"mdd{n}"] for row in sample]
    empty = sum(row[f"buys{n}"] == 0 for row in sample)
    return {
        "median_return": median(returns), "mean_return": mean(returns),
        "median_mdd": median(mdds), "worst_mdd": max(mdds),
        "no_buy": empty, "no_buy_pct": 100 * empty / len(sample),
        "window_count": len(sample), "new_buys": sum(row[f"buys{n}"] for row in sample),
    }


def compare():
    engine = load_cross_check()
    old = json.loads((REFERENCE / "검산.json").read_text(encoding="utf-8"))
    prior_rows = REFERENCE / "구간별_성과.csv"
    paths = [Path(engine.__file__), prior_rows]
    paths.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    for name, digest in hashes.items():
        if name != prior_rows.name and old["input_sha256"][name] != digest:
            raise RuntimeError(f"Previous comparison used a different input: {name}")

    with prior_rows.open(encoding="utf-8-sig", newline="") as file:
        reference = [row for row in csv.DictReader(file) if row["side"] == "current"]
    assert len(reference) == 319
    source = engine.load_data()
    index = engine.precompute_series(source[1]["KOSPI"])
    regimes = kospi_regimes(index)
    run = gap_open_engine(engine)
    config = settings("current")

    rows, fills = [], []
    operation_counts = {}
    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        original = candidate_tables(engine, pre, regimes, {}, source[3], fin_year)[0]["current"]
        priority, flags = promote_breakouts(original, pre, regimes)
        affected_days = {day for day in original if original[day] != priority[day]}
        order_ranks = {
            side: {day: {code: rank for rank, (code, _, _) in enumerate(order, 1)} for day, order in orders.items()}
            for side, orders in (("current", original), ("breakout_priority", priority))
        }
        day_index = {trade: offset for offset, (_, trade) in enumerate(pre["sig_days"])}
        operation_counts[year] = {
            "candidate_signal_days": sum(bool(candidates) for candidates in flags.values()),
            "candidate_count": sum(len(candidates) for candidates in flags.values()),
            "days_reordered": len(affected_days),
            "windows_with_reordered_day": 0,
        }
        for ref in (row for row in reference if row["year"] == year):
            first = day_index[ref["start"]]
            longest = pre["sig_days"][first:first + 8]
            if len(longest) != 8 or longest[-1][1] != ref["end"]:
                raise RuntimeError(f"Window differs from previous comparison: {ref['start']}")
            may_change = any(signal in affected_days for signal, _ in longest)
            operation_counts[year]["windows_with_reordered_day"] += int(may_change)
            signal_by_order = {trade: signal for signal, trade in longest}
            paired = []
            for side, orders in (("current", original), ("breakout_priority", priority)):
                row = {"year": year, "start": ref["start"], "end": ref["end"], "side": side,
                       "priority_possible": int(may_change)}
                for n in HORIZONS:
                    stats = run({**pre, "candidate_days": orders, "sig_days": longest[:n], "trace": n == 8}, config)
                    row.update({f"ret{n}": stats["cum_ret"], f"mdd{n}": -stats["mdd"], f"buys{n}": stats["buys"]})
                buys = [(date, code, route, price, prev) for date, code, route, price, prev in stats["events"]
                        if route.startswith("매수 ")]
                assert len(buys) == row["buys8"]
                for date, code, route, price, prev in buys:
                    signal = signal_by_order[date]
                    fills.append({
                        "year": year, "start": ref["start"], "side": side, "signal": signal, "buy": date,
                        "code": code, "route": route, "price": price, "previous_close": prev,
                        "gap_pct": (price / prev - 1) * 100, "previous_gap_screen": int(price > prev * 1.03),
                        "breakout_priority_qualified": int(code in flags.get(signal, set())),
                        "current_rank": order_ranks["current"][signal][code],
                        "priority_rank": order_ranks["breakout_priority"][signal][code],
                    })
                row["gap_buys8"] = sum(price > prev * 1.03 for _, _, _, price, prev in buys)
                rows.append(row)
                paired.append(row)
            if not may_change:
                for n in HORIZONS:
                    for metric in ("ret", "mdd", "buys"):
                        assert paired[0][f"{metric}{n}"] == paired[1][f"{metric}{n}"]
        print(f"{year}: {sum(r['year'] == year for r in reference)} paired starts completed", flush=True)

    summary, paired_stats = {}, {}
    for group in ("2025", "2026", "전체"):
        scoped = [row for row in rows if row["year"] == group or group == "전체"]
        summary[group] = {
            side: {n: summarize([row for row in scoped if row["side"] == side], n) for n in HORIZONS}
            for side in ARMS
        }
        compare_by_start = {side: {row["start"]: row["ret8"] for row in scoped if row["side"] == side} for side in ARMS}
        delta = [value - compare_by_start["current"][date] for date, value in compare_by_start["breakout_priority"].items()]
        counts = Counter(1 if x > 1e-9 else -1 if x < -1e-9 else 0 for x in delta)
        paired_stats[group] = {
            "priority_ahead": counts[1], "current_ahead": counts[-1], "ties": counts[0],
            "median_difference_percentage_points": median(delta),
            "mean_difference_percentage_points": mean(delta),
        }

    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "구간별_성과.csv", rows)
    write_table(OUTPUT / "체결과_시가갭.csv", fills)
    (OUTPUT / "검산.json").write_text(json.dumps({
        "summary": summary, "paired_8d": paired_stats, "priority_activity": operation_counts, "input_sha256": hashes,
    }, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({group: {"8d_paired": paired_stats[group], **{side: summary[group][side][8] for side in ARMS}}
                      for group in summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    compare()
