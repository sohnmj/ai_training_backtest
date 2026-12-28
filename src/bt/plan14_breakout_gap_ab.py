"""Compare only the +3% opening-gap screen on the saved breakout-priority strategy."""
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_breakout_gap_compare import OUTPUT as PRIOR, promote_breakouts, summarize
from bt.plan14_compare import PERIODS, kospi_regimes, load_cross_check
from bt.plan14_eight_day import HORIZONS, candidate_tables, settings, write_table
from bt.plan14_trade_attribution import audit_engine, trade_rows

OUTPUT = ROOT / "results" / "comparisons" / "14차_신고가우선_갭유지비교"
ARMS = ("capped", "uncapped")
DIRECT = "+3% 초과 직접 추가"
INDIRECT = "+3% 이하 간접 추가"
LOST = "제한 유지안만 체결"
SHARED = "공통 체결"


def gap_engine(engine):
    return audit_engine(engine, [
        ("            if open_p > prev_c * 1.03:",
         "            if cfg['apply_upper_gap'] and open_p > prev_c * 1.03:"),
        ("save_trade(code, pos, last_td, cl, '8일 종가 평가')",
         "save_trade(code, pos, last_td, cl, '구간 종가 평가')"),
    ])


def compare_fills(year, start, n, days, pre, capped, uncapped, names):
    left, right = trade_rows(capped), trade_rows(uncapped)
    signal_by_buy = {trade: signal for signal, trade in days}
    output = []
    for buy, code in sorted(left.keys() | right.keys()):
        a, b = left.get((buy, code)), right.get((buy, code))
        signal_day = signal_by_buy[buy]
        previous_close = pre["daily_raw"][signal_day][code]["c"]
        price = (a or b)["entry_price"]
        qualifies_as_gap = price > previous_close * 1.03
        if a:
            assert not qualifies_as_gap
        if a and b:
            group = SHARED
        elif a:
            group = LOST
        else:
            group = DIRECT if qualifies_as_gap else INDIRECT
        a_pnl = a["pnl"] if a else 0
        b_pnl = b["pnl"] if b else 0
        row = {
            "year": year, "start": start, "end": days[-1][1], "horizon": n, "signal": signal_day,
            "buy": buy, "code": code, "name": names[code], "group": group,
            "previous_close": previous_close, "entry_price": price,
            "gap_pct": 100 * (price / previous_close - 1), "delta_pnl": b_pnl - a_pnl,
        }
        for side, trade, result in (("capped", a, capped), ("uncapped", b, uncapped)):
            row.update({f"{side}_{col}": trade[col] if trade else None
                        for col in ("route", "qty", "paid", "sell", "exit_price", "pnl", "exit_reason")})
            row[f"{side}_status"], row[f"{side}_rank"] = result["decisions"].get((buy, code), ("후보 없음", None))
        output.append(row)
    assert abs(sum(row["delta_pnl"] for row in output) / 1_000_000 - (uncapped["cum_ret"] - capped["cum_ret"])) < 1e-8
    return output


def summarize_trades(rows):
    results = {}
    for name in (DIRECT, INDIRECT, LOST, SHARED):
        group = [row for row in rows if row["group"] == name]
        pnl = sum(row["delta_pnl"] for row in group)
        result = {"count": len(group), "unique_buy_code_dates": len({(row["buy"], row["code"]) for row in group}),
                  "delta_pnl": pnl}
        if name in (DIRECT, INDIRECT, LOST):
            side = "capped" if name == LOST else "uncapped"
            profits = [row[f"{side}_pnl"] for row in group]
            paid = sum(row[f"{side}_paid"] for row in group)
            result.update(
                pnl=sum(profits), paid=paid, wins=sum(value > 0 for value in profits),
                weighted_return=100 * sum(profits) / paid if paid else None,
                median_trade_return=median(100 * row[f"{side}_pnl"] / row[f"{side}_paid"] for row in group) if paid else None,
            )
        results[name] = result
    return results


