"""Independent entry filters and joint trial. Run from repository root."""
import replay as b
from replay import reg,selected,I,ma,dates,starts,mirror,arms,Path,Counter,mean,median,defaultdict,readcsv
from itertools import groupby
import csv,json
root=b.OUT
out=root/'세부국면'
out.mkdir(exist_ok=True)
diag=Path('results/diagnostics/14차_세부국면_674/windows.csv')
tags={x['start']:x for x in b.pinned(diag)}
assert len(tags)==674
down=[1-x/max(I[max(0,j-59):j+1])for j,x in enumerate(I)]
state={}
for i in range(b.start,b.N-1):
    t=tags.get(dates[i+1],{})
    if t:
        assert t['signal']==dates[i] and t['추세'].replace('조정·하락전환','조정')==reg[i]
    else:
        assert i>=max(starts) and not selected[i] and not mirror[i]
    bull=reg[i] in ('강한 상승','일반 상승')
    mood=t.get('시장 심리','미확인')
    wide=t.get('시장 폭','미확인')
    concentration=t.get('쏠림 조합','미확인')
    repair=t.get('급락 후 회복','미확인')
    m60=ma(I,i,60)-ma(I,i-5,60)
    sub=('조정J' if m60>0 else '하락전환D') if reg[i]=='조정' else reg[i]
    reclaim=I[i-1]<=ma(I,i-1,5) and I[i]>ma(I,i,5)
    hot=mood in ('공포','패닉','과열') or I[i]<=I[i-1]*.97
    state[i]=dict(session=dates[i+1],signal=dates[i],phase=sub,mood=mood,width=wide,concentration=concentration,recovery=repair,
        alarm=bull and hot, narrow=bull and wide=='혼재' and concentration in ('대형주만 집중','업종만 집중','동시 집중'),
        side=reg[i]=='횡보' and (wide=='전반적 하락' or hot), turn=sub=='하락전환D', falling=reg[i]=='조정' and repair=='하락 지속',
        broad=mirror[i] and wide!='전반적 하락', rebound=I[i]>=1.03*I[i-1],
        b2=reg[i]=='강한 하락' and (down[i]>=.15 or (max(down[i-4:i+1])>=.10 and reclaim)),
        newlow=mirror[i] and I[i]>=min(I[i-5:i]),mirror=mirror[i],stocks=' '.join(selected[i]))
def write(name,records):
    records=list(records)
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)
write('decision',state.values())
def rule(i,a):
    t=state[i];u=tests[a]
    block=any(t[k] for k in ('alarm','side','turn','falling') if k in u)
    if not block and 'narrow' in u and t['narrow']:block='눌림'
    stop='b2' in u and t['b2']
    shield=stop or any(t[k]for k in ('broad','rebound','newlow')if k in u)
    return block,shield,stop
joint='alarm narrow side turn falling'
tests={'현행':'','상승경보':'alarm','집중상승눌림보류':'narrow','횡보약세':'side','하락전환D':'turn','조정하락지속':'falling','주식결합':joint}
for a in arms[1:]:
    tests[a]=''
    for label,key in [('시장폭','broad'),('급반등','rebound'),('B2','b2'),('신저가','newlow'),('주식결합',' '.join([joint,'broad rebound b2']))]:
        tests[a+label]=key
        b.funds[a+label]=b.funds[a]
tests={k:v.split() for k,v in tests.items()}
ref={(int(x['fill']),x['arm'],x['start']):x for x in readcsv(root/'windows.csv')}
summary=[];audit=[];details=[];events=[]
def base(a):return next((k for k in arms[1:] if a.startswith(k)),arms[0])
def key(x):return (x['start'],x['date'],x['code'],x['reason'])
for f in (100,95):
    originals={}
    for a in tests:
        for s in starts:b.run(s,a,f,rule)
        z=b.windows
        assert len(z)==674
        old=base(a)
        if not tests[a]:
            originals[a]=Counter(key(x)for x in b.orders if x['flow']<0)
            assert all(all(abs(x['day'+str(j)]-float(ref[f,a,x['start']]['day'+str(j)]))<.001 for j in range(1,9))for x in z)
        buys=Counter(key(x)for x in b.orders if x['flow']<0)
        ledger=Counter()
        for r in b.orders:
            ledger[r['start']]+=r['flow']
            if r['flow']>=0:continue
            i=b.dn[r['signal']];c=r['code']
            block,shield,_=rule(i,a)
            if c in b.funds.values():
                assert c==b.funds[a] and not shield and mirror[i]
            else:
                assert c in selected[i] and not(block==True or block==selected[i][c])
        for x in z:
            assert abs(x['r8']-ledger[x['start']]/1e6)<1e-7
            x['sub']=state[b.dn[x['start']]-1]['phase']
        for group in ['전체','강한 상승','일반 상승','횡보','조정','조정J','하락전환D','강한 하락']:
            g=[x for x in z if group in ('전체',x['phase'],x['sub'])]
            if not g:continue
            changes=[x['r8']-float(ref[f,old,x['start']]['r8']) for x in g]
            summary.append(dict(fill=f,arm=a,control=old,phase=group,n=len(g),**{k:mean(x[k]for x in g)for k in ['r3','r5','r8','idx8','dd','weight']},median=median(x['r8']for x in g),worst=max(x['dd']for x in g),delta=mean(changes),better=sum(y>1e-7 for y in changes),worse=sum(y< -1e-7 for y in changes),buy=sum(x['first']for x in g)))
        audit.append(dict(fill=f,arm=a,control=old,keys=' '.join(tests[a]),lost=sum((originals[old]-buys).values()),new=sum((buys-originals[old]).values()),orders=sum(buys.values())))
        details.extend(z);events.extend(b.orders)
        b.windows=[];b.daily=[];b.requests=[];b.orders=[]
write('summary',summary);write('audit',audit);write('windows',details);write('orders',events)
(out/'inputs.json').write_text(json.dumps(b.used,ensure_ascii=False,indent=2),encoding='utf8')
for v in summary:
    if v['fill']==100 and (v['phase']=='전체' or v['phase']=='강한 하락' and v['arm'].startswith('인버스')):
        print(v['arm'],v['phase'],*(round(v[k],4)for k in ('r8','delta','worst','better','worse','buy')))

