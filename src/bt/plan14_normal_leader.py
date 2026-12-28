"""Isolate opening the existing leader route on normal-up signal days."""
from collections import defaultdict
from statistics import mean, median
from bt.plan14_regime_participation import (ROOT, FOLLOWUP, read_csv, input_data, load_cross_check,
    candidate_variants, short_stop_order, CROSS_CHECK, PERIODS, settings, replay_engine, write_table)

dest = ROOT / "results/comparisons/14차_일반상승_주도주"
engine = load_cross_check()
source, market, modes = input_data(engine)
names = {r["code"]:r["name"] for r in source[0]}
refs = read_csv(FOLLOWUP / "319개_구간별_비교.csv")
run = replay_engine(engine, [
    ("    exits = []", "    exits = []\n    sales = []"),
    ("        if reducing:", "        if reducing:\n            prior = positions.copy()"),
    ("                total_closed += full", "                sales.append((prior[code]['entry_record'],qty,price,td,reason))\n                total_closed += full"),
    ("                proceeds = pos", "                sales.append((pos['entry_record'],pos['qty'],exit_p,td,'60일선'))\n                proceeds = pos"),
    ("        final_nav += pos", "        sales.append((pos['entry_record'],pos['qty'],cl,last_td,'기말'))\n        final_nav += pos"),
    ('        "events": events,', '        "sales": sales,\n        "events": events,'),
])
cfg = dict(settings("current"), strong_cap=.10, strong_trade_risk=.007, trim=True)
windows, fills = [], []
for year,start,end,fy,_ in PERIODS:
    pre = engine.precompute_period(*source,start,end,fy)
    days = pre["sig_days"]
    scores = {s:engine.score_day(pre["daily_raw"].get(s,{}),CROSS_CHECK) for s,t in days}
    offsets = {t:i for i,(s,t) in enumerate(days)}
    for arm in ("현행","일반 상승 추가"):
        # Only candidate generation sees the extended gate.
        gate = modes if arm=="현행" else {s:"강한 상승" if v=="일반 상승" else v for s,v in modes.items()}
        orders = short_stop_order(pre,candidate_variants(engine,pre,gate,source[3],fy)[0]["baseline"])
        for ref in refs:
            if ref["year"]!=year or ref["arm"]!="현행":
                continue
            i = offsets[ref["start"]]
            period = days[i:i+8]
            assert period[-1][1]==ref["end"]
            signals = {t:s for s,t in period}
            out = run(dict(pre,sig_days=period,candidate_days=orders,regimes=modes,trim_scores=scores),cfg)
            if arm=="현행":
                assert out["cum_ret"]==float(ref["ret8"]) and -out["mdd"]==float(ref["mdd"])
            sales = out["sales"]+[(x,x["qty"],x["exit_price"],x["sell"],x["exit_reason"]) for x in out["exits"]]
            net = defaultdict(float)
            for x,q,px,d,reason in sales:
                net[x["buy"],x["code"]] += q*(px*.9985-x["entry_price"]*1.0015)
            assert abs(sum(net.values())/1e6-out["cum_ret"])<1e-8
            direct = []
            for key,x in out["entries"].items():
                if modes[signals[x["buy"]]]=="일반 상승" and x["route"]=="주도주":
                    direct.append(net[key])
                    fills.append(dict(start=ref["start"],signal=signals[x["buy"]],name=names[x["code"]],**x,pnl=net[key]))
            windows.append(dict(arm=arm,start=ref["start"],end=ref["end"],mode=ref["start_mode"],band=ref["band"],
                ret=out["cum_ret"],mdd=-out["mdd"],buys=out["buys"],extra=len(direct),pnl=sum(direct),delta=out["cum_ret"]-float(ref["ret8"])))
assert len(windows)==638
dest.mkdir(exist_ok=True)
write_table(dest/"구간.csv",windows)
write_table(dest/"일반상승_주도주.csv",fills)
for arm in ("현행","일반 상승 추가"):
    for tag in ("전체","일반 상승","상승","하락"):
        a=[r for r in windows if r["arm"]==arm and tag in ("전체",r["mode"],r["band"])]
        print(arm,tag,len(a),mean(r["ret"] for r in a),median(r["ret"] for r in a),max(r["mdd"] for r in a),sum(r["ret"]>=5 for r in a),sum(not r["buys"] for r in a),sum(r["buys"] for r in a),sum(r["extra"] for r in a),sum(r["pnl"] for r in a))
