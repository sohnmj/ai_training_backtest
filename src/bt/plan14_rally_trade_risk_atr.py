"""Compare rally trade-risk and stop-width changes on the saved 29 up / 56 down windows."""
import csv
import json
from collections import Counter, defaultdict
from hashlib import sha256
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_rally_account_cap import summarize
from bt.plan14_rally_ten_attribution import (
    CROSS_CHECK, PERIODS, REFERENCE, candidate_variants, input_data, load_cross_check,
    replay_engine, settings, short_stop_order, write_table,
)

OUTPUT = ROOT / "results" / "comparisons" / "14차_강한상승_거래위험1대1점5ATR"
BASE = "현행 0.7%·2 ATR"
ARMS = {BASE: (0.007, 2.0), "거래당 1%·2 ATR": (0.01, 2.0), "거래당 0.7%·1.5 ATR": (0.007, 1.5)}


def stats(windows, sizes):
    base = {row["start"]: row["ret8"] for row in windows if row["arm"] == BASE}
    results = {}
    for arm in ARMS:
        subset = [row for row in windows if row["arm"] == arm]
        if not subset:
            continue
        side = subset[0]["band"]
        trades = [row for row in sizes if row["arm"] == arm and row["band"] == side and row["signal_mode"] == "강한 상승"
                  and row["start"] in base]
        changes = [row["ret8"] - base[row["start"]] for row in subset]
        results[arm] = {
            **summarize(subset, side == "하락"),
            "hit10": sum(row["ret8"] >= 10 for row in subset),
            "no_buy": sum(row["buys"] == 0 for row in subset),
            "best": max(row["ret8"] for row in subset),
            "worst": min(row["ret8"] for row in subset),
            "stop_fills": sum(row["stops"] for row in subset),
            "leader_stop_fills": sum(row["leader_stops"] for row in subset),
            "trim_fills": sum(row["trims"] for row in subset),
            "strong_fills": len(trades),
            "strong_leader_fills": sum(row["route"] == "주도주" for row in trades),
            "strong_fill_mean_weight": mean(row["entry_weight_pct"] for row in trades) if trades else None,
            "strong_fill_mean_stop_pct": mean(row["stop_width_pct"] for row in trades) if trades else None,
            "strong_fill_size_limits": dict(Counter(row["sizing"] for row in trades)),
            "paired_delta_mean_pp": mean(changes),
            "paired_delta_median_pp": median(changes),
            "ahead": sum(delta > 1e-9 for delta in changes),
            "behind": sum(delta < -1e-9 for delta in changes),
            "tied": sum(abs(delta) <= 1e-9 for delta in changes),
        }
    return results


