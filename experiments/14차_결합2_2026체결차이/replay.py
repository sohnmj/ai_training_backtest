from collections import defaultdict
from statistics import mean,median
from bt.plan14_regime_participation import ROOT, FOLLOWUP, read_csv, input_data, load_cross_check, candidate_variants, short_stop_order, CROSS_CHECK, PERIODS, settings, write_table, annual_profit_and_equity_proxy
from bt.plan14_compare import is_leader
from bt.plan14_rally_downgrade import downgrade_runner, OUTPUT as OLD

from bt.plan14_rally_followup import transition_rebound,candidate_tables
from bt.plan14_eight_day import excess_returns
import math
dest=ROOT/"results/diagnostics/14차_결합2_2026체결차이"
engine=load_cross_check()
source,market,modes=input_data(engine)
import bt.plan14_rally_downgrade as mod
from bt.plan14_regime_participation import qualifies
original=mod.instrument_engine
extra=[
("            if len(positions) >= 10:", """            prior=positions.get(code)
            if code=='000660' and td in ('20260409','20260416','20260417') and cfg['id'] in ('100','95'):
                print(cfg['id'],td,route,len(positions),used_risk/nav,prior and prior['leader'])
            if code=='000660' and td=='20260409' and cfg['id']=='skip':continue
            add=bool(prior and strong and cfg['arm']!='현행' and route=='주도주' and prior['leader'] and prior['n']<cfg['adds'])
            if len(positions)>=cfg['slots'] and not add:
                d['slots']+=int(not prior)
                continue
            if False:"""),
("            if code in positions:\n                counters", "            if prior and not add:\n                counters"),
("            risk_ps = 2.0 * atr", """            risk_ps = 2.0 * atr
            special=strong and add
            trade_cap=(cfg['extra'] if special else cfg['strong_trade_risk']) if strong else .005
            if code=='000660' and td=='20260409' and cfg['id'] in ('100','95'):print('budget',nav*account_cap-used_risk-reserved,risk_ps)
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
            assert pr<=nav*trade_cap+1e-6
            if special:
                counters['special']+=1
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
            if td=='20260409' and code=='000660' and cfg['id'] in ('100','95'): print('sizes',qty_risk,qty_amt,rem_acct_risk,risk_ps,max_regime_amt)
            lim=min(dict(trade=nav*trade_cap/risk_ps,acct=rem_acct_risk/risk_ps,stock=max_stock_amt/open_p,sector=max_sector_amt/open_p,cashlim=min(max_regime_amt,max_cash_amt)/open_p).items(),key=lambda x:x[1])[0]
            if qty>0: d[lim]+=1
            elif lim=='sector': d['sectorblock']+=1"""),
("        buy_counts_per_day.append(buys_today)","        d.update(marketcap=max_stock_w,buys=buys_today,risk=100*used_risk/nav,n=len(positions),openw=100*held_val_open/nav)\n        buy_counts_per_day.append(buys_today)"),
("        equity_curve.append(eod_nav)","        d['w']=100*held_val_close/eod_nav\n        equity_curve.append(eod_nav)"),
('        "both":both','        "log":log,"both":both')])
extra.extend([
("    audit=[]; log=[]","    audit=[]; log=[]; peak_nav=prev_nav=100000000.; pause=0; restart=0; half_state=False"),
("        # 3. Compute start-of-day equity", """        def mark(c,p):
            stock=series[c]; k=stock['d2i'].get(td)
            return stock['o'][k] if k is not None else p['entry_price']
        start_nav=cash+sum(mark(c,p)*p['qty'] for c,p in positions.items())
        was_pause=pause>0
        daily_stop=start_nav<=prev_nav*.98
        if cfg['halt']:
            peak_nav=max(peak_nav,start_nav)
            if pause and not daily_stop:
                pause-=1
                if not pause: half_state=True;restart=start_nav
            if not pause and start_nav<=(restart*.98 if half_state else peak_nav*.95):
                pause=2;half_state=False
        freeze=cfg['halt'] and (pause>0 or daily_stop)
        rawcap=pre['regime_cap'].get(sd,1.)
        shock=.05 if rawcap==1 else .15 if rawcap<.49 else .10
        budget=.09 if rawcap==.90 else .05
        allowed=rawcap if not cfg['q'] else budget/(shock+.05*cfg['q'])
        if half_state: allowed*=.5
        sold=0
        if cfg['policy'] not in ('base','halt') or half_state:
            total=start_nav-cash
            if total>allowed*start_nav:
                scale=allowed*(start_nav-total*cost_rate)/total
                for c,p in list(positions.items()):
                    price=mark(c,p)
                    if td not in series[c]['d2i'] or price<=0:continue
                    keep=int(p['qty']*scale)
                    sold+=p['qty']-keep
                    cash+=(p['qty']-keep)*price*(1-cost_rate)
                    p['planned_risk']*=keep/p['qty'];p['qty']=keep
                    if not keep:del positions[c]
                    elif 'lots' in p:sync(p)
        # 3. Compute start-of-day equity"""),
("max_stock_w = regime_cap.get(sd, 1.0)","max_stock_w = allowed"),
("        log.append(d)", """        log.append(d)
        d.update(freeze=int(bool(freeze)),half_state=int(half_state),trim=sold,cancel=0)
        cfg['needs'].update((sd,td,c) for c in set(positions)|{r[0] for r in cands})
        if freeze:cands=[]
        locked=0.;reserved=0.;pending=defaultdict(float)"""),
("            risk_ps = 2.0 * atr","""            if cfg['bp']:
                open_p*=1+cfg['bp']/10000
                if open_p<=prev_ma60:continue
            risk_ps = 2.0 * atr"""),
("                arm=cfg['arm']","                arm=cfg['arm']\n                if cfg['bp'] and s['o'][ti]*(1-cost_rate)<=prior['entry_price']*(1+cost_rate):continue"),
("nav * account_cap - used_risk + release","nav * account_cap - used_risk + release - reserved"),
("            qty_amt = int(", """            max_cash_amt-=locked
            max_regime_amt-=locked
            max_sector_amt-=pending[info['sector']]
            qty_amt = int("""),
("            cost = qty * open_p", """            if cfg['partial']:
                got=qty*cfg['fill']//100
                lost=qty-got
                locked+=lost*open_p;reserved+=lost*risk_ps;pending[info['sector']]+=lost*open_p
                d['cancel']+=lost
                qty=got
                if not qty:continue
            cost = qty * open_p"""),
("        d['w']=100*held_val_close/eod_nav","""        prev_nav=eod_nav
        if cfg['halt']:
            peak_nav=max(peak_nav,eod_nav)
            if not pause and eod_nav<=(restart*.98 if half_state else peak_nav*.95):
                pause=2;half_state=False
            elif half_state and eod_nav>peak_nav*.97: half_state=False
        d['w']=100*held_val_close/eod_nav""")])
