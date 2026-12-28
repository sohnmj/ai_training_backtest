"""Run from ai_training_backtest. Standard library only. No prior-year warmup."""
import csv,gzip,json,math,hashlib,datetime,statistics
from pathlib import Path
from collections import Counter,defaultdict
from statistics import mean,median
from itertools import groupby
from functools import lru_cache

R=Path('공용데이터')
OUT=Path('results/comparisons/14차_11_상대강도_ETF')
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

long='122630';short='252670';funds=(long,short)
for row in readcsv(R/'ETF/자료목록.csv'):
    code=row['파일'][:6]
    if code not in funds:continue
    path=R/'ETF'/row['파일']
    assert hashlib.sha256(path.read_bytes()).hexdigest()==row['SHA256']
    used[str(path)]=row['SHA256']
    for i,r in enumerate(readcsv(path)):
        assert dates[i]==r['date'].replace('-','')
        o,h,l,c,v=[int(r[key])for key in 'ohlcv']
        assert 0<l<=min(o,c)<=max(o,c)<=h and v>0
        bars[code][i]=(o,h,l,c,v,0,0,1,False,code)
    assert len(bars[code])==N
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
def trend(i):
    if reg[i]=='강한 상승':return long
    x,y,z=[ma(I,i,k) for k in (20,60,120)]
    if I[i]<x<y<z and x<ma(I,i-5,20) and y<ma(I,i-5,60) and z<ma(I,i-20,120) and I[i]<1.05*min(I[i-59:i+1]):return short
    return ''
direction={i:trend(i)for i in pool}
def percentile(u):
    sort=sorted(u,key=u.get);r={};k=0
    for v,g in groupby(sort,key=u.get):
        group=list(g)
        for c in group:r[c]=(k+(len(group)-1)/2)/(len(sort)-1)
        k+=len(group)
    return r
strength={};scores=[]
for i,u in pool.items():
    rs=[]
    for n in (20,60):
        rel={c:bars[c][i][3]/bars[c][i-n][3]-I[i]/I[i-n] for c in u}
        rs.append(percentile(rel))
    for c in u:
        strength[i,c]=(rs[0][c]+rs[1][c])/2
        scores.append(dict(date=dates[i],regime=reg[i],code=c,name=u[c]['name'],p20=rs[0][c],p60=rs[1][c],rs=strength[i,c]))
write('scores',scores)
CAP=100_000_000;fee=.0015
modes=['equal','rank','equal_L','rank_L','equal_LI','rank_LI']
states=['강한 상승','일반 상승','횡보','조정','강한 하락']
modes+=['only_'+r for r in states]+['equal_held','rank_held']
events=[];decisions=[]
def run(mode,fill,s,diagnostic=''):
    pos={};usedadd=set();weights=[];peak=CAP;cash=CAP;dd=0;exp=[];buys=0
    block=Counter()
    flag=mode.startswith('only_')
    allowed=funds if mode.endswith('_LI') or flag else (long,) if mode.endswith(('_L','_held')) else ()
    row=dict(start=dates[s],end=dates[s+7],fill=fill,mode=mode,market=reg[s-1])
    for t in range(s,s+8):
        i=t-1
        sold=set()
        def event(c,reason,amount,n,px,entry,pnl=''):
            events.append(dict(start=dates[s],fill=fill,mode=mode,signal=dates[i],regime=reg[i],date=dates[t],code=c,name=bars[c][t][9],reason=reason,amount=amount,qty=n,price=px,entry=dates[entry],pnl=pnl))
        def sell(c,lot,px,why):
            nonlocal cash
            n,stop,entry,paid,first=lot
            pos[c].remove(lot)
            if not pos[c]:del pos[c];usedadd.discard(c)
            received=n*px*(1-fee)
            cash+=received;sold.add(c)
            event(c,why,received,n,px,entry,received-paid)
        for c in list(pos):
            o=bars[c][t][0]
            for lot in list(pos[c]):
                if o<=lot[1] and not (diagnostic=='hold_stop' and c not in funds):sell(c,lot,o,'갭손절')
                elif bars[c][i][3]<av[c,i]:sell(c,lot,o,'60일선')
                elif c in funds and direction[i]!=c:sell(c,lot,o,'추세종료')
        def route(c):
            return '20일' if '20' in pool[i][c]['pull'].split('/') else '주도주'
        eligible=[];opportunity=False
        selected=picks[i]
        if diagnostic=='no_pull':
            selected=[c for c in selected if route(c)!='20일']
        if diagnostic=='rank_cut':
            selected=[c for c in selected if strength[i,c]>=.70]
        if diagnostic=='leader_score':
            selected=selected+[c for c,r in pool[i].items() if c not in selected and r['leader']=='True' and route(c)=='주도주' and reg[i] in ('강한 상승','일반 상승') and float(r['total'])<65]
            assert len(selected)<=20
        if diagnostic=='one_skip' and len(selected)==1:selected=[]
        for c in selected:
            if c in sold:continue
            b=bars[c]
            if t not in b or min(b[t][:5])<=0 or b[t][8]:
                opportunity=True;continue
            o=b[t][0]
            if c in pos:
                if reg[i]!='강한 상승' or c in usedadd or route(c)!='주도주':continue
                if min(b[i][3],o)*(1-fee)*sum(v[0] for v in pos[c])<=sum(v[3]for v in pos[c]):continue
            opportunity=True
            if o>b[i][3]*1.03 or o<=av[c,i]:continue
            eligible.append(c)
        for c in funds:
            if c in pos and (eligible or (c==short and opportunity)):
                sell(c,pos[c][0],bars[c][t][0],'개별주우선')
        weighted=mode.startswith('rank') or mode=='only_'+reg[i]
        factors={c:1+strength[i,c] if weighted else 1.0 for c in eligible}
        total=sum(factors.values())
        def buy(c,allocated):
            nonlocal cash,buys
            b=bars[c][t];o=b[0];f=b[7]
            requested=math.floor(allocated/(o/f*(1+fee)))
            n=requested*fill//100
            if n:
                qty=n/f;paid=qty*o*(1+fee)
                first=reason='ETF' if c in funds else route(c)
                if c in pos:
                    assert c not in funds
                    first=pos[c][0][-1];usedadd.add(c)
                    reason='추가' if first=='주도주' else '보충'
                cash-=paid;buys+=1
                pos.setdefault(c,[]).append((qty,o-2*atr[c,i],t,paid,first))
                event(c,reason,-paid,qty,o,t)
            return requested/f*o*(1+fee)
        prior_stock=any(k not in funds for k in pos)
        avail=cash;reserved=0
        for c in eligible:
            alloc=avail*(factors[c]/total) if weighted else avail/len(eligible)
            cost=buy(c,alloc);reserved+=cost
            if len(eligible)>1 and not flag:
                decisions.append(dict(start=dates[s],mode=mode,fill=fill,date=dates[t],regime=reg[i],code=c,rs=strength[i,c],orders=len(eligible),cash=avail,allocation=alloc,reserved=cost))
        left=max(0,avail-reserved)
        assert left<=cash+.0001 and reserved<=avail+.0001
        c=direction[i]
        if c in allowed and not any(k in pos or k in sold for k in funds):
            if mode.endswith('_held') and not (prior_stock or reserved>0):block['no_stock']+=1
            elif c==short and opportunity:block['inverse_stock']+=1
            elif bars[c][t][0]>bars[c][i][3]*1.03:block['etf_gap']+=1
            elif bars[c][t][0]<=av[c,i]:block['etf_ma']+=1
            elif left<bars[c][t][0]*(1+fee):block['no_cash']+=1
            else:buy(c,left)
        assert cash>=-.001
        for c in list(pos):
            for lot in list(pos[c]):
                if bars[c][t][2]<=lot[1] and not (diagnostic=='hold_stop' and c not in funds):sell(c,lot,lot[1],'장중손절')
        market={c:sum(v[0]for v in lots)*bars[c][t][3]for c,lots in pos.items()}
        value=sum(market.values());net=cash+value*(1-fee)
        equity=cash+value
        exp.append(100*sum(market.get(k,0) for k in funds)/equity)
        weights.append(100*value/equity)
        peak=max(peak,net);dd=max(dd,100*(1-net/peak))
        j=t-s+1
        if j in (3,5,8):row['r'+str(j)]=(net/CAP-1)*100
        if j==8:
            for c in list(pos):
                for lot in list(pos[c]):sell(c,lot,bars[c][t][3],'종료')
            assert abs(cash-net)<.01
    return dict(**row,mdd=dd,weight=mean(weights),etf_w=mean(exp),buys=buys,**{k:block[k] for k in ['no_cash','inverse_stock','etf_gap','etf_ma','no_stock']})

