"""Attribute the 2026 plan-14 eight-session comparison to fills, ranking and position limits."""
import csv
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_compare import CROSS_CHECK, kospi_regimes, load_cross_check
from bt.plan14_eight_day import candidate_tables, instrument_engine, settings, write_table

REFERENCE = ROOT / "results" / "comparisons" / "14차_8거래일_검산"
OUTPUT = ROOT / "results" / "diagnostics" / "14차_2026_체결원인"
CAPS = (("기본", 20, 10), ("20개 해제", None, 10), ("10종목 해제", 20, None), ("양쪽 해제", None, None))
DURATION = 8


def audit_engine(engine, additional_edits=()):
    edits = [
        ("    events = []", "    events = []\n    trades = []\n    decisions = {}\n    held_at_open = {}"),
        ("    for day_idx, (sd, td) in enumerate(sig_days):",
         "    def save_trade(code, position, exit_day, price, reason):\n"
         "        qty = position['qty']\n"
         "        paid = qty * position['entry_price'] * (1 + cost_rate)\n"
         "        net = qty * price * (1 - cost_rate) - paid\n"
         "        trades.append((code, position['entry_day'], exit_day, position['route'], qty,\n"
         "                       position['entry_price'], price, paid, net, reason))\n"
         "    for day_idx, (sd, td) in enumerate(sig_days):"),
        ("        cands = ranked[:20]",
         "        cands = ranked[:cfg['candidate_cap']]\n"
         "        held_at_open[td] = set(positions)\n"
         "        for place, (code, _, _) in enumerate(ranked, 1):\n"
         "            reason = '기존 보유' if code in positions else ('20개 조사 상한' if place > len(cands) else '미분류')\n"
         "            decisions[td, code] = (reason, place)"),
        ("            if len(positions) >= 10:\n                counters['최대 10종목'] += len(cands) - index\n                break",
         "            if cfg['position_cap'] is not None and len(positions) >= cfg['position_cap']:\n"
         "                for place, (skipped, _, _) in enumerate(cands[index:], index + 1):\n"
         "                    decisions[td, skipped] = ('기존 보유' if skipped in positions else '10종목 보유 상한', place)\n"
         "                counters['최대 10종목'] += len(cands) - index\n"
         "                break"),
        ("                \"pending_exit\": False,", "                \"pending_exit\": False,\n"
         "                \"entry_day\": td,\n                \"route\": route,"),
        ("            counters['체결 ' + route] += 1", "            decisions[td, code] = ('체결', index + 1)\n"
         "            counters['체결 ' + route] += 1"),
        ("                counters['60일선 청산'] += 1\n                exit_p = s[\"o\"][ti]",
         "                counters['60일선 청산'] += 1\n                exit_p = s[\"o\"][ti]\n"
         "                save_trade(code, pos, td, exit_p, '60일선 청산')"),
        ("                exit_p = op\n                cash +=", "                exit_p = op\n"
         "                save_trade(code, pos, td, exit_p, '시가 손절')\n                cash +="),
        ("                exit_p = sp\n                cash +=", "                exit_p = sp\n"
         "                save_trade(code, pos, td, exit_p, '장중 손절')\n                cash +="),
        ("        final_nav += pos[\"qty\"] * cl * (1.0 - cost_rate)",
         "        save_trade(code, pos, last_td, cl, '8일 종가 평가')\n"
         "        final_nav += pos[\"qty\"] * cl * (1.0 - cost_rate)"),
        ("        \"events\": events,", "        \"events\": events,\n"
         "        \"trades\": trades,\n        \"decisions\": decisions,\n        \"held_at_open\": held_at_open,"),
    ]
    reasons = [
        ("counters['시가 미확인'] += 1", "'시가 미확인'"),
        ("counters['ATR 미확인'] += 1", "'ATR 미확인'"),
        ("counters['상승 갭 +3% 초과'] += 1", "'상승 갭 +3% 초과'"),
        ("counters['시가 60일선 이하'] += 1", "'시가 60일선 이하'"),
        ("counters['계좌위험 잔여 부족' if rem_acct_risk < nav * cfg['trade_risk'] else '거래위험 1주 미달'] += 1",
         "'계좌위험 잔여 부족' if rem_acct_risk < nav * cfg['trade_risk'] else '거래위험 1주 미달'"),
        ("counters[min(limits, key=limits.get)] += 1", "min(limits, key=limits.get)"),
        ("counters['현금 한도'] += 1", "'현금 한도'"),
    ]
    for old, label in reasons:
        edits.append((old, old + f"\n                decisions[td, code] = ({label}, index + 1)"))
    return instrument_engine(engine, (*edits, *additional_edits))


