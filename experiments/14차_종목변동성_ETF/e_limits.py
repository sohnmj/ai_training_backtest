"""E long ETF limits. Standalone experiment, run from repository root.
Pin the prior engine, instrument only the long ETF branch in memory.
"""
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from collections import Counter,defaultdict
from statistics import mean
import csv,json,hashlib,math,inspect
import grid as m
prior=m.out/'E_상승ETF'
out=m.out/'E_상승ETF_한도'
out.mkdir(exist_ok=True)
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
pin=json.loads((prior/'inputs.json').read_text(encoding='utf8'))
assert digest(Path(m.__file__))==pin['grid.py']=='4ed4158d7bf1472ce47b2fe42a1d261d20c75fb51b439405f8dab05c5805a6da'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=items[0]);w.writeheader();w.writerows(items)
def make_runner():
    # Extend the pinned engine locally. Default path must match every prior fill.
    s=inspect.getsource(m.run)
    def replace(old,new):
        nonlocal s
        assert s.count(old)==1,old
        s=s.replace(old,new)
    replace('normal_long=False):','normal_long=False,release="",trace=None):')
    replace('impact=sum(v*mult(c,shock)for c,v in amounts.items())/nav',"""impact=sum(v*mult(c,shock)for c,v in amounts.items() if not (release=='충격' and c==long))/nav
            if release=='변동성' and long in amounts:
                vol=portfolio(i,{c:v for c,v in amounts.items() if c!=long},nav)[0]""")
    replace('sum(plan.values())+2*n*price',"sum(plan.values())+(0 if release=='충격' else 2*n*price)")
    replace('return vol<=volcap and tail<=.05',"""if release=='변동성' and n:vol=portfolio(i,plan,equity)[0]
                return vol<=volcap and tail<=.05""")
    replace('why=min(limits,key=limits.get);mx=math.floor(limits[why]/o)',"""disable=release if c==long else ''
            if disable in ('거래위험','충격'):limits.pop(disable)
            why=min(limits,key=limits.get);mx=math.floor(limits[why]/o)
            if c==long:
                detail=dict(start=dates[s],date=dates[t],signal=dates[i],bound=why,dist=100*dist,
                    risk_limit=100*.009*multiple/dist,shock_limit=50*(budget/shock-sum(reserved.values())/room),
                    max_weight=100*max(0,mx)*o/nav,over30=int(mx>math.floor(.30*room/o)),
                    mx=mx,max_legal=0,full_vol='',full_cvar='',vol_block=0,tail_block=0,
                    utility_cut=0,utility_reject=0,selected=0,filled=0)
                trace.append(detail)""")
    replace('if vol>volcap-.0002 or tail>.0499:continue',"""if c==long and ratio==1:
                    detail.update(full_vol=100*vol,full_cvar=100*tail,vol_block=int(vol>volcap-.0002),tail_block=int(tail>.0499))
                if (disable!='변동성' and vol>volcap-.0002) or tail>.0499:continue
                if c==long:detail['max_legal']=n""")
    replace("if u>current or (c==two and inverse_check):current=u;choice=n","""if u>current or (c==two and inverse_check) or disable=='기대효용':current=u;choice=n
            if c==long:
                detail.update(selected=choice,utility_cut=int(0<choice<detail['max_legal']),utility_reject=int(legal and not choice))""")
    replace("if vol>volcap or tail>.05:return '체결후한도',0","""if (disable!='변동성' and vol>volcap) or tail>.05:return '체결후한도',0
            if c==long:detail['filled']=filled""")
    ns=vars(m).copy()
    exec(compile(s,'E_long_instrumented','exec'),ns)
    return ns['run']
