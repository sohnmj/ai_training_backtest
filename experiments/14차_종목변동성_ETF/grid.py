"""From ai_training_backtest run python -X utf8 experiments/14차_종목변동성_ETF/grid.py."""
import sys,csv,math,json,gzip
from pathlib import Path
from statistics import mean,median
from collections import defaultdict,Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'14차_04_강한하락_인버스편입'))
import replay as b
from replay import reg,bars,dates,master,pool,atr,av,dn,fee,CAP,I,starts,normal
out=Path('results/comparisons/14차_종목변동성_ETF')
out.mkdir(parents=True,exist_ok=True)
def save(n,g):
    with (out/(n+'.csv')).open('w',encoding='utf-8-sig',newline='')as file:
        w=csv.DictWriter(file,fieldnames=g[0].keys());w.writeheader();w.writerows(g)
rs={(dn[r['date']],r['code']):float(r['rs'])for r in b.pinned(Path('results/comparisons/14차_11_상대강도_ETF/scores.csv'))}
st={dn[r['signal']]:r for r in b.pinned(b.OUT/'세부국면/decision.csv')}
extra={};leader='주도주'
for i,t in st.items():
    assert dates[i+1]==t['session'] and t['stocks'].split()==list(b.selected[i])
    extra[i]={c:leader for c,r in pool[i].items() if (i,c)in master and float(r['total'])>=65 and r['leader']=='True' and c not in b.selected[i]}
    assert not extra[i] or reg[i]not in ('강한 상승','일반 상승')
    assert len(extra[i])+len(b.selected[i])<=20
def dd(path):
    hi=path[0];v=0
    for val in path:hi=max(hi,val);v=max(v,100*(1-val/hi))
    return v

import hashlib
from itertools import product
import statistics
prior=Path('results/comparisons/14차_거래위험_단계완화')
long,two='122630','252670'
funds={long,two}
short=stress=False
for item in b.readcsv(Path('공용데이터/ETF/자료목록.csv')):
    file=Path('공용데이터/ETF')/item['파일']
    c=file.name[:6]
    if c not in funds:continue
    assert hashlib.sha256(file.read_bytes()).hexdigest()==item['SHA256']
    rows=b.pinned(file)
    assert [x['date'].replace('-','')for x in rows]==dates
    tr=[];prev=None
    for j,r in enumerate(rows):
        vals=tuple(int(r[k])for k in 'ohlcv')
        assert min(vals)>0
        if c==two:assert bars[c][j][:5]==vals
        bars[c][j]=vals+(0,0,1,0,c)
        _,h,l,p,_=vals
        tr.append(h-l if prev is None else max(h-l,abs(h-prev),abs(l-prev)));prev=p
        if j==13:v=mean(tr)
        elif j>13:v=(13*v+tr[-1])/14
        if j>=13:
            if c==two:assert abs(v-atr[c,j])<1e-7
            atr[c,j]=v
        if j>=59:av[c,j]=sum(bars[c][k][3]for k in range(j-59,j+1))/60
assert all(len(bars[c])==len(dates) for c in funds)
from functools import lru_cache
import statistics
# Matching historical calendar, ending strictly on the signal date.
@lru_cache(None)
def prices(c,i):
    a=bars[c]
    return tuple(a[j][3] if j in a and a[j][3]>0 and a[j][4]>0 else 0 for j in range(i-499,i+1))
@lru_cache(maxsize=8192)
def history(i,keys):
    paths=[prices(c,i) for c in keys]
    common=[j for j in range(250 if short else 0,500) if all(p[j] for p in paths)]
    if len(common)<250 or common[-61:]!=list(range(439,500)):return
    return tuple((tuple(p[j]/p[j-1]-1 for j in range(440,500)),tuple(p[j]/p[j-5]-1 for j in common if j>=(255 if short else 5) and all(p0[j-5]for p0 in paths)))for p in paths)
@lru_cache(maxsize=50000)
def pair(i,c,d):
    a=history(i,(c,d))
    if not a:return 1
    x,y=a[0][0],a[1][0]
    try:return statistics.correlation(x,y)
    except statistics.StatisticsError:return 1
