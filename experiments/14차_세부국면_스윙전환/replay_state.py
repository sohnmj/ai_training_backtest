"""From ai_training_backtest run python -X utf8 experiments/14차_세부국면_스윙전환/replay_state.py."""
import sys,csv,math,json,gzip
from pathlib import Path
from statistics import mean,median
from collections import defaultdict,Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'14차_04_강한하락_인버스편입'))
import replay as b
from replay import reg,bars,dates,master,pool,atr,av,dn,fee,CAP,I,starts,normal
out=Path('results/comparisons/14차_세부국면_스윙전환')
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
A=['현행','현행ETF','완화','완화ETF','세부','세부ETF','실적대용ETF','진입만','배정만','감액만','청산만','진입배정']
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
save('signals',list(state.values()))
def run(s,end,arm,f,cont=False):
    soft=not arm.startswith('현행')
    act=arm.startswith(('세부','실적'));use=arm.endswith('ETF');proxy=arm=='실적대용ETF'
    entry=act or arm in ("진입만","진입배정");size=act or arm in ("배정만","진입배정");trim=act or arm=="감액만";exit_rule=act or arm=="청산만"
    cash=CAP;pos={};path=[cash];weight=[];log=[];trades=[];first=0;record=[];trimmed=False
    head=dict(arm=arm,fill=f,start=dates[s])
    def event(c,reason,px,q,flow):
        log.append(dict(**head,date=dates[t],signal=dates[i],phase=z['sub'],code=c,reason=reason,price=px,qty=q,flow=flow))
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
        picks=b.selected[i].copy()
        if soft and reg[i]=='횡보':
            picks.update({c:r for c,r in extra[i].items()if rs[i,c]>=.6})
        if entry and z['sub']=='조정J' and restore and not broad:
            picks.update({c:r for c,r in extra[i].items()if rs[i,c]>=.8})
        scope={}
        for c,r in picks.items():
            if c in pos:
                h=pos[c]
                if h['added'] or r=='눌림':continue
                if not (reg[i]=='강한 상승' or (soft and reg[i]=='일반 상승')):continue
                if bars[c][i][3]*(1-fee)*sum(v[0]for v in h['lots'])<=sum(v[2]for v in h['lots']):continue
            scope[c]=r
        # A risk or price veto must not create an inverse opportunity.
        target=z['target'] if use and not scope else ''
        why='개별주우선' if scope else z['why']
        for c in list(pos):
            o=bars[c][t][0];assert min(bars[c][t][:5])>0
            for lot in list(pos[c]['lots']):
                if o<=lot[1]:sell(c,lot,o,'갭손절')
                elif bars[c][i][3]<av[c,i]:sell(c,lot,o,'60일선')
                elif c in funds and c!=target:sell(c,lot,o,'전환매도' if target else why)
                elif c not in funds and exit_rule and panic:sell(c,lot,o,'패닉청산')
                elif c not in funds and trim and caution and not trimmed:
                    fac=bars[c][t][7];cut=math.floor(round(lot[0]*fac)/2)
                    if cut:sell(c,lot,o,'경계감액',cut/fac)
        trimmed=caution
        for c,r in scope.items():
            if entry and (panic or (caution and (c in pos or rs[i,c]<.8))):
                blocked.append(c);continue
            bar=bars[c].get(t)
            if c in sold or not bar or min(bar[:5])<=0 or bar[8]:continue
            o=bar[0];p=bars[c][i][3]
            if c in pos:
                h=pos[c]
                if min(o,p)*(1-fee)*sum(v[0]for v in h['lots'])<=sum(v[2]for v in h['lots']):continue
            if o>p*(1.07 if soft else 1.03) or o<=av[c,i]:continue
            w=1+rs[i,c] if soft else 1
            if soft and (st[i]['narrow']=='True' or z['sub'] in ('하락전환D','강한 하락') or broad):w*=1+rs[i,c]
            if size and concentrated and r!='눌림':
                w*=2 if z['focus']=='동시 집중' else 1.5
            cand[c]=(r,w)
        rate=1.0
        if size:
            if panic and entry:rate=0
            elif caution:rate=.50
            elif falling and width!='전반적 상승':rate=.75
            if proxy and z['proxy'] in ('혼합하락','배수하락'):rate*=.8
        total=sum(w for r,w in cand.values());avail=cash*rate
        for c,(r,w) in cand.items():buy(c,r,avail*w/total)
        status='비교제외'
        if use:
            c=target;status=why
            if c:
                assert not cand and not scope
                if c in pos:status='보유'
                elif c in sold:status='재진입금지'
                elif before and before not in sold:raise AssertionError('unsettled')
                elif before and any(x['reason']in ('갭손절','60일선') and x['code']==before for x in log[startlog:]):status='청산우선'
                elif bars[c][t][0]>1.03*bars[c][i][3]:status='갭제외'
                elif bars[c][t][0]<=av[c,i]:status='60일선제외'
                else:
                    status='전환매수' if before else '인버스신규'
                    if not buy(c,status,cash):status='잔액부족'
        assert cash>-.001 and len(set(pos)&funds)<=1
        for c in list(pos):
            for lot in list(pos[c]['lots']):
                if bars[c][t][2]<=lot[1]:sell(c,lot,lot[1],'손절')
        v=sum(q*bars[c][t][3] for c,h in pos.items()for q,_,_ in h['lots'])
        weight.append(100*v/(v+cash));path.append(cash+v*(1-fee))
        record.append(dict(**head,date=dates[t],signal=dates[i],rate=rate,scope=' '.join(scope),blocked=' '.join(blocked),candidates=' '.join(cand),before=before,target=target,status=status,nav=path[-1]))
    for c in list(pos):
        for lot in list(pos[c]['lots']):sell(c,lot,bars[c][t][3],'종료')
    assert abs(cash-path[-1])<.001 and abs(cash-CAP-sum(x['proceeds']-x['paid'] for x in trades))<.001
    if arm=='현행' and not cont:
        assert all(abs(float(b.ref[dates[s],f]['day'+str(k)])-v)<.001 for k,v in enumerate(path[1:],1))
    z=dict(**head,end=dates[end],phase=reg[s-1],sub=st[s-1]['phase'],first=first,trades=len(trades),weight=mean(weight),
           **{'r'+str(k):100*(path[k]/CAP-1)for k in (3,5,8)},r=100*(cash/CAP-1),idx=100*(I[end]/I[s-1]-1),
           mdd=dd(path),idxdd=dd(I[s-1:end+1]))
    return z,log,trades,record
