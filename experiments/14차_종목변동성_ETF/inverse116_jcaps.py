"""116 1x inverse J-only sizing. Run with stock program directory as argv[1]."""
from collections import Counter
import inverse116_entry_phase as prior
from pathlib import Path
import csv,inspect,json,math
from statistics import mean
from collections import defaultdict
import inverse116_all as base
from inverse116_all import b,m,r,E,prev,sc
out=prior.out/'조정1배_상한비교'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=items[0]);w.writeheader();w.writerows(items)
def runner(cap):
    src=inspect.getsource(r.settle)
    assert src.count("'ETF상한':room*.10")==1
    ctx=dict(vars(r),iv_cap=cap/100)
    exec(compile(src.replace("'ETF상한':room*.10","'ETF상한':room*iv_cap"),'inverse_cap','exec'),ctx)
    fn=prior.runner('J')
    assert fn.__globals__['settle'] is r.settle
    return prev.local(fn,dict(fn.__globals__,settle=ctx['settle']))
def main():
    assert len(m.starts)==674 and m.CAP==100000000 and m.fee==.0015 and sc.active=={'상관','종목','상승ETF'}
    pin=json.loads((prior.out/'inputs.json').read_text(encoding='utf8'))
    parent=prior.prior/'inputs.json'
    assert b.digest(parent)==pin[str(parent)]
    pin={**json.loads(parent.read_text(encoding='utf8')),**pin}
    for file in [prior.__file__,base.__file__,prev.__file__,r.__file__,m.__file__,b.__file__,sc.__file__,E.__file__]:
        assert b.digest(Path(file))==pin[file]
        r.sources[file]=pin[file]
    refs={};led=defaultdict(list);ws=[];log=[];stats=[];pl=[];dlog=[]
    control={int(x['fill']):x for x in base.read(prior.out/'summary.csv')if x['variant']=='조정만'}
    for x in base.read(prior.out/'windows.csv'):
        if x['variant']=='조정만':refs[int(x['fill']),x['start']]=x
    assert len(refs)==1348
    for t in base.read(prior.out/'ledger.csv'):
        if t['variant']=='조정만':led[int(t['fill']),t['start']].append(t)
    for f in (100,95):
        for cap in (10,20,30,50):
            batch=[];trades=[];replays=0;binding=Counter()
            if cap!=10:sim=runner(cap)
            for s in m.starts:
                date=m.dates[s];k=f,date;cash=refs[k]
                if cap==10 or not any(r.env[i]['phase']=='J' for i in range(s-1,s+7)):
                    x,y=cash,led[k]
                else:
                    x,y,_,d=sim(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active,shadow={i:False for i in range(s-1,s+7)})
                    replays+=1
                    dlog.extend(dict(t,iv_cap=cap)for t in d if 'ph' in t)
                    binding.update(t['binding'] for t in d if 'ph' in t and t['filled'])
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
                        assert sig=='J' and t['signal']<t['date'] and held is None
                        held=t
                    else:
                        assert held and float(held['qty'])==qty
                        trade=dict(fill=f,iv_cap=cap,start=date,phase=sig,signal=held['signal'],entry=held['date'],exit=t['date'],reason=t['reason'],qty=qty,price=float(held['price']),sale=px,net=v+float(held['flow']))
                        trades.append(trade);pl.append(trade);held=None
                assert not held and abs(pnl/1e6-float(x['shortpnl']))<1e-7
                batch.append(x)
                if cap!=10:
                    ws.append(dict(x,variant='조정만',iv_cap=cap));log.extend(dict(t,variant='조정만',iv_cap=cap)for t in y)
            def avg(k):return mean(float(x[k])for x in batch)
            n=len(batch);assert n==674
            net=sum(t['net']for t in trades)
            z=dict(fill=f,iv_cap=cap,n=n,r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('long')-avg('inverse'),long=avg('long'),inverse=avg('inverse'),invbuys=len(trades),ivsells=len(trades),days=len({t['entry']for t in trades}),qty=sum(int(t['qty'])for t in trades),net=net,per_window=net/n,per_trade=net/len(trades)if trades else 0,contrib=net/1e6/n,delta=avg('r8')-float(control[f]['r8']),replays=replays)
            assert all(math.isfinite(v)for v in z.values()if isinstance(v,float))
            if cap==10:
                for k in ('r8','weight','stock','long','inverse','invbuys','net'):assert abs(z[k]-float(control[f][k]))<1e-6
            stats.append(z)
            print(f,cap,binding)
    out.mkdir(exist_ok=True)
    for n,items in [('windows',ws),('ledger',log),('summary',stats),('trades',pl),('decisions_new',dlog)]:
        if items:save(n,items)
    fields='체결률% 인버스상한% 표본 비용후8일평균% 총투자율% 개별주% 상승ETF% 인버스% 인버스매수건 인버스매도건 고유매수일 매수수량 인버스순손익합계원 구간당순손익원 거래당순손익원 인버스직접기여%p 10%대비%p 재계산구간'.split()
    save('비교표',[dict(zip(fields,[round(v,6) if isinstance(v,float)else v for v in z.values()],strict=True)) for z in stats])
    for p in (Path(__file__),Path(base.__file__),prior.out/'inputs.json'):r.sources[str(p)]=b.digest(p)
    (out/'inputs.json').write_text(json.dumps(r.sources,ensure_ascii=False,indent=2),encoding='utf8')
    assert len(list(b.read(out/'비교표.csv')))==8
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()

