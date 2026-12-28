"""From ai_training_backtest run python -X utf8 experiments/14차_거래위험_단계완화/steps.py."""
import sys,csv,math,json,gzip
from pathlib import Path
from statistics import mean,median
from collections import defaultdict,Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'14차_04_강한하락_인버스편입'))
import replay as b
from replay import reg,bars,dates,master,pool,atr,av,dn,fee,CAP,I,starts,normal
out=Path('results/comparisons/14차_거래위험_단계완화')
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
src=Path('공용데이터/세부국면/시장관측.csv')
assert hashlib.sha256(src.read_bytes()).hexdigest()==next(b.readcsv(src.parent/'자료목록.csv'))['SHA256']
raw={x['Date'].replace('-',''):x for x in b.pinned(src)}
assert list(raw)==dates
prior=Path('results/comparisons/14차_04_스윙매수확대')/'완화'
prev={(x['arm'],x['fill'],x['start']):x for x in b.pinned(prior/'windows.csv') if x['arm'] in ('현행','갭7횡보60일반세부')}
one,two='114800','252670'
funds={one,two}
short=diagnostic=stress=False
state={};labels={r['signal']:r for r in b.pinned(Path('results/diagnostics/14차_세부국면_674/windows.csv'))}
for i,t in st.items():
    d=dates[i];x=raw[d]
    assert x['동력']=='미확인' and abs(float(x['종가'])-I[i])<.001
    if x['비율기준일']:assert x['비율기준일'].replace('-','')<=dates[i-2]
    def pct(k):return float(x[k]) if x[k] else None
    cap=pct('상위10기여율');sector=pct('최대업종기여율');u=pct('업종미확인비중')
    large=cap is not None and cap>=50
    industry=sector is not None and sector>=50
    unknown=sector is None or cap is None or (not industry and (u is None or sector+u>=50))
    focus='미확인' if unknown else '동시 집중' if large and industry else '대형주만 집중' if large else '업종만 집중' if industry else '양쪽 비집중'
    width=x['시장폭분류'].replace('전반적','전반적 ')
    mood=x['심리'];rec=x['회복단계']
    if d in labels:
        y=labels[d]
        if y['시장 심리']=='미확인':mood='미확인'
        assert y['시장 폭']==width and y['쏠림 조합']==focus and y['시장 심리']==mood and y['급락 후 회복']==rec,d
    broad=width=='전반적 하락';recover=rec in ('기술적 반등','추세 회복')
    deep=1-I[i]/max(I[i-59:i+1])
    cross=I[i-1]<=b.ma(I,i-1,5) and I[i]>b.ma(I,i,5)
    low=I[i]<min(I[i-5:i])
    falling=pct('하락비율')
    reason='';target=''
    if reg[i]!='강한 하락':reason='국면종료'
    elif recover or cross or I[i]>=I[i-1]*1.03:reason='반등'
    elif mood=='패닉' or deep>=.15:reason='급락'
    elif not b.mirror[i]:reason='역배열종료'
    elif broad and low and falling is not None and falling>=60 and mood in ('정상','공포') and rec=='하락 지속':target=two
    else:target=one
    state[i]=dict(signal=d,date=dates[i+1],regime=reg[i],sub=t['phase'],width=width,focus=focus,mood=mood,recovery=rec,
        driver=x['동력'],proxy=x['대체동력'],flag=x['주가대조주의'],down=falling,dd=deep*100,low=int(low),cross=int(cross),
        target=target,why=reason,mirror=int(b.mirror[i]))
assert len(state)==681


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
def method(i):
    z=state[i];m=z['mood'];r=z['recovery']
    if m=='패닉':return '패닉현금'
    if reg[i]=='강한 하락':return '강한하락'
    if m=='공포' and r not in ('기술적 반등','추세 회복'):return '공포대기'
    if m=='과열':return '과열눌림'
    if reg[i]=='조정' or m=='공포':
        return '반등회복' if r in ('기술적 반등','추세 회복') else '독립강세'
    if reg[i]=='횡보':return '횡보지지'
    if z['focus']in ('대형주만 집중','업종만 집중','동시 집중'):return '집중돌파'
    if z['width']=='전반적 상승':return '확산상승'
    return '혼재상승'
