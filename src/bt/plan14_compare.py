"""Replay the two plan-14 quantitative entry paths with the saved cross-check engine."""
import csv
import importlib.util
import json
import math
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT

PERIODS = [
    ("2025", "20250401", "20251230", 2024, (36, 9.35, -7.93)),
    ("2026", "20260401", "20261218", 2025, (52, 12.60, -15.12)),
]
CROSS_CHECK = {
    "use_score": True, "min_score": 65, "vol_mode": "gt1_only",
    "fin_mode": "market", "require_op_profit": True,
}
WINDOW = 10


def load_cross_check():
    path = ROOT / "plan14_engine" / "run_backtest.py"
    spec = importlib.util.spec_from_file_location("plan14_saved_cross_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def kospi_regimes(index):
    """Match the manual's price-only five regimes using information through each signal day."""
    close, ma20, ma60 = (index[key] for key in ("c", "ma20", "ma60"))
    ma120 = [None if i < 119 else mean(close[i - 119:i + 1]) for i in range(len(close))]
    regimes = {}
    for i, day in enumerate(index["dates"]):
        if i < 139:
            regimes[day] = "판정 불가"
            continue
        price, short, mid, long = close[i], ma20[i], ma60[i], ma120[i]
        short_change = short - ma20[i - 5]
        mid_change = mid - ma60[i - 5]
        long_change = long - ma120[i - 20]
        drawdown = price / max(close[i - 59:i + 1]) - 1
        if (price < min(short, mid) and short_change < 0 and mid_change < 0
                and ((mid < long and long_change < 0) or drawdown <= -0.15)):
            regimes[day] = "강한 하락"
        elif ((price < short and (short_change < 0 or drawdown <= -0.05))
              or (price < mid and (mid_change < 0 or drawdown <= -0.10))):
            regimes[day] = "조정·하락전환"
        elif (price > short > mid > long and short_change > 0 and mid_change > 0
              and long_change > 0 and drawdown > -0.05):
            regimes[day] = "강한 상승"
        elif price > mid and mid_change > 0 and price > min(short, long):
            regimes[day] = "일반 상승"
        else:
            regimes[day] = "횡보"
    return regimes


def is_leader(pre, day, code):
    stock = pre["series"][code]
    market = pre["meta"][code]["market"]
    index = pre["idx_kospi"] if market == "KOSPI" else pre["idx_kosdaq"]
    at, market_at = stock["d2i"][day], index["d2i"][day]
    if market_at < 60 or at < 64:
        return False
    if not (stock["c"][at] > stock["ma20"][at] > stock["ma60"][at] > stock["ma60"][at - 5]):
        return False
    for days in (20, 60):
        previous = stock["d2i"].get(index["dates"][market_at - days])
        if previous is None:
            return False
        if stock["c"][at] / stock["c"][previous] <= index["c"][market_at] / index["c"][market_at - days]:
            return False
    return True


def comparisons(engine, pre, regimes):
    """Keep the old score inputs and differ on the Boolean entry condition alone."""
    baseline_days, added_days, scores_by_day = {}, {}, {}
    diagnostic = Counter()
    for day, eligible in pre["daily_raw"].items():
        scores = engine.score_day(eligible, CROSS_CHECK)
        baseline, added = {}, {}
        for code, info in eligible.items():
            pullback = info["cross_up"] and info["vol_ratio"] > 1
            strong_leader = (regimes[day] == "강한 상승" and info["long_trend"]
                             and is_leader(pre, day, code))
            baseline[code] = info if pullback == info["cross_up"] else {**info, "cross_up": pullback}
            added[code] = baseline[code] if not strong_leader or pullback else {**info, "cross_up": True}
            if strong_leader and scores.get(code, 0) >= CROSS_CHECK["min_score"]:
                diagnostic["leader_qualified"] += 1
                if not pullback:
                    diagnostic["leader_only_qualified"] += 1
                    diagnostic["leader_only_day:" + day] += 1
        baseline_days[day], added_days[day], scores_by_day[day] = baseline, added, scores
    return baseline_days, added_days, scores_by_day, diagnostic


def summarize(rows, side):
    if not rows:
        return None
    returns = sorted(row[f"{side}_return_pct"] for row in rows)
    drawdowns = [row[f"{side}_mdd_pct"] for row in rows]
    buys = [row[f"{side}_buys"] for row in rows]
    return {
        "windows": len(rows), "return_median_pct": median(returns), "return_mean_pct": mean(returns),
        "return_bottom10_mean_pct": mean(returns[:math.ceil(len(rows) / 10)]),
        "positive_pct": 100 * sum(value > 0 for value in returns) / len(rows),
        "mdd_median_pct": median(drawdowns), "mdd_worst_pct": max(drawdowns),
        "no_buy_count": buys.count(0), "no_buy_pct": 100 * buys.count(0) / len(rows),
        "buys_per_window_mean": mean(buys),
    }


def main():
    engine = load_cross_check()
    original_score = engine.score_day
    source = engine.load_data()
    regimes = kospi_regimes(engine.precompute_series(source[1]["KOSPI"]))
    windows = []
    continuous = {}
    for label, start, end, year, expected in PERIODS:
        engine.score_day = original_score
        pre = engine.precompute_period(*source, start, end, year)
        baseline, added, scores, diagnostic = comparisons(engine, pre, regimes)
        variants = [("baseline", baseline), ("leader", added)]
        cached = {id(days[day]): value for _, days in variants for day, value in scores.items()}

        def use_common_scores(eligible, config):
            if id(eligible) in cached:
                return cached[id(eligible)]
            return original_score(eligible, config)

        engine.score_day = use_common_scores
        config = {**CROSS_CHECK, "vol_mode": "none"}  # The volume rule is already in the baseline entry flag.
        for side, raw in variants:
            full = engine.run_strategy({**pre, "daily_raw": raw}, config)
            continuous.setdefault(label, {})[side] = full
        old = continuous[label]["baseline"]
        actual = (old["buys"], round(old["cum_ret"], 2), round(old["mdd"], 2))
        if actual != expected:
            raise RuntimeError(f"{label} baseline mismatch against plan 14: expected {expected}, got {actual}")

        # Remove only the common warm-up prefix. After the first valid date, no-score days count.
        eligible_start = next(i for i, (signal, _) in enumerate(pre["sig_days"]) if scores.get(signal))
        days = pre["sig_days"][eligible_start:]
        continuous[label].update(
            first_trade_day=days[0][1], warmup_days=eligible_start,
            strong_days=sum(regimes[sd] == "강한 상승" for sd, _ in days),
            leader_qualified=diagnostic["leader_qualified"],
            leader_only_qualified=diagnostic["leader_only_qualified"],
            leader_only_days=sum(key.startswith("leader_only_day:") for key in diagnostic),
        )
        for index in range(len(days) - WINDOW + 1):
            segment = days[index:index + WINDOW]
            first_signal, first_trade = segment[0]
            modes = [regimes[sd] for sd, _ in segment]
            row = {
                "year": label, "start": first_trade, "end": segment[-1][1],
                "start_regime": regimes[first_signal], "strong_signal_days": modes.count("강한 상승"),
                "nonoverlap": int(index % WINDOW == 0),
            }
            for side, raw in variants:
                result = engine.run_strategy({**pre, "daily_raw": raw, "sig_days": segment}, config)
                row[f"{side}_return_pct"] = result["cum_ret"]
                row[f"{side}_mdd_pct"] = -result["mdd"]
                row[f"{side}_buys"] = result["buys"]
            if row["strong_signal_days"] == 0:
                assert all(row[f"baseline_{metric}"] == row[f"leader_{metric}"]
                           for metric in ("return_pct", "mdd_pct", "buys"))
            windows.append(row)
        print(f"{label}: baseline reproduced, {len(days) - WINDOW + 1} paired windows", flush=True)

    groups = {"전체": windows, "비중첩": [row for row in windows if row["nonoverlap"]]}
    for year, *_ in PERIODS:
        groups[year] = [row for row in windows if row["year"] == year]
    for regime in dict.fromkeys(row["start_regime"] for row in windows):
        groups[regime] = [row for row in windows if row["start_regime"] == regime]
    strong_starts = groups["강한 상승"]
    groups["강한 상승 유지"] = [row for row in strong_starts if row["strong_signal_days"] == WINDOW]
    groups["강한 상승 이탈"] = [row for row in strong_starts if row["strong_signal_days"] < WINDOW]
    summaries = {
        group: {side: summarize(rows, side) for side in ("baseline", "leader")}
        for group, rows in groups.items()
    }
    differences = [row["leader_return_pct"] - row["baseline_return_pct"] for row in windows]
    paired = {
        "leader_ahead": sum(value > 1e-9 for value in differences),
        "tie": sum(abs(value) <= 1e-9 for value in differences),
        "baseline_ahead": sum(value < -1e-9 for value in differences),
        "median_difference_pp": median(differences),
    }
    inputs = [Path(engine.__file__)]
    inputs.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    input_hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in inputs}
    output = ROOT / "results" / "comparisons" / "14차_주도주_비교"
    output.mkdir(parents=True, exist_ok=True)
    with (output / "10거래일_구간.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(windows[0]))
        writer.writeheader()
        writer.writerows(windows)
    (output / "성과.json").write_text(
        json.dumps(
            {"fresh_windows": summaries, "paired_comparison": paired, "continuous": continuous,
             "input_sha256": input_hashes},
            ensure_ascii=False, indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summaries["전체"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
