"""Eight-session comparison of separate plan-14 candidates using the saved daily-bar engine."""
import csv
import inspect
import json
import math
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_compare import CROSS_CHECK, PERIODS, is_leader, kospi_regimes, load_cross_check

REFERENCE = ROOT / "results" / "comparisons" / "14차_주도주_비교"
OUTPUT = ROOT / "results" / "comparisons" / "14차_8거래일_검산"
HORIZONS = (3, 5, 8)
ARMS = ("current", "relative_strength", "down_gap", "rebound", "trade_risk")
STRONG, CORRECTION = "강한 상승", "조정·하락전환"


def annual_profit_and_equity_proxy(financials, code, year):
    filing = financials.get(code, {})
    values = [filing.get(field, {}).get(str(year)) for field in ("영업이익", "BPS")]
    if any(value is None for value in values):
        return "재무 대용치 미확인"
    if min(values) <= 0:
        return "영업이익 또는 BPS 비양수"
    return None


def excess_returns(pre, day, code):
    stock = pre["series"][code]
    market = pre["meta"][code]["market"]
    index = pre["idx_kospi"] if market == "KOSPI" else pre["idx_kosdaq"]
    at, market_at = stock["d2i"][day], index["d2i"][day]
    result = []
    for days in (20, 60):
        old = stock["d2i"].get(index["dates"][market_at - days])
        if old is None:
            return None
        result.append(stock["c"][at] / stock["c"][old] - index["c"][market_at] / index["c"][market_at - days])
    return tuple(result)


def rebound_days(index, regimes):
    """Track only peaks and lows that were observable by the close."""
    close = index["c"]
    active, armed, low, low_at, event = False, True, 0.0, 0, 0
    eligible = {}
    for i in range(59, len(close)):
        day = index["dates"][i]
        price = close[i]
        drawdown = price / max(close[i - 59:i + 1]) - 1
        if drawdown > -0.05:
            armed, active = True, False
        if armed and drawdown <= -0.10:
            event += 1
            armed, active, low, low_at = False, True, price, i
        if not active:
            continue
        mode = regimes[day]
        if mode in (STRONG, "일반 상승"):
            active = False
            continue
        if price < low:
            low, low_at = price, i
        if (mode in ("횡보", CORRECTION) and 1 <= i - low_at <= 20
                and price / low >= 1.03 and price > mean(close[i - 4:i + 1])):
            eligible[day] = event
    return eligible


def rebound_price(pre, day, code):
    stock = pre["series"][code]
    at = stock["d2i"][day]
    return stock["c"][at] > max(stock["h"][at - 1], mean(stock["c"][at - 9:at + 1]))


