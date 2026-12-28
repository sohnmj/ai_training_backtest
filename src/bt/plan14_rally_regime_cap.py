"""Replay fixed and strong-rally-only account risk on the same up/down windows."""
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_compare import PERIODS, kospi_regimes, load_cross_check
from bt.plan14_eight_day import STRONG, instrument_engine, settings, write_table
from bt.plan14_five_percent_check import candidate_variants
from bt.plan14_rally_account_cap import INITIAL_CASH, OUTPUT as REFERENCE, defense_rate, summarize
from bt.plan14_rally_sizing import short_stop_order

OUTPUT = ROOT / "results" / "comparisons" / "14차_계좌위험_강한상승6"
POLICIES = ("고정 3%", "고정 6%", "강한 상승에만 6%")


def regime_cap_runner(engine):
    """Apply the cap to new orders; retain the existing exit rules and reserved position risk."""
    return instrument_engine(engine, [
        ("    equity_curve = []", "    equity_curve = []\n    risk_path = []"),
        ("        used_risk = sum(p[\"planned_risk\"] for p in positions.values())",
         "        used_risk = sum(p[\"planned_risk\"] for p in positions.values())\n"
         "        before_orders_risk = used_risk\n"
         "        account_cap = pre['account_cap_by_signal'][sd]"),
        ("            rem_acct_risk = max(0.0, nav * 0.03 - used_risk)",
         "            rem_acct_risk = max(0.0, nav * account_cap - used_risk)"),
        ("        buy_counts_per_day.append(buys_today)",
         "        buy_counts_per_day.append(buys_today)\n"
         "        risk_path.append((td, account_cap, before_orders_risk / nav, used_risk / nav, buys_today))"),
        ("        \"events\": events,", "        \"events\": events,\n        \"equity_curve\": equity_curve,\n"
         "        \"risk_path\": risk_path,"),
    ])


def by_policy(regimes):
    return {
        "고정 3%": dict.fromkeys(regimes, 0.03),
        "고정 6%": dict.fromkeys(regimes, 0.06),
        "강한 상승에만 6%": {day: 0.06 if label == STRONG else 0.03 for day, label in regimes.items()},
    }


def summarize_comparisons(windows):
    statistics, paired = {}, {}
    for band in ("상승", "하락"):
        statistics[band], paired[band] = {}, {}
        for year in ("2025", "2026", "전체"):
            scoped = [row for row in windows if row["band"] == band and (row["year"] == year or year == "전체")]
            sample = {policy: [row for row in scoped if row["policy"] == policy] for policy in POLICIES}
            statistics[band][year] = {policy: summarize(sample[policy], band == "하락") for policy in POLICIES}
            base = {row["start"]: row["ret8"] for row in sample["고정 3%"]}
            paired[band][year] = {}
            for policy in POLICIES[1:]:
                diffs = [row["ret8"] - base[row["start"]] for row in sample[policy]]
                counts = Counter(1 if diff > 1e-9 else -1 if diff < -1e-9 else 0 for diff in diffs)
                paired[band][year][policy] = {
                    "ahead": counts[1], "behind": counts[-1], "ties": counts[0],
                    "mean_delta_pp": mean(diffs), "median_delta_pp": median(diffs),
                }
    return statistics, paired


def summarize_days(daily):
    down_days, regime_days = {}, {}
    for band in ("상승", "하락"):
        down_days[band], regime_days[band] = {}, {}
        for policy in POLICIES:
            sample = [row for row in daily if row["band"] == band and row["policy"] == policy]
            down = [row for row in sample if row["index_pct"] < 0]
            index, account = ([row[key] for row in down] for key in ("index_pct", "strategy_pct"))
            above = [row for row in sample if row["reserved_before_pct"] > row["cap_pct"] + 1e-9]
            down_days[band][policy] = {
                "observations": len(down), "index_mean": mean(index), "strategy_mean": mean(account),
                "defense_rate": defense_rate(account, index),
            }
            regime_days[band][policy] = {
                "all_days": len(sample), "days_with_6pct": sum(row["cap_pct"] == 6 for row in sample),
                "days_above_current_cap_before_new_orders": len(above),
                "highest_reserved_after_pct": max(row["reserved_after_pct"] for row in sample),
            }
            assert all(row["buys"] == 0 for row in above)
    return down_days, regime_days