@lru_cache(None)
def signals(i,mode):
    picks=dict(b.selected[i])
    if mode and reg[i]=='횡보':picks.update({c:r for c,r in extra[i].items()if rs[i,c]>=.6})
    if mode!=2:return picks
    m=method(i);z=state[i]
    if m in ('패닉현금','강한하락','공포대기'):return {}
    if m in ('반등회복','독립강세'):picks.update(extra[i])
    routes={}
    for c,r in picks.items():
        a=bars[c];p=a[i][3];u=pool[i][c];score=rs[i,c]
        if m=='독립강세':
            if u['leader']=='True' and p>max(a[i-20][3],a[i-60][3]) and score>=.8:routes[c]='독립강세'
        elif m=='반등회복':
            if score>=.6 and p>a[i-1][1] and p>sum(a[j][3]for j in range(i-9,i+1))/10:routes[c]='반등'
        elif m=='과열눌림':
            if r=='눌림':routes[c]=r
        elif m=='집중돌파':
            if r!='눌림' and (u['breakout']=='True' or score>=.8):routes[c]='돌파' if u['breakout']=='True' else r
        elif m=='횡보지지':
            if r=='눌림' or (score>=.6 and (a[i][2]<=sum(a[j][3]for j in range(i-19,i+1))/20 or score>=.8)):routes[c]=r
        elif m=='확산상승' or r=='눌림' or score>=.6:routes[c]=r
    return dict(sorted(routes.items(),key=lambda item:item[1]!='돌파'))
def nav_at(t,pos,cash):
    return cash+sum(bars[c][t][0]*sum(l[0]for l in h['lots'])for c,h in pos.items())
def risk_at(t,pos):
    return {c:sum(l[0]*max(0,bars[c][t][0]-l[1])for l in h['lots'])for c,h in pos.items()}
