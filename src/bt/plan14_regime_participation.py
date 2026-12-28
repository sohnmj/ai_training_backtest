"""Diagnose portfolio exposure by regime and search for observable downside strength."""
import csv
import json
from collections import Counter, defaultdict
from statistics import mean, median

from bt.config import ROOT
from bt.plan14_breakout_gap_compare import qualifies
from bt.plan14_eight_day import annual_profit_and_equity_proxy, excess_returns
from bt.plan14_rally_ten_attribution import (
    CROSS_CHECK, PERIODS, REFERENCE, candidate_variants, input_data, load_cross_check,
    replay_engine, settings, short_stop_order, write_table,
)

OUTPUT = ROOT / "results" / "diagnostics" / "14차_국면별_상승비중과_하락강세_진단"
FOLLOWUP = ROOT / "results" / "comparisons" / "14차_조기감액_반등_A60_단독비교"
ATR_REFERENCE = ROOT / "results" / "comparisons" / "14차_강한상승_거래위험1대1점5ATR"
ARMS = {
    "현행": (0.007, 0.10),
    "돌파 주도주만 거래당 1%": (0.01, 0.10),
    "돌파 주도주만 종목 비중 15%": (0.007, 0.15),
}
ARM, LIFE, NONE = "강한 상승", ("조정·하락전환", "강한 하락"), "후보 없음"
FEATURES = {
    "20일 절대수익률 양수": lambda r: r["ret20"] > 0,
    "20일·60일 초과수익률 양수": lambda r: min(r["rs20"],r["rs60"]) > 0,
    "20일선·60일선 위": lambda r: r["above20_60"],
    "직전 20일 최고종가 5% 이내": lambda r: r["near_high"],
    "최근 시장 하락일 절반 이상 종목 상승": lambda r: r["down_resilient"],
    "20일 자체 상승·20일과 60일 지수 초과": lambda r: r["ret20"] > 0 and min(r["rs20"],r["rs60"]) > 0,
    "20일 자체 상승·지수 초과·고점 근접": lambda r: r["ret20"] > 0 and min(r["rs20"],r["rs60"]) > 0 and r["near_high"],
}


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def focus_runner(engine):
    return replay_engine(engine, [
        ("            rem_acct_risk = max(0.0, nav * account_cap - used_risk)",
         "            focused = strong and route == '주도주' and (sd, code) in pre['breakouts']\n"
         "            risk_cap = cfg['focus_risk'] if focused else trade_cap\n"
         "            rem_acct_risk = max(0.0, nav * account_cap - used_risk)"),
        ("min(nav * trade_cap, rem_acct_risk)", "min(nav * risk_cap, rem_acct_risk)"),
        ("counters['계좌위험 잔여 부족' if rem_acct_risk < nav * trade_cap",
         "counters['계좌위험 잔여 부족' if rem_acct_risk < nav * risk_cap"),
        ("decisions[td, code] = '계좌위험 잔여 부족' if rem_acct_risk < nav * trade_cap",
         "decisions[td, code] = '계좌위험 잔여 부족' if rem_acct_risk < nav * risk_cap"),
        ("sizing = '계좌 잔여 위험' if rem_acct_risk < nav * trade_cap",
         "sizing = '계좌 잔여 위험' if rem_acct_risk < nav * risk_cap"),
        ("            max_stock_amt = nav * 0.10",
         "            max_stock_amt = nav * (cfg['focus_weight'] if focused else 0.10)"),
        ("'stop_width_pct': 100 * risk_ps / open_p, 'rank': index + 1}",
         "'stop_width_pct': 100 * risk_ps / open_p, 'rank': index + 1, 'focused': focused}"),
    ])


