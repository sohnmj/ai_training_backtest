"""Relaxed 90% stocks plus 116 inverse timing. Use the bundled 116 snapshot."""
import sys,math,csv,json,inspect
from collections import Counter,defaultdict
from pathlib import Path
from statistics import mean
sys.dont_write_bytecode=True
import soft_inverse as inv
from soft_inverse import sc,m,b
prior=inv.out/'기대효용해제'
out=inv.out/'116_진입전환청산'
prog=Path(__file__).resolve().parent/'offline116'
sys.path.insert(0,str(prog/'종목자료'))
import ETF전략 as E, ETF시세 as Q, ETF계획 as P
src=m.out.parent/'14차_강한하락_인버스'
pin=json.loads((src/'inputs.json').read_text(encoding='utf8'))['sources']
sources={}
def check(p):
    sha=b.digest(p)
    if p.name in pin and p.name!='windows.csv':assert sha==pin[p.name],p.name
    sources[str(p)]=sha
    return p
for name in ('ETF전략','ETF시세','ETF계획','장세116','운용기준'):
    check(prog/'종목자료'/(name+'.py'))
pins=json.loads((prior/'inputs.json').read_text(encoding='utf8'))
for f0 in [m.__file__,b.__file__,sc.__file__,inv.__file__]:
    # Historical manifests contain absolute Windows paths from the original checkout.
    relative = Path(f0).resolve().relative_to(Path.cwd()).as_posix()
    expected = {v for k, v in pins.items() if k.replace(chr(92), '/').endswith('/' + relative)}
    assert expected == {b.digest(check(Path(f0)))}, relative
E.FEE=m.fee
assert E.FEE==.0015 and m.CAP==100000000
obs=list(b.read(check(Path('공용데이터/세부국면/시장관측.csv'))))
days=[x['Date'] for x in obs]
assert [v.replace('-','')for v in days]==m.dates
bars={}
for code in E.INV:
    raw=list(b.read(check(src/(code+'_2022-2026.csv'))))
    assert [x['date'] for x in raw]==days
    bars[code]=[q for _,q in Q.quote_series((x['date'],*[int(x[k]) for k in 'ohlcv'])for x in raw)]
hist=[];env={}
for i in range(139,len(days)):
    t=Q._trend(m.I[i-139:i+1]);x=Q.facts(t)
    assert abs(float(obs[i]['종가'])-t['종가'])<.001
    segment,age=Q.window(hist+[(days[i],x)])
    env[i]=dict(x,일자=days[i],일수익=t['일수익'],심리=obs[i]['심리'],패닉=obs[i]['심리']=='패닉',폭60=float(obs[i]['상회율']),하락비율=float(obs[i]['하락비율']),구간=segment,구간일수=age,history=[q for _,q in hist[-120:]],px={c:bars[c][i]for c in E.INV})
    hist.append((days[i],x))
starts=[s for s in m.starts if m.reg[s-1]=='강한 하락']
assert len(starts)==87 and all((m.reg[s-1]=='강한 하락')==(env[s-1]['phase']=='S') for s in m.starts)
assert all(env[i]['phase']!='H' and m.reg[i]!='강한 상승'for s in starts for i in range(s-1,s+7))
assert all(min(bars[c][i][k]for k in ['o','c','med','atr','v'])>0 for s in starts for i in range(s-1,s+8)for c in E.INV)
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as fp:
        w=csv.DictWriter(fp,fieldnames=items[0]);w.writeheader();w.writerows(items)
def plan(i,st,cash,pos,log,scope,shadow):
    # Previous close only. The shadow account supplies the E2-K switch decision.
    stock=used=0
    for c,h in pos.items():
        if c in E.INV:continue
        close=m.bars[c][i][3]
        for qty,stop,_ in h['lots']:
            stock+=qty*close
            used+=qty*max(0,close-stop)
    nav=cash+stock+st['book'].get('value',0)
    used+=st['book'].get('risk',0)
    stock_sold=any(t['date']==m.dates[i] and t['code']not in E.INV and t['flow']>0 for t in log)
    return E.close(days[i],i,env[i],st,nav,stock,cash,used,conflict=bool(scope),stock_sold=stock_sold,e2k_base_switch=shadow,capital=m.CAP if shadow is not None else None)
