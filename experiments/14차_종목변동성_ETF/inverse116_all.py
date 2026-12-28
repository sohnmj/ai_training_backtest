"""116 inverse IV vs cash in the same 674 independent cash starts.
Run with the stock program directory as argv[1]."""
from pathlib import Path
from statistics import mean
from collections import Counter,defaultdict
import inspect,csv,math,json
import inverse116_cash as bear
from inverse116_cash import root as r,prev,m,b,E,sc
source=r.inv.prior
out=source/'전체674_116인버스1배'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.DictWriter(fp,fieldnames=items[0]);w.writeheader();w.writerows(items)
def build():
    # Restore the existing strong-uptrend branch excluded in the previous 87 windows.
    src=inspect.getsource(r.build)
    replace="        assert not allow_long\n        target=''"
    assert src.count(replace)==1
    src=src.replace(replace,"        target=long if allow_long else ''").replace("why='개별주우선'\"\"\"","why='추세종료'\"\"\"")
    ctx=vars(r).copy()
    exec(compile(src,'combined_674','exec'),ctx)
    fn=ctx['build']()
    filt=prev.runner(True,True)
    select=filt.__globals__['signals']
    iv_plan=filt.__globals__['plan_signal']
    def plan(i,st,cash,pos,log,scope,shadow):
        # No purchase with pending long ETF sale. Strong-uptrend sizing belongs to sc.
        result=iv_plan(i,st,cash,pos,log,scope,shadow)
        if st['req']:
            assert st['req']['code']==E.IV and r.env[i]['phase'] in ('J','D')
            if m.long in pos:
                st['req']={}
                result.update(order={},target='',why='상승ETF 청산우선')
        return result
    return (prev.local(sc.run,dict(sc.run.__globals__,signals=select)),
            prev.local(fn,dict(fn.__globals__,signals=select,plan_signal=plan)))
def read(path):
    r.sources[str(path)]=b.digest(path)
    return b.read(path)