def stock_outcomes(pre, engine, source, fin_year, sd, td, last):
    """Score each eligible ticker before entry; mark an isolated eight-session holding."""
    raw = pre["daily_raw"].get(sd, {})
    scores = engine.score_day(raw, CROSS_CHECK)
    for code, info in raw.items():
        if (not info["long_trend"] or scores.get(code, -1) < 65
                or annual_profit_and_equity_proxy(source[3], code, fin_year) is not None):
            continue
        stock = pre["series"][code]
        entry, exit_at = stock["d2i"].get(td), stock["d2i"].get(last)
        if entry is None or exit_at is None or stock["v"][entry] <= 0 or stock["v"][exit_at] <= 0:
            continue
        open_px = stock["o"][entry]
        if open_px <= info["ma60"] or open_px > 1.03 * info["c"]:
            continue
        rs = excess_returns(pre, sd, code)
        if rs is None:
            continue
        market = pre["idx_kospi"] if pre["meta"][code]["market"] == "KOSPI" else pre["idx_kosdaq"]
        d, m = stock["d2i"][sd], market["d2i"][sd]
        previous20 = market["dates"][m-20]
        downs = [
            (market["dates"][i-1],market["dates"][i])
            for i in range(m-19,m+1) if market["c"][i]<market["c"][i-1]
        ]
        if any(day not in stock["d2i"] for pair in downs for day in pair):
            continue
        rises = sum(stock["c"][stock["d2i"][b]] > stock["c"][stock["d2i"][a]] for a,b in downs)
        window_return = 100*(stock["c"][exit_at]*.9985/(open_px*1.0015)-1)
        yield {
            "code":code,"sector":info["sector"],"score":scores[code],"rs20":rs[0],"rs60":rs[1],
            "ret20":stock["c"][d]/stock["c"][stock["d2i"][previous20]]-1,
            "above20_60":info["c"]>max(stock["ma20"][d],stock["ma60"][d]),
            "near_high":info["c"] >= .95 * max(stock["c"][d-20:d]),
            "down_resilient":len(downs)>=5 and rises*2>=len(downs),
            "past_market_down_days":len(downs),"stock_up_on_market_down_days":rises,
            "entry_price":open_px,"end_close":stock["c"][exit_at],"net8":window_return,
        }


def screen_summary(rows, starts):
    if not rows:
        return {}
    by_window = defaultdict(list)
    for row in rows:
        by_window[row["start"]].append(row)
    positive = [row for row in rows if row["net8"] > 0]
    others = [row for row in rows if row["net8"] <= 0]
    selected = {}
    for label, test in {"공통 자격 전체":lambda r:True, **FEATURES}.items():
        filtered = {date:[r for r in sample if test(r)] for date,sample in by_window.items()}
        eligible = {date:sample for date,sample in filtered.items() if sample}
        flat = [r for sample in eligible.values() for r in sample]
        paired = [mean(r["net8"] for r in sample)-mean(r["net8"] for r in by_window[date])
                  for date,sample in eligible.items()]
        selected[label] = {
            "total_starts":len(starts),"covered_starts":len(eligible),"n":len(flat),
            "mean_net8_when_available":mean(mean(r["net8"] for r in sample) for sample in eligible.values()) if flat else None,
            "mean_positive_share_when_available":mean(sum(r["net8"]>0 for r in sample)/len(sample)
                                                    for sample in eligible.values()) if flat else None,
            "pooled_positive_share":sum(r["net8"]>0 for r in flat)/len(flat) if flat else None,
            "paired_mean_gain_active_pp":mean(paired) if paired else None,
            "feature_prevalence_winners":sum(test(r) for r in positive)/len(positive) if positive else None,
            "feature_prevalence_others":sum(test(r) for r in others)/len(others) if others else None,
        }
    return selected


