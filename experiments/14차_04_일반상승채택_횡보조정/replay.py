"""Run from ai_training_backtest. Standard library only. 2022-26 input only."""
import csv,gzip,json,math,hashlib,datetime,statistics
from pathlib import Path
from collections import Counter,defaultdict
from statistics import mean,median
from itertools import groupby
from functools import lru_cache

R=Path('공용데이터')
OUT=Path('results/comparisons/14차_04_일반상승채택_횡보조정')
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
prev=Path('results/comparisons/14차_04_국면별_독립진입')
ref={(x['start'],int(x['fill'])):x for x in pinned(prev/'windows.csv') if x['arm']=='일반상승주도주'}
assert len(ref)==1348
base='현행';normal='일반상승주도주';side='횡보지지반등';bounce='조정반등선도주'
phase={k:'횡보' for k in [side,'횡보A20','횡보B1','횡보A20차트','횡보R20차트','횡보급락반등']}
phase.update({k:'조정' for k in [bounce,'조정기간20','조정회복속도','조정기울기양수','조정R20차트','조정A20차트']})
early={bounce,'조정기간20','조정회복속도','조정기울기양수','횡보급락반등'}
arms=[base,*phase]
selected=defaultdict(dict)
flow=defaultdict(dict)
for c in sorted({c for (i,c) in master if reg[i]=='횡보'}):
    for path in sorted((R/'수급').glob(c+'_*.json')):
        for row in json.loads(src(path.relative_to(R).as_posix()).read_text(encoding='utf-8-sig')):
            when=row['bizdate']
            n=row.get('foreignerPureBuyQuant')
            if n is None or when not in dn:continue
            assert row['itemCode']==c and flow[c].get(when,n)==n
            flow[c][when]=n
# Same drawdown state as 116, seeded with market prices only.
episode={};trough={};event='';low=None;armed=True
for i in range(139,N):
    dd=1-I[i]/max(I[i-59:i+1])
    if dd<.05:armed=True
    if armed and dd>=.10:
        event=dates[i];low=i;armed=False
    if reg[i].endswith('상승'):event='';low=None
    if event and I[i]<I[low]:low=i
    episode[i]=event;trough[i]=low
def ret(c,i,n):return bars[c][i][3]/bars[c][i-n][3]-I[i]/I[i-n]
def liquid(c,i):return median(bars[c][j][5] for j in range(i-20,i))
def leader_rank(i,names):
    u=[c for c in names if int(pool[i][c]['n'])>=672 and all(k in bars[c] and min(bars[c][k][:5])>0 for k in range(i-60,i+1))]
    scores=Counter()
    for n in (20,60):
        a=sorted(ret(c,i,n)for c in u)
        for c in u:
            v=ret(c,i,n)
            scores[c]+=(a.index(v)+(a.count(v)+1)/2)/len(u)/2
    return {c:j/len(u)for j,c in enumerate(sorted(u,key=lambda c:(-scores[c],-liquid(c,i),c)),1)}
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

legacy={(dn[r['signal']],r['code']):r for r in pinned(prev/'signal_review.csv')}
inst={}
for x in pinned(R/'횡보수급/직전5일.csv'):
    c=x['code'];d=x['date']
    if d in flow[c]:
        assert int(x['foreign'])==flow[c][d]
        inst[c,d]=int(x['institution'])
states={x['signal']:x['시장 심리']for x in pinned(Path('results/diagnostics/14차_세부국면_674/windows.csv'))}
for x in pinned(R/'세부국면/시장관측.csv'):states.setdefault(x['Date'].replace('-',''),x['심리'])
@lru_cache(None)
def avg(c,i,n):return mean(bars[c][j][3]for j in range(i+1-n,i+1))
def ratio(c,i):
    b=bars[c]
    return min(b[i][4]/median(b[j][4] for j in range(i-20,i)),b[i][5]/liquid(c,i))
def gap(c,i):return (bars[c][i][3]-avg(c,i,20))/atr[c,i]
def touch(c,i):
    b=bars[c];o,h,l,p=b[i][:4]
    return any(b[j][2]<=avg(c,j,20)<=b[j][1]for j in range(i-5,i))and p>max(o,b[i-1][3])
def cond(c,i):
    b=bars[c];p=b[i][3]
    return 0<gap(c,i)<=1.5 and avg(c,i,60)>avg(c,i-10,60) and ratio(c,i)>=.9
def deep(c,i):
    b=bars[c]
    if any(j not in b or min(b[j][:5])<=0 for j in range(i-223,i+1)):return False
    return avg(c,i,20)>avg(c,i,60)>avg(c,i,120) and b[i][3]>avg(c,i,224) and all(b[j][3]>=avg(c,j,120)for j in range(i-5,i))
