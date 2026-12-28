"""From repository root run with the 116 program directory as the only argument."""
import sys,json,csv,hashlib,math
from pathlib import Path
from collections import Counter
from statistics import mean,median
sys.dont_write_bytecode=True
prog=Path(sys.argv[1]);sys.path.insert(0,str(prog/'종목자료'))
import ETF전략 as E, ETF시세 as Q, ETF계획 as P
out=Path('results/comparisons/14차_강한하락_인버스')
out.mkdir(parents=True,exist_ok=True)
sources={}
def pin(p):
    sources[p.name]=hashlib.sha256(p.read_bytes()).hexdigest()
    return p
def read(p):
    with pin(p).open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
def write(name,z):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=z[0].keys());w.writeheader();w.writerows(z)
for name in ('ETF전략','ETF시세','ETF계획','장세116','운용기준','F00모의'):pin(prog/'종목자료'/(name+'.py'))
M=read(Path('results/diagnostics/14차_세부국면_674/windows.csv'))
R=Path('공용데이터')
obs=read(R/'세부국면/시장관측.csv')
idx=[r for r in json.loads(pin(R/'지수/KOSPI.json').read_text(encoding='utf-8-sig')) if '20220101'<=r[0]<='20261224']
dates=[r['Date'] for r in obs];ds=[x.replace('-','') for x in dates];I=[r[4] for r in idx]
assert len(dates)==len(set(dates))==1218 and ds==[r[0]for r in idx]
assert len(M)==len(set(x['start']for x in M))==674
B={}
for c in E.INV:
    src=prog/'백테스트/공용데이터/주가/ETF/20261224'/(c+'.csv')
    rows=[x for x in read(src) if '2022-01-03'<=x['date']<='2026-12-24']
    assert [x['date']for x in rows]==dates
    if c==E.TWO:assert rows==read(R/'ETF/252670_2022-2026.csv')
    write(c+'_2022-2026',rows)
    B[c]=[b for _,b in Q.quote_series((x['date'],*[int(x[k])for k in 'ohlcv']) for x in rows)]
hist=[];env={}
for i in range(139,len(ds)):
    z=Q._trend(I[i-139:i+1])
    assert abs(z['종가']-float(obs[i]['종가']))<.001
    f=Q.facts(z);g,a=Q.window(hist+[(dates[i],f)])
    env[i]=dict(f,일자=dates[i],일수익=z['일수익'],심리=obs[i]['심리'],패닉=obs[i]['심리']=='패닉',
        폭60=float(obs[i]['상회율']),하락비율=float(obs[i]['하락비율']),구간=g,구간일수=a,
        history=[x for _,x in hist[-120:]],px={c:B[c][i]for c in B})
    hist.append((dates[i],f))
S=[]
for x in M:
    s=ds.index(x['start'])
    assert ds[s-1]==x['signal'] and ds[s+7]==x['end']
    assert (env[s-1]['phase']=='S')==(x['추세']=='강한 하락')
    if env[s-1]['phase']=='S':S.append(s)
assert len(S)==87 and S==sorted(S)
assert all(min(B[c][i][k]for k in ['o','c','med','atr','v'])>0 for s in S for i in range(s-1,s+8)for c in B)
assert all(env[i]['phase']!='H' for s in S for i in range(s-1,s+7))
non=[]
for s in S:
    if not non or s>=non[-1]+8:non.append(s)
CAP=100000000;formal=E.FEE
w=[];ledger=[];decision=[];navs=[]
def stats(s,arm,series,first,held,wgt,buys,exits):
    vals=[CAP]+series;assert len(vals)==9
    ret=100*(vals[-1]/CAP-1)
    dd=max(100*(1-x/max(vals[:i+1]))for i,x in enumerate(vals))
    key=dict(fee=E.FEE,start=ds[s],arm=arm)
    assert abs(sum(x['flow']for x in ledger if all(x[k]==v for k,v in key.items()))-ret*1e6)<.001
    w.append(dict(**key,signal=ds[s-1],end=ds[s+7],nonoverlap=int(s in non),first=first,days=held,avg_weight=wgt/8,buys=buys,exits=exits,
        kospi=100*(I[s+7]/I[s-1]-1),kospi_open=100*(I[s+7]/idx[s][1]-1),ret=ret,mdd=dd))
    for j,v in enumerate(series):navs.append(dict(**key,date=ds[s+j],value=v))
def trade(s,t,arm,c,side,price,n,why,signal,origin):
    flow=price*n*((1-E.FEE) if side!='매수' else -(1+E.FEE))
    ledger.append(dict(fee=E.FEE,start=ds[s],arm=arm,date=ds[t],day=t-s+1,code=c,side=side,price=price,qty=n,flow=flow,reason=why,signal=signal,origin=origin))
    return flow