run=make_runner()
def worker(g):
    a,f=g;prefix=a+str(f)+'_'
    def old(kind):
        for row in m.b.pinned(prior/(prefix+kind+'.csv')):
            if row['normal_long']=='0' and int(row['long_cap']) in (30,50):
                assert row['policy']=='E' and row['vol']=='30' and row['cap']=='1'
                yield row
    led=defaultdict(list)
    for x in old('ledger'):led[int(x.pop('long_cap'))].append(x)
    assert led[30]==led[50]
    base={x['start']:(x,[],[],[]) for x in old('windows') if x['long_cap']=='50'}
    assert len(base)==674 and m.fee==.0015 and m.CAP==1e8
    for x in led[50]:base[x['start']][1].append(x)
    for x in old('etf'):
        if x.pop('long_cap')=='50':base[x['start']][2].append(x)
    def same(l,r):
        assert len(l)==len(r)
        for u,v in zip(l,r):
            assert all(str(u[k])==str(v[k])for k in ['date','code','reason','signal'])
            assert all(abs(float(u[k])-float(v[k]))<.00001 for k in ['price','qty','flow'])
    summary=[];windows=[];ledger=[];decisions=[];traces=[]
    for release in ('기준','거래위험','충격','변동성','기대효용'):
        cache={}
        for cap in (50,30):
            trace=[];batch=[];buys=[];extra=0
            for s in m.starts:
                date=m.dates[s];ref=base[date];r=ref[0]
                if '강한 상승' not in m.reg[s-1:s+7]:
                    x,y,d,detail=ref
                elif cap==30 and not any(t['over30'] for t in cache[date][3]):
                    x,y,d,detail=cache[date]
                elif release!='기준' and not prior_detail[date]:
                    x,y,d,detail=ref
                else:
                    detail=[]
                    x,y,_,d=run(s,s+7,a,f,1,.30,True,'E',long_cap=cap/100,release=release,trace=detail)
                    extra+=1
                if cap==50:cache[date]=x,y,d,detail
                assert x['start']==date and x['end']==m.dates[s+7] and float(x['idx'])==float(r['idx'])
                assert 0<=float(x['long'])+float(x['inverse'])<=float(x['weight'])+1e-8<=100.00001
                if release=='기준':
                    same(y,ref[1])
                    assert all(abs(float(x[k])-float(r[k]))<1e-6 for k in ('r8','long','weight'))
                assert abs(sum(float(t['flow']) for t in y)/1e6-float(x['r8']))<1e-6
                for t in y:
                    assert abs(float(t['flow'])-float(t['qty'])*float(t['price'])*((1 if float(t['flow'])>0 else -1)-m.fee))<.001
                    if t['code']==m.long and float(t['flow'])<0:
                        assert t['phase']=='강한 상승'
                        buys.append(t)
                def tagged(x):
                    return {**x,'policy':'E','long_cap':cap,'normal_long':0,'release':release}
                windows.append(tagged(x));batch.append(x)
                ledger.extend(map(tagged,y));decisions.extend(map(tagged,d));trace.extend(map(tagged,detail))
            if cap==50 and release=='기준':prior_detail={date:u[3] for date,u in cache.items()}
            traces.extend(trace)
            def avg(k):return mean(float(x[k])for x in batch)
            def count(k):return sum(t[k] for t in trace)
            assert len(batch)==674 and len(buys)==sum(t['filled']>0 for t in trace) and avg('inverse')==0
            bounds=Counter(t['bound']for t in trace)
            z=dict(arm=a,fill=f,release=release,cap=cap,n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('long'),etf=avg('long'),index=avg('idx'),excess=avg('r8')-avg('idx'),buys=len(buys),sized=len(trace),risk=bounds['거래위험'],shock=bounds['충격'],account=bounds['계좌'],cash=bounds['현금'],caplimit=bounds['ETF'+str(cap)+'%'],max_weight=max(x['max_weight']for x in trace),over30=count('over30'),vol_block=count('vol_block'),tail_block=count('tail_block'),both=sum(t['vol_block']*t['tail_block']for t in trace),risk_reject=sum(t['max_legal']==0 and t['mx']>0 for t in trace),utility_reject=count('utility_reject'),utility_cut=count('utility_cut'),replayed=extra)
            assert all(math.isfinite(t) for t in z.values()if isinstance(t,float))
            if not summary:control=z.copy()
            for k in ['r8','weight','stock','etf']:z['delta_'+k]=z[k]-control[k]
            summary.append(z)
    for k,v in [('windows',windows),('ledger',ledger),('etf',decisions),('sizing',traces)]:save(prefix+k,v)
    return summary
if __name__=='__main__':
    with ProcessPoolExecutor(max_workers=4)as pool:
        data=sum(pool.map(worker,[(a,f)for a in ('현행','완화')for f in (100,95)]),[])
    save('summary',data)
    cols='신호 체결률% 단독해제 ETF상한% 구간수 8일수익률% 수익차%p 투자율% 투자율차%p 개별주% ETF% ETF차%p 코스피% 코스피대비%p 매수횟수 수량산정 거래당제약 충격제약 ETF상한제약 전량시변동성초과 전량시CVaR초과 둘다초과 효용보류 효용축소'.split()
    save('비교표',[dict(zip(cols,[x['arm'],x['fill'],x['release'],x['cap'],x['n'],*[round(x[k],6)for k in 'r8 delta_r8 weight delta_weight stock etf delta_etf index excess buys sized risk shock caplimit vol_block tail_block both utility_reject utility_cut'.split()]],strict=True))for x in data])
    (out/'inputs.json').write_text(json.dumps({str(file.name):digest(file)for file in [Path(__file__),Path(m.__file__),prior/'summary.csv',prior/'inputs.json']},indent=2),encoding='utf8')
    print('OK',len(data),sum(t['replayed']for t in data))

