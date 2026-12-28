"""Run from ai_training_backtest. Standard library only. 2022-26 input only."""
import csv,gzip,json,math,hashlib,datetime,statistics
from pathlib import Path
from collections import Counter,defaultdict
from statistics import mean,median
from itertools import groupby
from functools import lru_cache

R=Path('공용데이터')
OUT=Path('results/comparisons/14차_04_강한하락_인버스편입')
OUT.mkdir(parents=True,exist_ok=True)
def write(name,records):
    records=list(records)
    with (OUT/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=records[0].keys())
        w.writeheader();w.writerows(records)
hashes={r['파일']:r['SHA256'] for r in csv.DictReader((R/'자료목록.csv').open(encoding='utf-8-sig'))}
used={}
def src(name):
    p=R/name
    assert hashlib.sha256(p.read_bytes()).hexdigest()==hashes[name],name
    used[name]=hashes[name]
    return p
def read(k):
    with gzip.open(src(k+'.csv.gz'),'rt',encoding='utf-8-sig') as f:yield from csv.DictReader(f)
idx=json.loads(src('지수/KOSPI.json').read_text(encoding='utf-8-sig'))
idx=[r for r in idx if "20220101"<=r[0]<="20261224"]
dates=[r[0] for r in idx]; I=[r[4] for r in idx]; N=len(I)
assert dates==sorted(set(dates)) and N==1218 and dates[0]=='20220103' and dates[-1]=='20261224'
dn={d:i for i,d in enumerate(dates)}
def day(d):return datetime.date.fromisoformat(d)
def ma(a,i,n):return sum(a[i+1-n:i+1])/n
def market(i):
    if i<139:return '미확인'
    c=I[i];a,b,h=[ma(I,i,n) for n in (20,60,120)]
    x,y,z=a-ma(I,i-5,20),b-ma(I,i-5,60),h-ma(I,i-20,120)
    dd=1-c/max(I[i-59:i+1])
    if c<min(a,b) and max(x,y)<0 and ((b<h and z<0) or dd>=.15): return '강한 하락'
    if (c<a and (x<0 or dd>=.05)) or (c<b and (y<0 or dd>=.10)):return '조정'
    if c>a>b>h and min(x,y,z)>0 and dd<.05:return '강한 상승'
    if c>b and y>0 and c>min(a,h):return '일반 상승'
    return '횡보'
reg=[market(i) for i in range(N)]

BASE=Path('results/comparisons/14차_03_독립진입_2022')
def readcsv(path):
    with path.open(encoding='utf-8-sig') as f:yield from csv.DictReader(f)
def previous(name):
    f=BASE/(name+'.csv')
    used[str(f)]=hashlib.sha256(f.read_bytes()).hexdigest()
    return readcsv(f)
for name,h in json.loads((BASE/'inputs.json').read_text(encoding='utf8'))['files'].items():
    src(name)
    assert used[name]==h,name
pool=defaultdict(dict);picks={};screen=set()
for r in previous('screen'):
    i=dn[r['date']];pool[i][r['code']]=r;screen.add(r['code'])
for r in previous('signals'):
    i=dn[r['date']];assert r['regime']==reg[i]
    picks[i]=r['기존20'].split()
start=min(pool);starts=range(start+1,N-7)
assert len(starts)==674
from itertools import chain
def combined(name):return chain(read('03확장/'+name),read('03보완/'+name))
fin=screen
facts=defaultdict(dict)
for r in combined('수정계수'):
    if r['code'] in fin and r['factor'] and float(r['factor'])>0:facts[r['code']][r['date']]=(float(r['factor']),int(r['managed']),int(r['flag']))
bars=defaultdict(dict);names={};universe=set();
for year in range(2022,2027):
    for r in read(f'주가/{year}'):
        d=r['Date'];c=r['Code']
        if r['Market']!='KOSPI':continue
        universe.add(c)
        if c not in facts or d not in facts[c] or not c.endswith('0'):continue
        assert d in dn and d.startswith(str(year))
        f,m,flag=facts[c][d]
        o,h,l,p,v,amt,cap=[int(float(r[k])) for k in ('Open','High','Low','Close','Volume','Amount','Marcap')]
        assert dn[d] not in bars[c]
        bars[c][dn[d]]=(o*f,h*f,l*f,p*f,v/f,amt,cap,f,m or flag,r['Name'])
        names[c]=r['Name']

