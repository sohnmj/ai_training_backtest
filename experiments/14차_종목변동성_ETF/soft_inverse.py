"""Strong-decline starts only, relaxed 90% stock cap. Keep the ETF branch unchanged."""
from pathlib import Path
import csv,json,math,types
from statistics import mean
from collections import Counter
import soft_cap as sc
from soft_cap import m,b
prior=sc.out/'70_80_90_해제'
out=prior/'강한하락_인버스'
out.mkdir(exist_ok=True)
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as file:
        w=csv.DictWriter(file,fieldnames=items[0]);w.writeheader();w.writerows(items)
def engine(code):
    fn=sc.run
    env={**fn.__globals__,'two':code,'funds':{m.long,code}}
    runner=types.FunctionType(fn.__code__,env,fn.__name__,fn.__defaults__,fn.__closure__)
    runner.__kwdefaults__=fn.__kwdefaults__
    return runner
if __name__=='__main__':
    starts=[s for s in m.starts if m.reg[s-1]=='강한 하락']
    assert len(m.starts)==674 and m.CAP==1e8 and m.fee==.0015
    assert all(not m.b.mirror[i] or m.reg[i]=='강한 하락' for i in m.st)
    pin=json.loads((prior/'inputs.json').read_text(encoding='utf8'))
    for file in (m.__file__,sc.__file__,b.__file__):assert b.digest(Path(file))==pin[file]
    windows=[];orders=[];decisions=[];summary=[]
    for f in (100,95):
        ref={x['start']:x for x in b.read(prior/f'{f}_windows.csv') if x['cap']=='0.9'}
        assert len(ref)==674 and {m.dates[s] for s in starts}=={k for k,x in ref.items() if x['phase']=='강한 하락'}
        for name,code in [('미투자',''),('일반 인버스','114800'),('2배 인버스','252670')]:
            batch=[];buys=[];status=Counter()
            if code:
                assert len(m.bars[code])==len(m.dates)
                sim=engine(code)
            for s in starts:
                date=m.dates[s];base=ref[date]
                if not code:x=base
                else:
                    x,y,_,d=sim(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active|{'인버스'})
                    assert abs(sum(t['flow']for t in y)/1e6-x['r8'])<1e-6
                    for t in y:
                        assert abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001
                        if t['code']==code and t['flow']<0:
                            assert t['phase']=='강한 하락' and m.b.mirror[m.dn[t['signal']]]
                            buys.append(t)
                    status.update(t['status']for t in d if t['target']==code)
                    if not any(t['code']==code for t in y):
                        assert abs(float(base['r8'])-x['r8'])<1e-8
                    orders.extend(dict(t,product=name)for t in y)
                    decisions.extend(dict(t,product=name) for t in d)
                assert x['start']==date and x['end']==base['end'] and x['phase']=='강한 하락'
                assert 0<=float(x['long'])+float(x['inverse'])<=float(x['weight'])+1e-7<=100.0001
                windows.append(dict(x,product=name));batch.append(x)
            def avg(k):return mean(float(x[k])for x in batch)
            z=dict(fill=f,product=name,n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('inverse')-avg('long'),inverse=avg('inverse'),long=avg('long'),buys=len(buys),starts_with_buys=len(set(x['start']for x in buys)),status=json.dumps(status,ensure_ascii=False))
            assert all(math.isfinite(t) for t in z.values() if isinstance(t,float))
            print(z)
            summary.append(z)
    for k,v in [('summary',summary),('windows',windows),('ledger',orders),('etf',decisions)]:
        if v:save(k,v)
    fields='매수체결률% 인버스구분 강한하락시작구간수 비용후8일평균% 총투자율% 개별주% 인버스% 상승ETF% 인버스매수건 인버스매수구간'.split()
    save('비교표',[dict(zip(fields,[x['fill'],x['product'],x['n'],*[round(x[k],6)for k in ('r8','weight','stock','inverse','long')],x['buys'],x['starts_with_buys']],strict=True)) for x in summary])
    files=[Path(__file__),Path(sc.__file__),Path(b.__file__),Path(m.__file__),prior/'inputs.json',*(prior/f'{f}_windows.csv' for f in (100,95))]
    (out/'inputs.json').write_text(json.dumps({str(p):b.digest(p)for p in files},ensure_ascii=False,indent=2),encoding='utf8')

