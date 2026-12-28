"""국내 주식 우선 배정 후 ETF 심사. 모의·전액 현금 예시·입력 잔고를 분리한다."""
from decimal import Decimal as D
from math import isfinite
from copy import deepcopy
import ETF전략 as engine
from ETF시세 import NAMES
from 마감선별 import require

FILE='ETF계획.csv'
REAL_INITIAL = 60_000_000

def initial_capital(guard):
    value=guard.get('초기자금',guard.get('비교초기자금',REAL_INITIAL))
    return value if type(value) is int and value>0 else None

def base_switch(day,base,capital):
    """동일 자금의 오늘 전환 판단만 확인한다. 0주 보류도 전환 심사다."""
    require(base and base.get('기준일')==day,'ETF 비교 기준일 불일치')
    a=base['계좌'].get(str(capital))
    require(a and a.get('초기')==capital and 'ETF판단' in a,'동일 자금 비교용 ETF 판단 누락')
    d=a['ETF판단']
    return (d.get('order') or {}).get('route')=='1→2' or (
        d.get('exit')=='배수전환' and d.get('target')==engine.TWO)

def real_budget(raw,guard,budget,base):
    """실제 잔고에서 ETF는 주식 업종·세금 계산과 분리하고 보유/대기 위험만 합산한다."""
    controls={'기편입','추가체결','A확인','주식매도','매도코드','매도사유','재심사유','남은일',
              '최초계획손실','최고가','매수국면','출처','취득액','비교초기자금','초기자금'}
    items=[(k,v) for k in ('보유','매수대기') for v in raw[k] if v['종목코드'] in NAMES]
    blocked=[c for c in raw['재진입제한'] if c in NAMES]
    if guard is None and not (items or blocked):return
    require(isinstance(guard,dict) and not set(guard)-controls,'ETF관리 형식 확인')
    if '초기자금' in guard:
        require(type(guard['초기자금']) is int and guard['초기자금']>0,'ETF 초기자금 확인')
    for k in ('기편입','추가체결','A확인','주식매도'):
        require(type(guard.get(k,False)) is bool,'ETF관리 여부')
    require(len(items)<=1,'실제 ETF 전환 미결·복수 보유 확인 필요')
    reason=guard.get('재심사유','')
    require(reason in ('','시가초과','현금','거리','총위험'),'ETF 재심 사유')
    if reason and reason!='현금':
        require(type(guard['남은일']) is int and 1<=guard['남은일']<=(3 if reason=='시가초과' else 5),'재심 기한')
    require(guard.get('매도코드','') in ('',*NAMES) and isinstance(guard.get('매도사유',''),str),'ETF 매도 기록')
    fee=D(str(engine.FEE))
    data=base['ETF입력']=dict(관리=guard,제한=blocked)
    for kind,v in items:
        code=v['종목코드'];n=v['수량'];stop=D(v['손절선'])
        if kind=='매수대기':
            p=D(v['지정가'])
            budget['사용위험']=str(D(budget['사용위험'])+n*(p*(1+fee)-stop*(1-fee)))
            budget['가용현금']=str(D(budget['가용현금'])-p*n*(1+fee))
            require(D(budget['가용현금'])>=0,'ETF 대기 현금 초과')
            data['대기']=code
        else:
            p=D(v['현재가'])
            hi=guard['최고가'];init=guard['최초계획손실']
            require(all(type(x) in (int,float) and isfinite(x) and x>0 for x in (hi,init))
                    and hi>=p and guard['매수국면'] in ('S','H','J','D') and guard['출처'] in ('일반','특례D','E2-D')
                    and (guard['출처']!='특례D' or code==engine.TWO),'ETF 보유 근거')
            if v['매도대기']:require(abs(v['최초계획손실']-init)<1,'최초위험 불일치')
            data['보유']=dict(code=code,qty=n,stop=float(stop),hi=hi,init=init,prev=float(p),
                value=float(n*p),phase=guard['매수국면'],origin=guard['출처'],exit='기존매도대기' if v['매도대기'] else '')
            if guard['출처']=='E2-D':
                require(code==engine.IV and guard['매수국면']=='D','E2-D는 하락전환 1배만 해당')
                paid=guard.get('취득액')
                if paid is not None:
                    require(type(paid) in (float,int) and isfinite(paid) and paid>0,'1배 매수비용 포함 취득액 확인')
                    data['보유']['paid']=paid
        if code==engine.LEV:base['총주식']+=int(p*n)

