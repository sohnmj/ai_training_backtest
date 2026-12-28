"""From ai_training_backtest run python -X utf8 experiments/14차_04_스윙매수확대/expand.py."""
import sys,csv,math,json,gzip
from pathlib import Path
from statistics import mean,median
from collections import defaultdict,Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'14차_04_강한하락_인버스편입'))
import replay as b
from replay import reg,bars,dates,master,pool,atr,av,dn,fee,CAP,I,starts,normal
out=Path('results/comparisons/14차_04_스윙매수확대')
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
tests={'현행':'','주도주갭':'lg','갭':'g','시가60':'m','주도주국면':'r','증액국면':'a','증액횟수':'n',
       '상대강도':'w','세부배정':'w s','갭국면':'g r','주도주갭국면':'lg r',
       '횡보개방':'h','횡보갭증액세부':'h g a w s','횡보갭반복세부':'h g a n w s',
       '갭증액':'g a','갭세부':'g w s','갭증액강도':'g a w','갭증액세부':'g a w s','갭증액횟수세부':'g a n w s',
       '신규확대':'r g m','전체해제':'r g m a n','전체해제강도':'r g m a n w','전체해제세부':'r g m a n w s'}
if '--moderate' in sys.argv:
    out=out/'완화';out.mkdir(exist_ok=True)
    tests={'현행':'','상대강도':'w','세부배정':'w s','갭5':'g5','갭7':'g7','횡보80':'h80','횡보60':'h60','일반증액':'u',
           '갭5일반':'g5 u','갭7일반':'g7 u'}
    for gap in ('g5','g7'):
        for cutoff in ('h80','h60'):
            label='갭'+gap[1]+'횡보'+cutoff[1:]
            tests[label+'일반']=gap+' '+cutoff+' u'
            tests[label+'일반세부']=gap+' '+cutoff+' u w s'