@lru_cache(maxsize=40000)
def metrics(i,values,turn):
    if not values:return (0,0,0)
    hist=history(i,tuple(c for c,w in values))
    if not hist or len(hist[0][1])<245:return (100,100,-1e8)
    ret=[0.]*60;five=[0.]*len(hist[0][1])
    for (_,w),(one_day,five_day) in zip(values,hist):
        ret=[v+w*x for v,x in zip(ret,one_day)]
        five=[v+w*x for v,x in zip(five,five_day)]
    vol=math.sqrt(max(0,sum(x*x for x in ret)-sum(ret)**2/60)*252/59)
    five.sort();k=len(five)*.05;n=int(k)
    tail=-(sum(five[:n])+(k-n)*five[n])/k
    cost=turn*fee
    util=sum(.5-.5/(1+x-cost)**2 for x in five)/len(five) if five[0]-cost>-1 else -1e8
    return vol,tail,util
def portfolio(i,amounts,nav,turn=0):
    return metrics(i,tuple(sorted((c,v/nav)for c,v in amounts.items()if v>0)),turn/nav)
@lru_cache(None)
def limit(i):
    marks=int(I[i]<=b.ma(I,i,200))+int(statistics.stdev([I[j]/I[j-1]-1 for j in range(i-19,i+1)])*math.sqrt(252)>=.25)
    strong=reg[i]=='강한 상승'
    return strong,(.10 if strong else .03),(.05,.10,.15)[marks],(.09 if strong and marks==1 else .05)
@lru_cache(None)
def sector(i,c):
    if c in funds:return 'ETF'
    return next((pool[j][c]['industry'] for j in range(i,b.start-1,-1)if c in pool[j]),'미확인')
def signals(i,mode):
    if mode and reg[i]=='횡보':
        return {**b.selected[i],**{c:r for c,r in extra[i].items() if rs[i,c]>=.6}}
    return b.selected[i]
def nav_at(t,pos,cash):
    return cash+sum(bars[c][t][0]*sum(l[0]for l in h['lots'])for c,h in pos.items())
def risk_at(t,pos):
    return {c:sum(l[0]*max(0,bars[c][t][0]-l[1])for l in h['lots'])for c,h in pos.items()}
def mult(c,s):return s*2 if c in funds else s+(.05 if stress else 0)
names=['강한 상승','일반 상승','횡보','조정J','하락전환D','강한 하락']
multipliers={'A':[1.25,1,1,1,1,1],'B':[1.5,1.25,1,1,1,1],'C':[2,1.5,1.25,1.25,1,1],'D':[1.25,1.25,1,1,1,1]}
def multiplier(cap,i,c):
    if cap not in multipliers:return cap
    state=st[i];phase=state['phase']
    k=multipliers[cap][names.index(phase)]
    if cap=='D':
        if state['mood'] in ('패닉','공포','과열'):return 1
        if phase in ('강한 상승','일반 상승'):
            if state['narrow']=='True' and pool[i][c]['breakout']=='True':return 1.5
            if state['width']!='전반적 상승':return 1
        if phase=='횡보' and rs[i,c]>=.8:return 1.25
        if phase=='조정J' and state['recovery'] in ('기술적 반등','추세 회복'):return 1.25
    return k
phase_mode='--phase' in sys.argv
inverse_check='--inverse-check' in sys.argv
if phase_mode:out=out/'국면';out.mkdir(exist_ok=True)
if inverse_check:out=out/'인버스진단';out.mkdir(exist_ok=True)
@lru_cache(None)
def intact(i,c):
    closes=[bars[c].get(j,(0,0,0,0))[3]for j in range(i-24,i+1)]
    return min(closes)>0 and (c,i) in av and closes[-1]>mean(closes[-20:])>av[c,i] and mean(closes[-20:])>mean(closes[:20])