def marked_budget(budget,market):
    if not budget.get('ETF입력',{}).get('보유'):return budget
    b=deepcopy(budget);pos=b['ETF입력']['보유'];x=(market or {}).get('px',{}).get(pos['code'])
    if not x or x['c']!=pos['prev'] or not x['atr']>0:
        return dict(기준='잔고 오류',오류='ETF 평가 시세·당일 잔고 불일치')
    pos['stop']=max(pos['stop'],pos['hi']-5*x['atr'])
    if x['c']<=pos['stop']:pos['exit']='손절'
    pos['risk']=max(pos['init'],pos['value']*(1+engine.FEE)-pos['stop']*pos['qty']*(1-engine.FEE))
    b['사용위험']=str(D(b['사용위험'])+D(str(pos['risk'])))
    return b

def assess(day,t,market,state,budget,decisions,picks,checks,stock_sold=False,*,env,e2k_base_switch=None,capital=None):
    import 계획116 as plan
    nav=float(budget['순자산'])
    used=D(budget['사용위험']);stock=D(budget['총주식']);cash=D(budget['가용현금'])
    pos=state['book'];conflict=False
    # ETF 충돌과 현금 목표는 증액 전 기본 주문으로 판단하고 실제 증액 비용은 전액 차감한다.
    alt=decisions
    if pos:
        compare=dict(budget,가용현금=str(cash+D(str(pos['value']))),
            총주식=str(stock-(D(str(pos['value'])) if pos['code']==engine.LEV else 0)),
            사용위험=str(max(D(0),used-D(str(pos['risk'])))))
        alt=plan.allocate(day,env,picks,compare,checks,formal_initial=capital)
        conflict=any((u['수량'] or 0)>(v.get('기본수량',v['수량']) or 0) for u,v in zip(alt,decisions,strict=True))
    leaders={}
    delta=dict(cash=0.,all=0.,risk=0.)
    base_cash,base_stock,base_used=cash,stock,used
    for r,other in zip(decisions,alt,strict=True):
        if engine.expanded(capital) and e2k_base_switch is not None:
            raw,full=r.get('기본수량',r['수량']) or 0,other.get('기본수량',other['수량']) or 0
            price,unit=r['지정가'],float(r['주당위험'])
            delta['cash']+=(full-raw)*price*(1+engine.FEE)
            delta['all']+=(full-raw)*price
            delta['risk']+=(full-raw)*unit
            if r['유형']=='LEAD' and (raw or full):
                _,total,exposure=plan.limits(env)
                room={'현금':float(base_cash)/(price*(1+engine.FEE)),
                      '주식':(nav*exposure-float(base_stock))/price,'총위험':(nav*total-float(base_used))/unit}
                engine.leader_budget(leaders,pos,raw,full,price,unit,room,delta)
        if not r['수량']:continue
        value=r['지정가']*r['수량']
        basic=r.get('기본수량',r['수량'])
        base_cash-=basic*r['지정가']*(1+plan.prior.FEE)
        base_stock+=basic*r['지정가'];base_used+=basic*D(r['주당위험'])
        cash-=value*(1+plan.prior.FEE)
        stock+=value;used+=D(r['계획손실'])
    row=engine.close(day,t,market,state,nav,float(stock),float(cash),float(used),
                     conflict=conflict,stock_sold=stock_sold,e2k_base_switch=e2k_base_switch,
                     capital=capital,leaders=leaders)
    q=row['order']
    if q.get('qty'):
        n=q['qty'];cost=q['limit']*n
        require(not conflict and n*q['unit']<=nav*q['rate']+.01 and float(used)+n*q['unit']<=nav*q['cap']+.01
                and cost*(1+engine.FEE)<=float(cash)+.01,'ETF 현금·계획손실 검산 실패')
    return row

