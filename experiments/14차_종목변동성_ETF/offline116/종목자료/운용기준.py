"""현행 운용의 공통 수치. 지침 표는 백테스트/기준표.py에서 대조한다."""

START = '2026-12-28'
SHORT_CAPITAL = 60_000_000  # 이 금액만 반등 기간 단축
SHORT_WINDOW, DEFAULT_WINDOW = 10, 20
ETF_THRESHOLD = 60_000_000  # 이 금액 이상에서 ETF 확장
CASH_RESERVE = .10
BOOST_RANK = .10
BOOST_RATE = .02

# 국내 주식 1회 계획손실, 계좌 총위험, 주식 비중. ETF 자체의 위험 한도와 구별한다.
STRONG = (.015, .15, 1.)
NORMAL = (.01125, .1125, .90)
SIDE = (.00375, .0125, .25)
BOUNCE = (.00375, .0125, .20)


def stock_limits(regime, early=False):
    if early:
        return BOUNCE
    if regime == '강한 상승':
        return STRONG
    if regime == '일반 상승':
        return NORMAL
    return SIDE


def bounce_days(initial):
    return SHORT_WINDOW if initial == SHORT_CAPITAL else DEFAULT_WINDOW


def expanded(capital):
    return capital is not None and capital >= ETF_THRESHOLD
# 마감과 장전 대조에서 함께 사용하는 전진 모의 전략. 내부 116은 전환 신호만 제공한다.
from typing import NamedTuple

class Strategy(NamedTuple):
    key: str
    title: str
    role: str
    common: bool
    boost: bool
    file: str

REVIEW='E2복기'
REVIEW_FILE='E2복기.json'
BASIC='E2K모의'
AUGMENTED='주도주A모의'
COMMON_K,COMMON_A='공통기본','공통증액'
STRATEGIES=(
    Strategy(COMMON_K,'① 공통 기본형','비교',True,False,REVIEW_FILE),
    Strategy(COMMON_A,'② 공통 증액형','비교',True,True,REVIEW_FILE),
    Strategy(BASIC,'③ 자금별 기본형','정식',False,False,'E2K계좌.json'),
    Strategy(AUGMENTED,'④ 자금별 증액형 A','비교',False,True,'주도주A계좌.json'),
)

def strategies():
    items={s.key:s for s in STRATEGIES}
    if (len(items)!=len(STRATEGIES) or len({s.title for s in STRATEGIES})!=len(items)
            or any(not s.key or s.key in ('계좌','기준일','시작일','일수','구성','F00모의',REVIEW)
                   or s.role not in ('정식','비교') for s in STRATEGIES)):
        raise ValueError('전진 전략 키·표시명 중복 또는 역할 오류')
    if [s.key for s in STRATEGIES if s.role=='정식']!=[BASIC]:
        raise ValueError('전진 정식·비교 역할 오류')
    for key,common,boost in ((COMMON_K,True,False),(COMMON_A,True,True),(BASIC,False,False),(AUGMENTED,False,True)):
        if key not in items or (items[key].common,items[key].boost)!=(common,boost):
            raise ValueError('필수 전진 전략 누락 또는 설정 오류')
    if any((s.file==REVIEW_FILE)!=(s.key not in (BASIC,AUGMENTED)) for s in STRATEGIES) or items[BASIC].file==items[AUGMENTED].file:
        raise ValueError('전진 원장 위치 오류')
    return items

def account_list():
    from 계획116 import CAPITALS
    if len(set(CAPITALS))!=len(CAPITALS) or not CAPITALS or any(type(n)!=int or n<=0 for n in CAPITALS):
        raise ValueError('전진 자금 중복 또는 오류')
    return [dict(전략=s.key,역할=s.role,초기자금=n,원장=s.file,공통=s.common,증액=s.boost)
            for s in strategies().values() for n in CAPITALS]

def ledger(rec,s):
    return rec[REVIEW][s.key] if s.file==REVIEW_FILE else rec[s.key]

def verify_accounts(rec):
    expected=account_list()
    audit=rec[REVIEW]
    if audit.get('구성')!=expected:
        raise ValueError('전진 계좌 구성·역할 불일치')
    expected_keys={s.key for s in strategies().values() if s.file==REVIEW_FILE}
    if {k for k,v in audit.items() if isinstance(v,dict) and '계좌' in v}!=expected_keys:
        raise ValueError('전진 복기 원장 누락 또는 중복')
    for s in strategies().values():
        b=ledger(rec,s)
        funds={str(x['초기자금']) for x in expected if x['전략']==s.key}
        if (set(b['계좌'])!=funds or any(b['계좌'][k]['초기']!=int(k) for k in funds)
                or any(b[k]!=audit[k] for k in ('시작일','기준일','일수')) or b['기준일']!=rec['시장']['일자']):
            raise ValueError(s.key+' 전진 계좌·기간 불일치')
    return len(expected)