def r20(c,i):
    b=bars[c]
    def stay(j):
        return cond(c,j) and gap(c,j)<=.75 and b[j][3]>avg(c,j,60)
    def raw(j):
        return b[j-2][3]<avg(c,j-2,20) and b[j-1][3]>max(avg(c,j-1,20),avg(c,j-1,60))and stay(j)
    return stay(i)and ((gap(c,i)>=.25 and raw(i))or(gap(c,i-1)<.25 and raw(i-1) and (i-1,c)in master))
def b1(c,i):
    if not all(j in bars[c] for j in range(i-180,i+1)):return False
    cross=next((j for j in range(i,i-60,-1) if avg(c,j-1,20)<=avg(c,j-1,60)and avg(c,j,20)>avg(c,j,60)),None)
    if cross is None:return False
    def ordered(j):return avg(c,j,20)>avg(c,j,60)>avg(c,j,120)
    start=next((j for j in range(cross,i+1) if ordered(j)),None)
    if start is None or i-start>=5 or not all(ordered(j)for j in range(start,i+1)):return False
    def bc(j):return avg(c,j,60)>=avg(c,j-10,60) and 0<gap(c,j)<=1.5 and ratio(c,j)>=1.2
    return next((j for j in range(start,i+1)if bc(j)),None)==i and ratio(c,i)>=1.5 and bars[c][i][3]/bars[c][i-20][3]<=1.1
def monthly(i):
    hist={}
    for j in range(i):
        if dates[j][:6]!=dates[i][:6]:hist[dates[j][:6]]=I[j]
    m=list(hist.values())[-10:]
    return len(m)==10 and m[-1]>mean(m)
def xyz(c,i,kind,j):
    if int(pool[i][c]['n'])<673:return '673일 미달'
    if states[dates[i]]!='정상' or I[i]/I[i-1]<=.97:return '시장 경보·미확인'
    if not monthly(i) or I[i]<=ma(I,i,60) or any(ma(I,i,k)<=ma(I,i-5,k)for k in [20,60]):return '지수 추세'
    b=bars[c]
    if atr[c,i]>=.05*b[i][3]:return '변동성'
    ds=dates[i-5:i]
    if not all(d in flow[c]for d in ds):return '외국인 미확인'
    fr=[flow[c][d] for d in ds]
    if sum(fr)<=0:return '외국인 순매수 미달'
    it=[inst[c,d]for d in ds if (c,d) in inst]
    flat=(I[i]-ma(I,i,120))*(ma(I,i,120)-ma(I,i-20,120))<=0
    def turn(a):return sum(a[:3])<=0<sum(a[3:])
    if flat and not turn(fr):
        if len(it)<5:return '기관 미확인'
        if not turn(it):return '전환 미달'
    if kind=='횡보A20' and gap(c,j)>1:
        if len(it)<5:return '기관 미확인'
        if sum(it)<=0:return '기관 순매수 미달'
    return ''
def choose(a,c,i,ranks):
    b=bars[c];p=b[i][3];r=pool[i][c]
    if r['trend']!='True':return '공통 추세'
    if a==side:
        row=legacy[i,c]
        return '' if row['signal_ok']=='1' else row['reason']
    if a in early:
        k=trough[i]
        if not episode[i] or not 1<=i-k<=20 or I[i]/I[k]<1.03-1e-12 or I[i]<=ma(I,i,5):return '급락·회복'
        if c not in ranks or ranks[c]>.2 or min(ret(c,i,20),ret(c,i,60))<=0:return '이력·상대강도'
        if p<=max(b[i-1][1],avg(c,i,10)):return '전고·10일선'
        u=dn[episode[i]];h=max(range(u-59,u+1),key=lambda j:(I[j],j))
        if a=='조정기간20' and k-h>20:return '하락 기간 초과'
        if a=='조정회복속도' and (I[i]-I[k])*(k-h)<(I[h]-I[k])*(i-k):return '회복 속도 미달'
        if a=='조정기울기양수' and ma(I,i,60)<=ma(I,i-5,60):return '하락전환'
        return ''
    if 'R20' in a:return '' if r20(c,i) else '재돌파·지지 미달'
    if a=='횡보B1':return xyz(c,i,a,i) if b1(c,i)else '초기 정배열 미달'
    if not cond(c,i):return '이격·기울기·거래 미달'
    def valid(t):
        return touch(c,t)and (a!='횡보A20' or deep(c,t))
    if gap(c,i)>=.5 and valid(i):j=i
    elif (i-1,c)in master and cond(c,i-1) and gap(c,i-1)<.5 and valid(i-1) and pool[i-1][c]['trend']=='True':j=i-1
    else:return '접촉·반등·재확인 미달'
    if a=='횡보A20':
        if not deep(c,i):return '추세 재확인 미달'
        return xyz(c,i,a,j)
    return ''