def run(s,end,arm,f,cap,volcap,use,policy="A",*,long_cap=.10,normal_long=False):
    multiple=1.25;off=set();skip_vol=skip_tail=skip_trim=False
    mode=int(arm=='완화');soft=bool(mode);act=False
    long_w=[];short_w=[];dailylog=[]
    peak=CAP;halt=-10;restart=0;reduced=False;last=CAP
    cash=CAP;pos={};path=[cash];weight=[];log=[];trades=[];first=0;record=[];trimmed=False
    head=dict(arm=arm,fill=f,start=dates[s],cap=cap,vol=round(volcap*100),etf=int(use))
    def event(c,reason,px,q,flow):
        log.append(dict(**head,date=dates[t],signal=dates[i],phase=reg[i],code=c,reason=reason,price=px,qty=q,flow=flow))
    def sell(c,lot,px,reason,q=None):
        nonlocal cash
        h=pos[c];q=lot[0] if q is None else q
        v=q*px*(1-fee);cash+=v;h['proceeds']+=v
        event(c,reason,px,q,v)
        if q==lot[0]:h['lots'].remove(lot)
        else:
            assert 0<q<lot[0]
            lot[2]*=1-q/lot[0];lot[0]-=q
        if not h['lots']:
            trades.append(dict(**head,code=c,entry=h['entry'],exit=dates[t],reason=reason,paid=h['paid'],proceeds=h['proceeds'],ret=(h['proceeds']/h['paid']-1)*100))
            del pos[c]
        sold.add(c)
    def buy(c,route,alloc):
        nonlocal cash,first
        o=bars[c][t][0];fac=bars[c][t][7]
        n=math.floor(alloc/(o/fac*(1+fee)))*f//100
        if not n:return False
        if c not in funds:assert (i,c)in master and float(master[i,c]['score'])>=65
        q=n/fac;cost=o*q*(1+fee)
        if c in pos:
            assert c not in funds and not pos[c]['added']
            reason='보충' if pos[c]['route']=='눌림' else '추가'
            pos[c]['added']=True
        else:
            reason=route;pos[c]=dict(entry=dates[t],route=route,lots=[],paid=0,proceeds=0,added=False)
        pos[c]['lots'].append([q,o-2*atr[c,i],cost])
        pos[c]['paid']+=cost;cash-=cost;event(c,reason,o,q,-cost)
        if t==s:first=1
        return True
    for t in range(s,end+1):
        i=t-1;sold=set();cand={};startlog=len(log)
        broad=st[i]['width']=='전반적 하락'
        before=next((c for c in pos if c in funds),'')
        strong,account,shock,budget=limit(i)
        expand=policy=='D' or (policy=='E' and reg[i] in ('강한 상승','일반 상승'))
        stock_factor=1.5 if expand else multiple
        picks=signals(i,mode);denied={};caps={}
        if '계좌'in off:account=100
        if '충격'in off:budget=100
        def deny(c,k):block[k]+=1;denied[c]=k
        opennav=nav_at(t,pos,cash);peak=max(peak,opennav)
        daily_stop='일일'not in off and opennav<=.98*last
        if halt>=0 and t>halt+1 and not daily_stop:restart=opennav;reduced=True;halt=-10
        if '누적' not in off and halt<0 and opennav<=(restart*.98 if reduced else peak*.95):halt=t
        stop=daily_stop or halt>=0
        if reduced:budget*=.5
        scope={};block=Counter()
        for c,r in picks.items():
            if c in pos:
                h=pos[c]
                if h['added'] or r not in (leader,normal,'돌파'):continue
                if not (strong or (soft and reg[i]=='일반 상승')):continue
                if bars[c][i][3]*(1-fee)*sum(v[0]for v in h['lots'])<=sum(v[2]for v in h['lots']):continue
            scope[c]=r
        allow_long=strong or (normal_long and reg[i]=='일반 상승')
        target=(long if allow_long else two if b.mirror[i] and not scope else '') if use else ''
        why='개별주우선' if before==two and scope else '추세종료'
        for c in list(pos):
            o=bars[c][t][0];assert min(bars[c][t][:5])>0
            for lot in list(pos[c]['lots']):
                if o<=lot[1]:sell(c,lot,o,'갭손절')
                elif bars[c][i][3]<av[c,i]:sell(c,lot,o,'60일선')
                elif c in funds and c!=target:sell(c,lot,o,'전환매도' if target else why)
        def shrink(c,frac,reason):
            for lot in sorted(list(pos[c]['lots']),key=lambda v:v[1]):
                fac=bars[c][t][7];cut=math.ceil(lot[0]*fac*min(1,frac)-1e-9)
                if cut:sell(c,lot,bars[c][t][0],reason,min(cut/fac,lot[0]))
        def holdings():
            return {c:bars[c][t][0]*sum(l[0]for l in h['lots'])for c,h in pos.items()}
        # Rebalance existing risk at open before evaluating new orders.
        if not strong and '비강세감액'not in off and not skip_trim:
            for c,risk in risk_at(t,pos).items():
                nav=nav_at(t,pos,cash)
                ceiling=.005
                if c not in funds and (expand or policy=='B' or (policy=='C' and intact(i,c))):
                    ceiling=.005*stock_factor
                if risk>ceiling*nav:shrink(c,1-(ceiling-.00001)*nav/risk,'종목위험감액')
        for c in sorted(pos,key=lambda c:(float(pool[i].get(c,{}).get('total',-1)),c)):
            risk=risk_at(t,pos);nav=nav_at(t,pos,cash)
            excess=sum(risk.values())-account*nav
            if not skip_trim and excess>0 and risk[c]>0:shrink(c,(excess+.00001*nav)/risk[c],'계좌감액')
        for _ in range(0 if skip_trim else 4):
            amounts=holdings();nav=cash+sum(amounts.values())
            if not amounts:break
            vol,tail,_=portfolio(i,amounts,nav)
            impact=sum(v*mult(c,shock)for c,v in amounts.items())/nav
            industry=Counter()
            for c,v in amounts.items():industry[sector(i,c)]+=v/nav
            scales=[impact/budget,0 if skip_vol else vol/volcap,0 if skip_tail else tail/.05,0 if '업종'in off else max(industry.values())/.30]
            factor=max(scales)
            if factor<=1+1e-9:break
            for c in list(pos):shrink(c,1-.999/factor,['충격','변동성','CVaR','업종'][scales.index(factor)]+'감액')
        amounts=holdings();nav=cash+sum(amounts.values())
        if '일일'not in off and nav<=last*.98:stop=True;daily_stop=True
        if '누적' not in off and halt<0 and nav<=(restart*.98 if reduced else peak*.95):halt=t;stop=True
        for c,r in scope.items():
            if stop:deny(c,'손실중단');continue
            bar=bars[c].get(t)
            if c in sold or not bar or min(bar[:5])<=0 or bar[8]:deny(c,'매도등');continue
            o=bar[0];p=bars[c][i][3]
            if c in pos:
                h=pos[c]
                if min(o,p)*(1-fee)*sum(v[0]for v in h['lots'])<=sum(v[2]for v in h['lots']):continue
            if o>p*(1.07 if soft else 1.03) or o<=av[c,i]:deny(c,'가격');continue
            if '상관'not in off and any(pair(i,c,d)>=.8 for d in set(pos)|set(cand) if d!=c and d not in funds):deny(c,'상관');continue
            if '종목수'not in off and len((set(pos)-funds)|set(cand)|{c})>10:deny(c,'종목수');continue
            w=1+rs[i,c] if soft else 1
            if soft and (st[i]['narrow']=='True' or st[i]['phase'] in ('하락전환D','강한 하락') or broad):w*=1+rs[i,c]
            cand[c]=(r,w)
        # Reserve stock orders first. Compute the stock-only feasible allocation,
        # then free just enough of an existing ETF to honour it.
        rate=1.
        old_long=amounts.pop(long,0) if cand else 0
        shadow_cash=cash+old_long*(1-fee)
        nav=shadow_cash+sum(amounts.values())
        used=risk_at(t,pos);available=nav*(1 if '여유'in off else .998)
        room=account*available-sum(v for c,v in used.items()if not (c==long and old_long))
        left=budget*available-sum(v*mult(c,shock)for c,v in amounts.items())
        industry=Counter()
        for c,v in amounts.items():industry[sector(i,c)]+=v
        total=sum(w for r,w in cand.values())
        proposals={};bound={}
        for c,(r,w) in cand.items():
            etf=c in funds;held=c in pos;add=held and pos[c]['route']!='눌림'
            pc=.10
            if strong and not etf:
                if held:pc=.20 if add else .15
                elif r!='눌림' and pool[i][c]['breakout']=='True':pc=.15
            pc*=multiplier(cap,i,c)
            per=((.010 if add else .009) if strong else .005)*stock_factor
            o=bars[c][t][0];distance=2*atr[c,i]/o
            limits={'현금':shadow_cash*w/total/(1+fee),'종목':pc*available-amounts.get(c,0),
                    '거래':(per*available-used.get(c,0))/distance,'계좌':room/distance,
                    '업종':available*.30-industry[sector(i,c)],'충격':left/mult(c,shock)}
            caps[c]=limits.copy()
            limits={k:v for k,v in limits.items() if k not in off}
            amount=max(0,min(limits.values()))*rate;bound[c]=min(limits,key=limits.get)
            if not amount:deny(c,bound[c]);continue
            proposals[c]=amount
            industry[sector(i,c)]+=amount;room-=amount*distance;left-=amount*mult(c,shock)
        # 10pp grid for total allocation plus exact constrained maxima. Compare keeping current holdings.
        fills={};alpha=0
        if proposals:
            base=sum(amounts.values());inc=sum(proposals.values())
            best=portfolio(i,amounts,nav)[2];legal=0;fulllegal=False;fail="";miss=""
            for k in sorted({1.0,.5,.25,.125}|{(nav*j/10-base)/inc for j in range(11)if base<nav*j/10<base+inc}):
                plan=amounts.copy()
                for c,v in proposals.items():plan[c]=plan.get(c,0)+k*v
                vol,tail,util=portfolio(i,plan,nav,k*inc)
                if (not skip_vol and vol>volcap-.0002) or (not skip_tail and tail>.0499):
                    miss='이력부족' if vol>=99 else '변동성+CVaR' if vol>volcap-.0002 and tail>.0499 else '변동성' if vol>volcap-.0002 else 'CVaR'
                    if k==1:fail=miss
                    continue
                legal+=1
                if k==1:fulllegal=True
                if util>best or '효용'in off:best=util;alpha=k
            if alpha:
                for c,v in proposals.items():
                    o=bars[c][t][0];unit=o/bars[c][t][7];cost=v*alpha
                    n=math.floor(cost/unit)*f//100
                    if n:fills[c]=n*unit
                plan=amounts.copy()
                for c,v in fills.items():plan[c]=plan.get(c,0)+v
                vol,tail,util=portfolio(i,plan,nav-fee*sum(fills.values()),sum(fills.values()))
                if (not skip_vol and vol>volcap) or (not skip_tail and tail>.05):fills.clear();block['체결후한도']+=1
            else:block['효용' if legal else '변동또는이력']+=1
        booked={}
        for c in fills:
            unit=bars[c][t][0]/bars[c][t][7]
            booked[c]=math.floor(proposals[c]*alpha/unit)*unit
        reserve=sum(booked.values())-sum(fills.values())
        if old_long and fills:
            price=bars[long][t][0];units=int(round(old_long/price))
            plan=amounts.copy()
            for c,v in booked.items():plan[c]=plan.get(c,0)+v
            risk0=sum(v for c,v in used.items()if c!=long)+sum(2*atr[c,i]*v/bars[c][t][0] for c,v in booked.items())
            def allowed(n):
                if n and len(plan)>=10:return False
                left=cash+(units-n)*price*(1-fee)-sum(booked.values())*(1+fee)
                if left<-.001:return False
                values={**plan,long:n*price};equity=left+sum(values.values())
                if risk0+used[long]*n/units>account*equity:return False
                if (sum(plan.values())+2*n*price)*shock>budget*equity:return False
                vol,tail,_=portfolio(i,values,equity)
                return vol<=volcap and tail<=.05
            if not allowed(units):
                lo=0;hi=units
                while hi-lo>1:
                    mid=(lo+hi)//2
                    if allowed(mid):lo=mid
                    else:hi=mid
                sell(long,pos[long]['lots'][0],price,'개별주재원',units-lo)
        for c in fills:
            assert buy(c,cand[c][0],proposals[c]*alpha*(1+fee))
        assert cash>=-.001
        # Unfilled stock orders are not reused for an ETF at the same open.
        residual=max(0,cash-reserve*(1+fee))
        def fund_order(c):
            if c in sold or sold & funds:return '당일매도',0
            if c in pos:return '보유',0
            if stop:return '중단',0
            if len(pos)>=10:return '종목수',0
            o=bars[c][t][0]
            if o>bars[c][i][3]*1.03:return '갭',0
            if o<=av[c,i]:return '60일선',0
            if residual<o*(1+fee):return '현금',0
            owned=holdings();nav=sum(owned.values())+cash
            reserved=owned.copy()
            for key,v in booked.items():reserved[key]=reserved.get(key,0)+v-fills[key]
            room=nav*.998-reserve*fee
            used=sum(risk_at(t,pos).values())+sum(2*atr[key,i]*(v-fills[key])/bars[key][t][0]for key,v in booked.items())
            dist=2*atr[c,i]/o
            limits={'현금':residual/(1+fee),('ETF10%' if c!=long else f'ETF{long_cap:.0%}'):room*(long_cap if c==long else .1),'거래위험':room*(.009 if strong else .005)*multiple/dist,
                    '계좌':(room*account-used)/dist,'충격':(room*budget/shock-sum(reserved.values()))/2}
            why=min(limits,key=limits.get);mx=math.floor(limits[why]/o)
            if mx<=0:return why,0
            current=portfolio(i,reserved,nav)[2];choice=0;legal=False
            for ratio in (.125,.25,.5,1):
                n=math.floor(mx*ratio)
                if not n:continue
                v=n*o
                vol,tail,u=portfolio(i,{**reserved,c:v},nav,v)
                if vol>volcap-.0002 or tail>.0499:continue
                legal=True
                if u>current or (c==two and inverse_check):current=u;choice=n
            if choice==0:return ('효용' if legal else '변동성·CVaR'),0
            filled=choice*f//100
            if not filled:return '정수미달',0
            vol,tail,_=portfolio(i,{**owned,c:filled*o},nav-fee*filled*o)
            if vol>volcap or tail>.05:return '체결후한도',0
            assert c==long and allow_long or c==two and b.mirror[i] and not scope
            assert buy(c,'상승2배' if c==long else '인버스2배',choice*o*(1+fee)+.00001)
            assert log[-1]['qty']==filled and -log[-1]['flow']<=residual+.001
            return '매수',filled
        if target:
            status,n=fund_order(target)
            dailylog.append(dict(**head,date=dates[t],signal=dates[i],target=target,status=status,residual=residual,qty=n,stockorders=len(fills)))
        elif use and b.mirror[i] and scope:
            dailylog.append(dict(**head,date=dates[t],signal=dates[i],target=two,status='개별주우선',residual=residual,qty=0,stockorders=len(fills)))
        assert cash>=-.001 and len(set(pos)&funds)<=1 and len(pos)<=10
        for c in list(pos):
            for lot in list(pos[c]['lots']):
                if bars[c][t][2]<=lot[1]:sell(c,lot,lot[1],'손절')
        vals={c:sum(l[0]for l in h['lots'])*bars[c][t][3]for c,h in pos.items()}
        v=sum(vals.values());last=cash+v;peak=max(peak,last)
        long_w.append(100*vals.get(long,0)/last);short_w.append(100*vals.get(two,0)/last)
        weight.append(100*v/last);path.append(cash+v*(1-fee))
        if halt<0 and last<=(restart*.98 if reduced else peak*.95):halt=t
        elif halt<0 and reduced and last>.97*peak:reduced=False
    for c in list(pos):
        for lot in list(pos[c]['lots']):sell(c,lot,bars[c][t][3],'종료')
    assert abs(cash-path[-1])<.001 and abs(cash-CAP-sum(x['proceeds']-x['paid'] for x in trades))<.001
    z=dict(**head,end=dates[end],phase=reg[s-1],trades=len(trades),weight=mean(weight),long=mean(long_w),inverse=mean(short_w),
        longpnl=sum(x['flow'] for x in log if x['code']==long)/1e6,shortpnl=sum(x['flow'] for x in log if x['code']==two)/1e6,
        **{'r'+str(k):100*(path[k]/CAP-1)for k in (3,5,8)},idx=100*(I[end]/I[s-1]-1),mdd=dd(path),idxdd=dd(I[s-1:end+1]),**recovery(path),
        **{'day'+str(k):v for k,v in enumerate(path[1:],1)})
    return z,log,trades,dailylog