def plan_for(day,env,market,b,rows,picks,checks,*,base=None):
    def wait(s):return dict(why=s,code='',qty=0,exit='',order={})
    if b.get('오류') or market.get('오류'):return wait(b.get('오류') or market['오류'])
    info=b.get('ETF입력',{})
    if info.get('대기'):return wait('기존 ETF 매수대기')
    if b['기준']=='당일 입력' and not info:return wait('실제 ETF관리 미입력')
    z=info.get('관리',{})
    capital=initial_capital(z) if b['기준']=='당일 입력' else b['순자산']
    st=engine.initial()
    st.update(segment=market.get('구간',0),book=deepcopy(info.get('보유',{})),ever=z.get('기편입',False),
        used_extra=z.get('추가체결',False),cool={c:1 for c in info.get('제한',[])},
        today=dict(sold=z.get('매도코드',''),sale=z.get('매도사유','')))
    if z.get('A확인'):st['deferred']=dict(t=1,segment=st['segment'])
    if z.get('재심사유'):
        st['pending']=dict(start=1,end=z.get('남은일') if z['재심사유']!='현금' else None,
                           parent='당일 잔고',reason=z['재심사유'])
    switch=False
    missing=''
    # 전액 현금 예시에는 전환할 1배가 없다. 실제 잔고의 초기자금은 순자산으로 추정하지 않는다.
    pos=st['book']
    if pos.get('origin')=='E2-D' and market['phase']=='S':
        ref=z.get('비교초기자금',capital)
        if 'paid' not in pos:
            missing='1배 취득액 미확인'
        elif pos['value']*(1-engine.FEE)>pos['paid']:
            if (not base or base.get('기준일')!=day or type(ref) is not int or ref!=capital
                or str(ref) not in base.get('계좌',{})
                or not base['계좌'][str(ref)].get('ETF판단')):
                missing='동일 자금 비교용 전환 판단 미확인'
            else:
                switch=base_switch(day,base,ref)
    # 입력 부족 시 청산 판단은 보존하고 전환 매수 계획만 보류한다.
    result=assess(day,1,market,st,b,rows,picks,checks,z.get('주식매도',False),env=env,
                  e2k_base_switch=None if missing else switch,capital=capital)
    if missing and (result.get('order') or {}).get('route')=='1→2':
        result.update(order={},why='2배 전환 매수 보류 · '+missing)
    return result

FIELDS='구분 자금 보유코드 보유수량 청산사유 신규코드 경로 근거 수량 지정가 주문액 손절선 1회한도 총위험한도 계획손실 제한 판정 적용기준 부분매도수량 목표현금'.split()
def summaries(rec):
    main=rec['현행116']
    def view(b,cap):
        d=dict(b['ETF'],strategy=engine.strategy(cap) if cap else '')
        if engine.expanded(cap) and any(r.get('유형')=='LEAD' and r.get('수량') for r in b.get('판정',[])):
            d['reserve']=float(b['예산']['순자산'])*engine.RESERVE
        return d
    for b in main['현금예시']:
        cap=b['예산']['순자산']
        yield '현금 예시',cap,view(b,cap)
    if main['예산']['기준'] in ('당일 입력','잔고 오류'):
        guard=main['예산'].get('ETF입력',{}).get('관리',{})
        yield '실제 입력',main['예산'].get('순자산',0),view(main,initial_capital(guard))
    import 주도주증액 as boost
    import 운용기준 as rules
    key=rules.BASIC if rules.BASIC in rec else 'F00모의'
    for a in rec.get(key,{}).get('계좌',{}).values():
        if 'ETF판단' in a:
            if key in ('E2K모의',boost.KEY):
                b=dict(ETF=a['ETF판단'],예산=a,판정=a.get('심사',[]))
                yield ('정식 A 모의' if key==boost.KEY else '정식 K 모의'),a['초기'],view(b,a['초기'])
            else:
                yield '독립 모의',a['초기'],a['ETF판단']