def main():
    pin=json.loads((bear.out/'inputs.json').read_text(encoding='utf8'))
    pin.update(json.loads((prev.out/'inputs.json').read_text(encoding='utf8')))
    pin.update(json.loads((r.out/'inputs.json').read_text(encoding='utf8')))
    for file in (bear.__file__,prev.__file__,r.__file__,m.__file__,b.__file__,sc.__file__,E.__file__):
        assert b.digest(Path(file))==pin[file]
    assert len(m.starts)==674 and m.fee==.0015 and m.CAP==1e8
    assert sc.active=={'상관','종목','상승ETF'}
    noinv,iv=build()
    rows=[];logs=[];reports=[];days=[]
    for f in (100,95):
        win={(x['start'],x['variant']):x for x in read(bear.out/'windows.csv')if int(x['fill'])==f}
        led=defaultdict(list)
        for t in read(bear.out/'ledger.csv'):
            if int(t['fill'])==f:led[t['start'],t['variant']].append(t)
        assert len(win)==174
        base={x['start']:x for x in read(source/f'{f}_windows.csv') if x['cap']=='0.9'}
        old=defaultdict(list)
        for x in read(source/f'{f}_ledger.csv'):
            if x['cap']=='0.9':old[x['start']].append(x)
        assert len(base)==674
        cashref={}
        for use,name in enumerate(('인버스 미투자','인버스 1배')):
            batch=[];trades=[];mode=Counter()
            for s in m.starts:
                day=m.dates[s];phases=m.reg[s-1:s+7]
                if (day,name) in win:
                    assert s in r.starts
                    x=win[day,name];y=led[day,name];mode['prior87']+=1
                elif not use and '강한 하락' not in phases:
                    x,y=base[day],old[day];mode['prior90']+=1
                elif use and all(r.env[j]['phase']not in ('J','D')for j in range(s-1,s+7)):
                    x,y=cashref[day];mode['same']+=1
                elif use:
                    x,y,_,d=iv(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active,shadow={i:False for i in range(s-1,s+7)})
                    d=[t for t in d if 'ph' in t]
                    assert len(d)==8 and all(t['signal']<t['date']for t in d)
                    days.extend(d);mode['run']+=1
                else:
                    x,y,_,_=noinv(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active)
                    mode['run']+=1
                if not use:cashref[day]=x,y
                assert x['start']==day and x['end']==base[day]['end']==m.dates[s+7]
                assert abs(float(x['idx'])-float(base[day]['idx']))<1e-7
                assert 0<=float(x['inverse'])+float(x['long'])<=float(x['weight'])+1e-7<=100.0001
                assert abs(sum(float(t['flow']) for t in y)/1e6-float(x['r8']))<1e-6
                for t in y:
                    v=float(t['flow'])
                    assert t['code']!=E.TWO and (use or t['code']!=E.IV)
                    assert abs(v-float(t['price'])*float(t['qty'])*((1 if v>0 else -1)-m.fee))<.001
                    if v<0:
                        assert t['signal']<t['date']
                        if t['code']==E.IV:assert r.env[m.dn[t['signal']]]['phase'] in ('J','D')
                        elif t['code']==m.long:assert t['phase']=='강한 상승'
                        else:assert t['phase']!='강한 하락'
                if use and not any(t['code']==E.IV for t in y):
                    assert all(abs(float(x[k])-float(cashref[day][0][k]))<1e-7 for k in ('r8','weight','long')),day
                batch.append(x);trades.extend(y)
                rows.append(dict(x,variant=name));logs.extend(dict(t,variant=name)for t in y)
            def avg(k):return mean(float(x[k])for x in batch)
            assert mode['prior87']==87 and len(batch)==674
            ref=next(x for x in read(bear.out/'summary.csv')if x['variant']==name and int(x['fill'])==f)
            for k in ('weight','r8','inverse'):
                assert abs(mean(float(x[k])for x in batch if x['phase']=='강한 하락')-float(ref[k]))<1e-7
            buys=[x for x in trades if float(x['flow'])<0]
            inv=[x for x in buys if x['code']==E.IV]
            up=sum(x['code']==m.long for x in buys)
            z=dict(fill=f,variant=name,n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('inverse')-avg('long'),long=avg('long'),inverse=avg('inverse'),buys=len(buys),stocks=len(buys)-up-len(inv),longbuys=up,invbuys=len(inv),sells=len(trades)-len(buys),total=len(trades),ivdays=len({x['date']for x in inv}),ivwindows=len({x['start']for x in inv}),J=sum(r.env[m.dn[x['signal']]]['phase']=='J' for x in inv),D=sum(r.env[m.dn[x['signal']]]['phase']=='D' for x in inv))
            if not use:ctrl=z.copy()
            z.update(delta=z['r8']-ctrl['r8'],dw=z['weight']-ctrl['weight'])
            assert all(math.isfinite(v)for v in z.values() if isinstance(v,float))
            print(f,name,mode,flush=True);reports.append(z)
    out.mkdir(exist_ok=True)
    for k,items in [('summary',reports),('windows',rows),('ledger',logs),('decisions_new',days)]:save(k,items)
    fields='체결률% 구분 시작일수 8일평균수익률% 총투자율% 개별주% 상승ETF% 인버스% 매수체결 개별주매수 상승ETF매수 인버스매수 매도체결 전체체결 인버스매수일수 인버스매수구간 조정J매수 하락전환D매수 수익률차%p 투자율차%p'.split()
    save('비교표',[dict(zip(fields,[round(v,6) if isinstance(v,float) else v for v in x.values()],strict=True))for x in reports])
    for p in (Path(__file__),Path(bear.__file__),Path(prev.__file__),Path(r.__file__)):r.sources[str(p)]=b.digest(p)
    (out/'inputs.json').write_text(json.dumps(r.sources,ensure_ascii=False,indent=2),encoding='utf8')
    assert len(list(b.read(out/'windows.csv')))==674*4
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()