windows=[];orders=[];trades=[];continuous=[];carry=[];stats=[]
def avg(g,k):return mean(x[k]for x in g)
def summarize(group,z,log,tr):
    if not z:return
    gain=[x['ret']for x in tr if x['ret']>0];loss=[x['ret']for x in tr if x['ret']<0]
    up=[x for x in z if x['idx']>0];dn=[x for x in z if x['idx']<0]
    def part(g):return 100*avg(g,'r')/avg(g,'idx') if g else None
    count=Counter((x['start'],x['date'],x['code']) for x in log if x['flow']<0)
    old=Counter({k:v for k,v in refbuys.items()if k[0]in groupdates})
    stats.append(dict(arm=arm,fill=f,group=group,n=len(z),r8=avg(z,'r'),delta=mean(x['r']-ref[x['start']]for x in z),idx=avg(z,'idx'),excess=avg(z,'r')-avg(z,'idx'),
        trade=avg(tr,'ret')if tr else None,ratio=mean(gain)/-mean(loss)if gain and loss else None,win=100*len(gain)/len(tr)if tr else None,
        up=part(up),down=part(dn),defense=100-part(dn)if dn else None,avgdd=avg(z,'mdd'),idxavgdd=avg(z,'idxdd'),worst=max(x['mdd']for x in z),meddd=median(x['mdd']for x in z),
        idxworst=max(x['idxdd']for x in z),idxmeddd=median(x['idxdd']for x in z),r3=avg(z,'r3'),r5=avg(z,'r5'),med=median(x['r']for x in z),
        hit5=sum(x['r']>=5 for x in z),hit10=sum(x['r']>=10 for x in z),no_buy=100*sum(not x['trades']for x in z)/len(z),
        weight=avg(z,'weight'),trades=len(tr),buys=sum(count.values()),new=sum((count-old).values()),lost=sum((old-count).values()),
        positive=len(up),negative=len(dn),first=sum(x['first']for x in z),wins=len(gain),losses=len(loss),carry=c['r'] if group=='전체' else None))
daily=[]
for f in (100,95):
    for arm in A:
        a=[];l=[];tr=[]
        for s in starts:
            x,y,h,rec=run(s,s+7,arm,f)
            daily.extend(rec)
            if arm in ('현행','완화'):
                q=prev['현행' if arm=='현행' else '갭7횡보60일반세부',str(f),dates[s]]
                for k in ('r3','r5','r8','mdd','weight'):assert abs(float(q[k])-x[k])<1e-7,(k,x,q)
            for k in ('width','focus','mood','recovery','driver','proxy','flag'):x[k]=state[s-1][k]
            a.append(x);l.extend(y);tr.extend(h)
        if arm=='현행':
            ref={x['start']:x['r']for x in a}
            refbuys=Counter((x['start'],x['date'],x['code'])for x in l if x['flow']<0)
        c,cl,ct,_=run(min(starts),b.N-1,arm,f,True)
        continuous.append(c);carry.extend(cl)
        for group in ['전체','강한 상승','일반 상승','횡보','조정','조정J','하락전환D','강한 하락','2024','2025','2026']:
            z=[x for x in a if group in ('전체',x['phase'],x['sub'],x['start'][:4])]
            groupdates={x['start']for x in z}
            summarize(group,z,[x for x in l if x['start']in groupdates],[x for x in tr if x['start']in groupdates])
        windows.extend(a);orders.extend(l);trades.extend(tr)
        print(f,arm,*(round(stats[-11][k],4)for k in ['r8','trade','ratio','win','up','down','defense','worst','carry','new','lost']),flush=True)
for name,rows in [('daily',daily),('windows',windows),('orders',orders),('trades',trades),('summary',stats),('continuous',continuous),('carry_orders',carry)]:save(name,rows)
(out/'inputs.json').write_text(json.dumps(b.used,ensure_ascii=False,indent=2),encoding='utf8')