def candidate_tables(engine, pre, regimes, rebounds, financials, year):
    tables = {side: {} for side in ARMS}
    funnel = Counter()
    removed = Counter()
    rank = engine.percentile_ranks
    for day, raw in pre["daily_raw"].items():
        if not raw:
            continue
        scores = engine.score_day(raw, CROSS_CHECK)
        strong = regimes[day] == STRONG
        leaders = {code for code in raw if strong and is_leader(pre, day, code)}
        for code in leaders:
            funnel["주도주 가격 조건"] += 1
            if not raw[code]["long_trend"]:
                funnel["공통 200일 추세 미달"] += 1
            elif code not in scores:
                funnel["점수 미산출"] += 1
            elif scores[code] < 65:
                funnel["65점 미달"] += 1
            else:
                funnel["65점 통과"] += 1

        qualified = {}
        for code in raw:
            reason = annual_profit_and_equity_proxy(financials, code, year)
            if reason is None:
                qualified[code] = raw[code]
            elif code in leaders:
                removed[reason] += 1
        eligible = [code for code, info in qualified.items() if info["long_trend"]]
        pullback = {code for code in eligible if qualified[code]["cross_up"] and qualified[code]["vol_ratio"] > 1}
        trend_leaders = leaders.intersection(eligible)
        final_current = {code for code in pullback | trend_leaders if scores.get(code, -1) >= 65}

        def score_key(code):
            return -scores[code], -qualified[code]["amt20"], code

        current = [(code, "눌림" if code in pullback else "주도주", 0)
                   for code in sorted(final_current, key=score_key)]
        relative, rebound = current, current
        if strong or day in rebounds:
            # Rank the common liquidity/financial pool before applying technical filters.
            pool_excess = {code: values for code in qualified if (values := excess_returns(pre, day, code)) is not None}
            ranks20 = rank({code: values[0] for code, values in pool_excess.items()})
            ranks60 = rank({code: values[1] for code, values in pool_excess.items()})
            composite = {code: (ranks20[code] + ranks60[code]) / 2 for code in ranks20}

            def strength_key(code):
                return -composite[code], -qualified[code]["amt20"], code

            if strong:
                old_pullback = pullback.intersection(final_current)
                rs_codes = trend_leaders.intersection(composite).difference(old_pullback)
                relative = [(code, "눌림", 0) for code in sorted(old_pullback, key=score_key)]
                relative.extend((code, "주도주", 0) for code in sorted(rs_codes, key=strength_key))
                for code in rs_codes:
                    if code not in scores:
                        funnel["재무 통과·점수 미산출 재진입"] += 1
                    elif scores[code] < 65:
                        funnel["재무 통과·65점 미달 재진입"] += 1

            if day in rebounds:
                top = sorted(composite, key=strength_key)[:math.ceil(len(composite) * 0.20)]
                new = [code for code in top if code not in final_current and min(pool_excess[code]) > 0
                       and rebound_price(pre, day, code)]
                rebound = current + [(code, "급락반등", rebounds[day]) for code in new]

        day_candidates = dict(current=current, relative_strength=relative, down_gap=current,
                              rebound=rebound, trade_risk=current)
        for side, candidates in day_candidates.items():
            tables[side][day] = candidates
    return tables, dict(funnel), dict(removed)


