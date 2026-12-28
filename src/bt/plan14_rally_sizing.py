"""Diagnose position sizing in the 85 rally windows and test a shorter-stop tie-break."""
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_breakout_gap_compare import qualifies
from bt.plan14_compare import PERIODS, kospi_regimes, load_cross_check
from bt.plan14_eight_day import settings, write_table
from bt.plan14_five_percent_check import candidate_variants
from bt.plan14_rally_capture import OUTPUT as RALLY
from bt.plan14_trade_attribution import audit_engine, trade_rows

OUTPUT = ROOT / "results" / "comparisons" / "14차_급등85_위험배정"
SIDES = ("baseline", "shorter_stop")
ACCOUNT = "계좌 3%·잔여 위험"
TRADE = "거래 0.5%·2 ATR"


def sizing_engine(engine):
    return audit_engine(engine, [
        ("    events = []", "    events = []\n    sizing = {}\n    cash_path = {}"),
        ("        buys_today = 0",
         "        risk_at_open = used_risk\n"
         "        initial_nav = nav\n"
         "        buys_today = 0"),
        ("            qty = min(qty_risk, qty_amt)",
         "            qty = min(qty_risk, qty_amt)\n"
         f"            amount_limits = {{'{ACCOUNT}': rem_acct_risk * open_p / risk_ps,\n"
         f"                             '{TRADE}': nav * cfg['trade_risk'] * open_p / risk_ps,\n"
         "                             '종목 한도': max_stock_amt, '업종 한도': max_sector_amt,\n"
         "                             '시장 충격 한도': max_regime_amt, '현금 한도': max_cash_amt}\n"
         "            limiting = min(amount_limits, key=amount_limits.get)"),
        ("            counters['체결 ' + route] += 1",
         "            sizing[td, code] = (limiting, 100 * risk_ps / open_p, 100 * qty * open_p / nav,\n"
         "                                100 * rem_acct_risk / nav, 100 * amount_limits[limiting] / nav)\n"
         "            counters['체결 ' + route] += 1"),
        ("        stock_weights.append(held_val_close / eod_nav if eod_nav > 0 else 0.0)",
         "        stock_weights.append(held_val_close / eod_nav if eod_nav > 0 else 0.0)\n"
         "        cash_path[td] = (100 * stock_weights[-1], 100 * risk_at_open / initial_nav,\n"
         "                         100 * used_risk / initial_nav, buys_today)"),
        ("        \"held_at_open\": held_at_open,",
         "        \"held_at_open\": held_at_open,\n        \"sizing\": sizing,\n        \"cash_path\": cash_path,"),
    ])


def short_stop_order(pre, current):
    """Keep pullback slots and breakout priority; compare planned stop width at signal close."""
    ordered = {}
    for day, orders in current.items():
        leaders = [row for row in orders if row[1] == "주도주"]
        info = pre["daily_raw"].get(day, {})

        def key(row):
            code = row[0]
            atr = info[code]["atr14"]
            width = 2 * atr / info[code]["c"] if atr and atr > 0 else float("inf")
            return not qualifies(pre["series"][code], day), width

        ranked = iter(sorted(leaders, key=key))
        ordered[day] = [next(ranked) if row[1] == "주도주" else row for row in orders]
        assert {row[0] for row in ordered[day]} == {row[0] for row in orders}
    return ordered


def day_diagnostics(days, orders, result, first_buy, meta):
    output = []
    order_details = []
    for signal, date in days:
        candidates = orders.get(signal, [])
        traced, chosen = result["decisions"], result["sizing"]
        held = result["held_at_open"][date]
        status = Counter()
        fresh, shortlisted = 0, 0
        for rank, (code, route, _) in enumerate(candidates, 1):
            stage = traced[date, code][0]
            if code in held:
                continue
            fresh += 1
            if rank <= 20:
                shortlisted += 1
            status[stage] += 1
            size = chosen.get((date, code))
            order_details.append({
                **meta, "date": date, "post_first_buy": int(first_buy is not None and date > first_buy), "code": code, "route": route,
                "rank": rank, "status": stage,
                "binding_on_fill": size[0] if size else None, "stop_pct_at_open": size[1] if size else None,
                "allocated_pct": size[2] if size else None, "account_risk_remaining_pct": size[3] if size else None,
                "binding_notional_pct": size[4] if size else None,
            })
        stock, reserved_open, reserved_post_orders, fills = result["cash_path"][date]
        if fills:
            reason = "신규 체결"
        elif not candidates:
            reason = "진입 후보 없음"
        elif not fresh:
            reason = "기존 보유 종목만 후보"
        elif not shortlisted:
            reason = "새 후보는 조사 상한 밖"
        elif status["계좌위험 잔여 부족"] == shortlisted:
            reason = "계좌 3%만으로 미체결"
        elif status["계좌위험 잔여 부족"]:
            reason = "계좌 3%와 다른 사유 혼합"
        else:
            reason = "가격·보유 상한 등"
        output.append({
            **meta, "date": date, "post_first_buy": int(first_buy is not None and date > first_buy),
            "stock_pct_at_close": stock, "reserved_risk_pct_at_open": reserved_open,
            "reserved_risk_pct_after_orders": reserved_post_orders, "buys": fills,
            "new_order_signal": fresh, "considered_top20": shortlisted,
            "equity_risk_block": status["계좌위험 잔여 부족"], "day_reason": reason,
        })
    assert sum(row["buys"] for row in output) == result["buys"]
    return output, order_details