def compare():
    engine = load_cross_check()
    old = json.loads((REFERENCE / "검산.json").read_text(encoding="utf-8"))
    paths = [Path(engine.__file__)]
    paths.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    if any(old["input_sha256"][key] != digest for key, digest in hashes.items()):
        raise RuntimeError("The original engine or cached inputs changed.")
    ref = REFERENCE / "상승·하락_구간별_성과.csv"
    hashes["선행_85상승·56하락_구간.csv"] = sha256(ref.read_bytes()).hexdigest()
    with ref.open(encoding="utf-8-sig", newline="") as file:
        previous = [row for row in csv.DictReader(file) if row["cap"] == "3"]
    assert Counter(row["band"] for row in previous) == {"상승": 85, "하락": 56}

    source = engine.load_data()
    market = engine.precompute_series(source[1]["KOSPI"])
    regimes = kospi_regimes(market)
    schedules = by_policy(regimes)
    run = regime_cap_runner(engine)
    windows, daily = [], []
    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        baseline = candidate_variants(engine, pre, regimes, source[3], fin_year)[0]["baseline"]
        orders = short_stop_order(pre, baseline)
        offsets = {trade: i for i, (_, trade) in enumerate(pre["sig_days"])}
        for ref_row in (row for row in previous if row["year"] == year):
            seed = ref_row["start"]
            days = pre["sig_days"][offsets[seed]:offsets[seed] + 8]
            assert len(days) == 8 and days[-1][1] == ref_row["end"]
            for policy, caps in schedules.items():
                stats = run({**pre, "candidate_days": orders, "sig_days": days, "account_cap_by_signal": caps},
                            settings("current"))
                meta = {"year": year, "start": seed, "end": ref_row["end"], "band": ref_row["band"], "policy": policy}
                row = {
                    **meta, "index": float(ref_row["index"]), "ret8": stats["cum_ret"],
                    "mdd": -stats["mdd"], "avg_stock": stats["avg_w"], "buys": stats["buys"],
                    "account_blocks": stats["reasons"].get("계좌위험 잔여 부족", 0),
                }
                if policy == "고정 3%":
                    for key in ("ret8", "mdd", "avg_stock", "buys", "account_blocks"):
                        assert row[key] == float(ref_row[key])
                windows.append(row)
                prev_nav = INITIAL_CASH
                for (signal, date), nav, trace in zip(days, stats["equity_curve"], stats["risk_path"], strict=True):
                    trace_date, cap, reserved_before, reserved_after, buys = trace
                    assert date == trace_date
                    index_return = market["c"][market["d2i"][date]] / market["c"][market["d2i"][signal]] - 1
                    daily.append({
                        **meta, "date": date, "signal_regime": regimes[signal], "cap_pct": round(cap * 100),
                        "reserved_before_pct": 100 * reserved_before, "reserved_after_pct": 100 * reserved_after,
                        "buys": buys, "index_pct": 100 * index_return, "strategy_pct": 100 * (nav / prev_nav - 1),
                    })
                    prev_nav = nav
        print(f"{year}: fixed 3% reproduced, three policies run on common starts.", flush=True)

    summary, paired = summarize_comparisons(windows)
    down_days, regime_days = summarize_days(daily)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "상승·하락_구간별_성과.csv", windows)
    write_table(OUTPUT / "일별_상한과_수익률.csv", daily)
    (OUTPUT / "검산.json").write_text(json.dumps({
        "windows": summary, "paired_vs_fixed3": paired, "down_index_days": down_days, "regime_days": regime_days,
        "input_sha256": hashes,
    }, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"up": summary["상승"]["전체"], "down": summary["하락"]["전체"],
                      "down_days": down_days, "regime_days": regime_days}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    compare()
