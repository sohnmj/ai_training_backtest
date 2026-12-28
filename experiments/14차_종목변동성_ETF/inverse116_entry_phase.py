"""Only change 1x inverse entry regimes. Run with stock-program directory as argument."""
from pathlib import Path
import csv,inspect,json,math
from statistics import mean
from collections import defaultdict
import inverse116_all as base
from inverse116_all import b,m,r,E,prev,sc
prior=base.out
out=prior/'조정_하락전환_진입비교'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=items[0]);w.writeheader();w.writerows(items)
def runner(phase):
    # Each build has a separate copy of the 1x strategy namespace.
    fn=base.build()[1]
    iv_plan=inspect.getclosurevars(fn.__globals__['plan_signal']).nonlocals['iv_plan']
    ns=iv_plan.__globals__['E'].close.__globals__
    assert ns is not vars(E) and ns['_close'].__globals__ is ns
    order=ns['_order']
    def filtered(day,t,env,state,nav,stock,freecash,used,code,route,*args,**kwargs):
        if code==E.IV and env['phase']!=phase:
            assert not state['book']
            return dict(code=code,route=route,status='진입국면제외',qty=0)
        return order(day,t,env,state,nav,stock,freecash,used,code,route,*args,**kwargs)
    ns['_order']=filtered
    return fn
def main():
    assert len(m.starts)==674 and m.CAP==100000000 and m.fee==.0015 and sc.active=={'상관','종목','상승ETF'}
    pin=json.loads((prior/'inputs.json').read_text(encoding='utf8'))
    for file in [base.__file__,prev.__file__,r.__file__,m.__file__,b.__file__,sc.__file__,E.__file__]:
        assert b.digest(Path(file))==pin[file]
    names={'':'미투자','J':'조정만','D':'하락전환만','JD':'둘 다 허용'}
    sims={phase:runner(phase)for phase in ('J','D')}
    refs={};led=defaultdict(list);ws=[];log=[];stats=[];pl=[];dlog=[]
    def key(x):return int(x['fill']),('' if x['variant']=='인버스 미투자' else 'JD'),x['start']
    control={(int(x['fill']),x['variant']):x for x in base.read(prior/'summary.csv')}
    for x in base.read(prior/'windows.csv'):refs[key(x)]=x
    assert len(refs)==674*4
    for t in base.read(prior/'ledger.csv'):led[key(t)].append(t)
    for f in (100,95):
        for phase,name in names.items():
            batch=[];trades=[];replays=0
            for s in m.starts:
                date=m.dates[s];ph={r.env[i]['phase']for i in range(s-1,s+7)}
                cash=refs[f,'',date]
                # If neither eligible phase nor excluded phase occurs, one existing path is exact.
                which=phase if phase in ('','JD') else '' if phase not in ph else 'JD' if not ((ph&{'J','D'})-{phase}) else None
                if which is not None:
                    k=f,which,date;x,y=refs[k],led[k]
                else:
                    x,y,_,d=sims[phase](s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active,shadow={i:False for i in range(s-1,s+7)})
                    replays+=1
                    dlog.extend(dict(t,variant=name)for t in d if 'ph' in t)
                assert x['start']==date and x['end']==cash['end']==m.dates[s+7]
                assert 0<=float(x['inverse'])+float(x['long'])<=float(x['weight'])+1e-7<=100.00001
                assert abs(sum(float(t['flow'])for t in y)/1e6-float(x['r8']))<1e-6
                held=None;pnl=0.
                for t in y:
                    v=float(t['flow']);qty=float(t['qty']);px=float(t['price'])
                    assert abs(v-qty*px*((1 if v>0 else -1)-m.fee))<.001 and t['code']!=E.TWO
                    assert not (v<0 and t['phase']=='강한 하락')
                    if t['code']!=E.IV:continue
                    pnl+=v
                    if v<0:
                        sig=r.env[m.dn[t['signal']]]['phase']
                        assert sig in ('J','D') and sig in phase and t['signal']<t['date'] and held is None
                        held=t
                    else:
                        assert held and float(held['qty'])==qty
                        trade=dict(fill=f,variant=name,start=date,phase=sig,signal=held['signal'],entry=held['date'],exit=t['date'],reason=t['reason'],qty=qty,price=float(held['price']),sale=px,net=v+float(held['flow']))
                        trades.append(trade);pl.append(trade);held=None
                assert not held and abs(pnl/1e6-float(x['shortpnl']))<1e-7
                if not any(t['code']==E.IV for t in y):
                    assert abs(float(cash['r8'])-float(x['r8']))<1e-7
                batch.append(x)
                if phase in sims:
                    ws.append(dict(x,variant=name));log.extend(dict(t,variant=name)for t in y)
            def avg(k):return mean(float(x[k])for x in batch)
            n=len(batch);assert n==674
            net=sum(t['net']for t in trades)
            z=dict(fill=f,variant=name,n=n,r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('long')-avg('inverse'),long=avg('long'),inverse=avg('inverse'),invbuys=len(trades),ivsells=len(trades),days=len({t['entry']for t in trades}),ivwindows=len({t['start']for t in trades}),J=sum(t['phase']=='J'for t in trades),D=sum(t['phase']=='D'for t in trades),net=net,per_window=net/n,per_trade=net/len(trades)if trades else 0,contrib=net/1e6/n,delta=avg('r8')-float(control[f,'인버스 미투자']['r8']),replays=replays)
            assert all(math.isfinite(v)for v in z.values()if isinstance(v,float))
            if phase not in sims:
                old=control[f,'인버스 1배' if phase else '인버스 미투자']
                for k in ('r8','weight','stock','long','inverse','invbuys','J','D'):assert abs(z[k]-float(old[k]))<1e-6
            stats.append(z)
    out.mkdir(exist_ok=True)
    for n,items in [('windows',ws),('ledger',log),('summary',stats),('trades',pl),('decisions_new',dlog)]:
        if items:save(n,items)
    fields='체결률% 진입국면 표본 비용후8일평균% 총투자율% 개별주% 상승ETF% 인버스% 인버스매수건 인버스매도건 고유매수일 매수구간 조정매수 하락전환매수 인버스순손익합계원 구간당순손익원 거래당순손익원 인버스직접기여%p 미투자대비%p 재계산구간'.split()
    save('비교표',[dict(zip(fields,[round(v,6) if isinstance(v,float)else v for v in z.values()],strict=True)) for z in stats])
    for p in (Path(__file__),Path(base.__file__),prior/'inputs.json'):r.sources[str(p)]=b.digest(p)
    (out/'inputs.json').write_text(json.dumps(r.sources,ensure_ascii=False,indent=2),encoding='utf8')
    assert len(list(b.read(out/'비교표.csv')))==8
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()

