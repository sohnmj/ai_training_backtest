"""Three variants of the integrated 116 run. Pass the stock program directory."""
from pathlib import Path
import csv,json,math,types
from statistics import mean
from collections import Counter
import inverse116 as root
from inverse116 import m,b,E,sc,starts
ref=root.out
out=ref/'눌림금지_1배한정'
def bind(fn,ctx):return types.FunctionType(fn.__code__,ctx,fn.__name__,fn.__defaults__,fn.__closure__)
def local(fn,ctx):
    f=bind(fn,ctx);f.__kwdefaults__=fn.__kwdefaults__;return f
def runner(no_pull,only_one):
    ctx=root.run.__globals__.copy()
    if no_pull:
        def select(i,mode):
            picks=m.signals(i,mode)
            if m.reg[i]=='강한 하락':
                return {c:r for c,r in picks.items() if r!='눌림'}
            return picks
        ctx['signals']=select
    if only_one:
        # No substitution. Keep ordinary exits on IV, omit the 2x-only exception.
        def signals(t,env,state,x,flags,freecash,stock_sold):
            result=E._signals(t,env,state,x,flags,freecash,stock_sold)
            return ('','','',False) if x['ph']=='S' else result
        def on_exit(*args):
            why=E._exit(*args)
            return '' if why=='배수전환' else why
        env=dict(vars(E),_signals=signals,_exit=on_exit)
        env['_close']=local(E._close,env)
        env['close']=local(E.close,env)
        ctx['plan_signal']=local(root.plan,dict(vars(root),E=types.SimpleNamespace(**env)))
    return local(root.run,ctx)
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as fp:
        w=csv.DictWriter(fp,fieldnames=items[0]);w.writeheader();w.writerows(items)
def main():
    out.mkdir(exist_ok=True)
    oldpins=json.loads((ref/'inputs.json').read_text(encoding='utf8'))
    for file in (root.__file__,m.__file__,sc.__file__,E.__file__):
        assert b.digest(Path(file))==oldpins[file]
    assert len(starts)==87 and m.fee==.0015 and m.CAP==1e8
    summary=[];windows=[];orders=[];decisions=[]
    for f in (100,95):
        prev=next(x for x in b.read(ref/'summary.csv') if int(x['fill'])==f and x['product']=='116 신호')
        base={x['start']:x for x in b.read(ref/'windows.csv') if int(x['fill'])==f}
        assert len(base)==87
        for name,np,iv in [('116 기준',False,False),('강한 하락 눌림 금지',True,False),('인버스 1배만',False,True),('두 조건 적용',True,True)]:
            if np or iv:
                sim=runner(np,iv);batch=[];log=[]
                for s in starts:
                    def replay(shadow):
                        return sim(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active,shadow=shadow)
                    if iv:shadow={i:False for i in range(s-1,s+7)}
                    else:shadow={m.dn[d['signal']]:d['switch'] for d in replay(None)[3]}
                    x,y,_,d=replay(shadow)
                    assert len(d)==8 and all(t['signal']<t['date']for t in d)
                    assert not iv or all(t['code']!=E.TWO for t in y)
                    assert not np or not any(t['flow']<0 and t['phase']=='강한 하락' and t['reason']=='눌림' for t in y)
                    assert all(t['code']!=m.long for t in y)
                    assert abs(sum(t['flow']for t in y)/1e6-x['r8'])<1e-6
                    assert all(abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001 for t in y)
                    batch.append(x);log.extend(y)
                    windows.append(dict(x,variant=name))
                    orders.extend(dict(t,variant=name)for t in y)
                    decisions.extend(dict(t,variant=name)for t in d)
            else:
                batch=list(base.values())
                log=[x for x in b.read(ref/'ledger.csv')if int(x['fill'])==f]
            assert len(batch)==87 and {x['start'] for x in batch}=={m.dates[s] for s in starts}
            assert all(x['end']==base[x['start']]['end'] and 0<=float(x['inverse'])<=float(x['weight'])+1e-7<=100.0001 for x in batch)
            buys=[t for t in log if float(t['flow'])<0]
            n1=sum(t['code']==E.IV for t in buys);n2=sum(t['code']==E.TWO for t in buys)
            def avg(k):return mean(float(t[k])for t in batch)
            z=dict(fill=f,variant=name,n=len(batch),r8=avg('r8'),delta=avg('r8')-float(prev['r8']),weight=avg('weight'),stock=avg('weight')-avg('inverse'),inverse=avg('inverse'),buys=len(buys),stockbuys=len(buys)-n1-n2,inversebuys=n1+n2,one=n1,two=n2,sells=len(log)-len(buys),executions=len(log))
            if not(np or iv):
                assert all(abs(z[k]-float(prev[k]))<1e-7 for k in ('r8','weight','stock','inverse','one','two'))
                assert abs(sum(float(t['flow'])for t in log)/87e6-z['r8'])<1e-7
            assert all(math.isfinite(v) for v in z.values()if isinstance(v,float))
            summary.append(z)
    for k,v in [('summary',summary),('windows',windows),('ledger',orders),('decisions',decisions)]:save(k,v)
    fields='체결률% 전략 표본 비용후8일평균% 기준차%p 총투자율% 개별주% 인버스% 매수건 개별주매수 인버스매수 1배매수 2배매수 매도건 매수매도합계'.split()
    save('비교표',[dict(zip(fields,[round(v,6) if isinstance(v,float) else v for v in x.values()],strict=True))for x in summary])
    for p in [Path(__file__),Path(root.__file__),ref/'summary.csv',ref/'ledger.csv',ref/'windows.csv']:root.sources[str(p)]=b.digest(p)
    (out/'inputs.json').write_text(json.dumps(root.sources,ensure_ascii=False,indent=2),encoding='utf8')
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()

