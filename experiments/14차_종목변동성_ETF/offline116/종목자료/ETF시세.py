"""국내 주식 모집단과 분리한 F·W60D·ABC 일봉 입력. 당일 종가까지의 정보만 사용."""
from hashlib import sha256
from math import isfinite
from statistics import median
from urllib.error import HTTPError
import 마감선별 as scan
from 마감선별 import require
from 장세116 import _trend

NAMES={'122630':'KODEX 레버리지','114800':'KODEX 인버스','252670':'KODEX 200선물인버스2X'}
PHASE={'강한 상승':'H','일반 상승':'U','횡보':'N','강한 하락':'S'}
def facts(x):
    phase=('J' if x['기울기60']>0 else 'D') if x['국면']=='조정·하락전환' else PHASE[x['국면']]
    return dict(phase=phase,종가=x['종가'],선5=x['이평5'],선20=x['이평20'],선60=x['이평60'],
                기울기20=x['기울기20'],기울기60=x['기울기60'],고점낙폭=-x['낙폭'])
def window(hist):
    prev=None
    group=age=0
    for key,x in hist:
        above=lambda item,k:item['종가']>=item[k]
        end=prev and ((above(x,'선60') and above(prev,'선60')) or
             (above(x,'선20') and above(prev,'선20') and x['기울기20']>0))
        if x['phase'] in ('H','U') or end:
            group=age=0
        if not group and x['phase'] in ('J','D','S') and x['기울기20']<0 and x['종가']<min(x['선20'],x['선60']):
            group=int(key.replace('-',''))
        if group:age+=1
        prev=x
    return group,age
def quote_series(rows):
    """Wilder ATR14는 첫 TR로 시작한다. 거래대금은 당일 제외 20일 종가×거래량."""
    prev=atr=None
    amounts=[]
    for day,o,h,l,c,v in rows:
        require(all(isfinite(z) and z>=0 for z in (o,h,l,c,v)) and c>0,day+' ETF 일봉 오류')
        if not o or not h or not l:
            require(v==0,day+' ETF 가격 누락')
            o=h=l=c
        require(l<=min(o,c)<=max(o,c)<=h,day+' ETF 고저가 불일치')
        tr=h-l if prev is None else max(h,prev)-min(l,prev)
        atr=tr if atr is None else (1-1/14)*atr+(1/14)*tr
        yield day,dict(o=o,h=h,l=l,c=c,atr=atr,med=median(amounts[-20:]) if len(amounts)>=20 else None,v=v)
        prev=c
        amounts.append(c*v)

def prepare(index,env,get):
    from collections import deque
    day=index[-1][0]
    try:
        require(day==env['일자'] and env['종가']==index[-1][4] and len(index)>=260,'ETF 지수 이력 부족')
        history=[]
        v=[r[4] for r in index]
        for i in range(140,len(index)):
            history.append((index[i-1][0],facts(_trend(v[i-140:i]))))
        latest=facts(env)
        group,age=window(history+[(day,latest)])
        prior=[x for _,x in history[-120:]]
        out=dict(latest,일자=day,일수익=env['일수익'],심리=env['심리'],패닉=env['패닉'],
                 폭60=env['상회율'],하락비율=env['하락비율'],구간=group,구간일수=age,history=prior,
                 px={},원문={},출처='네이버 ETF 수정 일봉')
        for code in NAMES:
            raw=get(code+'.xml',scan.INDEX.format(code,1100))
            rows=scan.bars(raw,code,day)
            require(len(rows)>=120 and [r[0] for r in rows[-120:]]==[r[0] for r in index[-120:]],code+' ETF 거래일 불일치')
            q=deque(quote_series(rows),maxlen=2)
            bar=q[-1][1]
            require(min(bar['v'],bar['atr'],bar['med'])>0,code+' ETF 거래 불가')
            out['px'][code]=dict(bar,prev=q[0][1]['c'])
            out['원문'][code]=sha256(raw).hexdigest()
        return out
    except HTTPError as exc:
        if exc.code in (403,429) or exc.headers.get('Retry-After'):raise
        return dict(일자=day,오류=f'ETF 시세 조회 실패 HTTP {exc.code}')
    except (ValueError,KeyError,TypeError,OSError,ArithmeticError,IndexError) as exc:
        return dict(일자=day,오류='ETF 시세·시장 자료 미확인 · '+str(exc)[:120])

def verify(folder,env,record):
    if record.get('오류'):return
    raw=folder/'원자료'
    index=scan.bars((raw/'KOSPI.xml').read_bytes(),'KOSPI',env['일자'])
    require(prepare(index,env,lambda name,url:(raw/name).read_bytes())==record,'ETF 일봉 및 시장 입력 불일치')
