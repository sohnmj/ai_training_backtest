"""Compare three independent additions against plan-14's adopted 10% rally cap."""
import csv
import json
import os
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_eight_day import annual_profit_and_equity_proxy, candidate_tables, rebound_days
from bt.plan14_rally_ten_attribution import (
    CROSS_CHECK, PERIODS, REFERENCE, candidate_variants, input_data, load_cross_check, replay_engine,
    settings, short_stop_order, write_table,
)

OUTPUT = ROOT / "results" / "comparisons" / "14차_조기감액_반등_A60_단독비교"
COMMON = Path(os.environ.get("PLAN14_FLOW_DIR", ROOT / "data" / "flows"))
BASE, EARLY, REBOUND, A60, PRICE = "현행", "조기 감액", "급락 반등", "횡보 A60", "횡보 A60 가격 대용"
ARMS = (BASE, EARLY, REBOUND, A60, PRICE)
STRONG, NORMAL, CORRECTION, SIDEWAYS = "강한 상승", "일반 상승", "조정·하락전환", "횡보"


def early_runner(engine):
    def cut_proportion(positions, series, day, cash, cost_rate):
        sales = []
        for code, pos in positions.items():
            stock = series[code]
            at = stock["d2i"].get(day)
            qty = pos["qty"] // 4
            if not qty or at is None or stock["o"][at] <= 0 or stock["v"][at] <= 0:
                continue
            price = stock["o"][at]
            released = pos["planned_risk"] * qty / pos["qty"]
            cash += qty * price * (1 - cost_rate)
            pos["qty"] -= qty
            pos["planned_risk"] -= released
            sales.append((day, code, qty, price, released, EARLY))
        return cash, sales

    engine.cut_proportion = cut_proportion
    return replay_engine(engine, [
        ("    seen_strong = False", "    seen_strong = False\n    warned_yesterday = False"),
        ("        # 3. Compute start-of-day equity (at today's open for held positions)",
         "        warned = cfg.get('early') and sd in pre.get('warnings', {})\n"
         "        if warned and not warned_yesterday:\n"
         "            cash, early_sales = cut_proportion(positions, series, td, cash, cost_rate)\n"
         "            trim_trace.extend(early_sales)\n"
         "        warned_yesterday = warned\n"
         "        # 3. Compute start-of-day equity (at today's open for held positions)"),
    ])


def alerts(pre, market, modes):
    """A weak close within the existing strong regime, using the eligible universe's breadth."""
    c = market["c"]
    warnings = {}
    for day, rows in pre["daily_raw"].items():
        if modes[day] != STRONG:
            continue
        i = market["d2i"][day]
        returns = []
        for code in rows:
            s = pre["series"][code]
            d = s["d2i"][day]
            if d > 0 and s["dates"][d-1] == market["dates"][i-1]:
                returns.append(s["c"][d] / s["c"][d-1] - 1)
        breadth = sum(r > 0 for r in returns) / len(returns) if returns else None
        index_return = c[i] / c[i-1] - 1
        index_rule = index_return <= -.02 and c[i] < mean(c[i-4:i+1])
        breadth_rule = len(returns) >= 50 and breadth <= 1/3 and index_return <= -.01
        if index_rule or breadth_rule:
            warnings[day] = {
                "index_pct": 100 * index_return, "issue_count": len(returns),
                "advancing_pct": 100 * breadth if breadth is not None else None,
                "index_rule": index_rule, "breadth_rule": breadth_rule,
            }
    return warnings