orig={(int(x['fill']),x['start']):x for x in previous('windows') if x['arm']=='일반상승허용'}
assert len(orig)==1348
legacy={r['start']for r in readcsv(Path('results/diagnostics/14차_B_급등29_진단/windows.csv'))}
assert len(legacy)==319
rows=[];summary=[]
for f in (95,100):
    groups={}
    for m in modes:
        y=[run(m,f,s)for s in starts];groups[m]=y;rows.extend(y)
        if m=='equal':
            for r in y:
                for k in ('r3','r5','r8','weight','mdd','buys'):
                    assert abs(float(orig[f,r['start']][k])-r[k])<1e-7,(k,r,orig[f,r['start']])
    for period in ('전체','319','2024','2025','2026',*states):
        for m,rr in groups.items():
            chosen=[j for j,r in enumerate(rr)if period=='전체' or r['start'].startswith(period) or (period=='319' and r['start'] in legacy) or r['market']==period]
            g=[rr[j] for j in chosen]
            compare='equal_LI' if m.startswith('only_') else m.replace('rank','equal')
            changes=[rr[j]['r8']-groups[compare][j]['r8'] for j in chosen]
            z=dict(period=period,fill=f,mode=m,n=len(g))
            for h in [3,5,8]:
                z['r'+str(h)]=mean(r['r'+str(h)] for r in g)
                z['kospi'+str(h)]=mean((I[dn[r['start']]+h-1]/I[dn[r['start']]-1]-1)*100 for r in g)
            z.update(median=median(r['r8'] for r in g),worst=max(r['mdd']for r in g),delta=mean(changes),win=sum(v>1e-7 for v in changes),loss=sum(v< -1e-7 for v in changes),hit5=sum(r['r8']>=5 for r in g),hit10=sum(r['r8']>=10 for r in g),no_buy=sum(r['buys']==0 for r in g),stock=mean(r['weight']-r['etf_w'] for r in g),etf=mean(r['etf_w'] for r in g))
            summary.append(z)
            if period=='전체':print(f,m,*(round(z[k],4) for k in ['r3','r5','r8','worst','delta','win','loss','etf']))
write('windows',rows);write('orders',events);write('allocation',decisions);write('summary',summary)
(OUT/'inputs.json').write_text(json.dumps(dict(files=used,script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()),indent=2,ensure_ascii=False),encoding='utf-8')