def settle(t,st,cash,pos,f):
    # Same competition cash/risk envelope for both products, no utility gate.
    req=st['req'];before=st['book'].copy();reason='';routed=0
    if req:
        c=req['code'];assert c in E.INV
        o=m.bars[c][t][0]
        assert not before or (before['code']==E.IV and c==E.TWO and before['exit']=='배수전환')
        available=cash+(before['qty']*m.bars[before['code']][t][0]*(1-m.fee)if before else 0)
        amounts={k:m.bars[k][t][0]*sum(a[0] for a in h['lots']) for k,h in pos.items() if k not in E.INV}
        nav=available+sum(amounts.values())
        _,account,shock,budget=m.limit(t-1)
        used=sum(v for k,v in m.risk_at(t,pos).items() if k not in E.INV)
        room=nav*.998;dist=2*m.atr[c,t-1]/o
        lim={'116':req['qty']*o,'현금':available/(1+m.fee),'ETF상한':room*.10,'거래':room*.00625/dist,
             '계좌':(room*account-used)/dist,'충격':(room*budget/shock-sum(amounts.values()))/2}
        reason=min(lim,key=lim.get);mx=math.floor(lim[reason]/o)
        if len(amounts)>=10:mx=0;reason='종목수'
        if mx>0:
            for ratio in (1,.5,.25,.125):
                n=math.floor(mx*ratio)
                if not n:continue
                vol,tail,_=m.portfolio(t-1,{**amounts,c:n*o},nav,n*o)
                if vol>.2998 or tail>.0499:continue
                q=n*f//100
                if not q:continue
                vol,tail,_=m.portfolio(t-1,{**amounts,c:q*o},nav-q*o*m.fee)
                if vol<=.30 and tail<=.05:routed=q;break
            if not routed:reason='변동성·CVaR'
        if not routed:st['req']={}
        else:req['qty']=routed
    settled=E.morning(days[t],t,env[t],st,cash)
    return before,settled,reason,routed