diagnostics=[]
for i in range(start,N-1):
    group=[c for c in pool[i] if (i,c) in master]
    ranks=leader_rank(i,group)
    orig={c:existing(i,c) for c in group if existing(i,c)}
    for c in group:
        if reg[i]=='일반 상승' and pool[i][c]['leader']=='True' and c not in orig:orig[c]=normal
    control=review(i,orig)
    selected[base,i]=control
    for a,ph in phase.items():
        if reg[i]!=ph:
            selected[a,i]=control;continue
        new=orig.copy()
        for c in group:
            r=pool[i][c]
            why=choose(a,c,i,ranks)
            if not why and c not in new:new[c]=a
            why=why or ('기존 중복' if c in orig else '65점 미달' if float(r['total'])<65 else '추가 통과')
            diagnostics.append(dict(arm=a,signal=dates[i],code=c,name=r['name'],score=r['total'],reason=why,episode=episode[i],rank=ranks.get(c,'')))
        selected[a,i]=review(i,new)
        assert all(selected[a,i].get(c)==v for c,v in control.items())
write('signal_review',diagnostics)
orders=[];windows=[];blocks=[];requests=[]
def run(s,arm,fill):
    key=dict(start=dates[s],arm=arm,fill=fill)
    cash=CAP;pos=defaultdict(list);added=set();path=[];weight=[];events=set()
    for t in range(s,s+8):
        i=t-1;sold=set()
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
        cand=[]
        for c,route in selected[arm,i].items():
            new=route in phase
            b=bars[c];p=b[i][3];reason=''
            if c in sold:reason='당일 매도'
            elif t not in b or min(b[t][:5])<=0 or b[t][8]:reason='거래 불가'
            elif route in early and (episode[i],c) in events:reason='같은 급락 기체결'
            elif c in pos:
                if reg[i]!='강한 상승' or c in added or route!='주도주' or pos[c][0]['basis'] in phase:reason='보유·증액 불가'
                elif min(b[t][0],p)*(1-fee)*sum(v['qty']for v in pos[c])<=sum(v['paid']for v in pos[c]):reason='미수익'
            if not reason:
                if b[t][0]>1.03*p:reason='갭'
                elif b[t][0]<=av[c,i]:reason='60일선'
            if not reason:cand.append((c,route))
            elif new:blocks.append(dict(**key,date=dates[t],signal=dates[i],code=c,status=reason))
        alloc=cash/len(cand) if cand else 0
        for c,route in cand:
            o,_,_,_,_,_,_,f,_,name=bars[c][t]
            x=master[i,c]
            req=math.floor(alloc/(o/f*(1+fee)))
            n=req*fill//100
            if req:requests.append(dict(**key,date=dates[t],signal=dates[i],code=c,route=route,requested=req,filled=n))
            if route in phase:blocks.append(dict(**key,date=dates[t],signal=dates[i],code=c,status='체결' if n else '체결내림' if req else '현금부족'))
            if not n:continue
            if route in early:events.add((episode[i],c))
            q=n/f;cost=o*q*(1+fee);cash-=cost
            reason=route
            if c in pos:
                reason='추가' if pos[c][0]['basis'] in ('주도주',normal)else '보충'
                added.add(c)
            orders.append(dict(**key,date=dates[t],code=c,reason=reason,signal=dates[i],price=o,qty=q,flow=-cost,receipt=x['receipt'],pnl=''))
            pos[c].append(dict(qty=q,paid=cost,basis=route,receipt=x['receipt'],entry=t,stop=o-2*atr[c,i]))
        assert cash>=-.01
        for c in list(pos):
            for v in list(pos[c]):
                if bars[c][t][2]<=v['stop']:sell(c,v,v['stop'],'손절')
        value=sum(v['qty']*bars[c][t][3]for c in pos for v in pos[c])
        weight.append(100*value/(value+cash));path.append(cash+value*(1-fee))
        if t==s+7:
            for c in list(pos):
                for v in list(pos[c]):sell(c,v,bars[c][t][3],'종료')
    assert abs(cash-path[-1])<.001
    if arm==base:
        prev=ref[dates[s],fill]
        assert prev['end']==dates[s+7] and all(abs(v-float(prev['day'+str(k+1)]))<.001 for k,v in enumerate(path))
    windows.append(dict(**key,end=dates[s+7],phase=reg[s-1],dd=max(100*(1-v/max([CAP]+path[:k+1]))for k,v in enumerate(path)),weight=mean(weight),**{'idx'+str(k):100*(I[s+k-1]/I[s-1]-1)for k in (3,5,8)},**{'r'+str(k):100*(path[k-1]/CAP-1)for k in (3,5,8)},**{'day'+str(k+1):v for k,v in enumerate(path)}))