funds={'인버스1배':'114800','인버스2배':'252670'}
for c,sha in zip(funds.values(),('6C822D282C32914CA345E8E632D73C259A414E4D3FD323A702434BB3B3F0F48D','9E62AA1A842AA7A18F87190B8B690E0791DEEDC9360BF982D52D8F7384DB6FCD')):
    file=Path('results/comparisons/14차_강한하락_인버스')/(c+'_2022-2026.csv')
    assert hashlib.sha256(file.read_bytes()).hexdigest().upper()==sha
    used[file.as_posix()]=sha
    for r in readcsv(file):
        j=dn[r['date'].replace('-','')]
        assert j not in bars[c]
        bars[c][j]=tuple(int(r[k])for k in 'ohlcv')+(0,0,1,0,c)
        assert min(bars[c][j][:5])>0
    assert list(bars[c])==list(range(N))
atr={};av={}
for c,b in bars.items():
    tr=[];prev=None;value=0
    for i in range(N):
        if i not in b or min(b[i][:5])<=0:continue
        o,h,l,p=b[i][:4]
        tr.append(h-l if prev is None else max(h-l,abs(h-prev),abs(l-prev)))
        if len(tr)==14:value=mean(tr)
        if len(tr)>14:value=(value*13+tr[-1])/14
        atr[c,i]=value;prev=p
        if i>=start and all(j in b for j in range(i-59,i+1)):
            av[c,i]=sum(b[j][3] for j in range(i-59,i+1))/60

