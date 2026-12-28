"""Attribute the benchmark gap in the 29 eight-session KOSPI rallies above 10%."""
import csv
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import mean, median
from types import FunctionType

from bt.config import ROOT
from bt.plan14_eight_day import instrument_engine
from bt.plan14_rally_capture import CASH, index_gap, leader_timing, stop_marks
from bt.plan14_rally_downgrade import (
    CROSS_CHECK, OUTPUT as REFERENCE, PERIODS, candidate_variants, downgrade_runner,
    kospi_regimes, load_cross_check, settings, short_stop_order, write_table,
)

OUTPUT = ROOT / "results" / "diagnostics" / "14차_코스피10퍼상승29_원인"
CAPS = {"강한 상승 6%": 0.06, "강한 상승 10%": 0.10}


def replay_engine(engine, extra_edits=()):
    edits = [
        ("    events = []", "    events = []\n    entries = {}\n    exits = []\n    exposure = []\n    decisions = {}"),
        ('        cands = ranked[:20]', '        cands = ranked[:20]\n'
         '        for rank, (ticker, route, _) in enumerate(ranked, 1):\n'
         '            decisions[td, ticker] = "기존 보유" if ticker in positions else '
         '("일일 후보 20개 상한" if rank > 20 else "미분류")'),
        ("                counters['최대 10종목'] += len(cands) - index",
         "                counters['최대 10종목'] += len(cands) - index\n"
         "                for ticker, _, _ in cands[index:]:\n"
         "                    decisions[td, ticker] = '기존 보유' if ticker in positions else '최대 10종목'"),
        ("            if code in positions:\n                counters['기존 보유']",
         "            if code in positions:\n                decisions[td, code] = '기존 보유'\n                counters['기존 보유']"),
        ("            counters['체결 ' + route] += 1",
         "            decisions[td, code] = '체결'\n"
         "            if qty_risk <= qty_amt:\n"
         "                sizing = '계좌 잔여 위험' if rem_acct_risk < nav * trade_cap else '거래당 위험과 2 ATR'\n"
         "            else:\n"
         "                amounts = {'종목 한도': max_stock_amt, '업종 한도': max_sector_amt,\n"
         "                           '시장 충격 한도': max_regime_amt, '현금 한도': max_cash_amt}\n"
         "                sizing = min(amounts, key=amounts.get)\n"
         "            entry = {'buy': td, 'code': code, 'route': route, 'qty': qty, 'entry_price': open_p,\n"
         "                     'sizing': sizing, 'entry_weight_pct': 100 * qty * open_p / nav,\n"
         "                     'stop_width_pct': 100 * risk_ps / open_p, 'rank': index + 1}\n"
         "            entries[td, code] = entry\n"
         "            positions[code]['entry_record'] = entry\n"
         "            counters['체결 ' + route] += 1"),
        ("        # 4. Intraday stop-loss", "        live_open_value = held_val_open\n        # 4. Intraday stop-loss"),
        ('            if op <= sp:', "            if not cfg.get('diagnostic_no_stop') and op <= sp:"),
        ('            elif lo <= sp:', "            elif not cfg.get('diagnostic_no_stop') and lo <= sp:"),
        ("                exit_p = op\n                cash +=",
         "                exit_p = op\n                live_open_value -= pos['qty'] * op\n"
         "                exits.append(({**pos['entry_record'], 'qty': pos['qty'], 'sell': td,\n"
         "                               'exit_price': exit_p, 'exit_reason': '시가 손절'}))\n                cash +="),
        ("                exit_p = sp\n                cash +=",
         "                exit_p = sp\n"
         "                exits.append(({**pos['entry_record'], 'qty': pos['qty'], 'sell': td,\n"
         "                               'exit_price': exit_p, 'exit_reason': '장중 손절'}))\n                cash +="),
        ("        equity_curve.append(eod_nav)", "        equity_curve.append(eod_nav)\n"
         "        exposure.append((td, live_open_value, held_val_close, eod_nav))"),
        ('        "events": events,', '        "events": events,\n        "exposure": exposure,\n'
         '        "entries": entries,\n        "exits": exits,\n        "decisions": decisions,'),
    ]
    for key, label in [
        ("counters['시가 미확인'] += 1", "'시가 미확인'"),
        ("counters['ATR 미확인'] += 1", "'ATR 미확인'"),
        ("counters['상승 갭 +3% 초과'] += 1", "'상승 갭 +3% 초과'"),
        ("counters['시가 60일선 이하'] += 1", "'시가 60일선 이하'"),
        ("counters['계좌위험 잔여 부족' if rem_acct_risk < nav * trade_cap else '거래위험 1주 미달'] += 1",
         "'계좌위험 잔여 부족' if rem_acct_risk < nav * trade_cap else '거래위험 1주 미달'"),
        ("counters[min(limits, key=limits.get)] += 1", "min(limits, key=limits.get)"),
        ("counters['현금 한도'] += 1", "'현금 한도'"),
        ("counters['동일 급락 사건 중복'] += 1", "'동일 급락 사건 중복'"),
    ]:
        edits.append((key, key + f"\n                decisions[td, code] = {label}"))
    # Extend the saved runner's instrumentation in a private namespace.
    def with_audit(saved_engine, existing_edits):
        return instrument_engine(saved_engine, (*existing_edits, *edits, *extra_edits))

    namespace = {**downgrade_runner.__globals__, "instrument_engine": with_audit}
    build = FunctionType(downgrade_runner.__code__, namespace)
    return build(engine)


