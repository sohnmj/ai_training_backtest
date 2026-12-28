from collections import defaultdict
from statistics import mean,median
from bt.plan14_regime_participation import ROOT, FOLLOWUP, read_csv, input_data, load_cross_check, candidate_variants, short_stop_order, CROSS_CHECK, PERIODS, settings, write_table, annual_profit_and_equity_proxy
from bt.plan14_compare import is_leader
from bt.plan14_rally_downgrade import downgrade_runner, OUTPUT as OLD

dest=ROOT/"results/comparisons/14차_주도주_AD합산"
engine=load_cross_check()
source,market,modes=input_data(engine)
import bt.plan14_rally_downgrade as mod
from bt.plan14_regime_participation import qualifies
original=mod.instrument_engine
extra=[
("            if len(positions) >= 10:", """            prior=positions.get(code)
            add=bool(prior and strong and cfg['arm']!='현행' and route=='주도주' and prior['leader'] and not prior['added'])
            if len(positions)>=10 and not add:
                continue
            if False:"""),
("            if code in positions:\n                counters", "            if prior and not add:\n                counters"),
("            risk_ps = 2.0 * atr", """            risk_ps = 2.0 * atr
            release=0
            if add:
                if (sd,code) not in pre['bo']:
                    continue
                if min(prev_c,open_p)*(1-cost_rate)<=prior['entry_price']*(1+cost_rate) or open_p<=prior['stop_price']:
                    continue
                stop=prior['stop_price']
                risk_ps=open_p-stop"""),
("nav * account_cap - used_risk","nav * account_cap - used_risk + release"),
("            used_risk += pr","            used_risk += pr - release"),
("            max_stock_amt = nav * 0.10","""            focus=cfg['arm']!='현행' and strong and route=='주도주' and (sd,code) in pre['bo']
            max_stock_amt = nav * ((int(cfg['arm'])/100) if add else (.15 if focus else .10)) - (prior['qty']*open_p if add else 0)"""),
("            if episode:\n                rebound_used", """            pos=positions[code]
            pos.update(leader=route=='주도주',added=add)
            if add:
                pos['qty']+=prior['qty']
                pos['entry_price']=(prior['qty']*prior['entry_price']+qty*open_p)/pos['qty']
                pos['planned_risk']+=prior['planned_risk']-release
                pos['stop_price']=stop
            if add:
                counters['effect']+=1
                w=pos['qty']*open_p/nav*100
                assert w<=int(cfg['arm'])+1e-8
                counters['peak']=max(counters['peak'],w)
                counters['over20']+=int(w>20)
                counters['over25']+=int(w>25)
            if episode:
                rebound_used""")]
mod.instrument_engine=lambda e,ed:original(e,ed+extra)
run=downgrade_runner(engine)
mod.instrument_engine=original
cfg=dict(settings("current"),strong_cap=.10,strong_trade_risk=.007,trim=True)
refs=[r for r in read_csv(FOLLOWUP/"319개_구간별_비교.csv") if r["arm"]=="현행"]
arms=['현행','20','25','30']
rows=[]
annual=defaultdict(list)
for year,start,end,fy,_ in PERIODS:
    pre=engine.precompute_period(*source,start,end,fy)
    base=candidate_variants(engine,pre,modes,source[3],fy)[0]["baseline"]
    scores={s:engine.score_day(pre["daily_raw"].get(s,{}),CROSS_CHECK) for s,t in pre["sig_days"]}
    offsets={t:i for i,(s,t) in enumerate(pre["sig_days"])}
    bo={(s,c) for s,items in base.items() for c,r,_ in items if r=='주도주' and qualifies(pre['series'][c],s)}
    for label in arms:
        cfg['arm']=label
        orders=base
        data=dict(pre,candidate_days=short_stop_order(pre,orders),regimes=modes,trim_scores=scores,bo=bo)
        annual[label].append(run(data,cfg)["cum_ret"])
        for ref in refs:
            if ref["year"]!=year:
                continue
            i=offsets[ref["start"]]
            days=pre["sig_days"][i:i+8]
            assert days[-1][1]==ref["end"]
            out=run(dict(data,sig_days=days),cfg)
            if label=="현행":
                assert out["cum_ret"]==float(ref["ret8"]) and -out["mdd"]==float(ref["mdd"])
            rows.append(dict(arm=label,start=ref["start"],end=ref["end"],band=ref["band"],index=float(ref["index"]),ret=out["cum_ret"],mdd=-out["mdd"],buys=out["buys"],peak=out["reasons"].get("peak",0),over20=out["reasons"].get("over20",0),over25=out["reasons"].get("over25",0),effect=out["reasons"].get("effect",0)))
assert len(rows)==1276
dest.mkdir(exist_ok=True)
write_table(dest/"구간별.csv",rows)
summary=[]
for label,(a,b) in annual.items():
    pool=[r for r in rows if r["arm"]==label]
    up=[r for r in pool if r["band"]=="상승"]
    down=[r for r in pool if r["band"]=="하락"]
    assert (len(pool),len(up),len(down))==(319,85,56)
    def capture(group):
        return 100*mean(r["ret"] for r in group)/mean(r["index"] for r in group)
    vals=[r["ret"] for r in pool]
    summary.append(dict(arm=label,peak=max(r["peak"] for r in pool),over20=sum(r["over20"] for r in pool),over25=sum(r["over25"] for r in pool),effects=sum(r["effect"] for r in pool),affected=sum(r["effect"]>0 for r in pool),avg=mean(vals),median=median(vals),median_mdd=median(r["mdd"] for r in pool),worst=max(r["mdd"] for r in pool),hit5=sum(v>=5 for v in vals),hit10=sum(v>=10 for v in vals),y25=a,y26=b,linked=a+b+a*b/100,up=capture(up),defense=100-capture(down)))
    print([round(x,4) if isinstance(x,float) else x for x in summary[-1].values()])
write_table(dest/"요약.csv",summary)