extra.extend([
("    cash = 100_000_000.0", """    cash = 100_000_000.0
    def record(c,born,qty,price,why):
        if qty:cfg['ledger'].append(dict(run=cfg['id'],day=td,code=c,name=cfg['names'][c],born=born,qty=qty,px=price,why=why,net=-qty*price*(1+.0015*(1 if qty>0 else -1))/1e6))"""),
("                proceeds = pos", "                record(code,pos['born'],-pos['qty'],exit_p,'MA60')\n                proceeds = pos"),
("            cash, reduced =", "            born_map={c:p['born'] for c,p in positions.items()}\n            cash, reduced ="),
("                trim_trace.append","                record(code,born_map[code],-qty,price,reason)\n                trim_trace.append"),
("                    sold+=", "                    record(c,p['born'],keep-p['qty'],price,'cap')\n                    sold+="),
("            if add and arm in", "            record(code,pos['born'],qty,open_p,'add' if add else route)\n            if add and arm in"),
("                        cash+=q*min", "                        record(code,pos['born'],-q,min(op,z),'lot stop')\n                        cash+=q*min"),
("            sp = pos[\"stop_price\"]","            sp = pos['stop_price']"),
("            if pos['added'] and min","            if min(op,lo)<=sp:record(code,pos['born'],-pos['qty'],min(op,sp),'stop')\n            if pos['added'] and min"),
("        final_nav += pos","        record(code,pos['born'],-pos['qty'],cl,'end')\n        final_nav += pos"),
("        rawcap=pre","""        if cfg['force'] is not None:freeze,half_state=cfg['force'][td]
        rawcap=pre"""),
("        prev_nav=eod_nav","""        d.update(nav=eod_nav,opening=start_nav,peak=max(peak_nav,eod_nav),daily=int(daily_stop),pause=pause,restart=restart,hold=' '.join(sorted(positions)))
        prev_nav=eod_nav"""),
("                lost=qty-got","""                if cfg['id']=='min1' and qty==1:got=1
                if cfg['id']=='round':got=round(qty*.95)
                if cfg['id']=='unlock':lost=0
                else:lost=qty-got""")])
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
arms=dict(base=(100,0),control=(100,0),fill80=(80,0),fill90=(90,0),fill95=(95,0),bp5=(100,5),bp10=(100,10),bp20=(100,20))
check={r['start']:r for r in read_csv(ROOT/'results/comparisons/14차_결합2_주문충격민감도/windows.csv') if r['arm']=='rebalance'}
old={r['start']:r for r in read_csv(ROOT/'results/comparisons/14차_90_BD결합/windows.csv') if r['arm']=='2'}
needs=set()
cfg['needs']=needs
annual=defaultdict(list)
cfg['top']=20
rows=[];logs=[]
for year,start,end,fy,_ in PERIODS:
    if str(year)!='2026':continue
    pre=engine.precompute_period(*source,start,end,fy)
    base=candidate_variants(engine,pre,modes,source[3],fy)[0]["baseline"]
    scores={s:engine.score_day(pre["daily_raw"].get(s,{}),CROSS_CHECK) for s,t in pre["sig_days"]}
    offsets={t:i for i,(s,t) in enumerate(pre["sig_days"])}
    bo={(s,c) for s,items in base.items() for c,r,_ in items if r=='주도주' and qualifies(pre['series'][c],s)}

    orders=short_stop_order(pre,base)
    eligible={d for d,v in pre['regime_cap'].items() if v==.5 and modes.get(d)=='강한 상승'}

    data=dict(pre,regime_cap={d:.90 if d in eligible else v for d,v in pre['regime_cap'].items()},candidate_days=orders,regimes=modes,trim_scores=scores,bo=bo)
    names={r['code']:r['name'] for r in source[0]}
    dest.mkdir(exist_ok=True)
    diets={}
    ledger=[];daily=[];stats=[]
    baseline={r['arm']:float(r['y26']) for r in read_csv(ROOT/'results/comparisons/14차_결합2_체결가격분리/summary.csv')}
    for label,fill,key in [('100',100,None),('95',95,None),('95_fix100',95,'100'),('100_fix95',100,'95'),('skip',95,None),('min1',95,None),('round',95,None),('unlock',95,None),('100off',100,'off'),('95off',95,'off')]:
        cfg.update(policy='order',strong_trade_risk=.009,extra=.01,partial=fill<100,halt=True,q=0,fill=fill,bp=0,id=label,ledger=ledger,names=names,force=diets.get(key))
        out=run(data,cfg)
        if label in ('100','95'):assert out['cum_ret']==baseline['control' if fill==100 else 'fill95']
        log=out['log']
        diets[label]={d['date']:(d['freeze'],d['half_state']) for d in log}
        diets['off']={d['date']:(False,False) for d in log}
        daily.extend(dict(run=label,**d) for d in log)
        trades=[t for t in ledger if t['run']==label]
        assert abs(sum(t['net'] for t in trades)-out['cum_ret'])<1e-7
        st=dict(run=label,ret=out['cum_ret'],buys=out['buys'],avgw=out['w'],freeze=sum(d['freeze'] for d in log),half=sum(d['half_state'] for d in log))
        stats.append(st)
        if label=='skip':print(st,[(t['day'],t['qty']) for t in trades if t['code']=='000660'])
    for f,z in [('ledger',ledger),('daily',daily),('summary',stats)]:write_table(dest/(f+'.csv'),z)

