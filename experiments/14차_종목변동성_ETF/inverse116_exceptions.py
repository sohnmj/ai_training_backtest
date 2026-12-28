"""Three stock exceptions, keeping the integrated 116 inverse 1x branch. Pass the 116 root."""
from pathlib import Path
import math,csv,json
from statistics import mean
from collections import Counter
from functools import lru_cache
import inverse116_filters as ref
from inverse116_filters import root,m,b,E,sc,starts
prior=ref.out
out=prior/'강한하락_예외매수'
labels=['기준','거래대금 증가','하락일 절반 이상 상승','둘 다 충족']
route='강한하락예외'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as fp:
        w=csv.DictWriter(fp,fieldnames=items[0]);w.writeheader();w.writerows(items)
@lru_cache(None)
def signal_info(i):
    assert m.reg[i]=='강한 하락'
    down=[j for j in range(i-19,i+1) if m.I[j]<m.I[j-1]]
    result={}
    for c,x in m.pool[i].items():
        if (i,c)not in m.master or float(x['total'])<65:continue
        h=m.bars[c]
        assert all(j in h and h[j][3]>0 and h[j][5]>0 for j in range(i-20,i+1))
        v5=mean(h[j][5] for j in range(i-4,i+1))
        v20=mean(h[j][5] for j in range(i-19,i+1))
        up=sum(h[j][3]>h[j-1][3] for j in down)
        result[c]=(v5>v20,bool(down) and 2*up>=len(down),v5,v20,len(down),up)
    return result
def ok(mode,v):
    return v[0] if mode==1 else v[1] if mode==2 else v[0] and v[1]
def new_run(mode):
    original=ref.runner(True,True)
    base=original.__globals__['signals']
    @lru_cache(None)
    def select(i,soft):
        normal=base(i,soft)
        if m.reg[i]!='강한 하락':return normal
        assert not normal
        picks={c:route for c,v in signal_info(i).items() if ok(mode,v)}
        return m.b.review(i,picks)
    return ref.local(original,dict(original.__globals__,signals=select))
def main():
    out.mkdir(exist_ok=True)
    pin=json.loads((prior/'inputs.json').read_text(encoding='utf8'))
    for file in (ref.__file__,root.__file__,m.__file__,sc.__file__,E.__file__):assert b.digest(Path(file))==pin[file]
    assert len(starts)==87 and m.fee==.0015 and m.CAP==1e8
    checked=0
    for x in b.read(prior/'02적격_관찰자료.csv'):
        v=signal_info(m.dn[x['판단일']])[x['종목']]
        assert v[:2]==(bool(int(x['최근거래대금증가'])),bool(int(x['하락일절반상승'])))
        checked+=1
    assert checked==sum(len(signal_info(s-1)) for s in starts)==325
    summary=[];windows=[];orders=[];decisions=[]
    for f in (100,95):
        def existing(tag):
            return [x for x in b.read(prior/(tag+'.csv')) if x['variant']=='두 조건 적용' and int(x['fill'])==f]
        base={x['start']:x for x in existing('windows')}
        prev=existing('summary')[0]
        for mode,name in enumerate(labels):
            if mode==0:
                batch=list(base.values());log=existing('ledger')
            else:
                sim=new_run(mode);batch=[];log=[]
                for s in starts:
                    x,y,h,d=sim(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active,shadow={i:False for i in range(s-1,s+7)})
                    assert len(d)==8 and all(t['signal']<t['date']for t in d)
                    assert abs(sum(t['flow']for t in y)/1e6-x['r8'])<1e-6
                    for t in y:
                        assert abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001
                        assert t['code'] not in (E.TWO,m.long)
                        if t['flow']<0 and t['code']!=E.IV:
                            i=m.dn[t['signal']];c=t['code']
                            assert (i,c)in m.master and float(m.master[i,c]['score'])>=65
                            assert (t['phase']=='강한 하락')==(t['reason']==route)
                            if t['reason']==route:assert ok(mode,signal_info(i)[c])
                    batch.append(x);log.extend(y)
                    windows.append(dict(x,variant=name))
                    orders.extend(dict(t,variant=name)for t in y)
                    decisions.extend(dict(t,variant=name)for t in d)
            assert len(batch)==87 and {x['start']for x in batch}=={m.dates[s] for s in starts}
            assert all(x['end']==base[x['start']]['end'] and 0<=float(x['inverse'])<=float(x['weight'])+1e-7<=100.00001 for x in batch)
            buys=[x for x in log if float(x['flow'])<0]
            ix=sum(x['code']==E.IV for x in buys)
            special=[x for x in buys if x['reason']==route]
            def avg(k):return mean(float(t[k])for t in batch)
            z=dict(fill=f,variant=name,n=len(batch),r8=avg('r8'),delta=avg('r8')-float(prev['r8']),weight=avg('weight'),stock=avg('weight')-avg('inverse'),inverse=avg('inverse'),buys=len(buys),stockbuys=len(buys)-ix,inversebuys=ix,exception=len(special),unique_dates=len({t['date'] for t in special}),sells=len(log)-len(buys),executions=len(log))
            if not mode:assert all(abs(z[k]-float(prev[k]))<1e-7 for k in ('r8','weight','stock','inverse','buys','stockbuys','inversebuys'))
            assert abs(sum(float(t['flow'])for t in log)/87e6-z['r8'])<1e-7
            assert all(math.isfinite(v)for v in z.values()if isinstance(v,float))
            summary.append(z)
    for k,v in [('summary',summary),('windows',windows),('ledger',orders),('decisions',decisions)]:save(k,v)
    fields='체결률% 전략 표본 비용후8일평균% 기준차%p 총투자율% 개별주% 인버스% 총매수건 개별주매수 인버스매수 강한하락예외매수 예외고유매수일 매도건 매수매도합계'.split()
    save('비교표',[dict(zip(fields,[round(v,6)if isinstance(v,float) else v for v in z.values()],strict=True))for z in summary])
    for file in (Path(__file__),Path(ref.__file__),prior/'windows.csv',prior/'ledger.csv',prior/'summary.csv',prior/'02적격_관찰자료.csv'):root.sources[str(file)]=b.digest(file)
    (out/'inputs.json').write_text(json.dumps(root.sources,ensure_ascii=False,indent=2),encoding='utf8')
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()

