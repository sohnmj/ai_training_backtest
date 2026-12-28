"""금융 포함 116 주식과 현금·위험을 공유하는 초기자금별 정식 ETF와 비교 F + W60D + ABC.

계좌별 initial → morning(전일 지시 결제, 보유 평가) → 국내 배정 → close.
모든 인덱스는 거래일 순서이며 state는 확정된 전일 사본으로 매일 다시 계산한다.
시장 입력에는 당시 공개된 값만 사용한다. 사후 하락 분류와 과거 원장을 읽지 않는다.
"""
from math import ceil, floor, isfinite
from 운용기준 import expanded, CASH_RESERVE as RESERVE

IV, TWO, LEV = '114800', '252670', '122630'
FEE = .00065
INV = (IV, TWO)
NEW = f'①+B+C · 후보 시 현금 {RESERVE:.0%}'


def strategy(capital):
    return NEW if expanded(capital) else 'E2-K 100%'


def leader_budget(screen, pos, raw, full, price, unit, room, delta):
    """LEAD 배정 직후까지 누적된 ETF 제외 가상 주문과 실제 주문 사이의 부족분."""
    if raw < 1 and full <= raw:
        return
    screen['live'] = True
    if pos.get('code') != LEV or full <= raw:
        return
    value = pos['value']
    screen['miss'] = True
    screen['short'] = max(screen.get('short', 0.),
        (delta['cash']-(room['현금']-raw)*price*(1+FEE))/(value*(1-FEE)),
        (delta['all']-(room['주식']-raw)*price)/value,
        (delta['risk']-(room['총위험']-raw)*unit)/max(1e-9,pos['risk']))


def initial():
    return dict(book={}, req={}, loss={}, cool={}, today={}, hist=[], seq=0, segment=0,
                age=0, ever=False, used_extra=False, pending={}, deferred={}, below=0)


def _number(x):
    return x is not None and isfinite(float(x))


def _bar(env, code, keys):
    x = env.get('px', {}).get(code) or {}
    if not all(_number(x.get(k)) and float(x[k]) > 0 for k in keys):
        return None
    return {k: float(x[k]) for k in keys}


def _sold(day, t, b, price, fee, gain):
    return dict(code=b['code'], signal=b['signal'], buy=b['buy'], sell=day,
                quantity=b['qty'], qty=b['qty'], entry=b['price'], exitprice=price,
                price=price, fee=fee, fees=fee+b['fee'], paid=b['paid'], pnl=gain,
                ret=100*gain/b['paid'], reason=b['exit'], phase=b['phase'],
                route=b['route'], origin=b['origin'], days=t-b['t'],
                decision_nav=b['nav'], entry_weight=100*b['qty']*b['price']/b['nav'])


def morning(day, t, env, state, cash):
    """보충과 부분 매도를 단일 보유분으로 정산한다. 매도대금은 체결 후 반영한다."""
    pos, req = state['book'], state['req']
    n = pos.get('trim', 0)
    add = req.get('route') == '추가'
    if not n and not add:
        return _settle(day, t, env, state, cash)
    if pos.get('code') != LEV or pos['exit'] or (n and req):
        raise ValueError('상승 ETF 보충·부분 매도 지시 충돌')
    if add:
        if req['code'] != LEV:
            raise ValueError('상승 ETF 보충 코드 불일치')
        lot = initial()
        lot['req'] = req
        fill = _settle(day, t, env, lot, cash)
        state['req'] = {}
        out = _settle(day, t, env, state, cash)
        out['buy'] = fill['buy']
        if lot['book']:
            b = lot['book']
            pos['price'] = (pos['price']*pos['qty']+b['price']*b['qty'])/(pos['qty']+b['qty'])
            for k in ('paid','fee','qty','init','value'):
                pos[k] += b[k]
            for k in ('stop','hi'):
                pos[k] = max(pos[k], b[k])
            if b['exit']:
                pos.update(exit=b['exit'], exitday=day)
            pos['risk'] = max(pos['init'],pos['value']*(1+FEE)-pos['stop']*pos['qty']*(1-FEE))
            out.update(fee=fill['fee'], cash=fill['cash'], value=pos['value'], risk=pos['risk'])
        return out
    bar = _bar(env, LEV, ['o','h','l','c','atr'])
    if not bar or not 0 < n < pos['qty']:
        raise ValueError('상승 ETF 부분 매도 시세·수량 확인 필요')
    pos.pop('trim')
    trade = dict(code=LEV, qty=n, signal=pos.pop('trimday'), filled=0)
    if bar['h'] == bar['l'] and bar['o']/pos['prev'] < .72:
        return dict(_settle(day,t,env,state,cash), trim=trade)
    frac = n/pos['qty']
    gross = n*bar['o']
    charge = gross*FEE
    cost = pos['paid']*frac
    gap = gross-frac*pos['value']
    trade.update(filled=n, price=bar['o'], fee=charge, pnl=gross-charge-cost)
    for k,v in dict(trimqty=n, trimcost=cost, trimgross=gross,
                    trimfee=charge+pos['fee']*frac, trimpnl=trade['pnl']).items():
        pos[k] = pos.get(k,0)+v
    pos['qty'] -= n
    for k in ('init','risk','value','paid','fee'):
        pos[k] *= 1-frac
    out = _settle(day,t,env,state,cash+(gross-charge))
    out.update(gap=out['gap']+gap, fee=out['fee']+charge, trim=trade)
    return out