def recovery(path):
    peak=path[0];loss=0;h=0;trough=0;prior=peak
    for j,v in enumerate(path):
        if v>=peak:peak=v;h=j
        if 1-v/peak>loss:
            loss=1-v/peak;trough=j;prior=peak;high=h
    if not loss:return dict(status='무낙폭',peak='',low='',restore='',duration='',follow='')
    end=next((j for j in range(trough+1,len(path)) if path[j]>=prior),None)
    return dict(status='회복' if end else '미회복',peak=high,low=trough,restore=end or '',duration=end-trough if end else '',follow=len(path)-trough-1)
def measure(windows,closed):
    risk=[x for x in windows if x['status']!='무낙폭'];rec=[x['duration']for x in risk if x['status']=='회복']
    win=[x for x in closed if x>0];loss=[x for x in closed if x<0]
    def part(sign):
        a=[x for x in windows if x['idx']*sign>0]
        return 100*sum(x['r8']for x in a)/sum(x['idx']for x in a)
    return dict(n=len(windows),r8=mean(x['r8']for x in windows),index=mean(x['idx']for x in windows),trade=mean(closed),
        ratio=mean(win)/-mean(loss),win=100*len(win)/len(closed),up=part(1),down=part(-1),defense=100-part(-1),
        draw=len(risk),recovered=len(rec),unrecovered=len(risk)-len(rec),unrate=100*(1-len(rec)/len(risk)),
        duration=median(rec)if rec else '',mean_days=mean(rec)if rec else '',lastlow=sum(x['low']==8 for x in risk),
        avgdd=mean(x['mdd']for x in windows),worst=max(x['mdd']for x in windows),weight=mean(x['weight']for x in windows))