import csv
from pathlib import Path
from collections import defaultdict

def get(f):return list(csv.DictReader(open(dest/(f+'.csv'),encoding='utf-8-sig')))
t=get('ledger')
d=get('daily')
def show(f,r):
 with open(dest/(f+'.csv'),'w',encoding='utf-8-sig',newline='') as w:
    c=csv.DictWriter(w,fieldnames=list(r[0]));c.writeheader();c.writerows(r)
def comp(keys):
 g=defaultdict(lambda:defaultdict(list))
 for x in t:
    if x['run'] in ('100','95'):g[tuple(x[i] for i in keys)][x['run']].append(x)
 rows=[]
 for k,v in g.items():
    r=dict(zip(keys,k))
    for a in ['100','95']:
        assert sum(int(x['qty']) for x in v[a])==0
        r['p'+a]=sum(float(x['net']) for x in v[a])
        r['trades'+a]=' '.join(x['day'][4:]+':'+x['qty'] for x in v[a])
    r.update(diff=r['p100']-r['p95'],group='both' if all(v.values()) else '100' if v['100'] else '95')
    rows.append(r)
 for group in ['both','100','95']:
    j=[r for r in rows if r['group']==group]
    print(group,len(j),*[round(sum(x[k] for x in j),3) for k in ('p100','p95','diff')])
 return sorted(rows,key=lambda x:-x['diff'])
s=comp(['code','name']);show('stocks',s)
e=comp(['code','name','born']);show('episodes',e)