def _settle(day, t, env, state, cash):
    """이전 종가의 지시만 집행한다. 매도 불발 시 교체 매수를 하지 않는다."""
    t, cash = int(t), float(cash)
    pos, req = state['book'], state['req']
    bars = {}
    for item in (pos, req):
        if item:
            code = item['code']
            bars[code] = _bar(env, code, ['o', 'h', 'l', 'c', 'atr'])
            if not bars[code]:
                raise ValueError(f'{day} {code} ETF 시가·평가 시세 미확인')
    if req and req['t']+1 != t:
        raise ValueError('ETF 전일 주문과 결제 거래일 불일치')
    fee = gap = profit = 0.
    sold = sale = ''
    closed = {}
    if pos:
        code = pos['code']
        bar = bars[code]
        opening = bar['o']
        gross = pos['qty']*opening
        gap = gross-pos['value']
        if pos['exit'] and not (bar['h'] == bar['l'] and opening/pos['prev'] < .72):
            charge = gross*FEE
            fee += charge
            cash += gross-charge
            profit = gross-charge-pos['paid']+pos.get('trimpnl',0.)
            sold, sale = code, pos['exit']
            closed = _sold(day, t, pos, opening, charge, profit)
            if pos.get('trimqty'):
                total = pos['qty']+pos['trimqty']
                paid = pos['paid']+pos['trimcost']
                closed.update(qty=total,quantity=total,paid=paid,ret=100*profit/paid,
                              entry=paid/(1+FEE)/total,
                              fees=closed['fees']+pos['trimfee'],exitprice=(gross+pos['trimgross'])/total,
                              entry_weight=100*paid/(1+FEE)/pos['nav'])
            if profit < 0:
                losses = [i for i in state['loss'].get(code, []) if t-i < 20]+[t]
                state['loss'][code] = losses
                if len(losses) >= 2:
                    state['cool'][code] = t+10
            state['book'] = pos = {}
    buy = req.copy()
    if req:
        code = req['code']
        bar = bars[code]
        opening = bar['o']
        buy.update(nextdate=day, open=opening, gap=100*(opening/req['ref']-1))
        if pos:
            buy['status'] = '매도미체결'
        elif opening > req['limit']+1e-6:
            buy['status'] = '시가초과'
        elif opening <= req['stop']:
            buy['status'] = '손절이하'
        elif bar['h'] == bar['l'] and opening > req['ref']*1.28:
            buy['status'] = '거래제한'
        else:
            qty = req['qty']
            gross = qty*opening
            charge = gross*FEE
            paid = gross+charge
            if paid > cash+.01 or gross > req['limit']*qty+.001:
                raise ValueError('ETF 매수 가능 현금 또는 예약 금액 초과')
            cash -= paid
            fee += charge
            state['book'] = pos = dict(code=code, qty=qty, price=opening, paid=paid,
                fee=charge, stop=req['stop'], init=qty*req['unit'], hi=max(opening, bar['c']),
                exit='', exitday='', t=t, phase=req['phase'], route=req['route'],
                origin=req['origin'], nav=req['nav'], signal=req['date'], buy=day)
            buy.update(status='체결', amount=gross, weight=100*gross/req['nav'],
                       filled=qty, fee=charge)
            if req['origin'] in ('재심B', '지속C'):
                state['used_extra'] = True
        state['req'] = {}
    if pos:
        bar = bars[pos['code']]
        pos['prev'] = bar['c']
        pos['value'] = pos['qty']*bar['c']
        pos['hi'] = max(pos['hi'], bar['c'])
        pos['stop'] = max(pos['stop'], pos['hi']-5*bar['atr'])
        if bar['c'] <= pos['stop']:
            pos.update(exit='손절', exitday=day)
        pos['risk'] = max(pos['init'], pos['value']*(1+FEE)-pos['stop']*pos['qty']*(1-FEE), 0.)
    state['today'] = dict(sold=sold, sale=sale,
        gap=buy if buy.get('code') in INV and buy.get('status') == '시가초과' else {})
    return dict(cash=cash, fee=fee, gap=gap, value=pos.get('value', 0.),
                risk=pos.get('risk', 0.), long=pos.get('code') == LEV,
                sale=sale, sold=sold, buy=buy, profit=profit, closed=closed)


