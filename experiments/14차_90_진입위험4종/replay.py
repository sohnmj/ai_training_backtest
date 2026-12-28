from collections import defaultdict
from statistics import mean,median
from bt.plan14_regime_participation import ROOT, FOLLOWUP, read_csv, input_data, load_cross_check, candidate_variants, short_stop_order, CROSS_CHECK, PERIODS, settings, write_table, annual_profit_and_equity_proxy
from bt.plan14_compare import is_leader
from bt.plan14_rally_downgrade import downgrade_runner, OUTPUT as OLD

from bt.plan14_rally_followup import transition_rebound,candidate_tables
from bt.plan14_eight_day import excess_returns
import math
dest=ROOT/"results/comparisons/14차_90_진입위험4종"
engine=load_cross_check()
source,market,modes=input_data(engine)
import bt.plan14_rally_downgrade as mod
from bt.plan14_regime_participation import qualifies
original=mod.instrument_engine
extra=[
("            if len(positions) >= 10:", """            prior=positions.get(code)
            add=bool(prior and strong and cfg['arm']!='현행' and route=='주도주' and prior['leader'] and prior['n']<cfg['adds'])
            if len(positions)>=cfg['slots'] and not add:
                d['slots']+=int(not prior)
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
            pos['n']=prior['n']+1 if add else 0
            d['repeat']+=int(pos['n']==2)
            if (not strong and route=='주도주') or route=='급락반등':
                counters['newroute']+=1
            pos['born']=prior['born'] if add else td
            if add and arm in '12':
                pos['lots']=prior.get('lots',[(prior['qty'],old,stop)])+[(qty,open_p,open_p-risk_ps)]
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
    if n!=p['qty'] and len(lots)>2:
        import math
        left=p['qty']; kept=[]
        for q,e,z in sorted(lots,key=lambda x:max(0,x[1]-x[2]),reverse=True):
            a=q*left//n
            if a: kept.append((a,e,z))
            n-=q;left-=a
        lots=p['lots']=kept
    elif n!=p['qty'] and len(lots)==1:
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
extra.extend([
("cands = ranked[:20]", "cands = ranked[:cfg['top']]"),
("    audit=[]","    audit=[]; log=[]"),
("        for index, (code, route, episode) in enumerate(cands):", """        leaders=[c for c,r,_ in cands if r=='주도주']
        d=dict(date=td,mode=pre['regimes'][sd],cands=len(cands),leaders=len(leaders),fresh=sum(c not in positions for c in leaders),slots=0,repeat=0,trade=0,acct=0,sector=0,stock=0,cashlim=0,acctblock=0,sectorblock=0,gap=0)
        log.append(d)
        for index, (code, route, episode) in enumerate(cands):"""),
("                counters['상승 갭 +3% 초과']", "                d['gap']+=1\n                counters['상승 갭 +3% 초과']"),
("            if trade_risk_lim < risk_ps:", "            if trade_risk_lim < risk_ps:\n                d['acctblock']+=int(rem_acct_risk<nav*trade_cap)"),
("nav * 0.30 - sector_val","nav * cfg['sector'] - sector_val"),
("            qty = min(qty_risk, qty_amt)", """            qty = min(qty_risk, qty_amt)
            lim=min(dict(trade=nav*trade_cap/risk_ps,acct=rem_acct_risk/risk_ps,stock=max_stock_amt/open_p,sector=max_sector_amt/open_p,cashlim=min(max_regime_amt,max_cash_amt)/open_p).items(),key=lambda x:x[1])[0]
            if qty>0: d[lim]+=1
            elif lim=='sector': d['sectorblock']+=1"""),
("        buy_counts_per_day.append(buys_today)","        d.update(marketcap=max_stock_w,buys=buys_today,risk=100*used_risk/nav,n=len(positions),openw=100*held_val_open/nav)\n        buy_counts_per_day.append(buys_today)"),
("        equity_curve.append(eod_nav)","        d['w']=100*held_val_close/eod_nav\n        equity_curve.append(eod_nav)"),
('        "both":both','        "log":log,"both":both')])
mod.instrument_engine=lambda e,ed:original(e,ed+extra)
run=downgrade_runner(engine)
mod.instrument_engine=original
cfg=dict(settings("current"),strong_cap=.10,strong_trade_risk=.007,trim=True)

refs=[r for r in read_csv(ROOT/'results/comparisons/14차_분리20_강한상승경고1/windows.csv') if r['arm']=='90']
reb=transition_rebound(market,modes)[0]
ends={r['start']:r['end'] for r in read_csv(FOLLOWUP/'319개_구간별_비교.csv') if r['arm']=='현행'}
for r in refs:r['end']=ends[r['start']]
assert len(refs)==319
cfg.update(arm='1',cap=.20,slots=10,sector=.30,adds=1)
arms=['base','breakout','rs10','rebound','risk1']
annual=defaultdict(list)
cfg['top']=20
rows=[];logs=[]
for year,start,end,fy,_ in PERIODS:
    pre=engine.precompute_period(*source,start,end,fy)
    base=candidate_variants(engine,pre,modes,source[3],fy)[0]["baseline"]
    scores={s:engine.score_day(pre["daily_raw"].get(s,{}),CROSS_CHECK) for s,t in pre["sig_days"]}
    offsets={t:i for i,(s,t) in enumerate(pre["sig_days"])}
    bo={(s,c) for s,items in base.items() for c,r,_ in items if r=='주도주' and qualifies(pre['series'][c],s)}

    orders=short_stop_order(pre,base)
    eligible={d for d,v in pre['regime_cap'].items() if v==.5 and modes.get(d)=='강한 상승'}
    gate={s:'강한 상승' if v=='일반 상승' else v for s,v in modes.items()}
    normal=candidate_variants(engine,pre,gate,source[3],fy)[0]['baseline']
    br=base.copy();rs=base.copy()
    for d,items in normal.items():
        if modes[d]!='일반 상승':continue
        raw=pre['daily_raw'][d]
        ex={c:v for c in raw if annual_profit_and_equity_proxy(source[3],c,fy) is None and (v:=excess_returns(pre,d,c)) is not None}
        a,b=[engine.percentile_ranks({c:v[i] for c,v in ex.items()}) for i in range(2)]
        top=set(sorted(ex,key=lambda c:(-a[c]-b[c],-raw[c]['amt20'],c))[:math.ceil(len(ex)/10)])
        br[d]=[r for r in items if r[1]!='주도주' or qualifies(pre['series'][r[0]],d)]
        rs[d]=[r for r in items if r[1]!='주도주' or r[0] in top]
    routes=candidate_tables(engine,pre,modes,reb,source[3],fy)[0]['rebound']
    rebound={s:orders.get(s,[])+[r for r in routes.get(s,[]) if r[1]=='급락반등'] for s,t in pre['sig_days']}
    tables=dict(base=orders,breakout=short_stop_order(pre,br),rs10=short_stop_order(pre,rs),rebound=rebound,risk1=orders)
    for label in arms:
        cfg['strong_trade_risk']=.01 if label=='risk1' else .007
        caps={d:.90 if d in eligible else v for d,v in pre['regime_cap'].items()}
        data=dict(pre,regime_cap=caps,candidate_days=tables[label],regimes=modes,trim_scores=scores,bo=bo)
        annual[label].append(run(data,cfg)['cum_ret'])
        for ref in refs:
            if ref['start'] not in offsets: continue
            i=offsets[ref['start']]
            days=pre['sig_days'][i:i+8]
            assert days[-1][1]==ref['end']
            out=run(dict(data,sig_days=days),cfg)
            if label=='base':
                assert out['w']==float(ref['w']) and out['cum_ret']==float(ref['ret']) and -out['mdd']==float(ref['mdd'])
            for j,d in enumerate(out['log']):logs.append(dict(arm=label,start=ref['start'],day=j+1,eligible=days[j][0] in eligible,**d))
            rows.append(dict(arm=label,start=ref['start'],end=ref['end'],band=ref['band'],idx=float(ref['idx']),w=out['w'],ret=out['cum_ret'],mdd=-out['mdd'],buys=out['buys'],new=out['reasons'].get('newroute',0)))
dest.mkdir(exist_ok=True)
assert len(rows)==319*len(arms)
write_table(dest/'daily.csv',logs)
write_table(dest/'windows.csv',rows)

summary=[]
for a in arms:
    r=[x for x in rows if x['arm']==a]
    u=[x for x in r if x['band']=='상승']
    h=[x for x in r if x['idx']>10]
    l=[x for x in r if x['band']=='하락']
    assert list(map(len,(r,u,h,l)))==[319,85,29,56]
    def m(g,k):return mean(x[k] for x in g)
    def ratio(g):return 100*m(g,'ret')/m(g,'idx')
    y,z=annual[a]
    t=[x for x in logs if x['arm']==a and x['eligible']]
    v=[x['ret'] for x in r]
    dd=[x['mdd'] for x in r]
    row=dict(arm=a,w=m(r,'w'),target=m(t,'w'),upw=m(u,'w'),hotw=m(h,'w'),downw=m(l,'w'),avg=mean(v),med=median(v),avgdd=mean(dd),meddd=median(dd),worst=max(dd),hit5=sum(x>=5 for x in v),hit10=sum(x>=10 for x in v),y25=y,y26=z,linked=y+z+y*z/100,up=ratio(u),hot=ratio(h),defense=100-ratio(l),new=sum(x['new'] for x in r),changed=sum(x['new']>0 for x in r),obs=len(t),dates=len(set(x['date'] for x in t)))
    summary.append(row)
    print(*[round(x,4) if not isinstance(x,str) else x for x in row.values()])
write_table(dest/'summary.csv',summary)
