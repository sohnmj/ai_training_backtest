import csv
from pathlib import Path
from statistics import mean
from collections import Counter,defaultdict
p=Path('results/comparisons/14차_종목변동성_ETF')
import json
from statistics import median
from itertools import groupby
def rows(path):
    with path.open(encoding='utf-8-sig') as file:yield from csv.DictReader(file)
def read(a,f,tag,folder=''):
    return list(rows(p/folder/(a+str(f)+'_'+tag+'.csv')))
groups=[(a,f)for f in [100,95]for a in ['현행','완화']]
def summ(g):
    return read(*g,'summary')+read(*g,'summary','국면')
def save(n,records):
    with (p/(n+'.csv')).open('w',encoding='utf-8-sig',newline='')as file:
        w=csv.DictWriter(file,fieldnames=records[0].keys());w.writeheader();w.writerows(records)
states={x['session']:x for x in rows(p.parent/'14차_04_강한하락_인버스편입/세부국면/decision.csv')}
dates=sorted(states)
good={(x['signal'],x['code'])for x in rows(p.parent/'14차_02한정_116/candidates.csv')if x['explicit']=='1' and float(x['score'])>=65}
def key(x):return x['cap'],x['vol'],x['etf']
def wk(x):return (*key(x),x['start'])
sums=[];phases=[];checks=[]
for g in groups:
    for folder in ('','국면','인버스진단'):
        print(g,folder,flush=True)
        daily=defaultdict(list); totals=Counter(); fund={}
        for x in read(*g,'etf',folder):
            if x['status']=='매수':
                assert x['signal']==states[x['date']]['signal']
                assert states[x['date']]['phase']=='강한 상승' if x['target']=='122630' else states[x['date']]['mirror']=='True' and int(x['stockorders'])==0
                fund[wk(x),x['date'],x['target']]=x
        for x in read(*g,'ledger',folder):
            k=wk(x);d=x['date'];c=x['code']
            assert x['signal']==states[d]['signal']<d
            val=float(x['flow'])
            if val<0:
                if c in ('122630','252670'):
                    y=fund.pop((k,d,c))
                    assert -val<=float(y['residual'])+.001 and float(x['qty'])==float(y['qty'])
                else:
                    assert (x['signal'],c) in good
                    totals['stock_buys']+=1
            totals['flows']+=1
            daily[k,d].append((val,c,float(x['qty']),x['reason']))
        assert not fund
        windows=defaultdict(list)
        for x in read(*g,'windows',folder):windows[key(x)].append(x)
        for z in read(*g,'summary',folder):
            win=windows[key(z)]
            assert sorted(x['start'] for x in win)==dates[:674] and len(win)==674
            allw=[];byphase=defaultdict(list)
            for x in win:
                i=dates.index(x['start']);cash=peak=1e8;mdd=0;balance=Counter();w=[]
                for j,d in enumerate(dates[i:i+8],1):
                    end=0
                    for v,c,q,r in daily.pop((wk(x),d),()):
                        balance[c]+=q if v<0 else -q
                        assert balance[c]>-1e-6
                        if r=='종료':
                            assert j==8
                            end+=v
                        else:cash+=v
                    v=float(x['day'+str(j)]);peak=max(peak,v);mdd=max(mdd,100*(1-v/peak))
                    held=(v-cash)/.9985
                    assert held>=-.001 and cash>=-.001
                    a=100*max(0,held)/(cash+held)
                    w.append(a)
                    byphase[states[d]['phase']].append(a)
                    cash+=end
                assert all(abs(q)<1e-6 for q in balance.values())
                assert abs((cash-1e8)/1e6-float(x['r8']))<1e-7 and abs(mdd-float(x['mdd']))<1e-7 and abs(mean(w)-float(x['weight']))<1e-6
                allw.extend(w)
            assert abs(mean(allw)-float(z['weight']))<1e-6
            nz=[a for a in allw if a>1e-6]
            z.update(day1_weight=mean(allw[::8]),day8_weight=mean(allw[7::8]),invested_days=len(nz),active_pct=len(nz)/len(allw)*100,active_weight=mean(nz),cash_weight=100-mean(allw),median_weight=median(float(x['weight'])for x in win),weight50=sum(v>=50 for v in allw),peak_weight=max(allw))
            if folder!='인버스진단':
                sums.append(z)
                for phase,l in byphase.items():
                    phases.append({**{k:z[k] for k in ('arm','fill','cap','vol','etf')},'phase':phase,'n_days':len(l),'weight':mean(l),'active_pct':100*sum(a>1e-6 for a in l)/len(l)})
        assert not daily
        checks.append(dict(arm=g[0],fill=g[1],folder=folder or '고정',windows=len(windows)*674,**totals,exceptions=0))
for z in sums:
    peers=[x for x in sums if (x['fill'],x['etf'])==(z['fill'],z['etf'])]
    z['rank_return']=1+sum(float(x['r8'])>float(z['r8']) for x in peers)
    z['rank_weight']=1+sum(float(x['weight'])>float(z['weight']) for x in peers)
    base=next(x for x in peers if x['arm']==z['arm'] and key(x)[:2]==('1','15'))
    z['weight_change']=float(z['weight'])-float(base['weight'])
save('summary',sums);save('phase_weight',phases);save('audit',checks)
print(sum(x['stock_buys'] for x in checks))

