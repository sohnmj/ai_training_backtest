"""Run from ai_training_backtest. Standard library only. No prior-year warmup."""
import csv,gzip,json,math,hashlib,datetime,statistics
from pathlib import Path
from collections import Counter,defaultdict
from statistics import mean,median
from itertools import groupby
from functools import lru_cache

R=Path('공용데이터')
OUT=Path('results/comparisons/14차_03_독립진입_2022')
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
first24=next(i for i,d in enumerate(dates) if d.startswith("2024"))
print('672일 이후',dates[671],Counter(reg[671:-1]))
# Calendar and corporate evidence use only dates in the permitted range.
fin=defaultdict(dict);audit={};warnings=defaultdict(list)
from itertools import chain
def combined(name):return chain(read('03확장/'+name),read('03보완/'+name))
meta={r['receipt']:r for r in combined('계정')}
wics={(r['date'][:4],r['code']):r['wics'] for r in read('03확장/분류')}
for x in chain(read('재무/분기공시_2022-2023'),read('03확장/2023결산'),read('재무/분기공시')):
    d=x['public'][:10].replace('-','')
    assert d[:4] in ('2022','2023','2024','2025','2026') and x['period'][:4] in ('2022','2023','2024','2025','2026')
    r=meta[x['receipt']]
    assert r['date']==d and r['scope']==x['scope'] and r['code']==x['Code']
    fin[x['Code']][int(x['period'])]={**x,**r}
for r in combined('감사'):
    if r['date'][:4]>='2024': audit[r['receipt']]=r