def mult(c,s):return s*2 if c in funds else s+(.05 if stress else 0)
def run(s,end,arm,f,multiple):
    off={'거래'} if multiple is None else set()
    global stress
    stress='기업' in off
    skip_trim='보유감액' in off
    skip_vol='변동성' in off;skip_tail='CVaR' in off
    mode=0 if arm.startswith('현행') else 1 if arm.startswith('완화') else 2
    soft=mode>0;act=mode==2;use=arm.endswith('ETF');proxy=arm=='동력대용ETF'
    peak=CAP;halt=-10;restart=0;reduced=False;last=CAP
    cash=CAP;pos={};path=[cash];weight=[];log=[];trades=[];first=0;record=[];trimmed=False
    head=dict(arm=arm,fill=f,start=dates[s])
    def event(c,reason,px,q,flow):
        log.append(dict(**head,date=dates[t],signal=dates[i],phase=z['sub'],method=method(i) if act else arm,code=c,reason=reason,price=px,qty=q,flow=flow))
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
        i=t-1;z=state[i];sold=set();cand={};blocked=[];startlog=len(log)
        width=z['width'];mood=z['mood'];rec=z['recovery']
        panic=mood=='패닉';hot=mood in ('공포','과열')
        broad=width=='전반적 하락';restore=rec in ('기술적 반등','추세 회복')
        falling=rec=='하락 지속'
        caution=hot or (broad and falling)
        concentrated=z['focus']in ('동시 집중','대형주만 집중','업종만 집중')
        before=next((c for c in pos if c in funds),'')
        strong,account,shock,budget=limit(i);m=method(i)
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
                if act and (m not in ('집중돌파','확산상승','혼재상승') or (m=='집중돌파' and r!='돌파') or (m=='혼재상승' and rs[i,c]<.8)):
                    deny(c,'증액국면');continue
                if bars[c][i][3]*(1-fee)*sum(v[0]for v in h['lots'])<=sum(v[2]for v in h['lots']):continue
            scope[c]=r
        target=z['target'] if use and not scope else ''
        why='개별주우선' if scope else z['why']
        if act and not scope and use and z['target'] and mood=='공포' and not z['low']:target=one
        for c in list(pos):
            o=bars[c][t][0];assert min(bars[c][t][:5])>0
            for lot in list(pos[c]['lots']):
                if o<=lot[1]:sell(c,lot,o,'갭손절')
                elif bars[c][i][3]<av[c,i]:sell(c,lot,o,'60일선')
                elif c in funds and c!=target:sell(c,lot,o,'전환매도' if target else why)
                elif c not in funds and act and (panic or reg[i]=='강한 하락'):sell(c,lot,o,'패닉청산' if panic else '강한하락청산')
                elif c not in funds and act and pos[c]['route']=='반등' and bars[c][i][3]<sum(bars[c][j][3]for j in range(i-4,i+1))/5:sell(c,lot,o,'반등실패')
                elif c not in funds and act and caution and not trimmed:
                    fac=bars[c][t][7];cut=math.floor(round(lot[0]*fac)/2)
                    if cut:sell(c,lot,o,'경계감액',cut/fac)
        trimmed=caution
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
                if risk>.005*nav:shrink(c,1-.00499*nav/risk,'종목위험감액')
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
            scales=[impact/budget,0 if skip_vol else vol/.15,0 if skip_tail else tail/.05,0 if '업종'in off else max(industry.values())/.30]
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
            if '종목수'not in off and len(set(pos)|set(cand)|{c})>10:deny(c,'종목수');continue
            w=1+rs[i,c] if soft else 1
            if soft and (st[i]['narrow']=='True' or z['sub'] in ('하락전환D','강한 하락') or broad):w*=1+rs[i,c]
            if act and r=='돌파':w*=2 if z['focus']=='동시 집중' else 1.5
            cand[c]=(r,w)
        rate=1.
        if act:
            if m in ('반등회복','독립강세','과열눌림'):rate=.50
            elif m in ('횡보지지','혼재상승'):rate=.75
            if proxy and z['proxy'] in ('혼합하락','배수하락'):rate*=.8
        status=why if use else '비교제외'
        if target:
            c=target
            if c in pos:status='보유'
            elif stop:status='중단'
            elif c in sold:status='재진입금지'
            elif before and any(x['reason']in ('갭손절','60일선') and x['code']==before for x in log[startlog:]):status='청산우선'
            elif bars[c][t][0]>1.03*bars[c][i][3] or bars[c][t][0]<=av[c,i]:status='가격제외'
            elif len(pos)>=10:status='종목수'
            else:
                assert not scope and not cand and (not before or before in sold)
                status='전환매수' if before else '인버스신규'
                cand[c]=(status,1);rate=1
        used=risk_at(t,pos);available=nav*(1 if '여유'in off else .998)
        room=account*available-sum(used.values())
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
            per=((.010 if add else .009) if strong else .005)*(multiple or 1)
            o=bars[c][t][0];distance=2*atr[c,i]/o
            limits={'현금':cash*w/total/(1+fee),'종목':pc*available-amounts.get(c,0),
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
                if (not skip_vol and vol>.1498) or (not skip_tail and tail>.0499):
                    miss='이력부족' if vol>=99 else '변동성+CVaR' if vol>.1498 and tail>.0499 else '변동성' if vol>.1498 else 'CVaR'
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
                if (not skip_vol and vol>.15) or (not skip_tail and tail>.05):fills.clear();block['체결후한도']+=1
            else:block['효용' if legal else '변동또는이력']+=1
            for c in fills:
                assert buy(c,cand[c][0],proposals[c]*alpha*(1+fee))
        if target in cand and target not in fills:status='수량또는효용'
        assert cash>-.001 and len(set(pos)&funds)<=1 and ('종목수'in off or len(pos)<=10)
        amounts=holdings();nav=cash+sum(amounts.values())
        risk=risk_at(t,pos);impact=sum(v*mult(c,shock)for c,v in amounts.items())/nav
        for c in list(pos):
            for lot in list(pos[c]['lots']):
                if bars[c][t][2]<=lot[1]:sell(c,lot,lot[1],'손절')
        v=sum(q*bars[c][t][3] for c,h in pos.items()for q,_,_ in h['lots'])
        weight.append(100*v/(v+cash));path.append(cash+v*(1-fee))
        last=cash+v;peak=max(peak,last)
        if '누적' not in off and halt<0 and last<=(restart*.98 if reduced else peak*.95):halt=t
        elif halt<0 and reduced and last>.97*peak:reduced=False
        placed={r['code']:r for r in log[startlog:] if r['flow']<0}
        assert set(placed)==set(fills)
        if scope:
            for c in scope:
                if c in denied:why=denied[c]
                elif not alpha:why='효용' if legal else fail+'차단'
                elif c not in fills:why='체결후한도' if block['체결후한도'] else '정수미달'
                elif alpha<1:why='효용축소' if fulllegal else fail+'축소'
                else:why=bound[c]
                evidence.append(dict(**head,test=tag,date=dates[t],signal=dates[i],code=c,route=scope[c],bound=bound.get(c,''),last=why,alpha=alpha,raw_units=proposals.get(c,0)*alpha/(bars[c][t][0]/bars[c][t][7]) if c in proposals else 0,paid=-placed[c]['flow']if c in placed else 0,qty=placed[c]['qty']if c in placed else 0,**{k:caps.get(c,{}).get(k,'')for k in ['현금','거래','계좌','종목','업종','충격']}))
        status='보유' if v else '당일청산' if placed else '신호없음' if not picks else '증액부적격' if not scope else '조건제외' if all(denied.get(c)in ('가격','매도등')for c in scope) else '주문제약'
        record.append(dict(**head,date=dates[t],status=status,weight=weight[-1],signal=len(picks),scope=len(scope),buy=len(placed),blocked=sum(block.values()),stop=stop,daystop=daily_stop,reduced=reduced,nav=path[-1]))
    for c in list(pos):
        for lot in list(pos[c]['lots']):sell(c,lot,bars[c][t][3],'종료')
    assert abs(cash-path[-1])<.001 and abs(cash-CAP-sum(x['proceeds']-x['paid'] for x in trades))<.001
    z=dict(**head,end=dates[end],method=method(s-1),phase=reg[s-1],sub=st[s-1]['phase'],first=first,trades=len(trades),weight=mean(weight),
           **{'r'+str(k):100*(path[k]/CAP-1)for k in (3,5,8)},r=100*(cash/CAP-1),idx=100*(I[end]/I[s-1]-1),
           mdd=dd(path),idxdd=dd(I[s-1:end+1]))
    return z,log,trades,record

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
    global evidence,tag
    arm,f=job;prefix=arm+str(f)+'_'
    old=Path('results/comparisons/14차_위험한도_비중분해')
    refs={(x['test'],x['start']):x for x in b.readcsv(old/(prefix+'windows.csv')) if x['test']in ('복원','거래')}
    assert len(refs)==1348
    evidence=[];summary=[];rows=[];ledger=[];recent={}
    for multiple in [1,1.25,1.5,2,2.5,3,None]:
        tag=str(multiple)if multiple else '해제'
        windows=[];closed=[];cuts=Counter();buys=Counter()
        for s in starts:
            x,y,h,d=run(s,s+7,arm,f,multiple)
            path=[CAP]+[t['nav']for t in d]
            x.update(test=tag,**recovery(path),**{'day'+str(j):v for j,v in enumerate(path[1:],1)})
            assert abs(100*(path[-1]/CAP-1)-x['r8'])<1e-8
            if multiple in (1,None):
                r=refs['복원' if multiple else '거래',dates[s]]
                for k,k2 in [('r8','r8'),('weight','weight'),('mdd','dd')]:assert abs(float(r[k2])-x[k])<1e-7
            closed.extend(v['ret']for v in h);windows.append(x)
            cuts.update(v['reason']for v in y if v['reason'].endswith('감액'))
            buys.update(v['reason']for v in y if v['flow']<0)
            ledger.extend(dict(test=tag,**v)for v in y)
        rows.extend(windows)
        z=measure(windows,closed)
        final=Counter(x['last']for x in evidence if x['test']==tag and x['paid']>0)
        blocked=Counter(x['last']for x in evidence if x['test']==tag and not x['paid'])
        assert sum(buys.values())==sum(final.values())
        z.update(arm=arm,fill=f,test=tag,ordinary=.5*multiple if multiple else '',strong=.9*multiple if multiple else '',add=multiple or '',
                 buys=sum(buys.values()),scale=buys['추가']+buys['보충'],cuts=sum(cuts.values()),trim=cuts['종목위험감액'],blocked=sum(blocked.values()),
                 final=json.dumps(final,ensure_ascii=False),denied=json.dumps(blocked,ensure_ascii=False))
        for k in ['weight','r8','avgdd','worst','unrate']:
            z['delta_'+k]=z[k]-summary[0][k] if summary else 0
            z['step_'+k]=z[k]-summary[-1][k] if summary else 0
        summary.append(z)
    for name,records in [('windows',rows),('summary',summary),('orders',evidence),('ledger',ledger)]:save(prefix+name,records)
    print(arm,f,[(r['test'],round(r['weight'],3),round(r['r8'],5),round(r['unrate'],2))for r in summary],flush=True)
if __name__=='__main__':
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(max_workers=4)as executor:
        list(executor.map(worker,[(a,f)for a in ('현행','완화')for f in (100,95)]))