def _index(day):
    p = float(day['종가'])
    return dict(p=p, ph=day['phase'], above5=p>=float(day['선5']),
                over5=p>float(day['선5']), above20=p>=float(day['선20']),
                above60=p>=float(day['선60']), slope=float(day['기울기20']),
                dd=float(day['고점낙폭']))


def _next_index(x, state):
    history = state['hist']
    prev = history[-1] if history else {}
    cond = x['ph'] in ('J','D','S') and not (x['above60'] or x['above20']) and x['slope'] < 0
    new = bool(prev and prev['above60'] and cond)
    day60 = 0 if x['above60'] else state['below']+1
    state['below'] = day60
    strong = x['ph'] == 'S'
    early = strong and prev.get('ph') != 'S' and 1 <= day60 <= 10 and x['dd'] < .15
    low = len(history) >= 5 and x['p'] < min(d['p'] for d in history[-5:])
    recover = bool(prev and x['over5'] and not prev['over5'])
    block = strong and (x['dd'] >= .15 or (recover and
        max([x['dd']]+[d['dd'] for d in history[-4:]]) >= .10))
    done = (x['ph'] in ('H','U') or (x['above60'] and prev.get('above60')) or
            (x['above20'] and prev.get('above20') and x['slope'] > 0))
    seg = state['segment']
    if not seg and cond:
        state['seq'] += 1
        seg = state['seq']
    if done:
        seg = 0
    state['age'] = (state['age']+1 if seg == state['segment'] else 1) if seg else 0
    state['segment'] = seg
    state['hist'] = (history+[x])[-5:]
    return dict(trend=cond, cross=new, early=early, low=low, recover=recover,
                block=block, failed=bool(prev.get('above5') and not x['above5']))


def seed(history):
    """판단 전일까지의 시장 이력만 이어 받는다. 과거 주문이나 잔고는 만들지 않는다."""
    state = initial()
    for row in history:
        _next_index(_index(row), state)
    return state


def _advance(env, state):
    prev = state['segment']
    if env.get('history'):
        h = seed(env['history'])
        if prev and h['segment'] and '구간' not in env:
            h['segment'] = prev
        state.update(hist=h['hist'], below=h['below'], segment=h['segment'], age=h['age'],
                     seq=max(h['seq'], state['seq']))
    x = _index(env)
    m = _next_index(x, state)
    if '구간' in env and '구간일수' in env:
        state['segment'] = int(env['구간'])
        state['age'] = int(env['구간일수'])
        state['seq'] = max(state['segment'], state['seq'])
    if prev != state['segment']:
        state.update(ever=False, pending={}, used_extra=False)
    return x, m