for r in combined('지정'):warnings[r['code']].append(r['date'])
bank={r['Code'] for r in chain(read('재무/금융공시_2022-2023'),read('재무/금융공시'))}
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
weeks=[day(x).isocalendar()[:2] for x in dates]
last=[max([j for j in range(i) if weeks[j]!=weeks[i]],default=-1) for i in range(N)]
# 15 rows in the same order as 02. Prior December WICS + preselected business exceptions.
groups=['반도체','전자부품','전지','수주 산업','건설·부동산','자동차','헬스케어','소프트웨어·플랫폼','콘텐츠','소비·유통','소재·에너지','운송','통신·유틸리티','일반지주·복합','기타 서비스']
weights=['0364','1365','3645','1645','0456','0164','2164','2136','3640','0136','3645','1546','0654','7465','2165']
byw={'1010':10,'1510':10,'2010':3,'2020':14,'2030':11,'2510':5,'2520':9,'2530':14,'2550':9,'2560':9,'3010':9,'3020':9,'3030':9,'3510':6,'3520':6,'4510':7,'4520':1,'4530':0,'4535':2,'4540':1,'5010':12,'5020':8,'5510':12}
exc={c:j for j,s in [(13,'000150 000880 028260 000210'),(4,'006360 028050 010780 000720'),(7,'035420 035720'),(1,'066570'),(2,'003670 020150'),(10,'002380'),(9,'047050')] for c in s.split()}
def industry(c,x):return exc.get(c,byw.get(x['wics'][1:]))
def statement(c,i):
    data=fin[c];d=dates[i]
    periods=[k for k in data if data[k]['date']<d]
    if not periods or max(periods)<20234:return '전년비 이력 부족'
    k=max(periods);x=data[k];q=k%10
    annual=(int(d[:4])-1)*10+4
    if annual not in periods and int(d[4:6])<=3:annual-=10
    if annual<20234 or annual not in periods:return '연간 미공개'
    yearend=k if q==4 else (k//10-1)*10+4
    if yearend!=annual:return '결산 누락'
    if x['month']!='12월' or c in bank:return '결산·업권'
    if (day(d)-day(x['date'])).days>180:return '180일 초과'
    auditrow=audit.get(data[annual]['receipt'])
    def clean(a,b):return a in ('적정','적정의견') and b in ('없음','해당사항없음','-','본문점검','미해당')
    if not auditrow or not clean(auditrow['opinion'],auditrow['uncertainty']) or (x['scope']=='CFS' and not clean(auditrow['consolidated'],auditrow['c_uncertainty'])):return '감사 미확인'
    g=industry(c,dict(wics=wics.get((d[:4],c),'')))
    if g is None:return '산업 미확인'
    require=[k,k-10] if q==4 else [k,k-10,k-20,yearend-10,yearend]
    if any(a not in periods or data[a]['scope']!=x['scope'] for a in require):return '범위·시점 미확인'
    def amt(k,key):return float(data[k][key])
    def val(key,offset=0):
        if q==4:return amt(k-offset,key)
        return amt(yearend-offset,key)+amt(k-offset,key)-amt(k-offset-10,key)
    try:
        assets=amt(k,'assets');prev=amt(k-10,'assets');eq=amt(k,'equity');debt=amt(k,'debt')
        op=val('op');ocf=val('cash');sales=val('sales');prior=val('sales',10);net=val('net')
        if min(op,ocf,eq,assets,prev,sales,prior)<=0:return '흑자·현금·분모'
        if x['inttype']=='이자비용' and x['ttm_int']:
            cost=float(x['ttm_int']);mode='이자비용'
        else:
            try:cost=val('int');mode='이자비용'
            except (ValueError,TypeError):cost=val('paid');mode='지급액 대용'
        if cost<0 or (mode=='지급액 대용' and cost==0):return '이자 미확인'
        cover=op/cost if cost else float('inf')
        if cover<3:return '이자보상 3배 미달'
        return g,[2*net/(assets+prev),op/sales,sales/prior-1,op/sales-val('op',10)/prior,-debt/eq,cover,ocf/assets,net],mode,x['receipt']
    except (ValueError,TypeError,ZeroDivisionError,KeyError):return '재무 금액 미확인'

# Technical features on adjusted valid daily bars, raw won turnover/capitalization.
features=defaultdict(dict)
for c,b in bars.items():
    if c not in {r['code'] for r in audit.values()}:continue
    P=[];H=[];V=[];tr=[];seq=0;atr=0
    for i in range(N):
        if i not in b or min(b[i][:5])<=0:
            seq=0;continue
        seq+=1;o,h,l,p,v,amt,cap,f,managed,name=b[i]
        tr.append(max(h-l,abs(h-P[-1]),abs(l-P[-1])) if P else h-l)
        if len(tr)==14:atr=mean(tr)
        if len(tr)>14:atr=(atr*13+tr[-1])/14
        P.append(p);H.append(h);V.append(v)
        if i<first24 or len(P)<250 or last[i] not in b or managed or cap<=0 or seq<121:continue
        if any(dates[i-20]<=t<=dates[i] for t in warnings[c]):continue
        turnover=[b[j][5] for j in range(i-20,i)]
        if median(turnover)<10**10:continue
        T=len(P)-1
        vol=ma(V,T-1,20)
        a=ma(P,T,20);s=ma(P,T,60);h200=ma(P,T,200)
        ret=[P[z]/P[z-1]-1 for z in range(T-119,T+1)]
        bench=[I[z]/I[z-1]-1 for z in range(i-119,i+1)]
        avg=sum(bench)/120
        beta=sum(x*(y-avg) for x,y in zip(ret,bench))/sum((y-avg)**2 for y in bench)
        peak=dd=0
        for price in P[-120:]:
            peak=max(peak,price);dd=max(dd,1-price/peak)
        rs=P[-1]/P[-61]-I[i]/I[i-60]
        tech=[a/s-1,s/ma(P,T-20,60)-1,rs,v/vol,-math.sqrt(sum(min(0,r)**2 for r in ret[-60:])/60),-dd,-abs(beta),mean(turnover)]
        trend=p>s>h200>ma(P,T-20,200)
        hist=len(P)>=672 and seq>=61
        leader=hist and trend and p>a>s>ma(P,T-5,60) and rs>0 and p/P[-21]>I[i]/I[i-20]
        pull=[n for n in [5,10,20] if trend and v>vol and P[-2]<=ma(P,T-1,n) and p>ma(P,T,n)]
        value=p*v
        br=trend and p>max(H[-21:-1]) and value>sum(x*y for x,y in zip(P[-21:-1],V[-21:-1]))/20
        features[i][c]=dict(tech=tech,trend=trend,hist=hist,leader=leader,pull=pull,br=br,atr=atr,ma60=s,vol=mean(turnover),n=len(P))
def ranks(rows,j,weight):
    sort=sorted(rows,key=lambda c:rows[c]['metrics'][j]);n=len(sort)
    assert n>=2
    out={};lo=0
    for x,items in groupby(sort,lambda c:rows[c]['metrics'][j]):
        same=list(items);v=weight*(lo+(len(same)-1)/2)/(n-1)
        if j==5 and x==float('inf'):v=weight
        if j==7 and x<=0:v=0
        for c in same:out[c]=v
        lo+=len(same)
    return out
pool={};screen=[];log=[];blocks=Counter()
for i in range(first24,N-1):
    group=defaultdict(dict);u={}
    for c,row in features[i].items():
        r=statement(c,i)
        if isinstance(r,str):blocks[r]+=1;continue
        g,data,mode,rid=r;data[7]/=bars[c][i][6]
        row.update(g=g,metrics=data+row['tech'],mode=mode,rid=rid)
        u[c]=group[g][c]=row
    if len(u)<2:continue
    A=[ranks(u,j,weight) for j,weight in enumerate([5]*8+[10,5,10,5,10,10,5,5])]
    for g,subset in group.items():
        B=[ranks(subset,int(j),5) for j in weights[g]] if len(subset)>=5 else []
        for c,r in subset.items():
            a=sum(col[c] for col in A[:8]);b=sum(col[c] for col in B)
            finpts=a/2+b if B else a
            score=finpts+sum(col[c] for col in A[8:])
            assert 0<=score<=100.000001 and r['rid'][:8]<dates[i]
            r['score']=score
            screen.append(dict(date=dates[i],code=c,name=bars[c][i][9],receipt=r['rid'],industry=groups[g],peers=len(subset),interest=r['mode'],A=a,B=b if B else '',financial=finpts,trend_score=sum(col[c]for col in A[8:12]),risk_score=sum(col[c]for col in A[12:]),total=score,n=r['n'],trend=r['trend'],pull='/'.join(map(str,r['pull'])),breakout=r['br'],leader=r['leader'],regime=reg[i]))
    pool[i]=u
start=min(pool)
print('first day',dates[start],len(pool),len(screen),len(set(r['code']for r in screen)),blocks,Counter(r['industry']for r in screen),Counter(r['peers']>=5 for r in screen))
print('coverage',Counter(reg[start:-1]),Counter(r['pull']for r in screen if r['total']>=65),sum(r['breakout']and r['total']>=65 for r in screen))
write('screen',screen)

CAP=100_000_000;fee=.0015
arms=['기존20','일반상승허용','5일교체','10일교체','돌파672추가','돌파672교체','5일추가','10일추가','돌파추가','돌파단독','돌파672단독','5일단독','10일단독','20일단독','돌파5월22제외','돌파삼성전기제외']
def signal(arm,i,r):
    if arm.endswith('단독') or arm.endswith('제외'):
        if arm.startswith('돌파'):return '돌파' if r['br'] and ('672' not in arm or r['hist']) else ''
        return arm[:-2] if int(arm.split('일')[0]) in r['pull'] else ''
    if not arm.endswith('교체') and 20 in r['pull']:return '20일'
    if arm in ('5일교체','5일추가') and 5 in r['pull']:return '5일'
    if arm in ('10일교체','10일추가') and 10 in r['pull']:return '10일'
    if r['leader'] and (reg[i]=='강한 상승' or (arm=='일반상승허용' and reg[i]=='일반 상승')):return '주도주'
    if arm.startswith('돌파') and r['br'] and ('672' not in arm or r['hist']):return '돌파'
    return ''
@lru_cache(None)
def picks(i,arm):
    u=pool.get(i,{})
    candidates=[c for c,r in u.items() if signal(arm,i,r) and r['score']>=60]
    candidates.sort(key=lambda c:(-u[c]['score'],-u[c]['vol'],c))
    islead=lambda c:signal(arm,i,u[c])=='주도주'
    leads=iter(sorted([c for c in candidates if islead(c)],key=lambda c:(not u[c]['br'],u[c]['atr']/bars[c][i][3])))
    top=[next(leads) if islead(c) else c for c in candidates][:20]
    return [c for c in top if u[c]['score']>=65]
orders=[]
@lru_cache(None)
def avg60(c,i):
    b=bars[c]
    return sum(b[j][3] for j in range(i-59,i+1))/60
def run(arm,fill,s):
    cash=CAP;pos={};peak=CAP;dd=0;buys=stops=gap=0;weights=[];equity=[]
    result=dict(start=dates[s],end=dates[s+7],fill=fill,arm=arm)
    usedadd=set()
    for t in range(s,s+8):
        i=t-1
        if arm=='코스피':
            equity.append(CAP*I[t]/I[s-1]);weights.append(100.)
        else:
            sold=set()
            def close(c,lot,price,why):
                nonlocal cash,stops
                quantity,stop,entry,paid,first=lot
                pos[c].remove(lot)
                if not pos[c]:
                    del pos[c]
                    usedadd.discard(c)
                cash+=quantity*price*(1-fee)
                if '손절' in why:stops+=1
                sold.add(c)
                orders.append(dict(start=dates[s],end=dates[s+7],fill=fill,arm=arm,date=dates[t],code=c,stock=bars[c][t][9],reason=why,quantity=quantity,price=price,amount=quantity*price*(1-fee),origin=dates[entry],pnl=quantity*price*(1-fee)-paid))
            for c in list(pos):
                today=bars[c][t];o=today[0]
                assert min(today[:5])>0,(c,dates[t])
                for lot in list(pos[c]):
                    if o<=lot[1]:close(c,lot,o,'갭손절')
                    elif bars[c][i][3]<avg60(c,i):close(c,lot,o,'60일선')
            eligible=[]
            for c in picks(i,arm):
                if c=='009150' and (arm=='돌파삼성전기제외' or (arm=='돌파5월22제외' and dates[t]=='20260522')):continue
                if c in sold:continue
                if t not in bars[c] or min(bars[c][t][:5])<=0 or bars[c][t][8]:continue
                o=bars[c][t][0]
                if c in pos:
                    if reg[i]!='강한 상승' or c in usedadd or signal(arm,i,pool[i][c])!='주도주':continue
                    if min(bars[c][i][3],o)*(1-fee)*sum(v[0] for v in pos[c])<=sum(v[3]for v in pos[c]):continue
                if o>bars[c][i][3]*1.03:
                    gap+=1;continue
                if o<=pool[i][c]['ma60']:continue
                eligible.append(c)
            alloc=cash/len(eligible) if eligible else 0
            for c in eligible:
                r=pool[i][c];o,_,_,_,_,_,_,f,_,name=bars[c][t]
                n=math.floor(alloc/(o/f*(1+fee)))*fill//100
                if n<1:continue
                qty=n/f;cost=qty*o*(1+fee);cash-=cost;buys+=1
                first=reason=signal(arm,i,r)
                if c in pos:
                    first=pos[c][0][-1];usedadd.add(c)
                    reason='추가' if first=='주도주' else '보충'
                if reason in ('주도주','보충','추가'):assert r['hist']
                pos.setdefault(c,[]).append((qty,o-2*r['atr'],t,cost,first))
                orders.append(dict(start=dates[s],end=dates[s+7],fill=fill,arm=arm,date=dates[t],code=c,stock=name,reason=reason,quantity=qty,price=o,amount=-cost,origin=dates[t],pnl=''))
            assert cash>=-1e-4
            for c in list(pos):
                for lot in list(pos[c]):
                    if bars[c][t][2]<=lot[1]:close(c,lot,lot[1],'손절')
            invested=sum(v[0]*bars[c][t][3] for c in pos for v in pos[c])
            weights.append(100*invested/(cash+invested))
            equity.append(cash+invested*(1-fee))
            if t==s+7:
                for c in list(pos):
                    for lot in list(pos[c]):close(c,lot,bars[c][t][3],'종료')
                assert abs(cash-equity[-1])<.01

        peak=max(peak,equity[-1]);dd=max(dd,100*(1-equity[-1]/peak))
        j=t-s+1
        if j in (3,5,8):result['r'+str(j)]=(equity[-1]/CAP-1)*100
    return dict(**result,mdd=dd,weight=mean(weights),buys=buys,stops=stops,gap=gap)
starts=range(start+1,N-7)
assert len(starts)>0 and len(pool)==N-1-start
rows=[];summary=[]
for fill in (95,100):
    windows={}
    for arm in ['코스피']+arms:
        records=[run(arm,fill,s) for s in starts]
        windows[arm]=records;rows.extend(records)
    for arm,rs in windows.items():
        z={'fill':fill,'arm':arm,'n':len(rs)}
        for h in (3,5,8):
            k=f'r{h}';a=[x[k] for x in rs]
            z[k]=mean(a);z['med'+str(h)]=median(a)
            for target,b in [('old','기존20'),('idx','코스피')]:z[f'vs_{target}{h}']=mean(x-y[k]for x,y in zip(a,windows[b]))
        better=[x['r8']-y['r8'] for x,y in zip(rs,windows['기존20'])]
        z.update(win=sum(x>1e-9 for x in better),loss=sum(x< -1e-9 for x in better),mdd=max(x['mdd']for x in rs),w=mean(x['weight']for x in rs),plus5=sum(x['r8']>=5 for x in rs),plus10=sum(x['r8']>=10 for x in rs))
        this=[o for o in orders if o['fill']==fill and o['arm']==arm]
        buy=[o for o in this if o['amount']<0]
        if arm!='코스피':
            z.update(empty=sum(x['buys']==0 for x in rs),buys=len(buy),unique_buys=len(set((o['date'],o['code']) for o in buy)),stops=sum(x['stops']for x in rs))
            assert abs(sum(o['amount'] for o in this)-sum(r['r8']*CAP/100 for r in rs))<.02
        else:z.update(empty='',buys='',unique_buys='',stops='')
        summary.append(z)
        print(fill,arm,len(rs),*(round(z[k],3)for k in ('r3','r5','r8','med8','mdd','w')),z['empty'],z['unique_buys'],z['win'],z['loss'])
write('summary',summary);write('windows',rows);write('orders',orders)
write('signals',[dict(date=dates[i],regime=reg[i],eligible=len(pool[i]),eligible672=sum(r['hist'] for r in pool[i].values()),**{a:' '.join(picks(i,a))for a in arms if not a.endswith('제외')}) for i in pool])
(OUT/'inputs.json').write_text(json.dumps(dict(files=used,code=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),first=dates[start+1],last=dates[N-8],end=dates[-1],years=[2022,2023,2024,2025,2026],universe=len(universe),bank=len(bank),audit_by_year={str(y):len(set(r['code']for r in audit.values() if r['date'][:4]==str(y))) for y in (2024,2025,2026)},audit=len({v['code'] for v in audit.values()}),ranked=len(set(r['code']for r in screen)),n=len(starts),market_after672=dict(Counter(reg[671:-1])),excluded=blocks),ensure_ascii=False,indent=2),encoding='utf8')

