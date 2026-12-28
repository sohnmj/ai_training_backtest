"""Compare the adopted guide with KOSPI using the frozen daily-bar proxy. Run in repo root with 116 root as argv[1]."""
import inspect, json, csv
from pathlib import Path
from statistics import mean
from collections import defaultdict,Counter
import inverse116_jcaps as caps
from inverse116_jcaps import m,b,r,E,prior,prev,sc,base
out=m.out/'조정1배20_편입후_코스피'
def model():
    # Keep the 116 order and exit code, restore competition stock allocation from grid.
    def convert(src,name,mode):
        if name=='integrated116':
            def change(a,z):
                nonlocal src
                assert src.count(a)==1,a
                src=src.replace(a,z)
            change('multiple=1.25','multiple=1.')
            change("old_long=amounts.pop(long,0)","old_long=amounts.pop(long,0) if cand else 0")
            change("if old_long:", "if old_long and fills:")
            change("pc=cap","pc*=multiplier(cap,i,c)")
            change("assert set(limits)=={'현금','종목'}","assert '거래' in limits and '계좌' in limits")
            change('if amount:assert amount+amounts.get(c,0)<=cap*available+.001','if amount:assert amount+amounts.get(c,0)<=pc*available+.001')
            change("old,settled,binding,routed=settle(t,state,cash,pos,f)", """if stop:state['req']={}
        old,settled,binding,routed=settle(t,state,cash,pos,f,budget)""")
            # Only the previous stop is used at the open. Synchronize the later close with 116 after trims.
            change("        vals={c:","""        if state['book']:
            h=state['book'];q=sum(l[0]for l in pos.get(E.IV,{}).get('lots',[]))
            assert 0<=q<=h['qty']
            if q==0:state['book']={}
            elif q<h['qty']:
                for k in ('init','risk','value','paid','fee'):h[k]*=q/h['qty']
                h['qty']=q
            if q:pos[E.IV]['lots'][0][1]=h['stop']
        vals={c:""")
            change("        if target:","        if target and not state['book']:")
        return compile(src,name,mode)
    assert 'compile' not in vars(r)
    r.compile=convert
    try:fn=prior.runner('J')
    finally:del r.compile
    src=inspect.getsource(r.settle)
    for a,z in [('pos,f):','pos,f,remaining_budget):'),('room*.10','room*.20'),('room*.00625','room*.005'),('vol>.2998','vol>.1498'),('vol<=.30','vol<=.15'),('room*budget/shock','room*remaining_budget/shock'),('dist=2*m.atr[c,t-1]/o','dist=max(2*m.atr[c,t-1],o-req["stop"])/o')]:
        assert src.count(a)==1,a
        src=src.replace(a,z)
    ctx=vars(r).copy()
    exec(compile(src,'guide_20','exec'),ctx)
    return prev.local(fn,dict(fn.__globals__,settle=ctx['settle']))
def verify(i,x,log):
    assert x['start']==m.dates[i] and x['end']==m.dates[i+7]
    assert abs(x['idx']-100*(m.I[i+7]/m.I[i-1]-1))<1e-8
    cash=m.CAP;book=defaultdict(float);weights=[];iv=[]
    for j in range(8):
        for t in log:
            if t['date']!=m.dates[i+j]or t['reason']=='종료':continue
            v=t['flow'];q=t['qty'];c=t['code'];p=t['price']
            assert c!=E.TWO and q>0 and abs(v-q*p*((1 if v>0 else -1)-m.fee))<.001
            if v<0:
                assert t['phase']!='강한 하락' and p==m.bars[c][i+j][0] and t['signal']==m.dates[i+j-1]
                if c==E.IV:assert r.env[i+j-1]['phase']=='J'
                elif c==m.long:assert t['phase']=='강한 상승'
                else:assert (i+j-1,c) in m.master
            book[c]+=q if v<0 else -q;cash+=v
            assert cash>=-.01 and book[c]>=-1e-6
        vals={c:m.bars[c][i+j][3]*q for c,q in book.items()if q>1e-7}
        v=sum(vals.values());nav=cash+v
        weights.append(100*v/nav);iv.append(100*vals.get(E.IV,0)/nav)
        assert abs(cash+v*(1-m.fee)-x['day'+str(j+1)])<.01
    for t in log:
        if t['reason']=='종료':
            assert t['date']==m.dates[i+7] and t['price']==m.bars[t['code']][i+7][3]
            book[t['code']]-=t['qty'];cash+=t['flow']
    assert all(abs(q)<1e-6 for q in book.values()) and abs(cash-x['day8'])<.01
    assert abs(mean(weights)-x['weight'])<1e-7 and abs(mean(iv)-x['inverse'])<1e-7
    assert abs(sum(t['flow']for t in log)/1e6-x['r8'])<1e-6
def main():
    assert m.CAP==1e8 and m.fee==.0015 and len(m.starts)==674
    pins=json.loads((caps.out/'inputs.json').read_text(encoding='utf8'))
    for file in (r.__file__,m.__file__,b.__file__,E.__file__,sc.__file__,prev.__file__,prior.__file__,base.__file__,caps.__file__):
        assert b.digest(Path(file))==pins[file];r.sources[file]=pins[file]
    sim=model()
    bench={(int(x['fill']),x['start']):float(x['idx']) for x in base.read(caps.out/'windows.csv')if x['iv_cap']=='20'}
    assert len(bench)==1348
    ws=[];ledger=[];summ=[];dec=[]
    for f in (95,100):
        group=[];orders=[]
        for i in m.starts:
            x,y,_,d=sim(i,i+7,'편입후',f,1,.15,True,'A',long_cap=.10,normal_long=False,active=set(b.main),shadow={k:False for k in range(i-1,i+7)})
            verify(i,x,y)
            assert abs(x['idx']-bench[f,x['start']])<1e-8
            group.append(x);ws.append(x);orders.extend(y);ledger.extend(y)
            dec.extend(a for a in d if 'ph'in a)
        assert len(group)==674
        avg=lambda k:mean(x[k]for x in group)
        v=dict(fill=f,n=len(group),r8=avg('r8'),kospi=avg('idx'),excess=avg('r8')-avg('idx'),weight=avg('weight'),stock=avg('weight')-avg('long')-avg('inverse'),long=avg('long'),inverse=avg('inverse'),invbuys=sum(t['flow']<0 and t['code']==E.IV for t in orders),invnet=sum(t['flow']for t in orders if t['code']==E.IV),wins=sum(x['r8']>x['idx'] for x in group))
        print(v,Counter(t['reason'] for t in orders if t['code']==E.IV))
        summ.append(v)
    fields='체결률% 구간수 비용후8일평균% 코스피8일평균% 초과수익률%p 총투자율% 개별주% 상승ETF% 인버스% 인버스매수건 인버스순손익합계원 코스피초과구간'.split()
    table=[dict(zip(fields,[round(t,6) if isinstance(t,float)else t for t in z.values()],strict=True)) for z in summ]
    out.mkdir(exist_ok=True)
    for name,data in [('windows',ws),('ledger',ledger),('summary',summ),('decisions',dec),('비교표',table)]:
        with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as fp:
            w=csv.DictWriter(fp,fieldnames=data[0]);w.writeheader();w.writerows(data)
        assert len(list(b.read(out/(name+'.csv'))))==len(data)
    r.sources[str(Path(__file__))]=b.digest(Path(__file__))
    (out/'inputs.json').write_text(json.dumps(r.sources,ensure_ascii=False,indent=2),encoding='utf8')
if __name__=='__main__':main()