def instrument_engine(engine, additional_edits=()):
    """Use the original ledger, adding candidate ordering and first-cause audit counters in memory."""
    source = inspect.getsource(engine.run_strategy)
    start = source.index("        # 2. Generate candidates")
    stop = source.index("        # 3. Compute start-of-day equity", start)
    source = source[:start] + """        # Candidates were prepared from the information known at the preceding close.
        ranked = pre["candidate_days"].get(sd, [])
        cands = ranked[:20]
        counters["일일 후보 20개 상한"] += len(ranked) - len(cands)
        sig_count_total += len(cands)

""" + source[stop:]
    edits = [
        ("    positions = {}  # code -> {qty, entry_price, stop_price, planned_risk, sector, pending_exit}",
         "    positions = {}\n    counters = Counter()\n    events = []\n    rebound_used = set()"),
        ("        for sc, amt20, code in cands:\n            if len(positions) >= 10:\n                break\n            if code in positions:\n                continue",
         "        for index, (code, route, episode) in enumerate(cands):\n"
         "            if len(positions) >= 10:\n"
         "                counters['최대 10종목'] += len(cands) - index\n"
         "                break\n"
         "            if code in positions:\n"
         "                counters['기존 보유'] += 1\n"
         "                continue\n"
         "            if episode and (episode, code) in rebound_used:\n"
         "                counters['동일 급락 사건 중복'] += 1\n"
         "                continue"),
        ("            if ti is None:\n                continue\n            open_p = s[\"o\"][ti]",
         "            if ti is None:\n                counters['시가 미확인'] += 1\n                continue\n            open_p = s[\"o\"][ti]"),
        ("            if atr is None or atr <= 0:\n                continue",
         "            if atr is None or atr <= 0:\n                counters['ATR 미확인'] += 1\n                continue"),
        ("            if open_p > prev_c * 1.03 or open_p <= prev_ma60:\n                continue",
         "            if open_p > prev_c * 1.03:\n                counters['상승 갭 +3% 초과'] += 1\n                continue\n"
         "            if open_p <= prev_ma60:\n                counters['시가 60일선 이하'] += 1\n                continue\n"
         "            if cfg['down_gap'] and open_p <= prev_c * 0.97:\n"
         "                counters['하락 갭 재확인 보류'] += 1\n"
         "                if pre.get('trace'):\n"
         "                    events.append((td, code, '하락 갭 재확인 보류', open_p, prev_c))\n"
         "                continue"),
        ("trade_risk_lim = min(nav * 0.005, rem_acct_risk)",
         "trade_risk_lim = min(nav * cfg['trade_risk'], rem_acct_risk)"),
        ("            if trade_risk_lim < risk_ps:\n                continue",
         "            if trade_risk_lim < risk_ps:\n"
         "                counters['계좌위험 잔여 부족' if rem_acct_risk < nav * cfg['trade_risk'] else '거래위험 1주 미달'] += 1\n"
         "                continue"),
        ("            if qty <= 0:\n                continue",
         "            if qty <= 0:\n"
         "                limits = {'종목 한도': max_stock_amt, '업종 한도': max_sector_amt,\n"
         "                          '시장 충격 한도': max_regime_amt, '현금 한도': max_cash_amt}\n"
         "                counters[min(limits, key=limits.get)] += 1\n"
         "                continue"),
        ("            if cost > cash:\n                continue",
         "            if cost > cash:\n                counters['현금 한도'] += 1\n                continue"),
        ("            buys_today += 1\n            total_buys += 1",
         "            if episode:\n                rebound_used.add((episode, code))\n"
         "            counters['체결 ' + route] += 1\n"
         "            if pre.get('trace'):\n                events.append((td, code, '매수 ' + route, open_p, prev_c))\n"
         "            buys_today += 1\n            total_buys += 1"),
        ("            if op <= sp:\n                exit_p = op",
         "            if op <= sp:\n                counters['시가 손절선 하회 청산'] += 1\n"
         "                if pre.get('trace'):\n                    events.append((td, code, '시가 손절', op, sp))\n"
         "                exit_p = op"),
        ("            elif lo <= sp:\n                exit_p = sp",
         "            elif lo <= sp:\n                counters['장중 2 ATR 손절'] += 1\n"
         "                if pre.get('trace'):\n                    events.append((td, code, '장중 손절', sp, sp))\n"
         "                exit_p = sp"),
        ("                exit_p = s[\"o\"][ti]", "                counters['60일선 청산'] += 1\n                exit_p = s[\"o\"][ti]"),
        ("        \"signals\": sig_count_total,", "        \"signals\": sig_count_total,\n"
         "        \"reasons\": dict(counters),\n        \"events\": events,"),
    ]
    for old, new in (*edits, *additional_edits):
        if source.count(old) != 1:
            raise RuntimeError(f"Saved engine changed at {old.strip()!r}")
        source = source.replace(old, new, 1)
    namespace = dict(vars(engine), Counter=Counter)
    exec(compile(source, f"{engine.__file__} [eight-session audit]", "exec"), namespace)
    return namespace["run_strategy"]


def settings(side):
    return {**CROSS_CHECK, "down_gap": side == "down_gap", "trade_risk": 0.0075 if side == "trade_risk" else 0.005}


def quote_check(engine, pre, tables, run, dates):
    # 14차 원래 후보 생성과 동일한 리스트를 넣어 바뀐 엔진의 주문·손익 계산만 대조한다.
    old = engine.run_strategy(pre, CROSS_CHECK)
    rel = []
    for sd, _ in pre["sig_days"]:
        eligible = pre["daily_raw"].get(sd, {})
        scores = engine.score_day(eligible, CROSS_CHECK)
        codes = [code for code, info in eligible.items() if info["long_trend"]
                 and info["cross_up"] and info["vol_ratio"] > 1 and scores.get(code, -1) >= 65]
        codes.sort(key=lambda code: (-scores[code], -eligible[code]["amt20"], code))
        rel.append((sd, [(code, "눌림", 0) for code in codes]))
    new = run({**pre, "candidate_days": dict(rel)}, settings("current"))
    for key in ("cum_ret", "mdd", "buys", "avg_w", "zero_10d"):
        if old[key] != new[key]:
            raise RuntimeError(f"Replay disagrees with saved engine for {dates}: {key}")
    # A comparison arm can differ only by the configuration or by the candidate list.
    assert tables["current"] == tables["down_gap"] == tables["trade_risk"]