def build():
    ctx=vars(sc).copy()
    src=inspect.getsource(sc.build).replace("    ns=vars(m).copy();ns['rules']=b.main","    return s")
    exec(compile(src,'stock_builder','exec'),ctx)
    s=ctx['build']()
    def edit(old,new):
        nonlocal s
        assert s.count(old)==1,old
        s=s.replace(old,new)
    edit("    for t in range(s,end+1):","""    state=E.initial()
    E.morning(days[s-1],s-1,env[s-1],state,cash)
    for t in range(s,end+1):""")
    edit("normal_long=False,active=None):","normal_long=False,active=None,shadow=None):")
    edit("        why='개별주우선' if before==two and scope else '추세종료'","""        assert not allow_long
        target=''
        decision=plan_signal(i,state,cash,pos,log,scope,None if shadow is None else shadow[i])
        order=decision['order'].copy()
        assert not order or order['code'] in E.INV
        why='개별주우선'""")
    edit('            o=bars[c][t][0];assert min(bars[c][t][:5])>0','''            if c in E.INV:continue
            o=bars[c][t][0];assert min(bars[c][t][:5])>0''')
    edit('        def shrink(c,frac,reason):',"""        old,settled,binding,routed=settle(t,state,cash,pos,f)
        if settled['sold']:
            code=settled['sold'];assert code in pos
            sell(code,pos[code]['lots'][0],settled['closed']['price'],settled['sale'])
        fill=settled['buy']
        if fill.get('filled'):
            code=fill['code'];q=fill['filled'];px=fill['open'];paid=q*px*(1+fee)
            assert not scope and not (set(pos)&set(E.INV))
            assert code not in pos and q<=order['qty'] and px<=order['limit']
            if fill['route']=='1→2':assert settled['sold']==E.IV and code==E.TWO
            pos[code]=dict(entry=dates[t],route=fill['route'],lots=[[q,fill['stop'],paid]],paid=paid,proceeds=0,added=False)
            cash-=paid
            event(code,fill['route'],px,q,-paid)
        assert abs(cash-settled['cash'])<.001 and cash>=-.001
        assert not scope or not state['book']
        sw=P.base_switch(days[i],dict(기준일=days[i],계좌={str(CAP):dict(초기=CAP,ETF판단=decision)}),CAP)
        dailylog.append(dict(**head,signal=dates[i],date=dates[t],ph=env[i]['phase'],day=t-s+1,origin=order.get('origin',''),route=order.get('route',''),why=decision['why'],exit=decision['exit'],switch=sw,base_switch=None if shadow is None else shadow[i],qty=order.get('qty',0),binding=binding,routed=routed,filled=fill.get('filled',0),status=fill.get('status',''),sold=settled['sale']))
        def shrink(c,frac,reason):""")
    # Sole ownership of inverse exits by 116. Stocks keep their existing intraday stop.
    edit("        elif use and b.mirror[i] and scope:", "        elif False:")
    edit("                if bars[c][t][2]<=lot[1]:", "                if c not in E.INV and bars[c][t][2]<=lot[1]:")
    edit("short_w.append(100*vals.get(two,0)/last)","short_w.append(100*sum(vals.get(k,0)for k in E.INV)/last)")
    edit("if x['code']==two)/1e6","if x['code'] in E.INV)/1e6")
    ns=dict(vars(m),rules=b.main,funds={m.long,*E.INV},E=E,P=P,env=env,days=days,plan_signal=plan,settle=settle)
    exec(compile(s,'integrated116','exec'),ns)
    return ns['run']