def _signals(t, env, state, x, m, freecash, stock_sold):
    """기존 ABD 재심과 새 A,B,C의 우선순위 및 추가 체결 제한."""
    held = state['book'].get('code')
    seg, age = state['segment'], state['age']
    today = state['today']
    gap = today.get('gap')
    if held in INV:
        state.update(ever=True, pending={})
    p = state['pending']
    if p and p['end'] is not None and t > p['end']:
        state['pending'] = p = {}
    if (seg and not state['ever'] and not p and gap and gap['trigger_ok']
            and gap['segment'] == seg):
        state['pending'] = p = dict(reason='시가초과', start=t, end=t+2, parent=gap['date'])
    if (p and p['reason']=='현금' and stock_sold and t >= p['start'] and freecash > 0):
        p.update(reason='매도후현금', start=t, end=t)
    choices = []
    if seg and not state['ever'] and not held and m['trend']:
        if age <= 10 and m['low']:
            choices.append('A')
        if p and p['reason'] != '현금' and p['start'] <= t <= p['end']:
            choices.append('B')
    extra = 'A10' if m['early'] else choices[0] if choices and not m['cross'] else ''
    origin = '기존교차' if m['cross'] else extra
    deferred = state['deferred']
    state['deferred'] = {}
    first = deferred and deferred['segment'] == seg and deferred['t'] == t
    breadth, down = env.get('폭60'), env.get('하락비율')
    weak = (seg and m['trend'] and x['ph'] in ('J','D') and _number(breadth) and
            _number(down) and float(down) >= 60)
    b = bool(weak and m['failed'] and float(breadth) <= 30)
    c = bool(weak and age > 10 and m['low'] and float(breadth) <= 40 and x['dd'] < .30)
    if not held and not origin:
        if first:
            if x['ph']=='S' and m['trend'] and age==2:
                origin = '확인A'
        elif not state['used_extra']:
            if b and (not today.get('sold') or today.get('sale')=='국내우선'):
                origin = '재심B'
            elif c and not today.get('sold'):
                origin = '지속C'
    # 강한 하락 중 기존 신호 또는 1→2 전환만 특례 대상이다.
    special = (x['ph']=='S' and m['low'] and .15 <= x['dd'] < .25 and not m['recover']
               and ((held==IV and not state['book']['exit']) or
                    (not held and (m['cross'] or extra))))
    if special:
        origin = '특례D'
    return origin, extra, '+'.join(choices), bool(special)


def _exit(pos, x, m, conflict, panic, special):
    if pos['exit']:
        return pos['exit']
    if conflict:
        return '국내우선'
    ph = x['ph']
    held = pos['code']
    if held == LEV:
        return '상승종료' if ph!='H' or panic else ''
    if ph not in ('J','D','S'):
        return '하락종료'
    if x['above20']:
        return '20일선회복'
    if held == TWO and ph != 'S':
        return '강한하락완화'
    if ph == 'J' and pos['phase'] == 'D':
        return '조정전환'
    if held == TWO and pos['origin'] == '특례D':
        if x['dd'] >= .25:
            return '특례25%'
        if m['recover']:
            return '특례5일회복'
        return ''
    if m['block'] and not special:
        return 'B2급락' if x['dd'] >= .15 else 'B2반등'
    return '배수전환' if held == IV and ph == 'S' else ''


def _order(day, t, env, state, nav, stock, freecash, used, code, route,
           origin, extra, special, blocked, info, e2k_base_switch, active=False):
    bar = _bar(env, code, ['c','atr','med'])
    if not bar:
        return {}
    lim = floor(bar['c']*1.02)
    stop = floor(lim-2.5*bar['atr'])
    if lim <= 0:
        return {}
    unit = lim*(1+FEE)-stop*(1-FEE)
    dist = 1-stop/lim
    single = {IV:.40, TWO:.60, LEV:.20}[code]
    one, total = (.00375,.0125) if code == IV else (.015,.15)
    if origin == 'E2-D':
        breadth, down = env.get('폭60'), env.get('하락비율')
        if (_number(breadth) and _number(down)
                and float(breadth) <= 35 and float(down) >= 60):
            one = .0075
    if code == TWO and not special and 0 < stop < lim and dist <= .15:
        one = max(.015, single*unit/lim)
    liquidity = .001 if active and code == TWO and env['phase']=='S' else .0005
    limits = {'종목':nav*single/lim, '1회위험':nav*one/unit,
              '총위험':(nav*total-used)/unit, '현금':freecash/(lim*(1+FEE)),
              '거래대금':bar['med']*liquidity/lim}
    if code == LEV:
        limits['주식'] = (nav-stock)/lim
    binding = min(limits, key=limits.get)
    n = max(0, floor(limits[binding]))
    shock = code != LEV and float(env['일수익']) >= .03
    today = state['today']
    if shock:
        why = '지수충격'
    elif code != LEV and blocked and not special:
        why = 'B2보류'
    elif today.get('sold') == code and not (today.get('sale')=='국내우선' and
            (origin=='재심B' or (active and code==LEV))):
        why = '당일매도'
    elif state['cool'].get(code, -1) >= t:
        why = '휴지기'
    elif not 0 < stop < lim or dist > (.25 if special else .18 if code==IV else .15):
        why = '거리'
    elif n < 1:
        why = binding
    elif state['segment'] and state['age'] == 1 and route == '2배직행' and not special:
        why = 'A하루보류'
        state['deferred'] = dict(t=t+1, segment=state['segment'])
    else:
        why = '주문'
    if e2k_base_switch is not None and route == '1→2':
        # 평가손익은 바로 이 종가만 쓴다. 다음 날 실제 청산대금은 미리 쓰지 않는다.
        first = state['book']
        paid = first.get('paid')
        if first['origin'] == 'E2-D' and (not _number(paid) or paid <= 0):
            raise ValueError('E2-D 전환의 매수비용 포함 취득액 확인 필요')
        profit = first['value']*(1-FEE)-paid if _number(paid) else None
        cap = None
        before = n if why == '주문' else 0
        if not e2k_base_switch and first['origin'] == 'E2-D' and profit > 0:
            cap = floor(profit/unit)
            if cap < before:
                n = cap
                binding = 'K평가이익'
                if not n:
                    why = binding
        info = dict(info, before_k=before, k_profit=profit, k_cap=cap,
                    base_switch=e2k_base_switch)
    valid = bool(state['segment'] and not state['ever'] and code in INV and
                 origin in ('기존교차','A10','A') and not state['pending'])
    if valid and why in ('거리','총위험','현금'):
        state['pending'] = dict(reason=why, start=t+1, end=None if why=='현금' else t+5, parent=day)
    return dict(date=day, t=t, code=code, route=route, phase=env['phase'],
                nav=nav, available=freecash, used=used, rate=one, cap=total,
                ref=bar['c'], atr=bar['atr'], limit=lim, stop=stop, dist=dist,
                unit=unit, shock=shock, binding=binding, maxqty=n, qty=n if why=='주문' else 0,
                filled=0, status=why, nextdate='', open=None, gap=None, amount=0., weight=0.,
                fee=0., index_ret=float(env['일수익']), origin=origin, extra=extra,
                trigger_ok=valid, **limits, **info)


