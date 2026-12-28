"""87 paired windows. Reuse actual 1x results; cancel inverse orders only in cash arm."""
from pathlib import Path
from collections import Counter
from statistics import mean
import csv,json,math
import inverse116_filters as prev
from inverse116_filters import root,m,b,E,sc,starts
prior=prev.out
out=prior/'인버스1배_현금비교'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=items[0]);w.writeheader();w.writerows(items)
def cash_runner():
    base=prev.runner(True,True)
    planner=base.__globals__['plan_signal']
    def hold(i,st,cash,pos,log,scope,shadow):
        result=planner(i,st,cash,pos,log,scope,shadow)
        assert not st['book']
        if st['req']:
            assert st['req']['code']==E.IV
            st['req']={}
            result.update(order={},target='',why='인버스 미투자')
        return result
    return prev.local(base,dict(base.__globals__,plan_signal=hold))
def main():
    pin=json.loads((prior/'inputs.json').read_text(encoding='utf8'))
    for file in [prev.__file__,root.__file__,m.__file__,sc.__file__,E.__file__]:
        assert b.digest(Path(file))==pin[file]
    assert len(starts)==87 and m.fee==.0015 and m.CAP==100000000
    run=cash_runner()
    summary=[];windows=[];orders=[]
    for f in (100,95):
        def prior_rows(tag):
            return [t for t in b.read(prior/(tag+'.csv')) if int(t['fill'])==f and t['variant']=='두 조건 적용']
        original=prior_rows('summary')[0]
        ref={t['start']:t for t in prior_rows('windows')}
        old=prior_rows('ledger')
        assert set(ref)=={m.dates[s]for s in starts}
        affected={t['start'] for t in old if t['code']==E.IV}
        for cash in (True,False):
            name='인버스 미투자'if cash else '인버스 1배'
            batch=[];log=[]
            for s in starts:
                date=m.dates[s]
                if cash and date in affected:
                    x,y,h,d=run(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active,shadow={i:False for i in range(s-1,s+7)})
                else:
                    x=ref[date];y=[t for t in old if t['start']==date]
                assert x['start']==date and x['end']==m.dates[s+7] and x['phase']=='강한 하락'
                assert 0<=float(x['inverse'])<=float(x['weight'])+1e-7<=100.00001
                assert abs(sum(float(t['flow'])for t in y)/1e6-float(x['r8']))<1e-6
                for t in y:
                    v=float(t['flow'])
                    assert t['code'] not in (E.TWO,m.long) and not(cash and t['code']==E.IV)
                    assert not(v<0 and t['phase']=='강한 하락' and t['code']!=E.IV)
                    assert abs(v-float(t['price'])*float(t['qty'])*((1 if v>0 else -1)-m.fee))<.001
                batch.append(x);log.extend(y)
                windows.append(dict(x,variant=name));orders.extend(dict(t,variant=name)for t in y)
            def avg(k):return mean(float(x[k])for x in batch)
            buys=[t for t in log if float(t['flow'])<0];iv=[t for t in buys if t['code']==E.IV]
            z=dict(fill=f,variant=name,n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('inverse'),inverse=avg('inverse'),buys=len(buys),stockbuys=len(buys)-len(iv),inversebuys=len(iv),sells=len(log)-len(buys),executions=len(log),ivdays=len({t['date']for t in iv}),ivwindows=len(affected)if not cash else 0)
            if not cash:assert all(abs(z[k]-float(original[k]))<1e-7 for k in ('r8','weight','stock','inverse','buys','stockbuys','inversebuys','sells'))
            assert all(math.isfinite(t)for t in z.values()if isinstance(t,float))
            print(name,f,Counter((t['phase'],t['code'],t['date'])for t in buys))
            summary.append(z)
    out.mkdir(exist_ok=True)
    for k,v in [('summary',summary),('windows',windows),('ledger',orders)]:save(k,v)
    cols='체결률% 전략 표본 비용후8일평균% 총투자율% 개별주% 인버스% 매수건 개별주매수 인버스매수 매도건 매수매도합계 인버스고유매수일 인버스매수구간'.split()
    save('비교표',[dict(zip(cols,[round(v,6)if isinstance(v,float)else v for v in z.values()],strict=True))for z in summary])
    for p in (Path(__file__),Path(prev.__file__),prior/'summary.csv',prior/'ledger.csv',prior/'windows.csv'):root.sources[str(p)]=b.digest(p)
    (out/'inputs.json').write_text(json.dumps(root.sources,ensure_ascii=False,indent=2),encoding='utf8')
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()