run=build()
def main():
    out.mkdir(exist_ok=True)
    oldwin=list(b.read(check(prior/'windows.csv')))
    oldsum=list(b.read(check(prior/'summary.csv')))
    oldled=list(b.read(check(prior/'ledger.csv')))
    final=[];windows=[];ledger=[];decisions=[];trades=[];causes=[]
    for f in (100,95):
        control={x['start']:x for x in oldwin if x['product']=='미투자'and int(x['fill'])==f}
        assert set(control)=={m.dates[s] for s in starts}
        for name,code in [('미투자',''),('일반 인버스',E.IV),('2배 인버스',E.TWO),('116 신호','116')]:
            batch=[];log=[]
            if code!='116':
                batch=[x for x in oldwin if int(x['fill'])==f and x['product']==name]
                if code:log=[x for x in oldled if int(x['fill'])==f and x['product']==name]
                else:log=[x for x in b.read(check(inv.out/'ledger.csv')) if x['product']=='일반 인버스'and int(x['fill'])==f]
            else:
                for s in starts:
                    def replay(shadow):
                        return run(s,s+7,'완화',f,.90,.30,True,'E',long_cap=.30,normal_long=False,active=sc.active,shadow=shadow)
                    # The internal reference supplies only the prior close switch flag.
                    pre=replay(None)[3]
                    x,y,h,d=replay({m.dn[t['signal']]:t['switch']for t in pre})
                    assert len(d)==8 and all(t['signal']<t['date'] for t in d)
                    assert all(t['code']!=m.long for t in y)
                    assert all(abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001 for t in y)
                    if not any(t['code'] in E.INV for t in y):
                        assert abs(float(control[x['start']]['r8'])-x['r8'])<1e-7
                    x['product']=name
                    batch.append(x);log.extend(y);windows.append(x);ledger.extend(y);decisions.extend(d)
            assert len(batch)==87 and {x['start'] for x in batch}==set(control)
            def avg(k):return mean(float(x[k])for x in batch)
            eq=iv=fees=0;active={};buys=[];tr=[];flows=Counter()
            for t in log:
                v=float(t['flow']);c=t['code'];s=t['start'];flows[s]+=v
                if c not in E.INV:eq+=v;continue
                iv+=v;px=float(t['price']);qty=float(t['qty']);fees+=px*qty*m.fee
                key=s,c
                if v<0:
                    assert key not in active
                    active[key]=t;buys.append(t)
                else:
                    e=active.pop(key);assert float(e['qty'])==qty
                    gross=(px-float(e['price']))*qty
                    net=v+float(e['flow'])
                    tr.append(dict(fill=f,product=name,start=s,code=c,route=e['reason'],entry=e['date'],exit=t['date'],exit_reason=t['reason'],entry_day=m.dn[e['date']]-m.dn[s]+1,qty=qty,open=float(e['price']),sell=px,gross=gross,fee=gross-net,net=net))
            assert not active and all(abs(float(x['r8'])-flows[x['start']]/1e6)<1e-6 for x in batch)
            assert all(x['end']==control[x['start']]['end'] and 0<=float(x['inverse'])<=float(x['weight'])+1e-7<=100.0001 for x in batch)
            denom=len(batch)*1e6
            diff=avg('r8')-mean(float(x['r8'])for x in control.values())
            z=dict(fill=f,product=name,n=len(batch),r8=avg('r8'),delta=diff,weight=avg('weight'),stock=avg('weight')-avg('inverse')-avg('long'),inverse=avg('inverse'),long=avg('long'),buys=len(buys),starts_with_buys=len({t['start']for t in buys}),unique_days=len({t['date']for t in buys}),one=sum(t['code']==E.IV for t in buys),two=sum(t['code']==E.TWO for t in buys),swaps=sum(t['reason']=='1→2' for t in buys),stockpnl=eq/denom,invpnl=iv/denom,fee=fees/denom,gross=(iv+fees)/denom,stockchange=diff-iv/denom)
            if code!='116':
                ref=next(x for x in oldsum if x['product']==name and int(x['fill'])==f)
                assert all(abs(z[k]-float(ref[k]))<1e-6 for k in ('r8','weight','stock','inverse','buys'))
            assert all(math.isfinite(t)for t in z.values() if isinstance(t,float))
            final.append(z);trades.extend(tr)
            for field in ('exit_reason','code','route','timing'):
                cat=defaultdict(list)
                for t in tr:cat[t[field] if field!='timing' else ('첫날' if t['entry_day']==1 else '2~8일')].append(t)
                for k,rows in cat.items():
                    causes.append(dict(fill=f,product=name,by=field,group=k,count=len(rows),win=sum(t['net']>0 for t in rows),gross=sum(t['gross']for t in rows)/denom,fees=sum(t['fee']for t in rows)/denom,net=sum(t['net']for t in rows)/denom))
    for n,x in [('summary',final),('windows',windows),('ledger',ledger),('decisions',decisions),('trades',trades),('causes',causes)]:save(n,x)
    fields='체결률% 인버스전략 구간수 비용후8일평균% 미투자대비%p 총투자율% 개별주% 인버스% 인버스매수건 매수구간 고유매수일 1배건 2배건 전환체결건'.split()
    save('비교표',[dict(zip(fields,[x['fill'],x['product'],x['n'],*[round(x[k],6)for k in ('r8','delta','weight','stock','inverse')],*[x[k]for k in ('buys','starts_with_buys','unique_days','one','two','swaps')]],strict=True))for x in final])
    check(Path(__file__))
    (out/'inputs.json').write_text(json.dumps(sources,ensure_ascii=False,indent=2),encoding='utf8')
    print((out/'비교표.csv').read_text(encoding='utf-8-sig'))
if __name__=='__main__':main()