CAP=100_000_000;fee=.0015
prior=Path('results/comparisons/14차_02한정_116')
def pinned(path):
    used[path.as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
    return list(readcsv(path))
source=pinned(prior/'candidates.csv')
master={(dn[x['signal']],x['code']):x for x in source if x['explicit']=='1' and float(x['score'])>=60}
assert all(pool[i][c]['receipt']==x['receipt'] and x['receipt'][:8]<dates[i] and float(pool[i][c]['total'])==float(x['score']) for (i,c),x in master.items())
prev=Path('results/comparisons/14차_04_일반상승채택_횡보조정')
base='현행';normal='일반상승주도주'
ref={(x['start'],int(x['fill'])):x for x in pinned(prev/'windows.csv') if x['arm']==base}
assert len(ref)==1348
selected={}
def existing(i,c):
    r=pool[i][c]
    if '20' in r['pull'].split('/'):return '눌림'
    if r['leader']=='True' and reg[i]=='강한 상승':return '주도주'
    return ''
def review(i,raw):
    def order(c):return (-float(pool[i][c]['total']),-mean(bars[c][j][5]for j in range(i-20,i)),c)
    def key(c):return (pool[i][c]['breakout']!='True',atr[c,i]/bars[c][i][3])
    ordered=sorted(raw,key=order)
    lead=[x for x in ordered if raw[x] in ('주도주',normal)]
    ordered_lead=iter(sorted(lead,key=key))
    top=[next(ordered_lead) if c in lead else c for c in ordered][:20]
    return {c:raw[c]for c in top if float(pool[i][c]['total'])>=65}


signals=[]
mirror={}
for i in range(start,N-1):
    group=[c for c in pool[i] if (i,c) in master]
    orig={c:existing(i,c) for c in group if existing(i,c)}
    for c in group:
        if reg[i]=='일반 상승' and pool[i][c]['leader']=='True' and c not in orig:orig[c]=normal
    selected[i]=review(i,orig)
    m,b,h=[ma(I,i,n)for n in (20,60,120)]
    x,y,z=m-ma(I,i-5,20),b-ma(I,i-5,60),h-ma(I,i-20,120)
    lo=min(I[i-59:i+1])
    mirror[i]=I[i]<m<b<h and max(x,y,z)<0 and I[i]<1.05*lo
    if mirror[i]: assert reg[i]=='강한 하락'
    signals.append(dict(signal=dates[i],session=dates[i+1],regime=reg[i],close=I[i],ma20=m,ma60=b,ma120=h,d20=x,d60=y,d120=z,low60=lo,rebound=100*(I[i]/lo-1),mirror=int(mirror[i]),stocks=' '.join(selected[i])))
if __name__=='__main__':write('signals',signals)
arms=[base,*funds]
daily=[]
orders=[];windows=[];requests=[]
def run(s,arm,fill,rule=None):
    key=dict(start=dates[s],arm=arm,fill=fill)
    cash=CAP;pos=defaultdict(list);added=set();path=[];weight=[];etf=funds.get(arm);offset=len(orders)
    for t in range(s,s+8):
        i=t-1;sold=set()
        # Before gap, cash and fill checks. No scale-ins outside strong up.
        opportunity=any(c not in pos or (reg[i]=='강한 상승' and c not in added and r=='주도주' and
                        bars[c][i][3]*(1-fee)*sum(v['qty']for v in pos[c])>sum(v['paid']for v in pos[c])) for c,r in selected[i].items())
        block,shield,exit_etf=rule(i,arm) if rule else (False,False,False)
        day_begin=len(orders)
        def sell(c,v,px,why):
            nonlocal cash
            flow=v['qty']*px*(1-fee)
            orders.append(dict(**key,date=dates[t],code=c,reason=why,signal=dates[v['entry']-1],price=px,qty=v['qty'],flow=flow,receipt=v['receipt'],pnl=flow-v['paid']))
            cash+=flow;sold.add(c);pos[c].remove(v)
            if not pos[c]:
                del pos[c];added.discard(c)
        for c in list(pos):
            o=bars[c][t][0]
            assert min(bars[c][t][:5])>0
            for v in list(pos[c]):
                if o<=v['stop']:sell(c,v,o,'갭손절')
                elif bars[c][i][3]<av[c,i]:sell(c,v,o,'60일선')
                elif c==etf and not mirror[i]:sell(c,v,o,'역배열조건종료')
                elif c==etf and opportunity:sell(c,v,o,'개별주우선')
                elif c==etf and exit_etf:sell(c,v,o,'B2')
        cand=[]
        for c,route in selected[i].items():
            if block==True or block==route or (block=='증액' and c in pos):continue
            b=bars[c];p=b[i][3];reason=''
            if c in sold:reason='당일 매도'
            elif t not in b or min(b[t][:5])<=0 or b[t][8]:reason='거래 불가'
            elif c in pos:
                if reg[i]!='강한 상승' or c in added or route!='주도주':reason='보유·증액 불가'
                elif min(b[t][0],p)*(1-fee)*sum(v['qty']for v in pos[c])<=sum(v['paid']for v in pos[c]):reason='미수익'
            if not reason:
                if b[t][0]>1.03*p:reason='갭'
                elif b[t][0]<=av[c,i]:reason='60일선'
            if not reason:cand.append((c,route))
        alloc=cash/len(cand) if cand else 0
        for c,route in cand:
            o,_,_,_,_,_,_,f,_,name=bars[c][t]
            x=master[i,c]
            req=math.floor(alloc/(o/f*(1+fee)))
            n=req*fill//100
            if req:requests.append(dict(**key,date=dates[t],signal=dates[i],code=c,route=route,requested=req,filled=n))
            if not n:continue
            q=n/f;cost=o*q*(1+fee);cash-=cost
            reason=route
            if c in pos:
                reason='추가' if pos[c][0]['basis'] in ('주도주',normal)else '보충'
                added.add(c)
            orders.append(dict(**key,date=dates[t],code=c,reason=reason,signal=dates[i],price=o,qty=q,flow=-cost,receipt=x['receipt'],pnl=''))
            pos[c].append(dict(qty=q,paid=cost,basis=route,receipt=x['receipt'],entry=t,stop=o-2*atr[c,i]))
        status='대조군'
        if etf:
            c=etf;o=bars[c][t][0]
            if not mirror[i]:status='추세 미달'
            elif opportunity:status='개별주 우선'
            elif c in sold:status='당일 매도'
            elif c in pos:status='보유'
            elif shield:status='세부국면 보류'
            elif o>1.03*bars[c][i][3]:status='갭'
            elif o<=av[c,i]:status='60일선'
            else:
                assert not cand and reg[i]=='강한 하락'
                req=math.floor(cash/(o*(1+fee)));q=req*fill//100
                if req:requests.append(dict(**key,date=dates[t],signal=dates[i],code=c,route='인버스',requested=req,filled=q))
                if not q:status='체결내림' if req else '현금부족'
                else:
                    status='편입'
                    cost=o*q*(1+fee);cash-=cost
                    orders.append(dict(**key,date=dates[t],code=c,reason='인버스',signal=dates[i],price=o,qty=q,flow=-cost,receipt='',pnl=''))
                    pos[c].append(dict(qty=q,paid=cost,basis='인버스',receipt='',entry=t,stop=o-2*atr[c,i]))
        assert cash>=-.01
        for c in list(pos):
            for v in list(pos[c]):
                if bars[c][t][2]<=v['stop']:sell(c,v,v['stop'],'손절')
        value=sum(v['qty']*bars[c][t][3]for c in pos for v in pos[c])
        weight.append(100*value/(value+cash));path.append(cash+value*(1-fee))
        ev=sum(v['qty']*bars[etf][t][3]for v in pos.get(etf,[]))
        daily.append(dict(**key,date=dates[t],regime=reg[i],mirror=int(mirror[i]),opportunity=int(opportunity),status=status,
                          buy=int(any(x['flow']<0 for x in orders[day_begin:])),weight=weight[-1],inverse=100*ev/(value+cash),nav=path[-1]))
        if t==s+7:
            for c in list(pos):
                for v in list(pos[c]):sell(c,v,bars[c][t][3],'종료')
    assert abs(cash-path[-1])<.001
    if arm==base:
        prev=ref[dates[s],fill]
        assert prev['end']==dates[s+7] and all(abs(v-float(prev['day'+str(k+1)]))<.001 for k,v in enumerate(path))
    log=orders[offset:]
    assert abs(sum(x['flow']for x in log)+CAP-cash)<.001
    inv=sum(x['flow']for x in log if x['code']==etf)
    windows.append(dict(**key,first=daily[-8]['buy'],first_etf=int(daily[-8]['status']=='편입'),etf_buys=sum(x['reason']=='인버스'for x in log),
                        etf_weight=mean(x['inverse']for x in daily[-8:]),etf_pnl=100*inv/CAP,end=dates[s+7],phase=reg[s-1],dd=max(100*(1-v/max([CAP]+path[:k+1]))for k,v in enumerate(path)),weight=mean(weight),**{'idx'+str(k):100*(I[s+k-1]/I[s-1]-1)for k in (3,5,8)},**{'r'+str(k):100*(path[k-1]/CAP-1)for k in (3,5,8)},**{'day'+str(k+1):v for k,v in enumerate(path)}))

if __name__=='__main__':
    for fill in (100,95):
        for arm in arms:
            for s in starts:run(s,arm,fill)
    previous_orders=[r for r in pinned(prev/'orders.csv') if r['arm']==base]
    assert [{k:str(v)for k,v in r.items()} for r in orders if r['arm']==base]==previous_orders
    for r in orders:
        if r['flow']<0:
            i=dn[r['signal']];c=r['code']
            assert dn[r['date']]==i+1
            if c in funds.values():
                assert mirror[i] and c==funds[r['arm']]
            else:
                assert c in selected[i] and master[i,c]['receipt']==r['receipt']
    write('windows',windows);write('orders',orders);write('requests',requests);write('daily',daily)
    (OUT/'inputs.json').write_text(json.dumps(used,ensure_ascii=False,indent=2),encoding='utf8')
    print(len(previous_orders),len(orders),sum(mirror.values()),len(windows))

