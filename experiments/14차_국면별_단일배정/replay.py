"""Run from ai_training_backtest. Standard library only. No prior-year warmup."""
import csv,gzip,json,math,hashlib,datetime,statistics
from pathlib import Path
from collections import Counter,defaultdict
from statistics import mean,median
from itertools import groupby
from functools import lru_cache

R=Path('공용데이터')
OUT=Path('results/comparisons/14차_국면별_단일배정')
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
    picks[i]=r['일반상승허용'].split()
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
ref={x['start']:x for x in previous('windows') if x['arm']=='일반상승허용' and x['fill']=='100'}
assert len(ref)==674
def leader(i,c):
    r=pool[i][c]
    return r['leader']=='True' and '20' not in r['pull'].split('/') and reg[i] in ('강한 상승','일반 상승')
def route(i,c):return '주도주' if leader(i,c) else '20일'
log=[];days=[];orders=[]
def simulate(s,limit,share):
    cash=CAP;pos={};peak=CAP;dd=0;usedadd=set();prev=[];weight=[];buys=0;leadbuys=0
    key=dict(start=dates[s],gap=limit,sole=share)
    hot=100*(I[s+7]/I[s-1]-1)
    for t in range(s,s+8):
        i=t-1;sold=set()
        def sell(c,lot,px,why):
            nonlocal cash
            n,stop,entry,paid,first=lot
            pos[c].remove(lot)
            if not pos[c]:
                del pos[c];usedadd.discard(c)
            proceeds=n*px*(1-fee)
            cash+=proceeds;sold.add(c)
            orders.append(dict(**key,date=dates[t],code=c,name=bars[c][t][9],reason=why,qty=n,price=px,amount=proceeds,entry=dates[entry]))
        for c in list(pos):
            o=bars[c][t][0]
            for lot in list(pos[c]):
                if o<=lot[1]:sell(c,lot,o,'갭손절')
                elif bars[c][i][3]<av[c,i]:sell(c,lot,o,'60일선')
        eligible=[];why={};gap={}
        for c in picks[i]:
            if c in sold:why[c]='당일청산';continue
            if t not in bars[c] or min(bars[c][t][:5])<=0 or bars[c][t][8]:
                why[c]='거래불가';continue
            o=bars[c][t][0];y=bars[c][i][3]
            gap[c]=100*(o/y-1)
            if c in pos:
                if reg[i]!='강한 상승' or c in usedadd or not leader(i,c):
                    why[c]='보유·증액불가';continue
                if min(y,o)*(1-fee)*sum(v[0] for v in pos[c])<=sum(v[3]for v in pos[c]):
                    why[c]='보유·수익미확인';continue
            cut=limit if leader(i,c) and c not in pos else 3
            if cut!='off' and o>y*(1+cut/100):
                why[c]='갭';continue
            if o<=av[c,i]:why[c]='60일선';continue
            eligible.append(c)
        before=cash
        pct={'강한 상승':70,'일반 상승':50,'횡보':30,'조정':30,'강한 하락':100}[reg[i]] if share=='state' else share
        alloc=(cash*pct/100 if len(eligible)==1 else cash/len(eligible)) if eligible else 0
        spending=0
        for c in eligible:
            o,_,_,_,_,_,_,f,_,name=bars[c][t]
            n=math.floor(alloc/(o/f*(1+fee)))
            if n<1:why[c]='현금부족';continue
            qty=n/f;cost=qty*o*(1+fee);cash-=cost;buys+=1
            first=reason=route(i,c)
            if c in pos:
                first=pos[c][0][-1];usedadd.add(c)
                reason='추가' if first=='주도주' else '보충'
            if reason=='주도주':leadbuys+=1
            why[c]=reason;spending+=cost
            pos.setdefault(c,[]).append((qty,o-2*atr[c,i],t,cost,first))
            orders.append(dict(**key,date=dates[t],code=c,name=name,reason=reason,qty=qty,price=o,amount=-cost,entry=dates[t]))
        assert cash>=-.001 and spending<=before*(pct/100 if len(eligible)==1 else 1)+.001
        if share=='state' and len(eligible)==1:
            cc=eligible[0]
            days.append(dict(start=dates[s],signal=dates[i],date=dates[t],regime=reg[i],pct=pct,code=cc,name=bars[cc][t][9],cash=before,spent=spending,status=why[cc],hot=int(hot>=10)))
        if share=='state':
            for c in picks[i]:
                log.append(dict(**key,idx8=hot,date=dates[t],regime=reg[i],code=c,name=bars[c][t][9],path=route(i,c),open_gap=gap.get(c,''),status=why[c],eligible=len(eligible),available=before,allocation=alloc if c in eligible else 0))
        for c in list(pos):
            for lot in list(pos[c]):
                if bars[c][t][2]<=lot[1]:sell(c,lot,lot[1],'손절')
        val=sum(lot[0]*bars[c][t][3]for c in pos for lot in pos[c])
        weight.append(100*val/(cash+val))
        net=cash+val*(1-fee);peak=max(peak,net);dd=max(dd,100*(1-net/peak))
        prev.append(100*(net/CAP-1))
        if t==s+7:
            for c in list(pos):
                for lot in list(pos[c]):sell(c,lot,bars[c][t][3],'종료')
            assert abs(cash-net)<.001
    return dict(**key,end=dates[s+7],idx=hot,r8=prev[-1],dd=dd,w=mean(weight),buys=buys,new_lead=leadbuys,**{'day'+str(k+1):x for k,x in enumerate(prev)})

