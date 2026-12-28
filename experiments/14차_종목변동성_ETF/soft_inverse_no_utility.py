"""Only bypass the inverse ETF utility gate in the 87 prior strong-decline windows."""
from pathlib import Path
import csv,json,math
from statistics import mean
from collections import Counter
import soft_inverse as parent
from soft_inverse import sc,m,b
prior=parent.out
out=prior/'기대효용해제'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.DictWriter(fp,fieldnames=items[0]);w.writeheader();w.writerows(items)
def main():
    pin=json.loads((prior/'inputs.json').read_text(encoding='utf8'))
    files=[Path(x.__file__)for x in (parent,sc,m,b)]
    for path in files:assert b.digest(path)==pin[str(path)]
    starts=[s for s in m.starts if m.reg[s-1]=='강한 하락']
    assert len(m.starts)==674 and len(starts)==87 and m.CAP==1e8 and m.fee==.0015
    assert sc.active=={'상관','종목','상승ETF'}
    summary=[];windows=[];orders=[];decisions=[]
    for f in (100,95):
        ref={x['start']:x for x in b.read(prior/'windows.csv') if int(x['fill'])==f and x['product']=='미투자'}
        base=next(x for x in b.read(prior/'summary.csv') if int(x['fill'])==f and x['product']=='미투자')
        assert len(ref)==87 and set(ref)=={m.dates[s]for s in starts}
        for name,code in [('미투자',''),('일반 인버스','114800'),('2배 인버스','252670')]:
            batch=[];buys=[];status=Counter()
            if code:
                sim=parent.engine(code)
                assert sim.__globals__['two']==code and not sim.__globals__['inverse_check']
                sim.__globals__['inverse_check']=True
            for s in starts:
                r=ref[m.dates[s]]
                if not code:x=r
                else:
                    x,y,_,d=sim(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active|{'인버스'})
                    assert abs(sum(t['flow']for t in y)/1e6-x['r8'])<1e-6
                    for t in y:
                        assert abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001
                        if t['code']==code and t['flow']<0:
                            assert t['phase']=='강한 하락' and m.b.mirror[m.dn[t['signal']]] and t['qty']>=1
                            buys.append(t)
                    status.update(t['status'] for t in d if t['target']==code)
                    if not any(t['code']==code for t in y):
                        assert all(abs(float(r[k])-x[k])<1e-7 for k in ('r8','weight'))
                    orders.extend(dict(t,product=name)for t in y)
                    decisions.extend(dict(t,product=name)for t in d)
                assert x['start']==r['start'] and x['end']==r['end']==m.dates[s+7] and x['phase']=='강한 하락'
                assert 0<=float(x['long'])+float(x['inverse'])<=float(x['weight'])+1e-7<=100.0001
                windows.append(dict(x,product=name));batch.append(x)
            assert len(buys)==status['매수'] and not status['효용']
            def avg(k):return mean(float(x[k])for x in batch)
            z=dict(fill=f,product=name,n=len(batch),r8=avg('r8'),delta=avg('r8')-float(base['r8']),weight=avg('weight'),stock=avg('weight')-avg('inverse')-avg('long'),inverse=avg('inverse'),long=avg('long'),buys=len(buys),starts_with_buys=len({t['start']for t in buys}),unique_days=len({t['date']for t in buys}),status=json.dumps(status,ensure_ascii=False))
            if not code:assert all(abs(z[k]-float(base[k]))<1e-8 for k in ('r8','weight','stock','inverse'))
            assert all(math.isfinite(t)for t in z.values()if isinstance(t,float))
            summary.append(z)
    out.mkdir(exist_ok=True)
    for k,v in [('summary',summary),('windows',windows),('ledger',orders),('etf',decisions)]:save(k,v)
    fields='매수체결률% 인버스구분 강한하락시작구간수 비용후8일평균% 미투자대비%p 총투자율% 개별주% 인버스% 상승ETF% 인버스매수체결건 인버스매수구간 고유매수일'.split()
    save('비교표',[dict(zip(fields,[x['fill'],x['product'],x['n'],*[round(x[k],6)for k in ('r8','delta','weight','stock','inverse','long')],x['buys'],x['starts_with_buys'],x['unique_days']],strict=True))for x in summary])
    files.extend([Path(__file__),prior/'inputs.json',prior/'windows.csv',prior/'summary.csv'])
    (out/'inputs.json').write_text(json.dumps({str(p):b.digest(p)for p in files},ensure_ascii=False,indent=2),encoding='utf8')
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()