def write_table(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows):
    summary = {}
    for year in ("2025", "2026", "전체"):
        summary[year] = {}
        for side in ARMS:
            sample = [row for row in rows if row["side"] == side and (year == "전체" or row["year"] == year)]
            zero = sum(row["buys"] == 0 for row in sample)
            summary[year][side] = {
                "windows": len(sample),
                **{f"return_{n}d_median": median(row[f"ret{n}"] for row in sample) for n in HORIZONS},
                "return_8d_mean": mean(row["ret8"] for row in sample),
                "mdd_median": median(row["mdd"] for row in sample),
                "mdd_worst": max(row["mdd"] for row in sample),
                "no_buy": zero, "no_buy_pct": 100 * zero / len(sample),
                "avg_stock": mean(row["avg_stock"] for row in sample),
                "buys_mean": mean(row["buys"] for row in sample),
            }
    return summary


def main():
    engine = load_cross_check()
    data = engine.load_data()
    index = engine.precompute_series(data[1]["KOSPI"])
    regimes = kospi_regimes(index)
    rebound = rebound_days(index, regimes)
    run = instrument_engine(engine)
    reference = csv.DictReader((REFERENCE / "10거래일_구간.csv").read_text(encoding="utf-8-sig").splitlines())
    date_rows = list(reference)
    assert len(date_rows) == 319
    rows, audit, window_checks = [], [], []
    reason_counts, funnels, removed = defaultdict(Counter), {}, {}
    for year, start, end, financial_year, _ in PERIODS:
        pre = engine.precompute_period(*data, start, end, financial_year)
        tables, funnels[year], removed[year] = candidate_tables(engine, pre, regimes, rebound, data[3], financial_year)
        quote_check(engine, pre, tables, run, year)
        positions = {day: i for i, (_, day) in enumerate(pre["sig_days"])}
        seeds = [row["start"] for row in date_rows if row["year"] == year]
        for seed in seeds:
            first = positions[seed]
            for side in ARMS:
                sliced = {**pre, "candidate_days": tables[side], "trace": seed in ("20260424", "20260527", "20260608")}
                config = settings(side)
                path = {}
                for n in HORIZONS:
                    path[n] = run({**sliced, "sig_days": pre["sig_days"][first:first + n]}, config)
                if first + 8 > len(pre["sig_days"]):
                    raise RuntimeError("Incomplete eight-session window")
                metrics = path[8]
                end_day = pre["sig_days"][first + 7][1]
                rows.append({"year": year, "start": seed, "end": end_day, "side": side,
                             **{f"ret{n}": path[n]["cum_ret"] for n in HORIZONS},
                             "mdd": -metrics["mdd"], "buys": metrics["buys"], "avg_stock": metrics["avg_w"]})
                reason_counts[year, side].update(metrics["reasons"])
                if sliced["trace"]:
                    for day, code, reason, price, reference in metrics["events"]:
                        audit.append({"start": seed, "side": side, "date": day, "code": code,
                                      "reason": reason, "price": price, "reference": reference})
        if year == "2026":
            for left, right in (("20260424", "20260511"), ("20260527", "20260610"), ("20260608", "20260619")):
                dates = [(signal, day) for signal, day in pre["sig_days"] if left <= day <= right]
                for side in ARMS:
                    metrics = run({**pre, "candidate_days": tables[side], "sig_days": dates, "trace": True},
                                  settings(side))
                    for day, code, reason, price, reference in metrics.pop("events"):
                        audit.append({"start": f"{left}~{right}", "side": side, "date": day, "code": code,
                                      "reason": reason, "price": price, "reference": reference})
                    window_checks.append({"start": left, "end": right, "side": side, **metrics})
        print(f"{year}: {len(seeds)} paired starts evaluated.", flush=True)

    result = summarize(rows)
    inputs = [Path(engine.__file__), REFERENCE / "10거래일_구간.csv"]
    inputs.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    payload = {
        "summary": result, "leader_price_funnel": funnels, "failed_common_finance": removed,
        "rebound_dates": rebound, "case_windows": window_checks,
        "reasons": {f"{year}/{side}": dict(counts) for (year, side), counts in reason_counts.items()},
        "input_sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in inputs},
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "구간별_성과.csv", rows)
    write_table(OUTPUT / "사례_체결.csv", audit)
    (OUTPUT / "검산.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"summary": result, "funnel": funnels, "finance": removed}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
