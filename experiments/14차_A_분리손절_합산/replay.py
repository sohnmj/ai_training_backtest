from collections import defaultdict
from statistics import mean,median
from bt.plan14_regime_participation import ROOT, FOLLOWUP, read_csv, input_data, load_cross_check, candidate_variants, short_stop_order, CROSS_CHECK, PERIODS, settings, write_table, annual_profit_and_equity_proxy
from bt.plan14_compare import is_leader
from bt.plan14_rally_downgrade import downgrade_runner, OUTPUT as OLD

dest=ROOT/"results/comparisons/14차_A_분리손절_합산"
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
                arm=cfg['arm']
                if min(prev_c,open_p)*(1-cost_rate)<=prior['entry_price']*(1+cost_rate) or open_p<=prior['stop_price']:
                    continue
                stop=prior['stop_price']
                old=prior['entry_price']
                if arm=='2':
                    stop=old*(1+cost_rate)/(1-cost_rate)
                if arm=='3':
                    stop=max(stop,open_p-2*atr)
                if arm=='4':
                    stop=(open_p+old)/2
                release=max(0,prior['planned_risk']-prior['qty']*max(0,old-stop)) if arm in '234' else 0
                if arm not in '12':
                    risk_ps=open_p-stop"""),
("nav * account_cap - used_risk","nav * account_cap - used_risk + release"),
("            used_risk += pr","            used_risk += pr - release"),
("            max_stock_amt = nav * 0.10","""            focus=strong and route=='주도주' and (sd,code) in pre['bo']
            max_stock_amt = nav * (cfg['cap'] if add else (.15 if focus else .10)) - (prior['qty']*open_p if add else 0)"""),
("            if episode:\n                rebound_used", """            pos=positions[code]
            pos['born']=prior['born'] if add else td
            if add and arm in '12':
                pos['lots']=[(prior['qty'],old,stop),(qty,open_p,open_p-risk_ps)]
            pos.update(leader=route=='주도주',added=add)
            if add:
                pos['qty']+=prior['qty']
                pos['entry_price']=(prior['qty']*prior['entry_price']+qty*open_p)/pos['qty']
                pos['planned_risk']+=prior['planned_risk']-release
                pos['stop_price']=stop
            if add:
                counters['effect']+=1
                wt=pos['qty']*open_p/nav
                assert wt<=cfg['cap']+1e-9
                for limit in (15,20,25):
                    counters[str(limit)]+=int(wt>limit/100)
            if episode:
                rebound_used""")]
def sync(p):
    lots=p['lots']
    n=sum(q for q,e,z in lots)
    if n!=p['qty'] and len(lots)==1:
        lots=p['lots']=[(p['qty'],*lots[0][1:])]
    elif n!=p['qty']:
        # Proportional trim, round retained high-risk lot down
        (q,e,z),(r,f,h)=sorted(lots,key=lambda l:max(0,l[1]-l[2]),reverse=True)
        a=q*p['qty']//n
        lots=p['lots']=[l for l in [(a,e,z),(p['qty']-a,f,h)] if l[0]]
    p['entry_price']=sum(q*e for q,e,z in lots)/p['qty']
    p['planned_risk']=sum(q*max(0,e-z) for q,e,z in lots)
    p['stop_price']=max(z for q,e,z in lots)
engine.sync=sync
extra.extend([
("    events = []","    events = []\n    audit=[]\n    held=set(); both=set()"),
("        used_risk = sum(p[","        for p in positions.values():\n            if 'lots' in p: sync(p)\n        used_risk = sum(p["),
("            sp = pos[\"stop_price\"]", """            sp = pos["stop_price"]
            if 'lots' in pos:
                left=[]
                for q,e,z in pos['lots']:
                    if min(op,lo)<=z:
                        cash+=q*min(op,z)*(1-cost_rate)
                    else:
                        left.append((q,e,z))
                if len(left)<len(pos['lots']):
                    audit.append((td,code,pos['born'],bool(left)))
                    if not left:
                        del positions[code]
                        continue
                    pos['lots']=left
                    pos['qty']=sum(l[0] for l in left)
                    sync(pos)
                if ma60_t is not None and cl<ma60_t:
                    pos['pending_exit']=True
                continue
            if pos['added'] and min(op,lo)<=sp:
                audit.append((td,code,pos['born'],False))"""),
("        held_val_close = 0.0","        held.update((td,k,p['born']) for k,p in positions.items())\n        both.update((td,k,p['born']) for k,p in positions.items() if len(p.get('lots',[]))==2)\n        held_val_close = 0.0"),
('        "events": events,','        "both":both,"audit":audit,"held":held,"w":100*sum(stock_weights)/len(stock_weights),\n        "events": events,')])
mod.instrument_engine=lambda e,ed:original(e,ed+extra)
run=downgrade_runner(engine)
mod.instrument_engine=original
cfg=dict(settings("current"),strong_cap=.10,strong_trade_risk=.007,trim=True)
refs=[r for r in read_csv(FOLLOWUP/"319개_구간별_비교.csv") if r["arm"]=="현행"]
arms=['A','15','20','25','30']
orig={r['start']:r for r in read_csv(ROOT/'results/comparisons/14차_주도주_ABCD/구간별.csv') if r['arm']=='A'}
baseline={}
ref15={r['start']:r for r in read_csv(ROOT/'results/comparisons/14차_A_손절4종/구간별.csv') if r['arm']=='1'}
held15={}
rows=[]
annual=defaultdict(list)
for year,start,end,fy,_ in PERIODS:
    pre=engine.precompute_period(*source,start,end,fy)
    base=candidate_variants(engine,pre,modes,source[3],fy)[0]["baseline"]
    scores={s:engine.score_day(pre["daily_raw"].get(s,{}),CROSS_CHECK) for s,t in pre["sig_days"]}
    offsets={t:i for i,(s,t) in enumerate(pre["sig_days"])}
    bo={(s,c) for s,items in base.items() for c,r,_ in items if r=='주도주' and qualifies(pre['series'][c],s)}
    for label in arms:
        cfg['arm']='A' if label=='A' else '1'
        cfg['cap']=.15 if label=='A' else int(label)/100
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
            key=ref['start']
            if label=='A':
                assert out['cum_ret']==float(orig[key]['ret']) and -out['mdd']==float(orig[key]['mdd'])
                baseline[key]=out['held']
            early=[p for t,c,b,p in out['audit'] if (t,c,b) in baseline[key]]
            if label=='15':
                assert all(out[x]==float(ref15[key][y])*sign for x,y,sign in [('cum_ret','ret',1),('mdd','mdd',-1),('w','w',1)])
                held15[key]=out['held'],out['both']
            if label=='A': continue
            diff=[p for t,c,b,p in out['audit'] if (t,c,b) in held15[key][int(p)]]
            rows.append(dict(arm=label,vs15full=diff.count(False),vs15part=diff.count(True),over15=out['reasons'].get('15',0),over20=out['reasons'].get('20',0),over25=out['reasons'].get('25',0),w=out['w'],full=sum(not p for t,c,b,p in out['audit']),partial=sum(p for t,c,b,p in out['audit']),earlyfull=early.count(False),earlypart=early.count(True),start=ref["start"],end=ref["end"],band=ref["band"],index=float(ref["index"]),ret=out["cum_ret"],mdd=-out["mdd"],buys=out["buys"],effect=out["reasons"].get("effect",0)))
assert len(rows)==1276
dest.mkdir(exist_ok=True)
write_table(dest/"구간별.csv",rows)
summary=[]
for label,(a,b) in annual.items():
    if label=="A": continue
    pool=[r for r in rows if r["arm"]==label]
    up=[r for r in pool if r["band"]=="상승"]
    down=[r for r in pool if r["band"]=="하락"]
    assert (len(pool),len(up),len(down))==(319,85,56)
    def capture(group):
        return 100*mean(r["ret"] for r in group)/mean(r["index"] for r in group)
    vals=[r["ret"] for r in pool]
    summary.append(dict(arm=label,up_w=mean(r["w"] for r in up),w=mean(r["w"] for r in pool),**{k:sum(r[k] for r in pool) for k in ("full","partial","earlyfull","earlypart","vs15full","vs15part","over15","over20","over25")},effects=sum(r["effect"] for r in pool),affected=sum(r["effect"]>0 for r in pool),avg=mean(vals),median=median(vals),median_mdd=median(r["mdd"] for r in pool),worst=max(r["mdd"] for r in pool),hit5=sum(v>=5 for v in vals),hit10=sum(v>=10 for v in vals),y25=a,y26=b,linked=a+b+a*b/100,up=capture(up),defense=100-capture(down)))
    print([round(x,4) if isinstance(x,float) else x for x in summary[-1].values()])
write_table(dest/"요약.csv",summary)
