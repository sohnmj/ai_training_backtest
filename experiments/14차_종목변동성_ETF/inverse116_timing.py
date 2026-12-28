"""Two independent changes only. Same 116 engine and market history."""
import inspect,types,csv,math,json
from collections import Counter
from statistics import mean
import inverse116 as r
from inverse116_filters import local,Path
from inverse116 import b,m,E,sc,starts
ref=r.out
out=ref/'2배시점_강제청산_독립비교'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as fp:
        w=csv.DictWriter(fp,fieldnames=items[0]);w.writeheader();w.writerows(items)
def build(delay):
    def ex(pos,x,flags,conflict,panic,special):
        # Retain all stock-order priority and other inverse exits.
        why=E._exit(pos,x,flags,False,panic,special)
        return '' if conflict and why=='배수전환' else why
    def signals(t,env,state,x,flags,freecash,stock_sold):
        native=E._signals(t,env,state,x,flags,freecash,stock_sold)
        pending=state.get('wait2')
        if pending and pending['t']==t-1 and x['ph']=='S' and x['p']<m.I[t-1] and not state['book']:
            state['confirmed2']=True
            if not native[0]:
                special=pending['origin']=='특례D' and flags['low'] and .15<=x['dd']<.25 and not flags['recover']
                return ('특례D' if special else '추가하락확인'),'','',special
        return native
    env=vars(E).copy()
    if delay:env['_signals']=signals
    else:env['_exit']=ex
    env['_close']=local(E._close,env);env['close']=local(E.close,env)
    underlying=local(r.plan,dict(vars(r),E=types.SimpleNamespace(**env)))
    def plan(i,st,cash,pos,log,scope,shadow):
        decision=underlying(i,st,cash,pos,log,scope,shadow)
        if not delay:return decision
        last=st.pop('wait2',None);confirm=st.pop('confirmed2',False)
        req=st['req']
        if req and req['code']==E.TWO:
            if confirm:
                assert last['t']==i-1 and m.I[i]<m.I[i-1] and r.env[i]['phase']=='S'
                if last.get('k_cap') is not None:
                    req['qty']=min(req['qty'],last['k_cap'])
                decision['order']['qty']=req['qty']
                decision['why']='전환확인' if last['route']=='1→2' else '직행확인'
            else:
                # Preserve any IV sale as scheduled. A new order is checked tomorrow only.
                st['wait2']=req.copy();st['req']={}
                decision['why']='하루보류';decision['order']['qty']=0
        return decision
    if delay:fn=r.run
    else:
        # The old sole-position assertion assumed liquidation whenever there were stock candidates.
        src=inspect.getsource(r.build).replace("        assert not scope or not state['book']","        assert not scope or not fill.get('filled')")
        ctx=vars(r).copy();exec(compile(src,'held_ETF','exec'),ctx)
        fn=ctx['build']()
    return local(fn,dict(fn.__globals__,plan_signal=plan))
def main():
    out.mkdir(exist_ok=True)
    pin=json.loads((ref/'inputs.json').read_text(encoding='utf8'))
    for p in (r.__file__,m.__file__,sc.__file__,E.__file__):assert b.digest(Path(p))==pin[p]
    assert len(starts)==87 and m.CAP==1e8 and m.fee==.0015
    totals=[];windows=[];ledger=[];decisions=[]
    for f in (100,95):
        prev=next(x for x in b.read(ref/'summary.csv')if int(x['fill'])==f and x['product']=='116 신호')
        base={x['start']:x for x in b.read(ref/'windows.csv')if int(x['fill'])==f}
        assert len(base)==87
        for name,delay in [('116 기준',None),('2배 추가 하락 확인',True),('국내우선 강제청산 해제',False)]:
            if delay is None:batch=list(base.values())
            else:
                sim=build(delay);batch=[]
                for s in starts:
                    def replay(shadow):
                        return sim(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active,shadow=shadow)
                    pre=replay(None)[3]
                    x,y,h,d=replay({m.dn[t['signal']]:t['switch']for t in pre})
                    assert len(d)==8 and all(t['signal']<t['date']for t in d)
                    assert all(abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001 for t in y)
                    assert abs(sum(t['flow']for t in y)/1e6-x['r8'])<1e-6
                    assert delay or all(t['reason']!='국내우선' for t in y)
                    if delay:
                        for t in y:
                            if t['code']==E.TWO and t['flow']<0:
                                j=m.dn[t['date']]-s
                                assert j>=1 and d[j-1]['why']=='하루보류' and d[j]['why'] in ('직행확인','전환확인')
                    batch.append(x);windows.append(dict(x,variant=name))
                    ledger.extend(dict(t,variant=name) for t in y)
                    decisions.extend(dict(t,variant=name)for t in d)
            assert len(batch)==87 and {x['start']for x in batch}==set(base)
            assert all(x['end']==base[x['start']]['end'] and 0<=float(x['inverse'])<=float(x['weight'])+1e-7<=100.00001 and float(x['long'])==0 for x in batch)
            def avg(k):return mean(float(x[k])for x in batch)
            z=dict(fill=f,variant=name,n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('inverse'),inverse=avg('inverse'))
            for k in ['r8','weight','stock','inverse']:
                z['delta_'+k]=z[k]-float(prev[k])
                if delay is None:assert abs(z['delta_'+k])<1e-7
            assert all(math.isfinite(t)for t in z.values() if isinstance(t,float))
            totals.append(z)
    for name,rows in [('windows',windows),('ledger',ledger),('decisions',decisions),('summary',totals)]:save(name,rows)
    fields='체결률% 전략 표본 비용후8일평균% 총투자율% 개별주% 인버스% 수익차%p 투자율차%p 개별주차%p 인버스차%p'.split()
    save('비교표',[dict(zip(fields,[round(v,6)if isinstance(v,float) else v for v in row.values()],strict=True))for row in totals])
    for p in [Path(__file__),Path(r.__file__),ref/'summary.csv',ref/'windows.csv']:r.sources[str(p)]=b.digest(p)
    (out/'inputs.json').write_text(json.dumps(r.sources,ensure_ascii=False,indent=2),encoding='utf8')
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()