fixed=Path('results/comparisons/14차_주도주갭_단일배정')
summary=[];diff=[]
prev=defaultdict(list)
for x in readcsv(fixed/'windows.csv'):
    if x['gap']=='off' and int(x['sole'])in (30,50,70):prev[int(x['sole'])].append(x)
# Validate three reference arms before reusing their original daily P&Ls.
for share in [30,50,70]:
    assert len(prev[share])==674
    for a,r in zip(starts,prev[share]):
        v=simulate(a,'off',share)
        assert all(str(v[k])==r[k] for k in v)
orders.clear()
state=[simulate(a,'off','state')for a in starts]
for period in ('전체','급등','2024','2025','2026'):
    for share in ['state',30,50,70]:
        rows=state if share=='state'else prev[share]
        group=[x for x in rows if period=='전체' or x['start'].startswith(period)or(period=='급등' and float(x['idx'])>=10)]
        for x in group:
            a=[0]+[float(x['day'+str(k)])for k in range(1,9)]
            assert abs(max(100*(1-(100+v)/(100+max(a[:j+1]))) for j,v in enumerate(a))-float(x['dd']))<1e-7
        v=dict(period=period,share=share,n=len(group),avg=mean(float(x['r8']) for x in group),idx=mean(float(x['idx'])for x in group),worst=max(float(x['dd'])for x in group),worst_start=max(group,key=lambda x:float(x['dd']))['start'],lag=sum(float(x['r8'])<float(x['idx'])for x in group))
        if share=='state':base=v
        v.update(state_minus_fixed=base['avg']-v['avg'],state_dd_minus_fixed=base['worst']-v['worst'])
        summary.append(v)
        if period in ('전체','급등'):print(period,share,*(round(v[k],4) for k in ('avg','idx','worst','state_minus_fixed','state_dd_minus_fixed','lag')))
for label in ('강한 상승','일반 상승','횡보','조정','강한 하락'):
    g=[x for x in days if x['regime']==label]
    print(label,len(g),sum(x['spent']>0 for x in g),len({(x['date'],x['code'])for x in g if x['spent']>0}),sum(x['hot'] and x['spent']>0 for x in g))
write('summary',summary);write('windows',state);write('orders',orders);write('sole',days)
(OUT/'inputs.json').write_text(json.dumps(dict(files=used,script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),reference=hashlib.sha256((fixed/'windows.csv').read_bytes()).hexdigest()),ensure_ascii=False,indent=2),encoding='utf8')