def compare():
    engine = load_cross_check()
    source, market, regimes = input_data(engine)
    run = replay_engine(engine, [
        ("            risk_ps = 2.0 * atr",
         "            risk_ps = (cfg['strong_atr'] if strong else 2.0) * atr"),
        ("else '거래당 위험과 2 ATR'", "else '거래당 위험과 손절 폭'"),
    ])
    source_file = REFERENCE / "상승·하락_구간별_성과.csv"
    with source_file.open(encoding="utf-8-sig", newline="") as file:
        refs = [row for row in csv.DictReader(file)
                if row["policy"] == "강한 상승 10% · 거래 0.7% · 감액"
                and (row["band"] == "하락" or float(row["index"]) > 10.0)]
    assert Counter(row["band"] for row in refs) == {"상승": 29, "하락": 56}
    windows, daily, sizes, stops, trims = [], [], [], [], []
    names = {row["code"]: row["name"] for row in source[0]}
    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        base = candidate_variants(engine, pre, regimes, source[3], fin_year)[0]["baseline"]
        orders = short_stop_order(pre, base)
        scores = {sd: engine.score_day(pre["daily_raw"].get(sd, {}), CROSS_CHECK) for sd, _ in pre["sig_days"]}
        offsets = {td: i for i, (_, td) in enumerate(pre["sig_days"])}
        for ref in refs:
            if ref["year"] != year:
                continue
            seed = ref["start"]
            days = pre["sig_days"][offsets[seed]:offsets[seed] + 8]
            assert len(days) == 8 and days[-1][1] == ref["end"]
            signal_days = {td: sd for sd, td in days}
            sliced = {**pre, "sig_days": days, "candidate_days": orders, "regimes": regimes, "trim_scores": scores}
            for arm, (risk, atr) in ARMS.items():
                cfg = {**settings("current"), "strong_cap": 0.10, "strong_trade_risk": risk,
                       "strong_atr": atr, "trim": True}
                result = run(sliced, cfg)
                meta = {"year": year, "band": ref["band"], "start": seed, "end": ref["end"], "arm": arm}
                row = {
                    **meta, "index": float(ref["index"]), "ret8": result["cum_ret"], "mdd": -result["mdd"],
                    "avg_stock": result["avg_w"], "buys": result["buys"],
                    "account_blocks": result["reasons"].get("계좌위험 잔여 부족", 0),
                    "stops": len(result["exits"]), "leader_stops": sum(e["route"] == "주도주" for e in result["exits"]),
                    "trims": len(result["trim_trace"]),
                    "strong_days": sum(regimes[sd] == "강한 상승" for sd, _ in days),
                }
                if arm == BASE:
                    for key in ("ret8", "mdd", "avg_stock", "buys", "account_blocks", "trims"):
                        assert row[key] == float(ref[key]), (seed, key)
                assert len(result["entries"]) == result["buys"]
                windows.append(row)
                for d, cap, per_trade, reducing, before, after, largest, placed, buys in result["daily_risk"]:
                    sd = signal_days[d]
                    strong = regimes[sd] == "강한 상승"
                    assert cap == (0.10 if strong else 0.03) and per_trade == (risk if strong else 0.005)
                    daily.append({**meta, "signal": sd, "date": d, "signal_mode": regimes[sd],
                                  "account_cap_pct": 100 * cap, "trade_cap_pct": 100 * per_trade,
                                  "atr": atr if strong else 2.0, "reducing": reducing, "before_pct": 100 * before,
                                  "after_trim_pct": 100 * after, "largest_after_trim_pct": 100 * largest,
                                  "after_orders_pct": 100 * placed, "buys": buys})
                for entry in result["entries"].values():
                    sd = signal_days[entry["buy"]]
                    sizes.append({**meta, "signal": sd, "signal_mode": regimes[sd], "name": names[entry["code"]], **entry})
                stops.extend({**meta, "name": names[entry["code"]], **entry} for entry in result["exits"])
                for d, code, quantity, price, released, reason in result["trim_trace"]:
                    trims.append({**meta, "date": d, "code": code, "name": names[code], "qty": quantity,
                                  "price": price, "risk_released_won": released, "reason": reason})
        print(f"{year}: baseline windows reconciled and independent risk/ATR arms finished.", flush=True)

    by_window = defaultdict(dict)
    for row in windows:
        by_window[row["start"]][row["arm"]] = row
    for rowset in by_window.values():
        previous = rowset[BASE]
        if previous["strong_days"] == 0:
            assert all((row["ret8"], row["mdd"], row["avg_stock"]) ==
                       (previous["ret8"], previous["mdd"], previous["avg_stock"]) for row in rowset.values())
    assert len(windows) == len(refs) * len(ARMS) and len(daily) == len(windows) * 8
    groups = {}
    for band in ("상승", "하락"):
        groups[band] = {}
        for year in ("전체", "2025", "2026"):
            subgroup = [row for row in windows if row["band"] == band and (year == "전체" or row["year"] == year)]
            groups[band][year] = stats(subgroup, sizes)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    for filename, rows in (
        ("구간별_성과.csv", windows), ("일별_위험과_손절배수.csv", daily), ("매수와_수량제약.csv", sizes),
        ("손절_체결.csv", stops), ("국면종료_감액.csv", trims),
    ):
        if rows:
            write_table(OUTPUT / filename, rows)
    payload = {"groups": groups, "reference_sha256": sha256(source_file.read_bytes()).hexdigest()}
    (OUTPUT / "검산.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({band: groups[band]["전체"] for band in groups}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    compare()