def close(day, t, env, state, nav, stock, freecash, remaining_used,
          conflict=False, stock_sold=False, final=False, *, e2k_base_switch=None,
          capital=None, leaders=None):
    """국내 선배정 이후에만 초기자금별 추가 규칙을 적용한다."""
    active = expanded(capital) and e2k_base_switch is not None
    row = _close(day,t,env,state,nav,stock,freecash,remaining_used,conflict,stock_sold,
                 final,e2k_base_switch=e2k_base_switch,active=active)
    if not active or final:
        return row
    pos = state['book']
    nav,stock,freecash,used = map(float,(nav,stock,freecash,remaining_used))
    panic = env.get('패닉') in (True,'패닉') or env['심리']=='패닉'
    holding = pos.get('code')==LEV and env['phase']=='H' and not panic
    if (holding and row['why']=='보유중' and pos['value'] < nav*.05 and not conflict
            and env['심리'] not in ('공포','과열') and float(env['일수익'])>-.03):
        q = _order(day,t,env,state,nav,stock,freecash,used,LEV,'추가','상승','',
                   False,False,{},e2k_base_switch,active)
        if q.get('qty') and pos['stop'] < q['limit']:
            limits = {k:q[k] for k in ('현금','거래대금','주식','총위험')}
            limits['종목'] = (nav*.20-pos['value'])/q['limit']
            limits['1회위험'] = (nav*.015-pos['risk'])/q['unit']
            bind = min(limits,key=limits.get)
            n = max(0,floor(limits[bind]))
            if n:
                q.update(qty=n,maxqty=n,stop=max(q['stop'],pos['stop']),binding=bind,**limits)
                state['req'] = q.copy()
                row.update(order=q,target=LEV,why='주문')
    if not leaders or not leaders.get('live'):
        return row
    if holding and (not pos['exit'] or (pos['exit']=='국내우선' and
            pos.get('exitday')==day and leaders.get('miss'))):
        frac = max(leaders.get('short',0.),(nav*RESERVE-freecash)/(pos['value']*(1-FEE)))
        n = min(pos['qty'],max(int(bool(leaders.get('miss'))),ceil(frac*pos['qty']-1e-9)))
        if n:
            state['req'] = {}
            row.update(order={},target='',why='후보자금',reserve=nav*RESERVE)
            if n == pos['qty']:
                pos.update(exit='국내우선',exitday=day)
                row['exit'] = '국내우선'
            else:
                pos.update(exit='',exitday='',trim=n,trimday=day)
                row.update(exit='부분',trim=n)
            return row
    q = row['order']
    if q.get('code')==LEV and q['qty']:
        n = max(0,floor((freecash-nav*RESERVE)/(q['limit']*(1+FEE))))
        if n < q['qty']:
            row['reserve'] = nav*RESERVE
            q.update(qty=n,maxqty=n,binding='후보현금')
            if not n:
                q['status'] = row['why'] = '후보현금'
            state['req'] = q.copy() if n else {}
    return row