def summarize(windows, daily, orders):
    later_days = [row for row in daily if row["post_first_buy"]]
    later_orders = [row for row in orders if row["post_first_buy"]]
    fills = [row for row in later_orders if row["status"] == "체결"]
    stopped_risk = [row for row in fills if row["binding_on_fill"] == TRADE]
    leader_orders = [row for row in orders if row["route"] == "주도주" and row["status"] == "체결"]
    return {
        "windows": len(windows), "median_return": median(row["ret8"] for row in windows),
        "mean_return": mean(row["ret8"] for row in windows),
        "mean_stock": mean(row["avg_stock"] for row in windows), "worst_mdd": max(row["mdd"] for row in windows),
        "positive_5": sum(row["ret8"] >= 5 for row in windows), "buys": sum(row["buys"] for row in windows),
        "post_entry_days": len(later_days),
        "day_reasons": dict(Counter(row["day_reason"] for row in later_days)),
        "post_entry_open_risk_median": median(row["reserved_risk_pct_at_open"] for row in later_days),
        "post_entry_close_stock_mean": mean(row["stock_pct_at_close"] for row in later_days),
        "post_entry_account_risk_block_days": sum(row["equity_risk_block"] > 0 for row in later_days),
        "post_entry_order_status": dict(Counter(row["status"] for row in later_orders)),
        "post_entry_fill_binding": dict(Counter(row["binding_on_fill"] for row in fills)),
        "post_entry_fill_median_allocation": median(row["allocated_pct"] for row in fills),
        "post_entry_2atr_bound_median_allocation": median(row["allocated_pct"] for row in stopped_risk),
        "post_entry_2atr_bound_median_stop": median(row["stop_pct_at_open"] for row in stopped_risk),
        "leader_filled_median_stop": median(row["stop_pct_at_open"] for row in leader_orders),
        "leader_filled_median_allocation": median(row["allocated_pct"] for row in leader_orders),
    }


def main():
    engine = load_cross_check()
    paths = [Path(engine.__file__)]
    paths.extend(engine.CACHE_DIR / file for file in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    existing = json.loads((RALLY / "검산.json").read_text(encoding="utf-8"))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    if any(existing["input_sha256"][key] != value for key, value in hashes.items()):
        raise RuntimeError("The earlier rally replay used different inputs.")
    previous = RALLY / "구간별_격차분해.csv"
    hashes["급등85_기준_구간.csv"] = sha256(previous.read_bytes()).hexdigest()
    with previous.open(encoding="utf-8-sig", newline="") as file:
        reference = [row for row in csv.DictReader(file) if row["side"] == "baseline"]
    assert len(reference) == 85
    source = engine.load_data()
    regimes = kospi_regimes(engine.precompute_series(source[1]["KOSPI"]))
    run = sizing_engine(engine)
    config = {**settings("current"), "candidate_cap": 20, "position_cap": 10}
    windows, daily, orders = [], [], []
    for year, start, end, financial_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, financial_year)
        base = candidate_variants(engine, pre, regimes, source[3], financial_year)[0]["baseline"]
        alternatives = {"baseline": base, "shorter_stop": short_stop_order(pre, base)}
        starts = {date: i for i, (_, date) in enumerate(pre["sig_days"])}
        for ref in (row for row in reference if row["year"] == year):
            seed = ref["start"]
            i = starts[seed]
            days = pre["sig_days"][i:i + 8]
            assert len(days) == 8 and days[-1][1] == ref["end"]
            for side, candidate_days in alternatives.items():
                result = run({**pre, "sig_days": days, "candidate_days": candidate_days}, config)
                if side == "baseline":
                    assert result["cum_ret"] == float(ref["ret8"]) and result["avg_w"] == float(ref["avg_stock"])
                trades = trade_rows(result)
                first = min((trade["buy"] for trade in trades.values()), default=None)
                meta = {"year": year, "start": seed, "end": ref["end"], "side": side}
                daily_rows, order_rows = day_diagnostics(days, candidate_days, result, first, meta)
                daily.extend(daily_rows)
                orders.extend(order_rows)
                assert sum(row["status"] == "체결" for row in order_rows) == result["buys"]
                windows.append({**meta, "ret8": result["cum_ret"], "index_ret8": float(ref["index"]), "mdd": -result["mdd"],
                                "avg_stock": result["avg_w"], "buys": result["buys"], "first_buy": first,
                                "nonoverlap": int(ref["nonoverlap"])})
        print(f"{year}: same rally windows, fixed risk budgets.", flush=True)

    summary, paired = {}, {}
    for year in ("2025", "2026", "전체"):
        summary[year] = {}
        subset = {side: [row for row in windows if row["side"] == side and (year == "전체" or row["year"] == year)]
                  for side in SIDES}
        for side in SIDES:
            def scope(row):
                return row["side"] == side and (year == "전체" or row["year"] == year)
            summary[year][side] = summarize(subset[side], [row for row in daily if scope(row)],
                                            [row for row in orders if scope(row)])
        old = {row["start"]: row["ret8"] for row in subset["baseline"]}
        delta = [row["ret8"] - old[row["start"]] for row in subset["shorter_stop"]]
        counts = Counter(1 if v > 1e-9 else -1 if v < -1e-9 else 0 for v in delta)
        paired[year] = {"ahead": counts[1], "behind": counts[-1], "ties": counts[0], "mean_delta_pp": mean(delta)}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "구간별_비교.csv", windows)
    write_table(OUTPUT / "일별_신호와_위험.csv", daily)
    write_table(OUTPUT / "후보별_체결과_수량한도.csv", orders)
    (OUTPUT / "검산.json").write_text(json.dumps({"summary": summary, "paired": paired, "input_sha256": hashes},
                                               ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"summary": summary, "paired": paired}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