def compare():
    engine = load_cross_check()
    previous = json.loads((PRIOR / "검산.json").read_text(encoding="utf-8"))
    prior_table = PRIOR / "구간별_성과.csv"
    inputs = [Path(engine.__file__)]
    inputs.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in inputs}
    if any(previous["input_sha256"][name] != digest for name, digest in hashes.items()):
        raise RuntimeError("Underlying prices, finance data or engine changed since the prior comparison.")
    hashes["신고가우선_선행_구간별성과.csv"] = sha256(prior_table.read_bytes()).hexdigest()
    with prior_table.open(encoding="utf-8-sig", newline="") as file:
        reference = [row for row in csv.DictReader(file) if row["side"] == "breakout_priority"]
    assert len(reference) == 319
    source = engine.load_data()
    regimes = kospi_regimes(engine.precompute_series(source[1]["KOSPI"]))
    names = {row["code"]: row["name"] for row in source[0]}
    run = gap_engine(engine)
    config = {**settings("current"), "candidate_cap": 20, "position_cap": 10}
    windows, trades = [], []
    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        orders = candidate_tables(engine, pre, regimes, {}, source[3], fin_year)[0]["current"]
        priority = promote_breakouts(orders, pre, regimes)[0]
        index = {trade: offset for offset, (_, trade) in enumerate(pre["sig_days"])}
        for ref in (row for row in reference if row["year"] == year):
            seed = ref["start"]
            first = index[seed]
            longest = pre["sig_days"][first:first + 8]
            if len(longest) != 8 or longest[-1][1] != ref["end"]:
                raise RuntimeError(f"Window differs from earlier run: {seed}")
            rows = {side: {"year": year, "start": seed, "end": longest[-1][1], "side": side} for side in ARMS}
            for n in HORIZONS:
                days = longest[:n]
                sliced = {**pre, "candidate_days": priority, "sig_days": days}
                results = {side: run(sliced, {**config, "apply_upper_gap": side == "capped"}) for side in ARMS}
                for side, result in results.items():
                    rows[side].update({f"ret{n}": result["cum_ret"], f"mdd{n}": -result["mdd"], f"buys{n}": result["buys"]})
                for metric in ("ret", "mdd", "buys"):
                    key = f"{metric}{n}"
                    assert rows["uncapped"][key] == float(ref[key])
                trades.extend(compare_fills(year, seed, n, days, pre, results["capped"], results["uncapped"], names))
            windows.extend(rows.values())
        print(f"{year}: same starts and prior no-cap outcomes verified.", flush=True)

    summary, trade_stats, paired = {}, {}, {}
    for group in ("2025", "2026", "전체"):
        scoped = [row for row in windows if row["year"] == group or group == "전체"]
        scoped_trades = [row for row in trades if row["year"] == group or group == "전체"]
        samples = {side: [row for row in scoped if row["side"] == side] for side in ARMS}
        summary[group] = {side: {n: summarize(rows, n) for n in HORIZONS} for side, rows in samples.items()}
        trade_stats[group] = {n: summarize_trades([row for row in scoped_trades if row["horizon"] == n]) for n in HORIZONS}
        paired[group] = {}
        for n in HORIZONS:
            by_start = {side: {row["start"]: row[f"ret{n}"] for row in sample} for side, sample in samples.items()}
            diffs = [value - by_start["capped"][seed] for seed, value in by_start["uncapped"].items()]
            counts = Counter(1 if v > 1e-9 else -1 if v < -1e-9 else 0 for v in diffs)
            paired[group][n] = {
                "uncapped_ahead": counts[1], "capped_ahead": counts[-1], "ties": counts[0],
                "median_difference_pp": median(diffs), "mean_difference_pp": mean(diffs),
            }
            pnl_difference = sum(entry["delta_pnl"] for entry in trade_stats[group][n].values())
            assert abs(pnl_difference / 1_000_000 / len(diffs) - mean(diffs)) < 1e-8

    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "구간별_성과.csv", windows)
    write_table(OUTPUT / "체결별_손익차이.csv", trades)
    payload = {"summary": summary, "trade_stats": trade_stats, "paired": paired, "input_sha256": hashes}
    (OUTPUT / "검산.json").write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({group: {"8d": {side: summary[group][side][8] for side in ARMS},
                              "8d_direct": trade_stats[group][8][DIRECT], "8d_paired": paired[group][8]}
                      for group in summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    compare()