tests={k:set(v.split())for k,v in tests.items()}
def run(s,end,arm,f,cont=False):
    cfg=tests[arm];cash=CAP;pos={};path=[cash];weight=[];log=[];trades=[];first=0
    head=dict(arm=arm,fill=f,start=dates[s])
    def event(c,reason,px,q,flow):
        log.append(dict(**head,date=dates[t],signal=dates[i],phase=st[i]['phase'],code=c,reason=reason,price=px,qty=q,flow=flow))
    def sell(c,lot,px,reason):
        nonlocal cash
        p=pos[c];v=lot[0]*px*(1-fee);cash+=v;p['proceeds']+=v;p['lots'].remove(lot)
        event(c,reason,px,lot[0],v)
        if not p['lots']:
            trades.append(dict(**head,code=c,entry=p['entry'],exit=dates[t],reason=reason,paid=p['paid'],proceeds=p['proceeds'],ret=(p['proceeds']/p['paid']-1)*100))
            del pos[c]
        sold.add(c)
    for t in range(s,end+1):
        i=t-1;sold=set();cand={}
        for c in list(pos):
            o=bars[c][t][0];assert min(bars[c][t][:5])>0
            for lot in list(pos[c]['lots']):
                if o<=lot[1]:sell(c,lot,o,'갭손절')
                elif bars[c][i][3]<av[c,i]:sell(c,lot,o,'60일선')
        picks=b.selected[i]
        if 'r'in cfg or ('h'in cfg and reg[i]=='횡보'):picks={**picks,**extra[i]}
        if reg[i]=='횡보' and cfg & {'h80','h60'}:
            floor=.8 if 'h80'in cfg else .6
            picks={**picks,**{c:r for c,r in extra[i].items() if rs[i,c]>=floor}}
        for c,route in picks.items():
            bar=bars[c].get(t)
            if c in sold or not bar or min(bar[:5])<=0 or bar[8]:continue
            o=bar[0];p=bars[c][i][3]
            if c in pos:
                h=pos[c]
                if route=='눌림' or ('a' not in cfg and reg[i]!='강한 상승' and not ('u'in cfg and reg[i]=='일반 상승')) or (h['added'] and 'n'not in cfg):continue
                if min(o,p)*(1-fee)*sum(x[0]for x in h['lots'])<=sum(x[2]for x in h['lots']):continue
            ceiling=1.05 if 'g5'in cfg else 1.07 if 'g7'in cfg else 1.03
            if o>p*ceiling and 'g'not in cfg and not ('lg'in cfg and route!='눌림' and c not in pos):continue
            if o<=av[c,i] and 'm'not in cfg:continue
            w=1+rs[i,c] if 'w'in cfg else 1
            if 's'in cfg:
                state=st[i]
                focus=(state['narrow']=='True' or state['phase'] in ('하락전환D','강한 하락') or state['width']=='전반적 하락')
                if focus:w*=1+rs[i,c]
            cand[c]=(route,w)
        total=sum(y for _,y in cand.values());avail=cash
        for c,(route,w) in cand.items():
            o=bars[c][t][0];fac=bars[c][t][7]
            n=math.floor((avail*w/total)/(o/fac*(1+fee)))*f//100
            if not n:continue
            assert (i,c)in master and float(master[i,c]['score'])>=65
            q=n/fac;cost=o*q*(1+fee)
            if c in pos:
                reason='보충' if pos[c]['route']=='눌림' else '추가'
                pos[c]['added']=True
            else:
                reason=route;pos[c]=dict(entry=dates[t],route=route,lots=[],paid=0,proceeds=0,added=False)
            pos[c]['lots'].append((q,o-2*atr[c,i],cost))
            pos[c]['paid']+=cost;cash-=cost;event(c,reason,o,q,-cost)
            if t==s:first=1
        assert cash>-.001
        for c in list(pos):
            for lot in list(pos[c]['lots']):
                if bars[c][t][2]<=lot[1]:sell(c,lot,lot[1],'손절')
        v=sum(q*bars[c][t][3] for c,h in pos.items()for q,_,_ in h['lots'])
        weight.append(100*v/(v+cash));path.append(cash+v*(1-fee))
    for c in list(pos):
        for lot in list(pos[c]['lots']):sell(c,lot,bars[c][t][3],'종료')
    assert abs(cash-path[-1])<.001 and abs(cash-CAP-sum(x['proceeds']-x['paid'] for x in trades))<.001
    if arm=='현행' and not cont:
        assert all(abs(float(b.ref[dates[s],f]['day'+str(k)])-v)<.001 for k,v in enumerate(path[1:],1))
    z=dict(**head,end=dates[end],phase=reg[s-1],sub=st[s-1]['phase'],first=first,trades=len(trades),weight=mean(weight),
           **{'r'+str(k):100*(path[k]/CAP-1)for k in (3,5,8)},r=100*(cash/CAP-1),idx=100*(I[end]/I[s-1]-1),
           mdd=dd(path),idxdd=dd(I[s-1:end+1]))
    return z,log,trades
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
        up=part(up),down=part(dn),defense=100-part(dn)if dn else None,worst=max(x['mdd']for x in z),meddd=median(x['mdd']for x in z),
        idxworst=max(x['idxdd']for x in z),idxmeddd=median(x['idxdd']for x in z),r3=avg(z,'r3'),r5=avg(z,'r5'),med=median(x['r']for x in z),
        hit5=sum(x['r']>=5 for x in z),hit10=sum(x['r']>=10 for x in z),no_buy=100*sum(not x['trades']for x in z)/len(z),
        weight=avg(z,'weight'),trades=len(tr),buys=sum(count.values()),new=sum((count-old).values()),lost=sum((old-count).values()),
        positive=len(up),negative=len(dn),first=sum(x['first']for x in z),wins=len(gain),losses=len(loss),carry=c['r'] if group=='전체' else None))
for f in (100,95):
    for arm in tests:
        a=[];l=[];tr=[]
        for s in starts:
            x,y,h=run(s,s+7,arm,f)
            a.append(x);l.extend(y);tr.extend(h)
        if arm=='현행':
            ref={x['start']:x['r']for x in a}
            refbuys=Counter((x['start'],x['date'],x['code'])for x in l if x['flow']<0)
        c,cl,ct=run(min(starts),b.N-1,arm,f,True)
        continuous.append(c);carry.extend(cl)
        for group in ['전체','강한 상승','일반 상승','횡보','조정','조정J','하락전환D','강한 하락','2024','2025','2026']:
            z=[x for x in a if group in ('전체',x['phase'],x['sub'],x['start'][:4])]
            groupdates={x['start']for x in z}
            summarize(group,z,[x for x in l if x['start']in groupdates],[x for x in tr if x['start']in groupdates])
        windows.extend(a);orders.extend(l);trades.extend(tr)
        print(f,arm,*(round(stats[-11][k],4)for k in ['r8','trade','ratio','win','up','down','defense','worst','carry','new','lost']),flush=True)
for name,rows in [('windows',windows),('orders',orders),('trades',trades),('summary',stats),('continuous',continuous),('carry_orders',carry)]:save(name,rows)
(out/'inputs.json').write_text(json.dumps(b.used,ensure_ascii=False,indent=2),encoding='utf8')