def _close(day, t, env, state, nav, stock, freecash, remaining_used,
          conflict=False, stock_sold=False, final=False, *, e2k_base_switch=None,active=False):
    """마감 후 국내 배정액 및 보유 ETF 위험까지 포함한 사용위험으로 판단한다.

    nav는 계좌 순자산, stock은 국내 주식 평가·주문액, freecash는 신규 국내 주문 예약 후
    현금이다. 직전 시가 매도대금만 사용할 수 있고 다음 매도를 가정해 한도를 늘리지 않는다.
    e2k_base_switch가 None이면 비교 기준이다. 정식 E2-K는 같은 자금의 116 확장형이
    당일 종가에 1→2 전환을 판단했는지 bool로 받는다. 체결·배정 결과를 참조하지 않는다.
    """
    if e2k_base_switch is not None and type(e2k_base_switch) is not bool:
        raise ValueError('같은 자금의 비교 계좌 전환 판단 확인 필요')
    t = int(t)
    nav, stock, freecash, used = map(float, (nav,stock,freecash,remaining_used))
    if not all(map(isfinite, (nav,stock,freecash,used))) or nav <= 0 or freecash < -.01 or used < -.01:
        raise ValueError('ETF 계좌 한도 입력 불일치')
    if state['req']:
        raise ValueError('ETF 시가 주문 결제 누락')
    x, m = _advance(env, state)
    ph = x['ph']
    pos = state['book']
    held = pos.get('code', '')
    panic = env.get('패닉') in (True,'패닉') or env.get('심리')=='패닉'
    origin, extra, possible, special = _signals(t, env, state, x, m, freecash, stock_sold)
    if e2k_base_switch is not None and ph == 'D' and not held:
        # 조정(J)·강한 하락(S)의 매수와 보유분 청산은 원래 규칙을 따른다.
        slope60 = env.get('기울기60')
        qualifies = m['failed'] and x['slope'] < 0 and _number(slope60) and float(slope60) < 0
        origin, extra, possible = ('E2-D' if qualifies else ''), '', ''
    pending = state['pending']
    info = dict(segment=state['segment'], segmentday=state['age'], already=state['ever'],
                possible=possible, timer=pending.get('reason',''), parent=pending.get('parent',''),
                stock_sale=bool(stock_sold))
    today = state['today']
    row = dict(date=day, code=held, qty=pos.get('qty',0), stop=pos.get('stop',0),
               value=pos.get('value',0.), etf_risk=pos.get('risk',0.), phase=ph, nav=nav,
               used=used, freecash=freecash, exit='', target='', why='', order={},
               conflict=bool(conflict), salereason=today.get('sale',''), sold=today.get('sold',''),
               base=m['cross'], extra=extra, invsignal=bool(origin), **info)
    if final:
        return row
    switch = False
    if pos:
        if not pos['exit']:
            reason = _exit(pos, x, m, conflict, panic, special)
            if reason:
                pos.update(exit=reason, exitday=day)
                switch = reason == '배수전환'
        row['exit'] = pos['exit']
    if conflict:
        row['why'] = '국내주문충돌'
        return row
    if pos and not switch:
        row['why'] = '청산대기' if pos['exit'] else '보유중'
        return row
    if switch:
        code, route = TWO, '1→2'
        if not special:
            origin = route
    elif origin:
        code = TWO if ph == 'S' else IV
        route = '2배직행' if code==TWO else '1배신규'
    elif (ph=='H' and not panic and env['심리'] not in ('공포','과열')
          and float(env['일수익']) > -.03):
        code, route, origin = LEV, '상승', '상승'
    else:
        row['why'] = '신호부재' if ph in ('J','D','S') else '해당없음'
        return row
    order = _order(day, t, env, state, nav, stock, freecash, used, code, route,
                   origin, extra, special, m['block'], info, e2k_base_switch,active)
    row.update(order=order, target=code, why=order.get('status','시세미확인'))
    if order.get('qty'):
        state['req'] = order.copy()
    elif switch and special:
        pos['exit'] = row['exit'] = 'B2급락'
    return row