def ordered_controls(tables):
    current = tables["current"]
    relative = tables["relative_strength"]
    controls = {"현행": current, "눌림 우선만": {}, "같은 65점 대상·주도주 순위만": {}, "상대강도안": relative}
    for day, candidates in current.items():
        admitted = {code for code, _, _ in candidates}
        priority = sorted(candidates, key=lambda row: row[1] != "눌림")
        same_pool_rs = [row for row in relative[day] if row[0] in admitted]
        assert {row[0] for row in same_pool_rs} == admitted
        controls["눌림 우선만"][day] = priority
        controls["같은 65점 대상·주도주 순위만"][day] = same_pool_rs
    return controls


def trade_rows(result):
    columns = ("code", "buy", "sell", "route", "qty", "entry_price", "exit_price", "paid", "pnl", "exit_reason")
    rows = [dict(zip(columns, record)) for record in result["trades"]]
    keyed = {(row["buy"], row["code"]): row for row in rows}
    assert len(keyed) == len(rows) == result["buys"]
    assert abs(sum(row["pnl"] for row in rows) / 1_000_000 - result["cum_ret"]) < 1e-8
    return keyed


def trade_attribution(start, old, new, names, scores):
    a, b = trade_rows(old), trade_rows(new)
    output = []
    for key in sorted(a.keys() | b.keys()):
        left, right = a.get(key), b.get(key)
        date, code = key
        status_old, rank_old = old["decisions"].get(key, ("후보 없음", None))
        status_new, rank_new = new["decisions"].get(key, ("후보 없음", None))
        if left and not right and code in new["held_at_open"][date]:
            status_new = "기존 보유"
        if right and not left and code in old["held_at_open"][date]:
            status_old = "기존 보유"
        if left and right:
            group = "공통 체결"
        else:
            group = "현행만 체결" if left else "상대강도만 체결"
        old_pnl = left["pnl"] if left else 0
        new_pnl = right["pnl"] if right else 0
        row = {"start": start, "buy": date, "code": code, "name": names[code],
               "group": group, "quant_score": scores[date].get(code), "pnl_delta": new_pnl - old_pnl}
        for prefix, trade, status, rank in (("current", left, status_old, rank_old), ("rs", right, status_new, rank_new)):
            row.update({f"{prefix}_{col}": trade[col] if trade else None
                        for col in ("route", "qty", "entry_price", "sell", "exit_price", "paid", "pnl", "exit_reason")})
            row[f"{prefix}_decision"], row[f"{prefix}_rank"] = status, rank
        output.append(row)
    assert abs(sum(row["pnl_delta"] for row in output) / 1_000_000 - (new["cum_ret"] - old["cum_ret"])) < 1e-8
    return output


def group_summary(rows):
    delta = sum(row["pnl_delta"] for row in rows)
    result = {"count": len(rows), "pnl_delta": delta}
    for side in ("current", "rs"):
        traded = [row for row in rows if row[f"{side}_pnl"] is not None]
        result[f"{side}_pnl"] = sum(row[f"{side}_pnl"] for row in traded)
        result[f"{side}_wins"] = sum(row[f"{side}_pnl"] > 0 for row in traded)
        result[f"{side}_paid"] = sum(row[f"{side}_paid"] for row in traded)
    return result


