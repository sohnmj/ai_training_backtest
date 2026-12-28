"""Compare account risk 3% and 4% for shorter-stop leader priority, including downside windows."""
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_compare import PERIODS, kospi_regimes, load_cross_check
from bt.plan14_eight_day import instrument_engine, settings, write_table
from bt.plan14_five_percent_check import OUTPUT as HISTORY, candidate_variants
from bt.plan14_rally_sizing import OUTPUT as SIZING, short_stop_order

OUTPUT = ROOT / "results" / "comparisons" / "14차_계좌위험3대4_상하방"
CAPS = (0.03, 0.04)
INITIAL_CASH = 100_000_000


def account_cap_runner(engine):
    return instrument_engine(engine, [
        ("            rem_acct_risk = max(0.0, nav * 0.03 - used_risk)",
         "            rem_acct_risk = max(0.0, nav * cfg['account_risk'] - used_risk)"),
        ("        \"events\": events,", "        \"events\": events,\n        \"equity_curve\": equity_curve,"),
    ])


def defense_rate(strategy, index):
    strategy_mean, index_mean = mean(strategy), mean(index)
    if not index_mean < 0:
        raise ValueError("The loss-defense rate requires a negative market average.")
    return 100 * (strategy_mean - index_mean) / abs(index_mean)


def summarize(sample, downside):
    result = {
        "windows": len(sample), "stock": mean(r["avg_stock"] for r in sample),
        "index_mean": mean(r["index"] for r in sample), "median_return": median(r["ret8"] for r in sample),
        "mean_return": mean(r["ret8"] for r in sample), "median_mdd": median(r["mdd"] for r in sample),
        "worst_mdd": max(r["mdd"] for r in sample), "positive_5": sum(r["ret8"] >= 5 for r in sample),
        "buys": sum(r["buys"] for r in sample), "loss_windows": sum(r["ret8"] < 0 for r in sample),
        "risk_blocks": sum(r["account_blocks"] for r in sample),
    }
    if downside:
        result["defense_rate"] = defense_rate([r["ret8"] for r in sample], [r["index"] for r in sample])
    return result


def compare():
    engine = load_cross_check()
    earlier = json.loads((HISTORY / "검산.json").read_text(encoding="utf-8"))
    files = [Path(engine.__file__)]
    files.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in files}
    if any(digest != earlier["input_sha256"][name] for name, digest in hashes.items()):
        raise RuntimeError("The cache or the original engine changed since the previous replay.")
    history_file = HISTORY / "구간별_성과.csv"
    prior_file = SIZING / "구간별_비교.csv"
    hashes["319개_시작일.csv"] = sha256(history_file.read_bytes()).hexdigest()
    hashes["짧은손절_85개_선행검산.csv"] = sha256(prior_file.read_bytes()).hexdigest()
    with history_file.open(encoding="utf-8-sig", newline="") as file:
        selected = [r for r in csv.DictReader(file) if r["side"] == "baseline" and abs(float(r["kospi_ret8"])) > 5]
    with prior_file.open(encoding="utf-8-sig", newline="") as file:
        prior = {r["start"]: r for r in csv.DictReader(file) if r["side"] == "shorter_stop"}
    assert len(prior) == sum(float(row["kospi_ret8"]) > 5 for row in selected) == 85
    assert sum(float(row["kospi_ret8"]) < -5 for row in selected) == 56

    source = engine.load_data()
    market = engine.precompute_series(source[1]["KOSPI"])
    regimes = kospi_regimes(market)
    run = account_cap_runner(engine)
    all_windows, market_down_days = [], []
    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        baseline = candidate_variants(engine, pre, regimes, source[3], fin_year)[0]["baseline"]
        orders = short_stop_order(pre, baseline)
        starts = {trade: i for i, (_, trade) in enumerate(pre["sig_days"])}
        for ref in (row for row in selected if row["year"] == year):
            seed = ref["start"]
            days = pre["sig_days"][starts[seed]:starts[seed] + 8]
            assert len(days) == 8 and days[-1][1] == ref["end"]
            band = "상승" if float(ref["kospi_ret8"]) > 5 else "하락"
            for cap in CAPS:
                stats = run({**pre, "candidate_days": orders, "sig_days": days},
                            {**settings("current"), "account_risk": cap})
                if cap == 0.03 and band == "상승":
                    expected = prior[seed]
                    for key, value in (("ret8", stats["cum_ret"]), ("mdd", -stats["mdd"]), ("avg_stock", stats["avg_w"])):
                        assert float(expected[key]) == value
                    assert int(expected["buys"]) == stats["buys"]
                meta = {"year": year, "start": seed, "end": ref["end"], "band": band, "cap": int(cap * 100)}
                all_windows.append({
                    **meta, "index": float(ref["kospi_ret8"]), "ret8": stats["cum_ret"],
                    "mdd": -stats["mdd"], "avg_stock": stats["avg_w"], "buys": stats["buys"],
                    "account_blocks": stats["reasons"].get("계좌위험 잔여 부족", 0),
                })
                prev_equity = INITIAL_CASH
                for (signal, date), nav in zip(days, stats["equity_curve"], strict=True):
                    i = market["d2i"][date]
                    j = market["d2i"][signal]
                    index_return = 100 * (market["c"][i] / market["c"][j] - 1)
                    strategy_return = 100 * (nav / prev_equity - 1)
                    if index_return < 0:
                        market_down_days.append({**meta, "date": date, "signal_regime": regimes[signal],
                                                 "index_pct": index_return, "strategy_pct": strategy_return})
                    prev_equity = nav
        print(f"{year}: paired account-cap outcomes complete.", flush=True)

    summary, paired = {}, {}
    for band in ("상승", "하락"):
        summary[band], paired[band] = {}, {}
        for year in ("2025", "2026", "전체"):
            sample = [row for row in all_windows if row["band"] == band and (row["year"] == year or year == "전체")]
            summary[band][year] = {cap: summarize([row for row in sample if row["cap"] == cap], band == "하락")
                                   for cap in (3, 4)}
            a = {row["start"]: row["ret8"] for row in sample if row["cap"] == 3}
            diffs = [row["ret8"] - a[row["start"]] for row in sample if row["cap"] == 4]
            signs = Counter(1 if v > 1e-9 else -1 if v < -1e-9 else 0 for v in diffs)
            paired[band][year] = {"4pct_ahead": signs[1], "3pct_ahead": signs[-1], "ties": signs[0],
                                  "median_delta_pp": median(diffs), "mean_delta_pp": mean(diffs)}

    day_metrics = {}
    for band in ("상승", "하락"):
        day_metrics[band] = {}
        for cap in (3, 4):
            sample = [r for r in market_down_days if r["band"] == band and r["cap"] == cap]
            strat = [r["strategy_pct"] for r in sample]
            index = [r["index_pct"] for r in sample]
            day_metrics[band][cap] = {"cumulative_observations": len(sample), "index_mean": mean(index),
                                      "strategy_mean": mean(strat), "defense_rate": defense_rate(strat, index)}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "상승·하락_구간별_성과.csv", all_windows)
    write_table(OUTPUT / "코스피하락일_원표.csv", market_down_days)
    data = {"windows": summary, "paired": paired, "down_index_days": day_metrics, "input_sha256": hashes}
    (OUTPUT / "검산.json").write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                                     encoding="utf-8")
    print(json.dumps({band: summary[band]["전체"] for band in summary} | {"down_days": day_metrics},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    compare()