def worker(job):
    arm,f=job;prefix=arm+str(f)+'_'
    ref={x['start']:x for x in b.pinned(prior/(prefix+'windows.csv')) if x['test']=='1.25'}
    assert len(ref)==674
    if phase_mode:control=[float(x['r8'])for x in b.pinned(out.parent/(prefix+'summary.csv')) if x['cap']=='1'and x['vol']=='15']
    summary=[];results=[];ledger=[];diag=[];daily=[]
    for cap,v in product(list(multipliers) if phase_mode else ([1] if inverse_check else [1,1.25,1.5,2]),[15,30] if inverse_check else [15,20,25,30]):
        for use in (False,True):
            group=[];closed=[];log=[];dec=[]
            for s in starts:
                x,y,h,d=run(s,s+7,arm,f,cap,v/100,use)
                if cap==1 and v==15 and not use:
                    for k in ('weight','r8','mdd',*['day'+str(j)for j in range(1,9)]):
                        assert abs(float(ref[x['start']][k])-x[k])<1e-5,(k,x,ref[x['start']])
                group.append(x);log.extend(y);closed.extend(z['ret']for z in h);dec.extend(d)
            z=measure(group,closed)
            def avg(k):return mean(x[k] for x in group)
            z.update(arm=arm,fill=f,cap=cap,vol=v,etf=int(use),r3=avg('r3'),r5=avg('r5'),med=median(x['r8']for x in group),
                meddd=median(x['mdd'] for x in group),hit5=sum(x['r8']>=5 for x in group),hit10=sum(x['r8']>=10 for x in group),
                cash=sum(x['trades']==0 for x in group),long=avg('long'),inverse=avg('inverse'),stock=avg('weight')-avg('long')-avg('inverse'),
                longpnl=avg('longpnl'),shortpnl=avg('shortpnl'),excess=avg('r8')-avg('idx'))
            for c in (long,two):
                subset=[x for x in log if x['code']==c and x['flow']<0]
                z[c]=len(subset);z[c+'_days']=len({x['date']for x in subset})
                z[c+'_wins']=len({x['start']for x in subset})
                z[c+'_status']=json.dumps(Counter(x['status']for x in dec if x['target']==c),ensure_ascii=False)
            z['etf_delta']=z['r8']-summary[-1]['r8'] if use else 0
            z['stock_delta']=z['etf_delta']-z['longpnl']-z['shortpnl']
            z['delta']=z['r8']-control[int(use)] if phase_mode else z['r8']-summary[int(use)]['r8'] if len(summary)>=2 else 0
            summary.append(z);results.extend(group);ledger.extend(log);daily.extend(dec)
        if cap==1 and v==15:print(arm,f,'matched',z['r8'],z['122630'],z['252670'],flush=True)
    for name,g in [('summary',summary),('windows',results),('ledger',ledger),('etf',daily)]:save(prefix+name,g)
    print(arm,f,'done',max(x['r8']for x in summary),flush=True)
if __name__=='__main__':
    from concurrent.futures import ProcessPoolExecutor
    (out/'inputs.json').write_text(json.dumps(b.used,ensure_ascii=False,indent=2),encoding='utf8')
    with ProcessPoolExecutor(max_workers=4)as executor:
        list(executor.map(worker,[(a,f)for a in ('현행','완화')for f in (100,95)]))