def aggregate_by(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return {name: group_summary(values) for name, values in groups.items()}


def main():
    original = json.loads((REFERENCE / "검산.json").read_text(encoding="utf-8"))
    engine = load_cross_check()
    cache_paths = [Path(engine.__file__)]
    cache_paths.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    for path in cache_paths:
        if sha256(path.read_bytes()).hexdigest() != original["input_sha256"][path.name]:
            raise RuntimeError(f"Different data or engine: {path.name}")
    with (REFERENCE / "구간별_성과.csv").open(encoding="utf-8-sig", newline="") as file:
        selected = {(row["start"], row["side"]): row for row in csv.DictReader(file)
                    if row["year"] == "2026" and row["side"] in ("current", "relative_strength")}
    starts = sorted({key[0] for key in selected})
    assert len(starts) == 169
    source = engine.load_data()
    pre = engine.precompute_period(*source, "20260401", "20261218", 2025)
    index = engine.precompute_series(source[1]["KOSPI"])
    regimes = kospi_regimes(index)
    tables, _, _ = candidate_tables(engine, pre, regimes, {}, source[3], 2025)
    controls = ordered_controls(tables)
    dates = {day: i for i, (_, day) in enumerate(pre["sig_days"])}
    scores = {day: engine.score_day(pre["daily_raw"].get(signal, {}), CROSS_CHECK)
              for signal, day in pre["sig_days"]}
    names = {code["code"]: code["name"] for code in source[0]}
    run = audit_engine(engine)
    all_attribution, all_cases, cap_recaptures = [], [], []
    missed_transitions = Counter()
    for start in starts:
        offset = dates[start]
        days = pre["sig_days"][offset:offset + DURATION]
        reference = selected[start, "current"]
        assert len(days) == DURATION and days[-1][1] == reference["end"]
        comparisons = {}
        for label, candidates in controls.items():
            scenarios = CAPS if label in ("현행", "상대강도안") else CAPS[:1]
            for scenario, candidate_cap, position_cap in scenarios:
                result = run({**pre, "candidate_days": candidates, "sig_days": days},
                             {**settings("current"), "candidate_cap": candidate_cap, "position_cap": position_cap})
                comparisons[label, scenario] = result
                all_cases.append({"start": start, "end": reference["end"], "side": label, "caps": scenario,
                                  "ret8": result["cum_ret"], "mdd": -result["mdd"], "buys": result["buys"]})
        old, new = comparisons["현행", "기본"], comparisons["상대강도안", "기본"]
        for label, result in (("current", old), ("relative_strength", new)):
            item = selected[start, label]
            assert result["cum_ret"] == float(item["ret8"]) and -result["mdd"] == float(item["mdd"])
            assert result["buys"] == int(item["buys"])
        attributed = trade_attribution(start, old, new, names, scores)
        all_attribution.extend(attributed)
        cap_keys = {scenario: trade_rows(comparisons["상대강도안", scenario]) for scenario, _, _ in CAPS[1:]}
        for row in attributed:
            if row["group"] != "현행만 체결":
                continue
            key = row["buy"], row["code"]
            for scenario, trades in cap_keys.items():
                alternative = comparisons["상대강도안", scenario]
                recovered_status, _ = alternative["decisions"].get(key, ("후보 없음", None))
                missed_transitions[(scenario, row["rs_decision"], recovered_status)] += 1
                captured = trades.get(key)
                if captured:
                    cap_recaptures.append({"start": start, "buy": row["buy"], "code": row["code"],
                                          "name": row["name"], "rs_block": row["rs_decision"], "relaxed_cap": scenario,
                                          "current_pnl": row["current_pnl"], "replayed_pnl": captured["pnl"]})

    metrics = {}
    for label, scenario in dict.fromkeys((row["side"], row["caps"]) for row in all_cases):
        sample = [row for row in all_cases if row["side"] == label and row["caps"] == scenario]
        current = {row["start"]: row["ret8"] for row in all_cases if row["side"] == label and row["caps"] == "기본"}
        diffs = [row["ret8"] - current[row["start"]] for row in sample]
        metrics[f"{label}/{scenario}"] = {
            "return_median": median(row["ret8"] for row in sample), "return_mean": mean(row["ret8"] for row in sample),
            "mdd_median": median(row["mdd"] for row in sample), "mdd_worst": max(row["mdd"] for row in sample),
            "buys": sum(row["buys"] for row in sample), "no_buy": sum(row["buys"] == 0 for row in sample),
            "ahead_vs_same_rank_default": sum(diff > 1e-9 for diff in diffs),
            "behind_vs_same_rank_default": sum(diff < -1e-9 for diff in diffs),
        }
    old_only = [row for row in all_attribution if row["group"] == "현행만 체결"]
    groups = aggregate_by(all_attribution, lambda row: row["group"])
    blockers = aggregate_by(old_only, lambda row: row["rs_decision"])
    codes = aggregate_by(all_attribution, lambda row: f"{row['code']} {row['name']}")
    new_only = [row for row in all_attribution if row["group"] == "상대강도만 체결"]
    by_new_score = aggregate_by(new_only, lambda row: (
        "미산출" if row["quant_score"] is None else "65점 미달" if row["quant_score"] < 65 else "65점 이상"
    ))
    replays = Counter((row["relaxed_cap"], row["rs_block"]) for row in cap_recaptures)
    acts = {
        "현행만 청산": dict(Counter(row["current_exit_reason"] for row in old_only)),
        "상대강도만 청산": dict(Counter(row["rs_exit_reason"] for row in all_attribution if row["group"] == "상대강도만 체결")),
    }
    payload = {"metrics": metrics, "trade_groups": groups, "missed_current_reasons": blockers, "by_stock": codes,
               "replays": {f"{k[0]}/{k[1]}": v for k, v in replays.items()}, "exit_reasons": acts,
               "new_only_by_quant_score": by_new_score,
               "missed_trade_transition": {"/".join(k): v for k, v in missed_transitions.items()}}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "거래별_손익대조.csv", all_attribution)
    write_table(OUTPUT / "구간별_순위와_상한.csv", all_cases)
    if cap_recaptures:
        write_table(OUTPUT / "상한_해제_회복체결.csv", cap_recaptures)
    (OUTPUT / "원인집계.json").write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"metrics": metrics, "trade_groups": groups, "missed_current_reasons": blockers,
                      "replays": payload["replays"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
