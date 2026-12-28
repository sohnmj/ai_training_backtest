"""Continue the relaxed 0.8 correlation / 30% long ETF experiment, cash only."""
import csv,math,json
from pathlib import Path
from statistics import mean
from concurrent.futures import ProcessPoolExecutor
import soft_cap as sc
from soft_cap import m,b
out=sc.out/'70_80_90_해제'
out.mkdir(exist_ok=True)
def save(name,rows):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as file:
        wr=csv.DictWriter(file,fieldnames=rows[0]);wr.writeheader();wr.writerows(rows)
def worker(f):
    ref={x['start']:x for x in b.read(sc.out/f'{f}_windows.csv') if float(x['cap'])==.7}
    base=next(x for x in b.read(sc.out/'summary.csv')if int(x['fill'])==f and x['stock_cap']=='70')
    assert len(ref)==len(m.starts)==674 and m.CAP==100000000 and m.fee==.0015
    assert sc.active=={'상관','종목','상승ETF'}
    results=[];windows=[];ledger=[];etf=[]
    for cap in (70,80,90,None):
        batch=[]
        for s in m.starts:
            date=m.dates[s];r=ref[date]
            if cap==70:x=r
            else:
                # Infinite single-stock room makes available cash the sole stock sizing bound.
                x,y,_,d=sc.run(s,s+7,'완화',f,cap/100 if cap else math.inf,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active)
                if cap is None:
                    for row in [x]+y+d:row['cap']='해제'
                assert abs(sum(t['flow']for t in y)/1e6-x['r8'])<1e-6
                for t in y:
                    assert abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001
                    assert t['code']!=m.two
                    if t['code']==m.long and t['flow']<0:assert t['phase']=='강한 상승'
                ledger.extend(y);etf.extend(d);windows.append(x)
            assert x['start']==date and x['end']==r['end']==m.dates[s+7] and abs(float(x['idx'])-float(r['idx']))<1e-8
            assert float(x['inverse'])==0 and 0<=float(x['long'])<=float(x['weight'])+1e-8<=100.00001
            batch.append(x)
        def avg(k):return mean(float(x[k])for x in batch)
        z=dict(fill=f,stock_cap=cap or '해제',n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('long'),etf=avg('long'))
        assert all(math.isfinite(v) for v in z.values() if isinstance(v,float))
        if cap==70:assert all(abs(z[k]-float(base[k]))<1e-7 for k in ('r8','weight','stock','etf'))
        results.append(z)
    for k,arr in [('windows',windows),('ledger',ledger),('etf',etf)]:save(str(f)+'_'+k,arr)
    return results
if __name__=='__main__':
    src=[Path(sc.__file__),Path(m.__file__),Path(b.__file__)]
    pin={Path(k).name:v for k,v in json.loads((sc.out/'inputs.json').read_text(encoding='utf8')).items()}
    for path in src:assert b.digest(path)==pin[path.name]
    with ProcessPoolExecutor(max_workers=2)as pool:
        data=sum(pool.map(worker,[100,95]),[])
    save('summary',data)
    fields='체결률% 종목당상한 구간수 비용후8일평균% 총투자율% 개별주% ETF%'.split()
    save('비교표',[dict(zip(fields,[x['fill'],str(x['stock_cap'])+('%'if isinstance(x['stock_cap'],int)else ''),x['n'],*[round(x[k],6)for k in ['r8','weight','stock','etf']]],strict=True))for x in data])
    files=src+[Path(__file__),sc.out/'summary.csv',*(sc.out/f'{f}_windows.csv'for f in (100,95))]
    (out/'inputs.json').write_text(json.dumps({str(p):b.digest(p)for p in files},ensure_ascii=False,indent=2),encoding='utf8')
    assert len(list(b.read(out/'비교표.csv')))==8
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))