def transition_rebound(index, modes):
    """Keep the correction filter and allow only the first qualifying general-up transition close."""
    c = index["c"]
    armed, active, low, low_i, event = True, False, 0.0, 0, 0
    qualified, audit = {}, {}
    for i in range(59, len(c)):
        day, mode = index["dates"][i], modes[index["dates"][i]]
        drawdown = c[i] / max(c[i-59:i+1]) - 1
        if drawdown > -.05:
            armed = True
        if armed and not active and drawdown <= -.10:
            event += 1
            armed, active, low, low_i = False, True, c[i], i
        if not active:
            continue
        if c[i] < low:
            low, low_i = c[i], i
        ma5 = mean(c[i-4:i+1])
        bounce = c[i] / low - 1
        if mode == STRONG:
            reason = "강한 상승 전환으로 종료"
        elif mode not in (CORRECTION, NORMAL):
            reason = "조정 또는 첫 일반 상승 아님"
        elif not 1 <= i-low_i <= 20:
            reason = "저점 후 1~20일 미충족"
        elif c[i] / c[i-1] - 1 <= -.03:
            reason = "당일 지수 -3% 이하"
        elif bounce < .03:
            reason = "저점 대비 3% 회복 미달"
        elif c[i] <= ma5:
            reason = "지수 5일선 이하"
        else:
            reason = "신호"
            qualified[day] = event
        audit[day] = {"signal": day, "mode": mode, "event": event, "observed_low_date": index["dates"][low_i],
                      "observed_low": low, "rebound_pct": 100 * bounce, "index_close": c[i], "ma5": ma5,
                      "reason": reason, "ends": mode in (STRONG, NORMAL)}
        if mode in (STRONG, NORMAL) or i-low_i > 20:
            active = False
    return qualified, audit