def hold(s,c):
    o=B[c][s]['o'];n=math.floor(CAP/(o*(1+E.FEE)))
    cash=CAP+trade(s,s,c,c,'매수',o,n,'시가',ds[s-1],'단순')
    vals=[cash+n*B[c][i]['c']*(1-E.FEE) for i in range(s,s+8)]
    assert abs(cash+trade(s,s+7,c,c,'종가청산',B[c][s+7]['c'],n,'만기',ds[s+7],'단순')-vals[-1])<.001
    stats(s,c,vals,1,8,sum(100*(v-cash)/v for v in vals),1,0)
def run(s):
    states=[E.initial(),E.initial()];cash=[CAP,CAP];vals=[];first=held=wgt=buys=exits=0
    for i in range(s-1,s+8):
        day=dates[i];x=env[i];sw=None
        for j,st in enumerate(states):
            old=st['book'].copy()
            m=E.morning(day,i,x,st,cash[j]);cash[j]=m['cash']
            pos=st['book'];nav=cash[j]+m['value']
            if j:
                if m['sold']:
                    exits+=1
                    trade(s,i,'116',m['sold'],'시가청산',m['closed']['price'],old['qty'],m['sale'],old['exitday'],old['origin'])
                b=m['buy']
                if b.get('filled'):
                    first=first or i-s+1;buys+=1
                    trade(s,i,'116',b['code'],'매수',b['open'],b['filled'],b['route'],b['date'],b['origin'])
                if i>=s:
                    v=nav-m['value']*E.FEE
                    vals.append(v);held+=int(bool(pos));wgt+=100*(v-cash[j])/v
            if i==s+7:
                if j and pos:trade(s,i,'116',pos['code'],'종가청산',pos['prev'],pos['qty'],'만기',ds[i],pos['origin'])
                continue
            d=E.close(day,i,x,st,nav,0,cash[j],m['risk'],e2k_base_switch=sw,capital=CAP if j else None)
            if not j:
                sw=P.base_switch(day,dict(기준일=day,계좌={str(CAP):dict(초기=CAP,ETF판단=d)}),CAP)
            else:
                q=d['order']
                decision.append(dict(fee=E.FEE,start=ds[s],date=ds[i],next_day=i-s+2,phase=x['phase'],segmentday=x['구간일수'],
                    dd60=x['고점낙폭'],close=x['종가'],ma5=x['선5'],ma20=x['선20'],ma60=x['선60'],breadth=x['폭60'],down=x['하락비율'],
                    held=d['code'],exit=d['exit'],target=d['target'],why=d['why'],route=q.get('route',''),origin=q.get('origin',''),
                    stop=q.get('stop',''),limit=q.get('limit',''),qty=q.get('qty',0),dist=q.get('dist',''),binding=q.get('binding',''),
                    base_switch=int(sw),k_cap=q.get('k_cap',''),open_status=b.get('status',''),sold=m['sale'],cash=cash[j],nav=nav))
    stats(s,'116',vals,first,held,wgt,buys,exits)
for fee in [.0015,formal]:
    E.FEE=fee
    for s in S:
        stats(s,'현금',[CAP]*8,0,0,0,0,0)
        for c in B:hold(s,c)
        run(s)
E.FEE=formal
summary=[]
for fee in [.0015,formal]:
    for grp,cond in [('전체',lambda r:True),('비중복',lambda r:r['nonoverlap']),('지수하락',lambda r:r['kospi_open']<0),('지수반등',lambda r:r['kospi_open']>=0)]+[(y,lambda r,y=y:r['start'].startswith(y))for y in ['2024','2025','2026']]:
        for arm in ['현금',*B,'116']:
            z=[r for r in w if r['fee']==fee and r['arm']==arm and cond(r)]
            ret=[v['ret'] for v in z];dd=[v['mdd'] for v in z]
            summary.append(dict(fee=fee,group=grp,arm=arm,n=len(z),avg=mean(ret),median=median(ret),avgdd=mean(dd),worst=max(dd),worst_start=z[dd.index(max(dd))]['start'],win=sum(x>0 for x in ret),tie=ret.count(0),win_pct=100*sum(x>0 for x in ret)/len(z),held=mean(v['days'] for v in z),weight=mean(v['avg_weight']for v in z)))
for name,data in [('summary',summary),('windows',w),('ledger',ledger),('decisions',decision),('nav',navs)]:write(name,data)
(out/'inputs.json').write_text(json.dumps(dict(sources=sources,script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),unique_days=len(set(i for s in S for i in range(s,s+8))),first=ds[S[0]],last=ds[S[-1]]),ensure_ascii=False,indent=2),encoding='utf8')
for k in ('why','origin','exit','open_status','phase'):print(k,Counter(r[k]for r in decision if r['fee']==.0015))
print(Counter(r['first']for r in w if r['arm']=='116' and r['fee']==.0015))