def input_data(engine):
    paths = [Path(engine.__file__)]
    paths.extend(engine.CACHE_DIR / n for n in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    saved = json.loads((REFERENCE / "검산.json").read_text(encoding="utf-8"))
    assert all(sha256(p.read_bytes()).hexdigest() == saved["input_sha256"][p.name] for p in paths)
    source = engine.load_data()
    market = engine.precompute_series(source[1]["KOSPI"])
    return source, market, kospi_regimes(market)


def summarize(windows, fills, stops, cuts, rejects):
    if not windows:
        return {}
    leader_buys = [r for r in fills if r["route"] == "주도주"]
    leader_stops = [r for r in stops if r["route"] == "주도주"]
    mean_keys = ("index", "ret8", "avg_stock", "pre_entry_gap", "later_cash_gap", "same_exposure_gap",
                 "index_before_first_leader_pct", "first_open_gap", "no_stop_return_delta",
                 "post_first_buy_weight", "post_first_leader_weight", "pre_leader_index_gap",
                 "pre_leader_strategy_return")
    result = {f"mean_{key}": mean(r[key] for r in windows if r[key] is not None)
              for key in mean_keys if any(r[key] is not None for r in windows)}
    result.update(
        n=len(windows), median_ret=median(r["ret8"] for r in windows),
        max_ret=max(r["ret8"] for r in windows), worst_mdd=max(r["mdd"] for r in windows),
        hit_5=sum(r["ret8"] >= 5 for r in windows), hit_10=sum(r["ret8"] >= 10 for r in windows),
        ahead=sum(r["ret8"] > r["index"] for r in windows),
        first_day_buys=sum(r["first_buy_day"] == 1 for r in windows),
        median_first_buy=median(r["first_buy_day"] for r in windows if r["first_buy_day"]),
        first_day_leader=sum(r["first_leader_day"] == 1 for r in windows),
        no_leader=sum(r["first_leader_day"] is None for r in windows),
        no_leader_candidate=sum(r["first_leader_candidate_day"] is None for r in windows),
        no_strong_signal=sum(r["strong_signal_days"] == 0 for r in windows),
        no_buys=sum(r["buys"] == 0 for r in windows),
        leader_fills=len(leader_buys), fills=len(fills),
        leader_sizing=dict(Counter(r["sizing"] for r in leader_buys)),
        all_sizing=dict(Counter(r["sizing"] for r in fills)),
        cut_orders=len(cuts),
        stop_windows=sum(r["stops"] > 0 for r in windows),
        leader_stops=len(leader_stops), stops=len(stops),
        stop_rebounds=sum((r["hold_to_end_delta"] or 0) > 0 for r in stops),
        stopped_leader_rebounds=sum((r["hold_to_end_delta"] or 0) > 0 for r in leader_stops),
        stop_mark_end_pp=sum(r["hold_to_end_delta"] or 0 for r in stops) / CASH * 100 / len(windows),
        leader_stop_mark_end_pp=sum(r["hold_to_end_delta"] or 0 for r in leader_stops) / CASH * 100 / len(windows),
        stop_missing_end=sum(r["hold_to_end_delta"] is None for r in stops),
        pre_leader_candidate_blocks=dict(Counter(r["status"] for r in rejects)),
    )
    if any(r["first_leader_day"] for r in windows):
        result["median_first_leader"] = median(r["first_leader_day"] for r in windows if r["first_leader_day"])
    if any(r["first_leader_candidate_day"] for r in windows):
        result["median_first_candidate"] = median(r["first_leader_candidate_day"] for r in windows if r["first_leader_candidate_day"])
    return result


def main():
    engine = load_cross_check()
    source, market, regimes = input_data(engine)
    runner = replay_engine(engine)
    names = {row["code"]: row["name"] for row in source[0]}
    reference_path = REFERENCE / "상승·하락_구간별_성과.csv"
    with reference_path.open(encoding="utf-8-sig", newline="") as file:
        references = {
            (r["start"], r["policy"]): r
            for r in csv.DictReader(file)
            if r["band"] == "상승" and float(r["index"]) > 10 and "0.7%" in r["policy"]
        }
    assert len(references) == 58 and len({key[0] for key in references}) == 29
    windows, fills, stops, daily, cuts, rejects = [], [], [], [], [], []
    for year, start, end, fin_year, _ in PERIODS:
        pre = engine.precompute_period(*source, start, end, fin_year)
        base = candidate_variants(engine, pre, regimes, source[3], fin_year)[0]["baseline"]
        orders = short_stop_order(pre, base)
        scores = {sd: engine.score_day(pre["daily_raw"].get(sd, {}), CROSS_CHECK) for sd, _ in pre["sig_days"]}
        dates = {td: i for i, (_, td) in enumerate(pre["sig_days"])}
        for (seed, policy), ref in references.items():
            if ref["year"] != year:
                continue
            name = policy.split(" · ", 1)[0]
            days = pre["sig_days"][dates[seed]:dates[seed] + 8]
            assert len(days) == 8 and days[-1][1] == ref["end"]
            sliced = {**pre, "sig_days": days, "candidate_days": orders, "regimes": regimes, "trim_scores": scores}
            cfg = {**settings("current"), "strong_cap": CAPS[name], "strong_trade_risk": 0.007, "trim": True}
            outcome = runner(sliced, cfg)
            without = runner(sliced, {**cfg, "diagnostic_no_stop": True})
            for key, value in {"ret8": outcome["cum_ret"], "mdd": -outcome["mdd"], "buys": outcome["buys"],
                               "avg_stock": outcome["avg_w"], "trims": len(outcome["trim_trace"])}.items():
                assert value == float(ref[key]), (seed, policy, key)
            entries = outcome["entries"]
            assert len(entries) == outcome["buys"]
            entry_gap, cash_gap, selection, matched, daily_rows = index_gap(days, market, outcome, entries)
            timing = leader_timing(days, market, orders, entries, regimes)
            stop_input = {i: {**row, "pnl": row["qty"] * (row["exit_price"] * .9985 - row["entry_price"] * 1.0015)}
                          for i, row in enumerate(outcome["exits"])}
            marked = stop_marks(stop_input, pre, days[-1][1], names)
            meta = {"year": year, "start": seed, "end": ref["end"], "policy": name}
            first, leader = timing["first_buy"], timing["first_leader_buy"]
            equity = {d: nav for (_, d), nav in zip(days, outcome["equity_curve"], strict=True)}
            idx0 = market["c"][market["d2i"][days[0][0]]]
            pre_leader_ret = None
            if leader:
                prior = next(s for s,d in days if d == leader)
                # Measure the strategy at T-1 close and the benchmark at the same timestamp.
                pre_leader_ret = 100 * (equity.get(prior, CASH) / CASH - 1)
                pre_leader_index = 100 * (market["c"][market["d2i"][prior]] / idx0 - 1)
                pre_leader_gap = pre_leader_index - pre_leader_ret
            else:
                pre_leader_gap = None
            stock_weights = {row["date"]: 100 * row["close_stock"] / row["close_nav_before_window_end_cost"]
                             for row in daily_rows}
            windows.append({
                **meta, "index": float(ref["index"]), "ret8": outcome["cum_ret"], "mdd": -outcome["mdd"],
                "avg_stock": outcome["avg_w"], "buys": outcome["buys"], "stops": len(marked),
                "pre_entry_gap": entry_gap, "later_cash_gap": cash_gap, "same_exposure_gap": selection,
                "first_open_gap": daily_rows[0]["index_overnight_pp"], "sleeve_index": matched,
                "post_first_buy_weight": mean(v for d,v in stock_weights.items() if d >= first) if first else None,
                "post_first_leader_weight": mean(v for d,v in stock_weights.items() if d >= leader) if leader else None,
                "pre_leader_index_gap": pre_leader_gap, "pre_leader_strategy_return": pre_leader_ret,
                "no_stop_return_delta": without["cum_ret"] - outcome["cum_ret"], **timing,
            })
            fills.extend({**meta, "name": names[r["code"]], **r} for r in entries.values())
            stops.extend({**meta, **r} for r in marked)
            daily.extend({**meta, **r} for r in daily_rows)
            cuts.extend({**meta, "date": d, "code": code, "qty": qty, "price": px, "released": freed, "reason": reason}
                        for d, code, qty, px, freed, reason in outcome["trim_trace"])
            for signal, date in days:
                if leader and date > leader:
                    continue
                for rank, (code, route, _) in enumerate(orders.get(signal, ()), 1):
                    if route == "주도주" and outcome["decisions"][date, code] != "체결":
                        rejects.append({**meta, "date": date, "code": code, "name": names[code], "rank": rank,
                                        "status": outcome["decisions"][date, code]})
        print(f"{year}: reference fills, returns, weights and drawdowns matched.", flush=True)

    groups = {}
    for year in ("전체", "2025", "2026"):
        groups[year] = {}
        for policy in CAPS:
            groups[year][policy] = summarize(*[
                [r for r in rows if r["policy"] == policy and (year == "전체" or r["year"] == year)]
                for rows in (windows, fills, stops, cuts, rejects)
            ])
    paired = defaultdict(dict)
    for r in windows:
        paired[r["start"]][r["policy"]] = r
    comparison = Counter()
    for records in paired.values():
        a, b = (records[k] for k in CAPS)
        d = b["ret8"] - a["ret8"]
        comparison["10% 우위" if d > 1e-9 else "6% 우위" if d < -1e-9 else "동일"] += 1
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for path, rows in (
        ("구간별_격차분해.csv", windows), ("주문_체결원장.csv", fills), ("손절_8일종가대조.csv", stops),
        ("일별_노출원장.csv", daily), ("국면종료_감액원장.csv", cuts), ("첫주도주전_후보차단.csv", rejects),
    ):
        if rows:
            write_table(OUTPUT / path, rows)
    result = {"summary": groups, "paired": comparison, "reference_hash": sha256(reference_path.read_bytes()).hexdigest()}
    (OUTPUT / "검산.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"전체": groups["전체"], "paired": comparison}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
