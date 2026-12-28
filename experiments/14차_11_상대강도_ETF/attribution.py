"""Replay and independently reconcile the allocation experiment; amounts in index minus portfolio percentage points."""
from replay import *
from collections import Counter
from statistics import mean
from itertools import chain
ledger=defaultdict(lambda:defaultdict(list))
for q in events:ledger[q['fill'],q['mode'],q['start']][q['date']].append(q)
columns=['first_gap','wait','idle','stock','stop','long','inverse','fees']
out=[];sources=defaultdict(Counter);impact=defaultdict(Counter);delays=defaultdict(Counter)
def status(i):
    u=pool[i]
    if picks[i]:return '가격·장중 주문 조건'
    sig=[c for c,r in u.items() if r['pull'] and '20' in r['pull'].split('/') or (r['leader']=='True' and reg[i] in ('일반 상승','강한 상승'))]
    if sig:return '65점 미달'
    return '기술 신호 없음'
for row in rows:
    f,m,begin=row['fill'],row['mode'],row['start']
    s=dn[begin];cash=CAP;lots={};ever=False;reason='미진입';acct=ledger[f,m,begin]
    parts=Counter();bycode=Counter();waiting=Counter();first=0
    for t in range(s,s+8):
        i=t-1;oo=idx[t][1];oc=I[t];h=t-s+1
        # Store opportunity costs in index units. Mark at the horizon's closing index.
        for overnight in (True,False):
            a,b=(I[i],oo) if overnight else (oo,oc)
            ret=b/a-1
            if not overnight:
                opening=[o for o in acct[dates[t]] if o['reason'] not in ('장중손절','종료')]
                for o in opening:
                    c=o['code'];k=c,o['entry']
                    assert abs(o['price']-bars[c][t][0])<.001
                    parts['fees']+=abs(o['qty']*o['price'])*fee/a
                    cash+=o['amount']
                    if o['amount']<0:
                        assert k not in lots and dates[i]==o['signal']
                        lots[k]=o['qty']
                        if not ever:first=h
                        ever=True
                    else:assert lots.pop(k)==o['qty']
                    assert cash>=-.001
            tag='first_gap' if t==s and overnight else ('wait' if not ever else 'idle')
            if not overnight and not ever:reason=status(i)
            parts[tag]+=cash*ret/b
            if tag=='wait':waiting[reason]+=cash*ret/b
            endtrades={} if overnight else {(o['code'],o['entry']):o for o in acct[dates[t]] if o['reason'] in ('종료','장중손절')}
            for k,n in list(lots.items()):
                c=k[0];bar=bars[c][t]
                v,w=(bars[c][i][3],bar[0]) if overnight else (bar[0],bar[3])
                cost=(v*(1+ret)-w)*n/b
                item='long' if c==long else 'inverse' if c==short else 'stock'
                parts[item]+=cost
                if item=='stock':bycode[c]+=cost
                if k in endtrades:
                    o=endtrades[k];assert n==o['qty']
                    parts['stop']+=(w-o['price'])*n/b
                    parts['fees']+=abs(o['qty']*o['price'])*fee/b
                    cash+=o['amount'];del lots[k]
        if h in [3,5,8]:
            held=sum(q*bars[c][t][3]for (c,e),q in lots.items())
            actual=100*((cash+held*(1-fee))/CAP-1)
            kret=100*(oc/I[s-1]-1)
            assert abs(row['r'+str(h)]-actual)<1e-7
            scale=oc*100/CAP
            z={k:parts[k]*scale for k in columns}
            z['fees']+=held*fee*100/CAP
            assert abs(sum(z.values())-kret+actual)<1e-7,(begin,m,z,kret,actual)
            if m in ('equal','rank','rank_L','rank_LI','rank_held'):
                out.append(dict(fill=f,mode=m,start=begin,days=h,first=first,r=actual,index=kret,gap=kret-actual,**z))
            if h==8 and m in ('rank_held','rank_LI','rank'):
                for period in ('전체',begin[:4]):
                    key=f,m,period
                    for c,x in bycode.items():sources[key][c]+=x*scale
                    for name,x in waiting.items():delays[key][name]+=x*scale
                    for k in columns:impact[key][k]+=z[k]
        assert h<8 or not lots
write('attribution_windows',out)
tabs=[];names_out=[];holding=[]
for f in (95,100):
    for m in ('rank_held','rank','rank_L','rank_LI','equal'):
        for h in (3,5,8):
            for y in ('전체','2024','2025','2026','319'):
                sub=[x for x in out if x['fill']==f and x['mode']==m and x['days']==h and (y=='전체' or x['start'].startswith(y) or y=='319' and x['start']in legacy)]
                v=dict(fill=f,mode=m,days=h,year=y,n=len(sub),never=sum(z['first']==0 for z in sub),day1=sum(z['first']==1 for z in sub),beats=sum(z['gap']<0 for z in sub))
                v.update({k:mean(z[k]for z in sub) for k in ['r','index','gap']+columns})
                tabs.append(v)
                if h==8 and (f,m,y) in sources:
                    key=f,m,y
                    for c,x in sources[key].items():names_out.append(dict(fill=f,mode=m,year=y,code=c,name=names[c],gap_pp=x/len(sub)))
                    for label,x in delays[key].items():holding.append(dict(fill=f,mode=m,year=y,reason=label,gap_pp=x/len(sub)))
                if f==100 and m in ('rank_held','rank_LI') and (y=='전체' or (y=='2025' and h==8)):
                    print(m,h,y,*(round(v[k],4)for k in ['gap']+columns),v['never'],v['day1'])
write('attribution',tabs);write('stock_gap',names_out);write('wait',holding)
funnel=[]
for i,u in pool.items():
    leads=[r for r in u.values()if r['leader']=='True' and reg[i] in ('강한 상승','일반 상승')]
    possible=[r for r in u.values() if '20'in r['pull'].split('/') or r in leads]
    funnel.append(dict(date=dates[i],regime=reg[i],qualified=len(u),lead=len(leads),lead65=sum(float(r['total'])>=65 for r in leads),signal=len(possible),below60=sum(float(r['total'])<60 for r in possible),under65=sum(60<=float(r['total'])<65 for r in possible),pass65=sum(float(r['total'])>=65 for r in possible),selected=len(picks[i]),gap=sum(bars[c][i+1][0]>1.03*bars[c][i][3]for c in picks[i])))
write('funnel',funnel)
print('reconciled',3*len(rows),len(events))

ref={(r['fill'],r['start']):r for r in rows if r['mode']=='rank_held'}
diagnostics=[]
for f in (95,100):
    for arm in ('hold_stop','no_pull','rank_cut','leader_score','one_skip'):
        alt=[run('rank_held',f,s,arm) for s in starts]
        for period in ('전체','2024','2025','2026'):
            group=[r for r in alt if period=='전체' or r['start'].startswith(period)]
            result=dict(fill=f,change=arm,sample=period,n=len(group),mean8=mean(r['r8']for r in group),delta=mean(r['r8']-ref[f,r['start']]['r8']for r in group),mdd=max(r['mdd'] for r in group),no_buy=sum(not r['buys'] for r in group))
            diagnostics.append(result)
            if period in ('전체','2025'):print(f,arm,period,*(round(result[k],4)for k in ('mean8','delta','mdd','no_buy')))
write('counterfactual',diagnostics)