def price_a60(stock, index, day, atr):
    """116's A60 price pattern on the contest data, keeping the contest's history and fills."""
    i = stock["d2i"][day]
    idx = index["d2i"][day]
    if not atr or atr <= 0 or i < 249 or stock["dates"][i-20:i+1] != index["dates"][idx-20:idx+1]:
        return False
    c, o, h, l, v = (stock[k] for k in ("c", "o", "h", "l", "v"))
    def average(n, ago=0):
        end = i + 1 - ago
        return mean(c[end-n:end])
    ma20, ma60, ma120, ma224 = (average(n) for n in (20,60,120,224))
    if not (ma20 > ma60 > ma120 and ma60 > average(60,10) and c[i] > ma224
            and 0 < (c[i]-ma60)/atr <= 1.5 and c[i] > max(o[i], c[i-1]) and atr/c[i] < .05):
        return False
    if not all(c[i-k] >= average(120,k) for k in range(1,6)):
        return False
    if not any(l[i-k] <= average(60,k) <= h[i-k] for k in range(1,6)):
        return False
    if v[i] < .9 * median(v[i-20:i]) or c[i]*v[i] < .9 * median(c[j]*v[j] for j in range(i-20,i)):
        return False
    if (c[i]-ma60 < .5*atr and 2*c[i] < h[i]+l[i]):
        return False
    stop_hint = min(l[i-4:i+1]) - .5*atr
    tick = [1,5,10,50,100,500,1000][sum(stop_hint >= x for x in (2000,5000,20000,50000,200000,500000))]
    if not 0 < (c[i] - (stop_hint//tick)*tick) / c[i] <= .08:
        return False
    for j in range(i-2, i+1):
        ret = c[j] / c[j-1] - 1
        d = index["d2i"][stock["dates"][j]]
        market_ret = index["c"][d] / index["c"][d-1] - 1
        if (abs(ret) >= .08 or abs(o[j]/c[j-1]-1) >= .06 or (h[j]-l[j])/c[j-1] >= .12
                or (abs(ret) >= .05 and abs(ret-market_ret) >= .06)):
            return False
    return True


def flow_cache(needed):
    """Read only matching shared-cache files. Conflicting values are kept and later rejected."""
    seen = defaultdict(set)
    paths = defaultdict(set)
    stats = Counter()
    for p in COMMON.rglob("*.json"):
        code = p.name.split("_",1)[0]
        if code not in needed:
            continue
        stats["matching_files"] += 1
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except (UnicodeError, json.JSONDecodeError):
            stats["invalid_files"] += 1
            continue
        if not isinstance(data, list):
            stats["other_format"] += 1
            continue
        for record in data:
            if not isinstance(record, dict) or record.get("itemCode") != code:
                continue
            day = record.get("bizdate")
            if day not in needed[code]:
                continue
            try:
                value = tuple(int(str(record[k]).replace(",","")) for k in
                              ("foreignerPureBuyQuant","closePrice","accumulatedTradingVolume"))
            except (KeyError, ValueError):
                stats["invalid_rows"] += 1
                continue
            seen[code, day].add(value)
            paths[code, day].add(str(p.relative_to(COMMON)))
    return seen, paths, stats


def a60_tables(pre, market, modes, orders, scores, financials, fin_year):
    needed = defaultdict(set)
    selected = []
    for day, raw in pre["daily_raw"].items():
        if modes[day] != SIDEWAYS:
            continue
        already = {code for code, _, _ in orders.get(day, [])}
        k = market["d2i"][day]
        required = market["dates"][k-5:k]
        for code, info in raw.items():
            stock = pre["series"][code]
            i = stock["d2i"][day]
            atr, line = info["atr14"], stock["ma60"][i]
            if not atr or not line or stock["dates"][i-5:i] != required:
                continue
            if not (0 < (stock["c"][i]-line)/atr <= 1.5
                    and stock["c"][i] > max(stock["o"][i],stock["c"][i-1])
                    and any(stock["l"][j] <= stock["ma60"][j] <= stock["h"][j] for j in range(i-5,i))):
                continue
            if not price_a60(stock, pre["idx_kospi"], day, atr):
                stage = "60일선 접촉·반등만 통과"
            elif code in already:
                stage = "기존 진입과 중복"
            elif not info["long_trend"]:
                stage = "공통 장기 추세 미달"
            elif annual_profit_and_equity_proxy(financials, code, fin_year) is not None:
                stage = "재무 대용치 미달·미확인"
            elif scores[day].get(code,-1) < 65:
                stage = "65점 미달·미산출"
            else:
                stage = "A60 가격·공통 자격 통과"
            selected.append((day, code, required, stage))
            needed[code].update(required)

    observed, paths, stats = flow_cache(needed)
    verified, price_only, ledger = defaultdict(list), defaultdict(list), []
    for day, code, required, stage in selected:
        stock = pre["series"][code]
        nets, missing, conflicting, mismatches, provenance = [], [], [], [], set()
        for d in required:
            candidates = observed.get((code,d), set())
            if not candidates:
                missing.append(d)
                continue
            at = stock["d2i"][d]
            matched = {shares for shares, close, volume in candidates if close == stock["c"][at] and volume == stock["v"][at]}
            if not matched:
                mismatches.append(d)
            elif len(matched) > 1:
                conflicting.append(d)
            else:
                nets.append(next(iter(matched)))
                provenance.update(paths[code,d])
        total = sum(nets) if len(nets) == 5 else None
        reason = "수급 미확인" if total is None else "수급 통과" if total > 0 else "수급 미달"
        if stage == "A60 가격·공통 자격 통과":
            price_only[day].append(code)
            if reason == "수급 통과":
                verified[day].append(code)
        ledger.append({"signal":day, "code":code, "first_flow_date":required[0], "last_flow_date":required[-1],
                       "matched_days":len(nets), "foreign_net":total, "price_stage":stage, "result":reason, "missing":" ".join(missing),
                       "conflict":" ".join(conflicting), "ohlcv_mismatch":" ".join(mismatches),
                       "sources":" | ".join(sorted(provenance))})
    def merge(table, label):
        return {day: orders.get(day, []) + [(code,label,0) for code in sorted(
            codes,key=lambda c: (-scores[day][c], -pre["daily_raw"][day][c]["amt20"],c))]
                for day,codes in table.items()}
    return {**orders, **merge(verified,A60)}, {**orders, **merge(price_only,PRICE)}, ledger, stats


def aggregate(rows):
    if not rows:
        return {}
    n = len(rows)
    return {
        "n": n, "mean_ret8": mean(r["ret8"] for r in rows), "median_ret8": median(r["ret8"] for r in rows),
        "median_mdd": median(r["mdd"] for r in rows), "worst_mdd": max(r["mdd"] for r in rows),
        "hit5": sum(r["ret8"] >= 5 for r in rows), "no_buy": sum(r["buys"] == 0 for r in rows),
        "no_buy_pct": 100 * sum(r["buys"] == 0 for r in rows)/n,
        "mean_stock": mean(r["avg_stock"] for r in rows), "fills": sum(r["buys"] for r in rows),
        "route_fills": sum(r["route_fills"] for r in rows), "early_cuts": sum(r["early_cuts"] for r in rows),
        "better": sum(r["delta"] > 1e-9 for r in rows), "worse": sum(r["delta"] < -1e-9 for r in rows),
    }


def main():
    engine = load_cross_check()
    source, market, modes = input_data(engine)
    runner = early_runner(engine)
    cfg = {**settings("current"), "strong_cap": 0.10, "strong_trade_risk": 0.007, "trim": True}
    ref319 = ROOT/"results"/"comparisons"/"14차_8거래일_검산"/"구간별_성과.csv"
    ref_bands = REFERENCE/"상승·하락_구간별_성과.csv"
    with ref319.open(encoding="utf-8-sig",newline="") as file:
        official = [r for r in csv.DictReader(file) if r["side"] == "current"]
    with ref_bands.open(encoding="utf-8-sig",newline="") as file:
        bands = {r["start"]:r for r in csv.DictReader(file) if r["policy"] == "강한 상승 10% · 거래 0.7% · 감액"}
    assert len(official) == 319 and Counter(r["band"] for r in bands.values()) == {"상승":85,"하락":56}
    seeds = {r["start"]:r for r in official}
    assert set(bands) <= set(seeds)
    prior, (rebound, rebound_audit) = rebound_days(market,modes), transition_rebound(market,modes)
    names = {r["code"]:r["name"] for r in source[0]}
    windows, orders_out, route_orders, cuts, warnings_out, a60_audit, checks = [],[],[],[],[],[],[]
    coverage, reasons = Counter(), {k:Counter() for k in ARMS}
    for year,start,end,fin_year,_ in PERIODS:
        pre = engine.precompute_period(*source,start,end,fin_year)
        offsets = {td:i for i,(_,td) in enumerate(pre["sig_days"])}
        base = candidate_variants(engine,pre,modes,source[3],fin_year)[0]["baseline"]
        orders = short_stop_order(pre,base)
        scores = {sd:engine.score_day(pre["daily_raw"].get(sd,{}),CROSS_CHECK) for sd,_ in pre["sig_days"]}
        warning = alerts(pre,market,modes)
        new_routes = candidate_tables(engine,pre,modes,rebound,source[3],fin_year)[0]["rebound"]
        new_orders = {day: orders.get(day,[]) + [r for r in new_routes.get(day,[]) if r[1]=="급락반등"]
                      for day in set(orders)|set(new_routes)}
        a60,a60_proxy,flow_rows,counts = a60_tables(pre,market,modes,orders,scores,source[3],fin_year)
        coverage.update(counts)
        a60_audit.extend({"year":year, "name":names[r["code"]], **r} for r in flow_rows)
        for sd,td in pre["sig_days"]:
            if sd in warning:
                warnings_out.append({"year":year, "signal":sd, "order_date":td, **warning[sd]})
            if sd in rebound_audit or sd in prior or sd in ("20260608","20260609","20260610"):
                checks.append({"year":year,"trade_date":td,"prior_signal":sd in prior,
                               "new_rebound_candidates":sum(route=="급락반등" for _,route,_ in new_orders.get(sd,[])),
                               **rebound_audit.get(sd,{"signal":sd,"mode":modes[sd]})})
        tables = {BASE:orders, EARLY:orders, REBOUND:new_orders, A60:a60, PRICE:a60_proxy}
        for seed,ref in seeds.items():
            if ref["year"] != year:
                continue
            days = pre["sig_days"][offsets[seed]:offsets[seed]+8]
            assert len(days)==8 and ref["end"]==days[-1][1]
            endday = days[-1][1]
            phases = [modes[sd] for sd,_ in days]
            phases_path = [mode for i,mode in enumerate(phases) if i==0 or mode!=phases[i-1]]
            first_mode = phases[0]
            benchmark = 100*(market["c"][market["d2i"][endday]]/market["c"][market["d2i"][days[0][0]]]-1)
            for arm,candidates in tables.items():
                slice_pre = {**pre,"sig_days":days,"candidate_days":candidates,"regimes":modes,
                             "trim_scores":scores,"warnings":warning}
                outcome = runner(slice_pre,{**cfg,"early":arm==EARLY})
                if arm == BASE:
                    ref_return = outcome["cum_ret"]
                    if seed in bands:
                        b = bands[seed]
                        assert abs(benchmark-float(b["index"]))<1e-9
                        assert ref_return == float(b["ret8"]) and -outcome["mdd"] == float(b["mdd"])
                        assert outcome["buys"] == float(b["buys"])
                meta = {"year":year,"start":seed,"end":endday,"arm":arm}
                route = "급락반등" if arm == REBOUND else arm
                route_trades = [r for r in outcome["entries"].values() if r["route"] == route]
                trades = [r for r in outcome["trim_trace"] if r[-1] == EARLY]
                windows.append({**meta, "band":bands.get(seed,{}).get("band","기타"),"start_mode":first_mode,
                                "mode_changed":len(phases_path)>1,"modes":" → ".join(phases_path),
                                "index":benchmark,"ret8":outcome["cum_ret"],"delta":outcome["cum_ret"]-ref_return,
                                "mdd":-outcome["mdd"],"avg_stock":outcome["avg_w"],"buys":outcome["buys"],
                                "route_fills":len(route_trades),"early_cuts":len(trades)})
                reasons[arm].update(outcome["reasons"])
                orders_out.extend({**meta,"name":names[record["code"]],**record} for record in outcome["entries"].values())
                for sd,td in days:
                    for rank,(code,row_route,_) in enumerate(candidates.get(sd,()),1):
                        if row_route == route:
                            route_orders.append({**meta,"signal":sd,"date":td,"code":code,"name":names[code],
                                                 "rank":rank,"decision":outcome["decisions"][td,code]})
                signals = {td:sd for sd,td in days}
                for td,code,qty,price,released,reason in trades:
                    stock = pre["series"][code]
                    at = stock["d2i"].get(endday)
                    eod = stock["c"][at] if at is not None else None
                    saved = (price-eod)*qty*.9985 if eod is not None else None
                    cuts.append({**meta,"signal":signals[td],"order_date":td,"fill_date":td,"code":code,
                                 "name":names[code],"qty":qty,"fill_price":price,"last_close":eod,
                                 "reserved_release_won":released,"loss_avoided":None if saved is None else max(0,saved),
                                 "upside_forgone":None if saved is None else max(0,-saved)})
        print(f"{year}: replayed five arms and confirmed saved 10% policy results.",flush=True)

    groups = {"전체319":lambda r:True, "상승85":lambda r:r["band"]=="상승", "하락56":lambda r:r["band"]=="하락",
              "횡보 시작":lambda r:r["start_mode"]==SIDEWAYS, "조정 시작":lambda r:r["start_mode"]==CORRECTION,
              "강한 하락 시작":lambda r:r["start_mode"]=="강한 하락", "강한 상승 시작":lambda r:r["start_mode"]==STRONG,
              "일반 상승 시작":lambda r:r["start_mode"]==NORMAL,
              "중간 국면 변경":lambda r:r["mode_changed"], "중간 국면 유지":lambda r:not r["mode_changed"]}
    output = {label:{arm:aggregate([r for r in windows if r["arm"]==arm and select(r)]) for arm in ARMS}
              for label,select in groups.items()}
    assert len(windows)==319*len(ARMS)
    assert output["상승85"][BASE]["n"]==85 and output["하락56"][BASE]["n"]==56
    OUTPUT.mkdir(parents=True,exist_ok=True)
    for name,rows in (
        ("319개_구간별_비교.csv",windows),("체결원장.csv",orders_out),("추가경로_후보와차단.csv",route_orders),
        ("조기감액_경보원장.csv",warnings_out),("조기감액_체결과_기말대조.csv",cuts),
        ("급락반등_지수신호대조.csv",checks),("A60_수급검증.csv",a60_audit),
    ):
        if rows:
            # Some event rows have optional metadata.
            columns = dict.fromkeys(key for r in rows for key in r)
            write_table(OUTPUT/name,[{key:r.get(key) for key in columns} for r in rows])
    result = {"groups":output, "reasons":reasons,"a60_cache":coverage,
              "a60_signal_status":Counter(r["result"] for r in a60_audit),
              "a60_price_status":Counter(r["price_stage"] for r in a60_audit),
              "route_decisions":{arm:Counter(r["decision"] for r in route_orders if r["arm"]==arm) for arm in ARMS},
              "cut_totals":{ "fills":len(cuts), "avoided_won":sum(r["loss_avoided"] or 0 for r in cuts),
                            "forgone_won":sum(r["upside_forgone"] or 0 for r in cuts)},
              "reference_hashes":{p.name:sha256(p.read_bytes()).hexdigest() for p in (ref319,ref_bands)}}
    (OUTPUT/"검산.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"groups":{key:output[key] for key in ("전체319","상승85","하락56")},
                      "A60":result["a60_signal_status"],"early":result["cut_totals"],
                      "routes":result["route_decisions"]},ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