def csv_data(rec):
    rows=[]
    for kind,amt,x in summaries(rec):
        q=x.get('order') or {}
        n=q.get('qty',0)
        rows.append(dict(zip(FIELDS,[kind,amt,x['code'],x['qty'],x['exit'],q.get('code'),q.get('route'),
             q.get('origin'),n,q.get('limit'),n*q.get('limit',0),q.get('stop'),q.get('rate'),q.get('cap'),
             n*q.get('unit',0.),q.get('binding'),x['why'],x.get('strategy',''),x.get('trim',0),x.get('reserve',0)],strict=True)))
    return rows,FIELDS

def order_size(qty,limit,nav):
    amount=qty*limit
    weight=f" · **{amount/nav:.2%}**" if nav else ''
    return f"{qty:,}주 × {limit:,}원 = {amount:,}원{weight}"

def display(rec):
    import 계획116 as plan
    if 'ETF' not in rec['현행116']:return []
    out=['### ETF 계획 · F + W60D + ABC','',
         '국내 주식을 먼저 배정하고 잔여 현금과 위험으로 심사했습니다. ETF는 마감에 확보한 네이버 수정 일봉 기준입니다.',
         '주문 비중은 지정가 기준 추가 매수액을 해당 계좌 순자산으로 나눈 값입니다. 레버리지 배수는 곱하지 않습니다.',
         '','| 구분 | 기준 | 보유·청산 | 신규 심사 | 수량 · 지정가 · 주문액 · 비중 | 최초 손절 | 1회 / 총위험 | 판정 |',
         '|---|---:|---|---|---:|---:|---:|---|']
    if 'E2K모의' in rec:
        out[0]='### 정식 ETF 계획 · 초기자금별 E2-K 100%와 ①+B+C'
    for kind,amt,x in summaries(rec):
        q=x.get('order') or {};n=q.get('qty',0)
        desc='—' if not x['code'] else f"{x['code']} {x['qty']:,}주 · {x['exit'] or '보유'}"
        if x.get('trim'):desc+=f" 매도 {x['trim']:,}주"
        if x.get('strategy'):kind+=' · '+x['strategy']
        cond=f"{NAMES[q['code']]} · {q['route']} · {q['origin']}" if q else '—'
        size=order_size(n,q['limit'],q.get('nav') or x.get('nav')) if q else '—'
        reason=str(x['why']).replace('|','/').replace('\n',' ')
        if x.get('reserve'):reason+=f" · 목표 현금 {x['reserve']:,.0f}원"
        if n:reason+=f" · {q['binding']} · 계획손실 {q['unit']*n:,.0f}원"
        if q.get('k_cap') is not None:
            reason+=f" · 비용 차감 1배 평가이익 {q['k_profit']:,.0f}원 · 제한 전 {q['before_k']:,}주 · 상한 {q['k_cap']:,}주"
        out.append('| '+' | '.join([kind,plan.capital_name(amt) if amt else '미확인',desc,cond,size,
            f"{q['stop']:,}원" if q else '—',f"{100*q['rate']:.3f}% / {100*q['cap']:g}%" if q else '—',reason])+' |')
    return out+['','현금 예시는 전액 현금·과거 주문 없음 기준입니다. 이월 신호와 보유분은 계좌별 기록에서 확인하세요. 1→2 교체는 1배 청산 체결이 필요합니다.','']