for fill in (100,95):
    for arm in arms:
        for s in starts:run(s,arm,fill)
write('windows',windows);write('orders',orders);write('requests',requests);write('fills',blocks)
allowed={(x['signal'],x['code']):x for x in pinned(prior/'candidates.csv') if x['explicit']=='1' and float(x['score'])>=65}
extra={(x['signal'],x['code'],x['arm'])for x in readcsv(OUT/'signal_review.csv')if x['reason']=='추가 통과'}
qty=Counter();ledger=Counter();buys=Counter()
for file in ('requests','orders'):
    for x in readcsv(OUT/(file+'.csv')):
        key=x['start'],x['arm'],int(x['fill'])
        k=key+(x['date'],x['code'])
        if file=='orders':
            ledger[key]+=float(x['flow'])
            if float(x['flow'])>=0:continue
            qty[k]-=round(float(x['qty'])*bars[x['code']][dn[x['date']]][7])
            buys[key]+=1
        else:qty[k]+=int(x['filled'])
        a=allowed[x['signal'],x['code']]
        assert dn[x['date']]==dn[x['signal']]+1 and x.get('receipt',a['receipt'])==a['receipt']
        if a['final']!='1' and x['code'] not in selected[base,dn[x['signal']]]:
            assert (x['signal'],x['code'],x['arm']) in extra and a['phase']==phase[x['arm']]
            assert x.get('route',x.get('reason'))==x['arm']
assert not any(qty.values())
for x in windows:
    k=x['start'],x['arm'],x['fill']
    assert abs(x['r8']*1e6-ledger[k])<.001
    
summary=[];detail=[];indirect=[]
for f in (100,95):
    compare={x['start']:x for x in windows if x['fill']==f and x['arm']==base}
    for a in arms:
        armw=[x for x in windows if x['arm']==a and x['fill']==f]
        assert len(armw)==674
        new=[x for x in blocks if x['arm']==a and x['fill']==f and x['status']=='체결']
        filled={x['start']for x in new}
        if a!=base:
            print(f,a,Counter(x['status'] for x in blocks if x['arm']==a and x['fill']==f),len(set((x['date'],x['code'])for x in new)))
        for x in armw:
            if x['start'] not in filled and any(abs(x['day'+str(d)]-compare[x['start']]['day'+str(d)])>.001 for d in range(1,9)):
                affected=[v for v in blocks if v['arm']==a and v['fill']==f and v['start']==x['start']and v['status'] in ('현금부족','체결내림')]
                assert affected
                indirect.append(dict(arm=a,fill=f,start=x['start'],date=affected[0]['date'],code=affected[0]['code'],delta=x['r8']-compare[x['start']]['r8']))
        for part in ['전체','2024','2025','2026','첫날국면','신규체결']:
            if a==base and part in ('첫날국면','신규체결'):continue
            g=[x for x in armw if part=='전체' or x['start'].startswith(part)or(part=='첫날국면'and x['phase']==phase[a])or(part=='신규체결'and x['start']in filled)]
            if not g:continue
            z=dict(fill=f,arm=a,part=part,n=len(g))
            for d in (3,5,8):
                r='r'+str(d);ix='idx'+str(d)
                z[r]=mean(x[r] for x in g);z[ix]=mean(x[ix] for x in g)
                z['vs_index'+str(d)]=z[r]-z[ix]
                z['vs_base'+str(d)]=z[r]-mean(compare[x['start']][r] for x in g)
            z.update(avgdd=mean(x['dd']for x in g),worst=max(x['dd']for x in g),idle=sum(not buys[x['start'],a,f]for x in g))
            summary.append(z)
            if part=='전체':print(f,a,*(round(v,4)for k,v in z.items()if k.startswith(('r','vs_base','idx'))))
        for d,c in sorted({(x['date'],x['code'])for x in new}):
            z=[x['start']for x in new if x['date']==d and x['code']==c]
            detail.append(dict(fill=f,arm=a,date=d,code=c,name=bars[c][dn[d]][9],windows=len(z),first=min(z),last=max(z)))
if indirect:write('indirect',indirect)
write('summary',summary);write('new_fills',detail)
(OUT/'audit.json').write_text(json.dumps(dict(inputs=used,script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),matched_daily_values=len(ref)*8,windows=len(windows),orders=len(requests),purchases=sum(buys.values()),outside=0,eligible=len(master),symbols=len({c for i,c in master})),ensure_ascii=False,indent=2),encoding='utf8')

