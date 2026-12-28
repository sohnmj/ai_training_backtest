"""Run from ai_training_backtest. Standard library only. No prior-year warmup."""
import csv,gzip,json,math,hashlib,datetime,statistics
from pathlib import Path
from collections import Counter,defaultdict
from statistics import mean,median
from itertools import groupby
from functools import lru_cache

R=Path('공용데이터')
OUT=Path('results/comparisons/14차_02한정_116')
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
ref={x['start']:x for x in previous('windows') if x['arm']=='일반상승허용' and x['fill']=='100'}
assert len(ref)==674
import sys
sys.dont_write_bytecode=True
prog=Path(sys.argv[1]);sys.path.insert(0,str(prog/'종목자료'))
import 장세116 as M, 신호116 as L, 계획116 as P, F00모의 as F
common=prog/'백테스트/공용데이터/분류'
def pin(p):
    used[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
    return p
for k in [M,L,P,F]:pin(Path(k.__file__))
def data(p):return list(readcsv(pin(p)))
caps={(r['Date'].replace('-',''),r['sector']):r for r in data(next(common.glob('업종한도/9db26*/산업별한도.csv'))) if r['Date']>='2022'}
sector={(r['date'][:4],r['code']):r['wics'] for r in read('03확장/분류')}
fins=defaultdict(dict)
for r in chain(read('재무/분기공시_2022-2023'),read('03확장/2023결산'),read('재무/분기공시')):
    fins[r['Code']][int(r['period'])]=r
checks={r['receipt']:r for r in combined('감사')}
obs=data(Path('공용데이터/세부국면/시장관측.csv'))
diagnostic={r['signal']:r for r in data(Path('results/diagnostics/14차_세부국면_674/windows.csv'))}
rs={(dn[r['date']],r['code']):float(r['rs']) for r in data(Path('results/comparisons/14차_11_상대강도_ETF/scores.csv'))}
def check(i,c):
    r=pool[i][c];d=dates[i]
    assert r['receipt'][:8]<d and float(r['total'])>=60 and r['industry'] and r['interest']
    assert r['regime']==reg[i] and not bars[c][i][8] and median(bars[c][u][5]for u in range(i-20,i))>=1e10
    f=fins[c];k=max(j for j,x in f.items() if x['public'][:10].replace('-','')<d)
    assert f[k]['receipt']==r['receipt']
    annual=k if k%10==4 else k//10*10-6
    a=checks[f[annual]['receipt']]
    assert a['date']<d and a['code']==c
    clean=all(a[w] in ('해당사항없음','미해당','없음') for w in ('uncertainty','c_uncertainty'))
    def profit(t):
        if f[t]['public'][:10].replace('-','')>=d or f[t]['scope']!=f[k]['scope']:raise ValueError
        return float(f[t]['op'])
    def q(t):return profit(t)-(profit(t-1) if t%10!=1 else 0)
    prev=k-1 if k%10!=1 else k-7
    try:
        a1=q(prev)-q(prev-10);b1=q(k)-q(k-10)
        phase=('성장' if a1>0 else '회복') if b1>0 else ('둔화' if a1>0 else '침체')
        if not a1 or not b1:phase='미확인'
    except (KeyError,ValueError):phase='미확인'
    return clean,phase,a['receipt']
env={};ep={}
for i in range(139,N):
    e=M._trend(I[i-139:i+1]);ep=M._episode(ep,dates[i],e)
    e.update(ep,심리=obs[i]['심리'],패닉=obs[i]['심리']=='패닉')
    e['조기']=M._early(e);env[i]=e
    assert e['국면'].split('·')[0]==reg[i]
    if dates[i] in diagnostic and diagnostic[dates[i]]['시장 심리']=='미확인':e['심리']='미확인'
@lru_cache(None)
def price(c,i,k):return mean(bars[c][j][3]for j in range(i-k+1,i+1))
def route(i,c):return '눌림' if '20' in pool[i][c]['pull'].split('/')else '주도주'
def shock(c,i):
    for j in range(i-19,i+1):
        o,h,l,v=bars[c][j][:4];p=bars[c][j-1][3]
        diff=v/p-1;gap=o/p-1;spread=(h-l)/p
        if abs(diff)>.305 or abs(gap)>.305 or spread>.62:return True
        if j>=i-2 and (abs(diff)>=.08 or abs(gap)>=.06 or spread>=.12 or abs(diff)>=.05 and abs(diff-I[j]/I[j-1]+1)>=.06):return True
        if abs((v/bars[c][j][7])/(p/bars[c][j-1][7])-v/p)>.05:return True
    return False
passed={};candidates=[];audit=[];info={};plans={};whitelist=defaultdict(list)
for i in range(start,N-1):
    e=env[i];d=dates[i];ranks=[]
    for c,r in pool[i].items():
        if float(r['total'])<60:continue
        ok,cy,a=check(i,c)
        permitted='20' in r['pull'].split('/') or (reg[i]=='강한 상승' and r['leader']=='True')
        eligible=ok and permitted and c in picks[i]
        if ok and int(r['n'])>=672:
            ranks.append(dict(code=c,med=median(bars[c][j][5]for j in range(i-20,i)),**{'r'+str(k):bars[c][i][3]/bars[c][i-k][3]-I[i]/I[i-k] for k in (20,60)}))
        if eligible:
            assert float(r['total'])>=65
            passed[i,c]=r
        candidates.append(dict(signal=d,code=c,name=r['name'],receipt=r['receipt'],audit=a,explicit=int(ok),score=r['total'],allowed=int(permitted),final=int(eligible),phase=reg[i],cycle=cy))
        info[i,c]=cy
    for k in ('r20','r60'):
        table=L._rank(ranks,k)
        for r in ranks:r[k+'rank']=table[r[k]]
    ranks.sort(key=lambda x:(-x['r20rank']-x['r60rank'],-x['med'],x['code']))
    ranks={r['code']:dict(r,pct=j/len(ranks))for j,r in enumerate(ranks,1)}
    for c in picks[i]:
        if (i,c) not in passed:continue
        whitelist[i].append(c)
        r=ranks.get(c);cy=info[i,c];s=sector.get((d[:4],c),'UNK')
        cap=caps.get((d,s));g=cap['group'] if cap else ''
        plan=L._route(e);why=''
        p=bars[c][i][3];f=bars[c][i][7];lim=P.price_down(p*1.02/f)*f
        stop=P.price_down((lim-2.5*atr[c,i])/f)*f if plan=='LEAD' else P.price_down((min(bars[c][j][2]for j in range(i-4,i+1))-.5*atr[c,i])/f)*f
        mx=.15 if plan=='LEAD' else (.08 if atr[c,i]/p<.03 else .12 if atr[c,i]/p<.05 else .16)
        if e['심리']=='미확인':why='심리 미확인'
        elif not plan:why=P.blocked(e) or '국면·반등 미충족'
        elif not r:why='이력 부족'
        elif not cap or s=='UNK' or cap['asof'].replace('-','')>=d:why='업종 미확인'
        elif shock(c,i):why='가격 급변'
        elif min(r['r20'],r['r60'])<=0:why='초과수익 미달'
        elif plan=='LEAD' and cy=='미확인':why='실적 미확인'
        elif r['pct']>(min(.4,P.threshold(g,cy)) if plan=='LEAD' else .20):why='순위·실적'
        elif plan=='LEAD' and not p>price(c,i,20)>price(c,i,60)>price(c,i-5,60):why='정배열'
        elif plan=='EARLY' and p<=max(bars[c][i-1][2],price(c,i,10)):why='고가·10일선'
        elif not 0<stop<lim or (lim-stop)/lim>mx:why='거리'
        if not why:plans[i,c]=(plan,r['pct'],lim,stop,s,g,float(cap['sector_cap']),float(cap['group_cap']),r['med'])
        audit.append(dict(signal=d,code=c,path=route(i,c),type116=plan,industry=g,cycle=cy,rank=r['pct'] if r else '',reason=why or '통과'))
print('eligible',len(passed),Counter(x['reason']for x in audit),Counter(x['type116'] for x in audit if x['reason']=='통과'))
write('candidates',candidates);write('signals',audit)
orders=[];windows=[];attempts=[]
arms=['현행','상대강도','단일30','갭해제','8일조정','증액제외','하락대응','116선별','116청산','116방식','116수량']
def run(s,arm,fill):
    key=dict(start=dates[s],arm=arm,fill=fill)
    full=arm in ('116방식','116수량')
    sell116=full or arm=='116청산'
    risk=arm=='116수량'
    filtered=full or arm=='116선별'
    cash=CAP;pos=defaultdict(list);added=set();path=[];weight=[];nbuy=0;loss=Counter()
    for t in range(s,s+8):
        i=t-1;sold=set();e=env[i]
        available=cash
        if risk:
            sectorval=Counter();groupval=Counter();stock=used=0
            for c in pos:
                for v in pos[c]:
                    val=v['qty']*bars[c][i][3];stock+=val
                    sectorval[v['sec']]+=val;groupval[v['grp']]+=val
                    used+=max(0,val*(1+fee)-v['손절']*v['qty'])
            nav=available+stock
        def sell(c,v,px,why):
            nonlocal cash
            flow=v['qty']*px*(1-fee)
            orders.append(dict(**key,date=dates[t],code=c,reason=why,signal=dates[v['시작']-1],price=px,qty=v['qty'],flow=flow,receipt=v['receipt']))
            cash+=flow
            if flow<v['paid']:loss[c]+=1
            sold.add(c);pos[c].remove(v)
            if not pos[c]:
                del pos[c];added.discard(c)
        for c in list(pos):
            o=bars[c][t][0]
            assert min(bars[c][t][:5])>0
            for v in list(pos[c]):
                if sell116:
                    if v['매도']:sell(c,v,o,v['매도'])
                elif arm=='하락대응' and (e['패닉']or reg[i]=='강한 하락'):sell(c,v,o,'시장청산')
                elif o<=v['손절']:sell(c,v,o,'갭손절')
                elif bars[c][i][3]<av[c,i]:sell(c,v,o,'60일선')
        cand=[]
        u=whitelist[i]
        if filtered:u=sorted([c for c in u if (i,c)in plans],key=lambda c:plans[i,c][1])
        if arm=='하락대응'and(e['패닉']or reg[i]=='강한 하락'):u=[]
        for c in u:
            if c in sold or (full and loss[c]>=2) or t not in bars[c]or min(bars[c][t][:5])<=0 or bars[c][t][8]:continue
            o=bars[c][t][0];p=bars[c][i][3]
            if c in pos:
                if full or arm=='증액제외' or reg[i]!='강한 상승'or c in added or route(i,c)!='주도주':continue
                if min(o,p)*(1-fee)*sum(v['qty']for v in pos[c])<=sum(v['paid']for v in pos[c]):continue
            if full:
                assert plans[i,c][0]=='LEAD'
                if not risk and not plans[i,c][3]<o<=plans[i,c][2]:continue
            else:
                if o<=av[c,i]:continue
                if o>1.03*p and not(arm in ('갭해제','8일조정') and c not in pos and route(i,c)=='주도주'):continue
            cand.append(c)
        money=cash*(.30 if arm in ('단일30','8일조정')and len(cand)==1 else 1)
        coeff={c:1+rs[i,c] if arm in ('상대강도','8일조정') else 1 for c in cand}
        for c in cand:
            o,_,_,_,_,_,_,f,_,name=bars[c][t]
            r=passed[i,c];p=bars[c][i][3]
            basis=route(i,c);reason=basis
            if c in pos:reason='추가' if pos[c][0]['basis']=='주도주'else '보충'
            grp=sector.get((dates[i][:4],c),'UNK');sectorcode=grp
            grp=caps.get((dates[i],grp),{}).get('group','')
            stop=o-2*atr[c,i]
            if sell116:stop=plans[i,c][3]if full else o-2.5*atr[c,i]
            if risk:
                kind,pct,lim,stop,sectorcode,grp,sc,gc,liquidity=plans[i,c]
                one,total,limit=P.limits(e)
                unit=lim*(1+fee)-stop*(1-fee)
                qty=min(available/(lim*(1+fee)),(nav*limit-stock)/lim,.25*nav/lim,(nav*sc-sectorval[sectorcode])/lim,(nav*gc-groupval[grp])/lim,liquidity*.0005/lim,nav*one/unit,(nav*total-used)/unit)
                req=max(0,math.floor(qty*bars[c][i][7]))
                a=req/bars[c][i][7]
                used+=a*unit;stock+=a*lim;available-=a*lim*(1+fee)
                sectorval[sectorcode]+=a*lim;groupval[grp]+=a*lim
                if not stop<o<=lim or abs(f/bars[c][i][7]-1)>.01:
                    if req:attempts.append(dict(**key,date=dates[t],signal=dates[i],code=c,requested=req,filled=0))
                    continue
            else:req=math.floor(money*coeff[c]/sum(coeff.values())/(o/f*(1+fee)))
            n=req*fill//100
            if req:attempts.append(dict(**key,date=dates[t],signal=dates[i],code=c,requested=req,filled=n))
            if not n:continue
            q=n/f;cost=o*q*(1+fee)
            cash-=cost;nbuy+=1
            if c in pos:added.add(c)
            if full:reason='LEAD'
            orders.append(dict(**key,date=dates[t],code=c,reason=reason,signal=dates[i],price=o,qty=q,flow=-cost,receipt=r['receipt']))
            pos[c].append(dict(qty=q,paid=cost,basis=basis,receipt=r['receipt'],sec=sectorcode,grp=grp,매도='',시작=t,유형='LEAD',주도=True,매수가=o,최고=o,하회=0,활성=True,시가급락=False,손절=stop,손절선=stop,추적ATR={'반도체':5.5,'방어':4}.get(grp,5)))
        assert cash>=-.01
        for c in list(pos):
            for v in list(pos[c]):
                if sell116:
                    b=dict(정지=False,종가=bars[c][t][3],M20=price(c,t,20),M60=av[c,t],ATR=atr[c,t])
                    v['매도']=F.exit_signal(v,b,t,env[t],False) or ''
                elif bars[c][t][2]<=v['손절']:sell(c,v,v['손절'],'손절')
        value=sum(v['qty']*bars[c][t][3]for c in pos for v in pos[c])
        weight.append(100*value/(value+cash));path.append(cash+value*(1-fee))
        if t==s+7:
            for c in list(pos):
                for v in list(pos[c]):sell(c,v,bars[c][t][3],'종료')
    assert abs(cash-path[-1])<.001
    windows.append(dict(**key,end=dates[s+7],phase=reg[s-1],ret=100*(cash/CAP-1),dd=max(100*(1-v/max([CAP]+path[:k+1]))for k,v in enumerate(path)),weight=mean(weight),buys=nbuy,idx=100*(I[s+7]/I[s-1]-1),idxdd=float(diagnostic[dates[s-1]]['kospi_mdd']),**{'day'+str(k+1):v for k,v in enumerate(path)}))
for fill in (100,95):
    for arm in arms:
        for s in starts:run(s,arm,fill)
write('windows',windows);write('orders',orders);write('requests',attempts)
# Independent join from saved rows, including attempts not filled.
allow={(r['signal'],r['code']):r for r in readcsv(OUT/'candidates.csv') if r['final']=='1' and r['explicit']=='1' and float(r['score'])>=65 and r['allowed']=='1'}
def valid(x):
    pair=(x['signal'],x['code'])
    return pair in allow and dn[x['signal']]+1==dn[x['date']] and x.get('receipt',allow[pair]['receipt'])==allow[pair]['receipt']
ledger=Counter();count=Counter();qty=Counter();flags=[]
for x in readcsv(OUT/'requests.csv'):
    if not valid(x):flags.append(x)
    qty[x['start'],x['fill'],x['arm'],x['date'],x['code']]+=int(x['filled'])
for x in readcsv(OUT/'orders.csv'):
    k=x['start'],x['fill'],x['arm']
    ledger[k]+=float(x['flow'])
    if float(x['flow'])<0:
        count[k]+=1
        if not valid(x):flags.append(x)
        qty[k+(x['date'],x['code'])]-=round(float(x['qty'])*bars[x['code']][dn[x['date']]][7])
assert not flags and not any(qty.values())
for x in windows:
    k=x['start'],str(x['fill']),x['arm']
    assert abs(x['ret']*1e6-ledger[k])<.001 and x['buys']==count[k]
summary=[]
for fill in (100,95):
    for group in ['전체','강한 상승','일반 상승','횡보','조정','강한 하락','2024','2025','2026']:
        for arm in arms:
            z=[x for x in windows if x['fill']==fill and x['arm']==arm and (group=='전체' or x['phase']==group or x['start'].startswith(group))]
            m=mean(v['ret']for v in z);b=mean(v['idx']for v in z)
            summary.append(dict(fill=fill,group=group,arm=arm,n=len(z),avg=m,med=median(v['ret']for v in z),idx=b,excess=m-b,dd=mean(v['dd']for v in z),worst=max(v['dd']for v in z),idxdd=mean(v['idxdd']for v in z),idxworst=max(v['idxdd']for v in z),weight=mean(v['weight']for v in z),buys=sum(v['buys']for v in z),idle=sum(not v['buys']for v in z)))
            if fill==100 and group=='전체':print(arm,*[round(x,3)for x in list(summary[-1].values())[4:]])
write('summary',summary)
v=dict(files=used,script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),eligible=len(allow),requests=len(attempts),buys=sum(count.values()),exceptions=len(flags),windows=len(windows))
(OUT/'audit.json').write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf8')
print({k:z for k,z in v.items() if k!='files'})

