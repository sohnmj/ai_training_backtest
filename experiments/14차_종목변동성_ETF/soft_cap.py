"""Only the three requested relaxed stock caps. Run from the repository root."""
import inspect, csv, json, math
from statistics import mean
from pathlib import Path
import bridge as b
import grid as m
from concurrent.futures import ProcessPoolExecutor
out=m.out/'완화_상관08_상승ETF30_종목상한'
out.mkdir(exist_ok=True)
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=items[0]);w.writeheader();w.writerows(items)
# Reuse the bridge switches in memory. Keep ETF checks separate from stock order sizing.
def build():
    src=inspect.getsource(b.prepare).replace("    ns=vars(m).copy();ns['rules']=main","    return s")
    ctx=vars(b).copy()
    exec(compile(src,'bridge_source','exec'),ctx)
    s=ctx['prepare']()
    def edit(old,new):
        nonlocal s
        assert s.count(old)==1,old
        s=s.replace(old,new)
    edit("pc*=multiplier(cap,i,c)","pc=cap")
    edit("if '계좌'in off:account=100","etf_account,etf_budget=account,budget\n        if '계좌'in off:account=100")
    edit("old_long=amounts.pop(long,0) if cand else 0","old_long=amounts.pop(long,0)")
    edit("if old_long and fills:", "if old_long:")
    edit("if risk0+used[long]*n/units>account*equity:return False","if risk0+used[long]*n/units>etf_account*equity:return False")
    edit("if (sum(plan.values())+2*n*price)*shock>budget*equity:return False","if (sum(plan.values())+2*n*price)*shock>etf_budget*equity:return False")
    edit("'계좌':(room*account-used)/dist,'충격':(room*budget/shock-sum(reserved.values()))/2","'계좌':(room*etf_account-used)/dist,'충격':(room*etf_budget/shock-sum(reserved.values()))/2")
    edit("amount=max(0,min(limits.values()))*rate;bound[c]=min(limits,key=limits.get)","""assert set(limits)=={'현금','종목'}
            amount=max(0,min(limits.values()))*rate;bound[c]=min(limits,key=limits.get)
            if amount:assert amount+amounts.get(c,0)<=cap*available+.001""")
    ns=vars(m).copy();ns['rules']=b.main
    exec(compile(s,'stock_caps','exec'),ns)
    return ns['run']
run=build()
active=frozenset(['상관','종목','상승ETF'])
def worker(f):
    ref={x['start']:x for x in b.read(b.out/f'{f}_windows.csv') if x['case']=='0'}
    original={x['start']:x for x in b.read(b.old/'windows.csv')if x['arm']=='갭7횡보60일반세부' and int(x['fill'])==f}
    assert len(ref)==len(original)==len(m.starts)==674 and m.fee==.0015 and m.CAP==1e8
    for date,x in ref.items():
        assert all(abs(float(original[date][k])-float(x[k]))<1e-6 for k in ['r8','weight','idx'])
    results=[];windows=[];orders=[];daily=[]
    for cap in (0,30,50,70):
        batch=[];count=0
        for s in m.starts:
            date=m.dates[s];base=ref[date]
            if not cap:x=base
            else:
                x,y,_,d=run(s,s+7,'완화',f,cap/100,.30,True,'E',long_cap=.30,normal_long=False,active=active)
                assert abs(sum(t['flow']for t in y)/1e6-x['r8'])<1e-6
                for t in y:
                    assert abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001
                    if t['code']==m.long and t['flow']<0:
                        assert t['phase']=='강한 상승'
                        count+=1
                    assert t['code']!=m.two
                    if t['code']!=m.long:assert t['reason'] in ('눌림','주도주',m.normal,'보충','추가','손절','갭손절','종료','60일선')
                orders.extend(y);daily.extend(d);windows.append(x)
            assert x['start']==date and x['end']==base['end'] and abs(float(x['idx'])-float(base['idx']))<1e-8
            assert float(x['inverse'])==0 and 0<=float(x['long'])<=float(x['weight'])+1e-8<=100.00001
            batch.append(x)
        def avg(k):return mean(float(t[k])for t in batch)
        z=dict(fill=f,stock_cap=cap or '기존 완화',n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('long'),etf=avg('long'),etf_orders=count)
        assert all(math.isfinite(t)for t in z.values()if isinstance(t,float))
        results.append(z);print(z,flush=True)
    for k,v in [('windows',windows),('ledger',orders),('etf',daily)]:save(str(f)+'_'+k,v)
    return results
if __name__=='__main__':
    with ProcessPoolExecutor(max_workers=2) as pool:
        data=sum(pool.map(worker,[100,95]),[])
    save('summary',data)
    fields='체결률% 개별주합산상한 구간수 비용후8일평균% 총투자율% 개별주% ETF%'.split()
    save('비교표',[dict(zip(fields,[x['fill'],str(x['stock_cap'])+('%' if isinstance(x['stock_cap'],int) else ''),x['n'],*[round(x[k],6) for k in ['r8','weight','stock','etf']]],strict=True)) for x in data])
    files=[Path(__file__),Path(b.__file__),Path(m.__file__),b.old/'windows.csv',*(b.out/f'{f}_windows.csv'for f in (100,95))]
    (out/'inputs.json').write_text(json.dumps({str(p):b.digest(p)for p in files},ensure_ascii=False,indent=2),encoding='utf8')