def main():
    engine=load_cross_check()
    src, market, modes=input_data(engine)
    run=focus_runner(engine)
    common=[r for r in read_csv(FOLLOWUP/"319개_구간별_비교.csv") if r["arm"]=="현행"]
    reference=[r for r in read_csv(ATR_REFERENCE/"구간별_성과.csv") if r["arm"]=="현행 0.7%·2 ATR"]
    reference_by_start={r["start"]:r for r in reference}
    assert len(common)==319 and len(reference)==85
    names={r["code"]:r["name"] for r in src[0]}
    windows, daily, fills, stock_rows, screen_starts = [],[],[],[],[]
    for year,start,end,fin_year,_ in PERIODS:
        pre=engine.precompute_period(*src,start,end,fin_year)
        base=candidate_variants(engine,pre,modes,src[3],fin_year)[0]["baseline"]
        orders=short_stop_order(pre,base)
        scores={sd:engine.score_day(pre["daily_raw"].get(sd,{}),CROSS_CHECK) for sd,_ in pre["sig_days"]}
        breakouts={(sd,code) for sd,cands in orders.items() for code,route,_ in cands
                   if route=="주도주" and qualifies(pre["series"][code],sd)}
        offsets={td:i for i,(_,td) in enumerate(pre["sig_days"])}
        for ref in (r for r in common if r["year"]==year):
            td,last=ref["start"],ref["end"]
            falls = ref["band"] == "하락"
            observed = ref["start_mode"] in LIFE
            if td not in reference_by_start and not observed:
                continue
            earliest=offsets[td]
            days=pre["sig_days"][earliest:earliest+8]
            sd=days[0][0]
            assert len(days)==8 and days[-1][1]==last and modes[sd]==ref["start_mode"]
            meta={"year":year,"start":td,"end":last,"start_mode":modes[sd],"falls8":falls}
            if falls or observed:
                screen_starts.append({**meta,"signal":sd})
                stock_rows.extend({**meta,"signal":sd,"name":names[row["code"]],**row}
                                  for row in stock_outcomes(pre,engine,src,fin_year,sd,td,last))
            if td not in reference_by_start:
                continue
            last_cfg={**pre,"sig_days":days,"candidate_days":orders,"regimes":modes,
                      "trim_scores":scores,"breakouts":breakouts}
            lookup={d:s for s,d in days}
            for arm,(risk,w) in ARMS.items():
                cfg={**settings("current"),"strong_cap":.10,"strong_trade_risk":.007,"trim":True,
                     "focus_risk":risk,"focus_weight":w}
                out=run(last_cfg,cfg)
                row={**meta,"arm":arm,"ret8":out["cum_ret"],"mdd":-out["mdd"],"stock":out["avg_w"],
                     "buys":out["buys"],"stop_fills":len(out["exits"])}
                if arm=="현행":
                    old=reference_by_start[td]
                    assert row["ret8"]==float(old["ret8"]) and row["mdd"]==float(old["mdd"]) and row["stock"]==float(old["avg_stock"])
                windows.append(row)
                for (s,d), (_,_,close_stock,nav), risk_trace in zip(days,out["exposure"],out["daily_risk"],strict=True):
                    daily.append({**row,"day":d,"mode":modes[s],"weight":100*close_stock/nav,
                                  "shock_cap":100*pre["regime_cap"].get(s,1.0),
                                  "risk_after_orders_pct":100*risk_trace[-2]})
                fills.extend({**meta,"arm":arm,"name":names[x["code"]],"mode":modes[lookup[x["buy"]]],**x}
                             for x in out["entries"].values())
        print(f"{year}: replay and downside feature comparison finished.",flush=True)

    policy={}
    for down in (False,True):
        subset="하락56" if down else "상승29"
        policy[subset]={}
        for arm in ARMS:
            sample=[r for r in windows if r["arm"]==arm and r["falls8"]==down]
            focus=[r for r in fills if r["arm"]==arm and r["falls8"]==down and r["focused"]]
            assert len(sample)==(56 if down else 29)
            policy[subset][arm]={
                "mean_ret8":mean(r["ret8"] for r in sample),"median_ret8":median(r["ret8"] for r in sample),
                "stock":mean(r["stock"] for r in sample),"worst_mdd":max(r["mdd"] for r in sample),
                "hit5":sum(r["ret8"]>=5 for r in sample),"hit10":sum(r["ret8"]>=10 for r in sample),
                "focus_fills":len(focus),"focus_over_10pct":sum(r["entry_weight_pct"]>10 for r in focus),
                "focus_avg_fill_weight":mean(r["entry_weight_pct"] for r in focus) if focus else None,
            }
    baseline_days=[r for r in daily if r["arm"]=="현행" and not r["falls8"]]
    exposure={}
    for label,pick in {
        "강한 상승":lambda r:r["mode"]==ARM,
        "나머지":lambda r:r["mode"]!=ARM,
        "강한 상승 및 충격 주식 상한 50%":lambda r:r["mode"]==ARM and r["shock_cap"]==50,
        "강한 상승 및 충격 주식 상한 100%":lambda r:r["mode"]==ARM and r["shock_cap"]==100,
    }.items():
        sample=[r for r in baseline_days if pick(r)]
        exposure[label]={"n":len(sample),"mean_stock":mean(r["weight"] for r in sample),
                         "max_stock":max(r["weight"] for r in sample),"max_risk":max(r["risk_after_orders_pct"] for r in sample)}
    features={}
    for label,pick in {
        "사후 하락56":lambda r:r["falls8"],
        "사전 하락130":lambda r:r["start_mode"] in LIFE,
        "두 조건 동시":lambda r:r["start_mode"] in LIFE and r["falls8"],
    }.items():
        features[label]=screen_summary([r for r in stock_rows if pick(r)],[r for r in screen_starts if pick(r)])
    payload={"policy":policy,"exposure":exposure,"stock_features":features}
    OUTPUT.mkdir(parents=True,exist_ok=True)
    for name, rows in (
        ("주도주_집중_구간별_대조.csv",windows),("국면별_일별_비중.csv",daily),("집중대상_매수.csv",fills),
        ("하락_강세특징_종목별.csv",stock_rows),("하락_강세특징_시작일.csv",screen_starts),
    ):
        write_table(OUTPUT/name,rows)
    (OUTPUT/"검산.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(payload,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
