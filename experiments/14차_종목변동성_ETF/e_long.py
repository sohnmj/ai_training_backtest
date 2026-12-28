"""E policy, volatility 30%, stock limit multiplier 1. Run from repository root."""
import csv,math,hashlib,json
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from statistics import mean
from pathlib import Path
import grid as m
out=m.out/'E_상승ETF'
prev=m.out/'감액'
out.mkdir(exist_ok=True)
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=items[0]);w.writeheader();w.writerows(items)
def worker(g):
    a,f=g;prefix=a+str(f)+'_'
    def prior(tag):
        for row in m.b.pinned(prev/(prefix+tag+'.csv')):
            if row['policy']=='E' and row['vol']=='30':
                assert row['cap']=='1' and row['etf']=='1'
                yield row
    prior_summary=next(x for x in m.b.pinned(prev/'summary.csv') if x['policy']=='E' and x['vol']=='30' and x['arm']==a and int(x['fill'])==f)
    baseline={x['start']:(x,[],[]) for x in prior('windows')}
    for k,kind in enumerate(('ledger','etf'),1):
        for x in prior(kind):baseline[x['start']][k].append(x)
    assert len(baseline)==674 and m.fee==.0015 and m.CAP==1e8
    summary=[];windows=[];ledger=[];decisions=[];restricted={}
    for normal in (False,True):
        for cap in (10,20,30,50):
            config=dict(policy='E',long_cap=cap,normal_long=int(normal))
            batch=[];buys=[];cache={};extra=0
            for s in m.starts:
                date=m.dates[s];prior_row=baseline[date][0]
                phases=m.reg[s-1:s+7]
                if not normal and (cap==10 or '강한 상승' not in phases):
                    x,y,d=baseline[date]
                elif normal and '일반 상승' not in phases:
                    x,y,d=restricted[cap][date]
                else:
                    x,y,_,d=m.run(s,s+7,a,f,1,.30,True,'E',long_cap=cap/100,normal_long=normal)
                    extra+=1
                cache[date]=x,y,d
                assert x['start']==date and x['end']==m.dates[s+7] and float(x['idx'])==float(prior_row['idx'])
                assert 0<=float(x['long'])+float(x['inverse'])<=float(x['weight'])+1e-8<=100.00001
                assert abs(sum(float(t['flow']) for t in y)/1e6-float(x['r8']))<1e-6
                for t in y:
                    cost=float(t['price'])*float(t['qty'])
                    assert abs(float(t['flow'])-cost*((1 if float(t['flow'])>0 else -1)-m.fee))<.001
                    if float(t['flow'])<0 and t['code']==m.long:
                        assert t['phase']=='강한 상승' or (normal and t['phase']=='일반 상승')
                        buys.append(t)
                batch.append(x);windows.append(dict(x,**config))
                ledger.extend(dict(t,**config)for t in y)
                decisions.extend(dict(t,**config)for t in d)
            if not normal:restricted[cap]=cache
            def avg(k):return mean(float(x[k])for x in batch)
            assert len(batch)==674
            z=dict(arm=a,fill=f,**config,n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('long')-avg('inverse'),etf_weight=avg('long')+avg('inverse'),long=avg('long'),inverse=avg('inverse'),kospi=avg('idx'),excess=avg('r8')-avg('idx'),long_orders=len(buys),normal_orders=sum(t['phase']=='일반 상승'for t in buys),longpnl=avg('longpnl'),replayed=extra)
            if not summary:
                base=z.copy()
                for k in ('r8','weight','stock','etf_weight','long_orders'):assert abs(z[k]-float(prior_summary[k]))<1e-7
            z.update(delta_r8=z['r8']-base['r8'],delta_weight=z['weight']-base['weight'])
            assert all(math.isfinite(t)for t in z.values()if isinstance(t,float))
            summary.append(z)
    for k,v in [('windows',windows),('ledger',ledger),('etf',decisions)]:save(prefix+k,v)
    return summary
if __name__=='__main__':
    with ProcessPoolExecutor(max_workers=4)as ex:
        data=sum(ex.map(worker,[(a,f)for a in ('현행','완화')for f in (100,95)]),[])
    save('summary',data)
    cols='신호 매수체결률% 허용국면 상승ETF상한% 구간수 8일수익률% 투자율% 개별주% ETF% 코스피% 코스피대비%p 기존E대비수익%p 기존E대비투자율%p'.split()
    save('비교표',[dict(zip(cols,[x['arm'],x['fill'],'강한+일반 상승' if x['normal_long'] else '강한 상승',x['long_cap'],x['n'],*[round(x[k],5)for k in 'r8 weight stock etf_weight kospi excess delta_r8 delta_weight'.split()]]))for x in data])
    files=[Path(__file__),Path(m.__file__),prev/'summary.csv',m.out/'inputs.json']
    (out/'inputs.json').write_text(json.dumps({str(f.name):hashlib.sha256(f.read_bytes()).hexdigest()for f in files},ensure_ascii=False,indent=2),encoding='utf8')
    print('OK',len(data),sum(t['replayed']for t in data))

