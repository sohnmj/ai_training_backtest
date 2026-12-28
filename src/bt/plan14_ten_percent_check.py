"""Check the eight-session +10% target and isolate selectivity and leader name limits."""
import csv
import json
import math
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_breakout_gap_ab import PRIOR as BREAKOUT_PRIOR
from bt.plan14_breakout_gap_compare import promote_breakouts
from bt.plan14_compare import PERIODS, kospi_regimes, load_cross_check
from bt.plan14_eight_day import candidate_tables, instrument_engine, settings, write_table

REFERENCE = ROOT / "results" / "comparisons" / "14차_신고가우선_갭유지비교"
OUTPUT = ROOT / "results" / "comparisons" / "14차_10퍼_목표검산"
SCENARIOS = (
    ("현행 돌파 우선", 0.10),
    ("돌파 주도주만", 0.10),
    ("주도주 종목 15%", 0.15),
    ("주도주 종목 상한 해제", math.inf),
)


def evaluation_engine(engine):
    return instrument_engine(engine, [
        ("            max_stock_amt = nav * 0.10",
         "            max_stock_amt = nav * (cfg['leader_cap'] if route == '주도주' else 0.10)"),
        ("            counters['체결 ' + route] += 1",
         "            unconstrained = min(qty_risk, int(min(max_sector_amt, max_regime_amt, max_cash_amt) // open_p))\n"
         "            if qty < unconstrained:\n"
         "                counters['종목 상한으로 수량 감소 ' + route] += 1\n"
         "            counters['체결 ' + route] += 1"),
    ])


def prior_tail():
    samples = [
        ROOT / "results" / "comparisons" / "14차_8거래일_검산" / "구간별_성과.csv",
        BREAKOUT_PRIOR / "구간별_성과.csv",
        REFERENCE / "구간별_성과.csv",
    ]
    result = {}
    for path in samples:
        with path.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        for side in dict.fromkeys(row["side"] for row in rows):
            sample = [row for row in rows if row["side"] == side]
            maximum = max(sample, key=lambda row: float(row["ret8"]))
            result[f"{path.parent.name}/{side}"] = {
                "count": len(sample), "best_pct": float(maximum["ret8"]), "best_start": maximum["start"],
                "at_least_5_count": sum(float(row["ret8"]) >= 5 for row in sample),
                "at_least_10_count": sum(float(row["ret8"]) >= 10 for row in sample),
            }
    return result


def summarize(sample):
    best = max(sample, key=lambda row: row["ret8"])
    return {
        "count": len(sample), "median_return": median(row["ret8"] for row in sample),
        "mean_return": mean(row["ret8"] for row in sample),
        "median_mdd": median(row["mdd"] for row in sample),
        "worst_mdd": max(row["mdd"] for row in sample),
        "best_pct": best["ret8"], "best_start": best["start"], "best_window_avg_weight": best["avg_stock"],
        "at_least_5_count": sum(row["ret8"] >= 5 for row in sample),
        "at_least_10_count": sum(row["ret8"] >= 10 for row in sample),
        "no_buy": sum(row["buys"] == 0 for row in sample),
        "total_buys": sum(row["buys"] for row in sample),
        "avg_stock": mean(row["avg_stock"] for row in sample),
        "leader_name_limited": sum(row["leader_name_limited"] for row in sample),
    }


def main():
    engine = load_cross_check()
    before = json.loads((REFERENCE / "검산.json").read_text(encoding="utf-8"))
    paths = [Path(engine.__file__)]
    paths.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    if any(hashes[key] != before["input_sha256"][key] for key in hashes):
        raise RuntimeError("The original prices, financial inputs or execution engine changed.")
    ref_csv = REFERENCE / "구간별_성과.csv"
    hashes["이전_갭유지_구간별성과.csv"] = sha256(ref_csv.read_bytes()).hexdigest()
    with ref_csv.open(encoding="utf-8-sig", newline="") as file:
        reference = [row for row in csv.DictReader(file) if row["side"] == "capped"]
    assert len(reference) == 319
    source = engine.load_data()
    market = engine.precompute_series(source[1]["KOSPI"])
    regimes = kospi_regimes(market)
    run = evaluation_engine(engine)

    summaries = []
    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        original, _, _ = candidate_tables(engine, pre, regimes, {}, source[3], fin_year)
        prioritized, flags = promote_breakouts(original["current"], pre, regimes)
        selective = {
            day: [row for row in orders if row[1] != "주도주" or row[0] in flags[day]]
            for day, orders in prioritized.items()
        }
        starts = {trade: i for i, (_, trade) in enumerate(pre["sig_days"])}
        for reference_row in (row for row in reference if row["year"] == year):
            seed = reference_row["start"]
            first = starts[seed]
            days = pre["sig_days"][first:first + 8]
            assert len(days) == 8 and days[-1][1] == reference_row["end"]
            prior_close = market["c"][market["d2i"][days[0][0]]]
            last_close = market["c"][market["d2i"][days[-1][1]]]
            index_return = 100 * (last_close / prior_close - 1)
            for label, leader_cap in SCENARIOS:
                candidates = selective if label == "돌파 주도주만" else prioritized
                result = run({**pre, "candidate_days": candidates, "sig_days": days},
                             {**settings("current"), "leader_cap": leader_cap})
                if label == "현행 돌파 우선":
                    assert result["cum_ret"] == float(reference_row["ret8"])
                    assert -result["mdd"] == float(reference_row["mdd8"])
                    assert result["buys"] == int(reference_row["buys8"])
                summaries.append({
                    "year": year, "start": seed, "end": days[-1][1], "side": label,
                    "ret8": result["cum_ret"], "mdd": -result["mdd"], "kospi_ret8": index_return,
                    "buys": result["buys"], "avg_stock": result["avg_w"],
                    "leader_name_limited": result["reasons"].get("종목 상한으로 수량 감소 주도주", 0),
                })
        print(f"{year}: original gaps-on result and isolated variants checked.", flush=True)
    statistics, paired_stats, benchmark = {}, {}, {}
    for year in ("2025", "2026", "전체"):
        scoped = [row for row in summaries if row["year"] == year or year == "전체"]
        statistics[year] = {
            label: summarize([row for row in scoped if row["side"] == label]) for label, _ in SCENARIOS
        }
        baseline = {row["start"]: row["ret8"] for row in scoped if row["side"] == "현행 돌파 우선"}
        kospi = [row for row in scoped if row["side"] == "현행 돌파 우선"]
        best_index = max(kospi, key=lambda row: row["kospi_ret8"])
        benchmark[year] = {"at_least_10_count": sum(row["kospi_ret8"] >= 10 for row in kospi),
                           "best_start": best_index["start"], "best_pct": best_index["kospi_ret8"],
                           "baseline_pct": best_index["ret8"], "baseline_avg_stock": best_index["avg_stock"]}
        paired_stats[year] = {}
        for label, _ in SCENARIOS[1:]:
            diffs = [row["ret8"] - baseline[row["start"]] for row in scoped if row["side"] == label]
            freq = Counter(1 if diff > 1e-9 else -1 if diff < -1e-9 else 0 for diff in diffs)
            paired_stats[year][label] = {"ahead": freq[1], "behind": freq[-1], "ties": freq[0],
                                         "mean_delta_pp": mean(diffs)}
    payload = {"summary": statistics, "paired": paired_stats, "prior_tail": prior_tail(),
               "kospi": benchmark, "input_sha256": hashes}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "구간별_성과.csv", summaries)
    (OUTPUT / "검산.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                     encoding="utf-8")
    print(json.dumps(statistics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
