"""116 코스피 종가 환경 계산. 파일 갱신·네트워크 조회·주문 기능 없음.

선택 자료는 종목자료/WICS/적용연도.csv로 준비한다. 예컨대 2027.csv에는
year,Code,업종코드,업종명,분류,기준일 열을 넣고 year=2027, 기준일은 2026-12의
실제 연말 WICS 기준일로 통일한다. 6자리 코드는 문자열이며 기존 업종/분류.csv의
분류명과 코드 체계를 쓴다. 파일을 제공하지 않으면 새해에 지난 명부를 재사용하지 않는다.

종목자료/장세보완/YYYY-MM-DD.json은 선택 입력이다. 기준일=판단일, 근거=출처가 필요하다.
VKOSPI와 직전 3년 95백분위 V95, 미수 반대매매비율(%)과 직전 3년 반대95(%)를
선택적으로 입력한다. 비율기준일은 판단일보다 두 거래일 앞선 날이다.
"""
import csv
import datetime as dt
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
import 마감선별 as scan
from 마감선별 import 보관입력

SEED = '2026-12-24'
BASE = Path(__file__).resolve().parent.parent / '백테스트'
STUDY = BASE / '01_현행116'
SOURCE = BASE / '03_이전실험/실험_2025_2026'
GROUPS = {'반도체', '기타경기민감', '방어', '혼합', '금융', '미분류'}


def _check(ok, msg):
    if not ok:
        raise ValueError('116 장세 · ' + msg)


def _num(x, label, positive=False):
    _check(type(x) in (int, float) and math.isfinite(x) and x >= 0 and (not positive or x > 0),
           label + ' 수치 오류')
    return x


def _trend(v):
    def ma(n, ago=0):
        return math.fsum(v[-n-ago:len(v)-ago]) / n
    c = v[-1]
    a, b, d = (ma(n) for n in (20, 60, 120))
    s, t, u = a-ma(20,5), b-ma(60,5), d-ma(120,20)
    loss = c / max(v[-60:]) - 1
    if c < a and c < b and s < 0 and t < 0 and ((b < d and u < 0) or loss <= -.15):
        phase = '강한 하락'
    elif (c < a and (s < 0 or loss <= -.05)) or (c < b and (t < 0 or loss <= -.10)):
        phase = '조정·하락전환'
    elif c > a > b > d and min(s,t,u) > 0 and loss > -.05:
        phase = '강한 상승'
    elif c > b and t > 0 and (c > d or c > a):
        phase = '일반 상승'
    else:
        phase = '횡보'
    return dict(국면=phase,종가=c,이평5=ma(5),이평20=a,이평60=b,이평120=d,기울기20=s,
                기울기60=t,기울기120=u,낙폭=loss,일수익=c/v[-2]-1,코스피20일=c/v[-21]-1,
                below5=c<ma(5) and v[-2]<ma(5,1))


def _episode(state, day, phase):
    active = state.get('사건', '')
    low = state.get('저점')
    first = state.get('저점일', '')
    arm = bool(state.get('재무장', True)) or phase['낙폭'] > -.05
    if arm and phase['낙폭'] <= -.10:
        active, low, first, arm = day, phase['종가'], day, False
    if phase['국면'].endswith('상승'):
        active, low, first = '', None, ''
    if active and phase['종가'] < low:
        low, first = phase['종가'], day
    age = (0 if day == first else state['저점경과일']+1) if active else None
    return dict(사건=active,저점일=first,저점=low,저점경과일=age,재무장=arm,
                반등률=phase['종가']/low-1 if active else None)


def _early(x):
    return bool(x['사건'] and 1 <= x['저점경과일'] <= 20 and x['국면'] in ('조정·하락전환','횡보')
                and x['심리'] not in ('패닉','과열') and x['일수익'] > -.03
                and x['반등률'] >= .03-1e-12 and x['종가'] > x['이평5'])


def _csv(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        yield from csv.DictReader(f)


def _riskdata(days, extras):
    today = days[-1]
    if extras is None or extras == {}:
        if today <= SEED:
            for row in _csv(보관입력(STUDY/'시장국면확장/위험자료/일별.csv')):
                if row['Date'] == today:
                    return {k:float(row[k]) if row[k] else None
                            for k in ('VKOSPI','V95','반대매매비율','반대95')} | dict(
                            비율기준일=row['비율기준일'],기준일=today,근거='보관 위험자료')
        return {}
    _check(isinstance(extras,dict) and extras.get('기준일')==today, '장세보완 기준일 확인')
    _check(isinstance(extras.get('근거'),str) and extras['근거'].strip(), '장세보완 근거 확인')
    _check(set(extras)<=set('기준일 근거 VKOSPI V95 반대매매비율 반대95 비율기준일'.split()), '장세보완 항목 확인')
    for k in ('VKOSPI','V95','반대매매비율','반대95'):
        if extras.get(k) is not None:
            _num(extras[k],k,k in ('VKOSPI','V95'))
    if extras.get('반대매매비율') is not None or extras.get('반대95') is not None:
        _check(extras.get('비율기준일')==days[-3], '미수 반대매매 비율기준일 오류')
    return dict(extras)


def _sentiment(x, risk):
    def ge(v, bound):
        if v is None or bound is None:
            return None
        return v >= bound
    def vote(marks, k, yes):
        n = sum(i is True for i in marks)
        holes = marks.count(None)
        return yes if n >= k else '비해당' if n+holes < k else '미확인'
    vk, v95 = risk.get('VKOSPI'), risk.get('V95')
    vol = ge(vk,30) or ge(vk,v95)
    sell = ge(risk.get('반대매매비율'),risk.get('반대95'))
    loss, b, mult = x['낙폭'],x['상회율'],x['거래대금배수']
    p = [loss<=-.20,vol,b<15 if b is not None else None,ge(mult,2),sell,ge(x['하락비율'],90)]
    fear = vote([loss<=-.10,b<30 if b is not None else None,x['일수익']<=-.03,ge(vk,30)],2,'공포')
    hot = vote([x['코스피20일']>=.10,x['종가']/x['이평20']>=1.05,ge(b,75),ge(mult,1.5)],3,'과열')
    panic = vote(p,3,'패닉')
    normal = (panic==fear==hot=='비해당' and b is not None and 30<=b<=75
              and abs(x['일수익'])<.03 and mult is not None and mult<1.5)
    mood = ('패닉' if panic=='패닉' else '공포' if fear=='공포' else '과열' if hot=='과열'
            else '정상' if normal else '미확인')
    return dict(심리=mood,패닉=panic=='패닉',패닉상태=panic,패닉충족=p.count(True),패닉결측=p.count(None),
                공포=fear,과열=hot,패닉근거=dict(zip(('낙폭','변동성','시장폭','대금','미수','하락수'),p)))


def _wics(root, day):
    year = int(day[:4])
    base = STUDY/'업종/분류.csv'
    custom = root/'WICS'/f'{year}.csv'
    lookup = {}
    dates = set()
    mapping = {}
    path = custom if year>2026 and custom.is_file() else base
    for row in _csv(보관입력(path) if path==base else path):
        if path == base and int(row['year'])!=year:
            continue
        if path == custom:
            d = dt.date.fromisoformat(row['기준일'])
            _check(int(row['year'])==year and d.month==12 and d.year==year-1, '전년 말 WICS 적용일 불일치')
            dates.add(d)
        code, sector = row['Code'],row['업종코드']
        group = row['분류'].replace(' ','')
        _check(re.fullmatch('[0-9A-Z]{6}',code) and code not in lookup, 'WICS 코드 중복·형식 오류')
        _check(group in GROUPS and re.fullmatch('G[0-9]{4}',sector), 'WICS 중분류·산업군 오류')
        _check(mapping.setdefault(sector,group)==group, 'WICS 산업군 매핑 충돌')
        lookup[code] = sector,group
    if path == custom:
        _check(len(dates)==1 and lookup, 'WICS 연말 기준일 확인')
    return lookup


def _limits(cap, lookup, codes, boost):
    total = sum(cap.values())
    _check(total>0,'전일 시가총액 없음')
    weights=Counter()
    for code,val in cap.items():
        weights[lookup.get(code,('UNK','미분류'))[0]] += val
    out={}
    for code in codes:
        sector,group = lookup.get(code,('UNK','미분류'))
        wt = weights[sector]/total
        extra = .15 if sector==boost else .10
        if group=='반도체':
            limit=all_limit=min(.55,max(.20,wt+extra))
        elif group=='기타경기민감':
            limit,all_limit=min(.35,max(.15,wt+extra)),.65
        else:
            limit,all_limit={'혼합':(.20,.35),'방어':(.15,.25),'금융':(.20,.35),'미분류':(.10,.10)}[group]
        out[code]=dict(sector=sector,group=group,sector_cap=limit,group_cap=all_limit,weight=wt,
                       stock_cap=.05 if group=='미분류' else .25)
    return out


# archive rows = (종가, 기준가, 거래대금, 시총, 시장폭 산입, 상장주식수)
def _archive(days,official=True,*,legacy=False):
    if not days:
        return {}
    scan.실행준비()
    import pyarrow.parquet as pq
    rows = {d:{} for d in days}
    cols = 'Date Code Name Open Close Changes Amount Market Marcap Volume Stocks'.split()
    corrected={r['Date'] for r in _csv(보관입력(STUDY/'업종/시총불일치점검.csv')) if r['Date']<=days[-1]}
    def one(d,r):
        code = r['Code']
        if r['Market']!='KOSPI' or not code.endswith('0'):
            return
        c,change,amt,cap,opening,vol,shares=(int(r[k]) for k in ('Close','Changes','Amount','Marcap','Open','Volume','Stocks'))
        # 과거 확정 화면 재현만 당시 분류를 쓴다. 전진 계산의 준비 이력도 날짜별 보통주로 복원한다.
        common = (not re.search('스팩|리츠|기업인수목적',r['Name']) if legacy
                  else scan.is_common(code,r['Name'],d,scan.product_type(r)))
        use = bool(common and opening>0 and vol>0 and c>0 and c-change>0)
        rows[d][code]=(c,c-change,amt,cap,use,shares)
    for year in sorted({int(d[:4]) for d in days}):
        stem=BASE/'03_이전실험/실험_코스피BC_2020_2024/market' if year<2022 else SOURCE/'data'
        path=stem/('full26.parquet' if year==2026 else f'marcap-{year}.parquet')
        subset=[d for d in days if int(d[:4])==year]
        table=pq.read_table(보관입력(path),columns=cols,filters=[('Market','==','KOSPI'),
                          ('Date','>=',dt.datetime.fromisoformat(subset[0])),('Date','<=',dt.datetime.fromisoformat(subset[-1]))])
        for r in table.to_pylist():
            d=str(r['Date'])[:10]
            if d in rows:one(d,r)
    for d in days:
        if d in ('2026-12-23','2026-12-24'):
            for r in _csv(보관입력(SOURCE/'data'/(d+'.csv'))):one(d,r)
        from 정규시세 import daily
        if official and daily(d):
            rows[d]={}
            for r in daily(d).values():one(d,r)
            corrected.discard(d)
        _check(rows[d], '준비 시세 누락 '+d)
    for a,b in zip(days,days[1:]):
        if b not in corrected:continue
        for code,item in rows[b].items():
            prev=rows[a].get(code)
            if prev and item[4] and prev[4] and prev[5]==item[5]:
                rows[b][code]=(item[0],prev[0],*item[2:])
    return rows


def _daily(src, prev, notes, day=None):
    _check(isinstance(src,dict) and src,'전종목 입력 없음')
    out={}; proxy=blank=0
    for code,row in src.items():
        _check(re.fullmatch('[A-Z0-9]{6}',code) and isinstance(row,dict),'전종목 코드 오류')
        if not code.endswith('0'):continue
        c=_num(row['종가'],'종가')
        amt=_num(row['거래대금'],'거래대금')
        vol=_num(row['거래량'],'거래량')
        cap=row.get('시가총액')
        if cap is None or cap==0:
            blank+=1;cap=0
        else:_num(cap,'시가총액',True)
        if row.get('등락액') is not None:
            change=row['등락액']
            _check(type(change) in (int,float) and math.isfinite(change),'등락액 오류')
            ref=c-change
        else:
            # 첫 준비일은 그날의 등락률을 쓰지 않고 연속 거래 여부만 본다.
            ref=prev.get(code,(0,))[0] if prev else c
            if c and vol:proxy+=1
        # 거래 여부만 바꾸고 기존 전일 시총 분모에 사용하는 행은 보존한다.
        use=bool(vol and c and ref>0 and scan.is_common(code,row.get('종목명',''),day,scan.product_type(row)))
        out[code]=(c,ref,amt,cap,use,None)
    if proxy:notes.add('등락액 미제공분은 전일 종가 기준으로 집계해 권리락·액면변경 주의')
    if blank:notes.add('시가총액 누락분은 가중치 계산에서 제외')
    return out


def _history(root,days,src,notes,*,legacy=False):
    # 기존 발표 시점 재현을 따로 지정한 경우만 과거 시세·분류를 적용한다.
    _check(not legacy or days[-1]<=SEED, '신규 거래일에 과거 분류를 사용할 수 없습니다')
    history=_archive([d for d in days if d<=SEED],official=not legacy,legacy=legacy)
    if days[-1]>SEED:notes.add('마감 명부상 스팩·리츠 등 제외로 과거 시총 분모와 차이 가능')
    for i,d in enumerate(days):
        if d<=SEED:continue
        if i==len(days)-1:
            q=src
        else:
            folder=root/d
            _check((folder/'확정.json').is_file() and (folder/'전종목.json').is_file(), '확정 전종목 이력 부족 '+d)
            record=json.loads((folder/'확정.json').read_bytes())
            raw=(folder/'전종목.json').read_bytes()
            _check(record['시장']['일자']==d and record['파일']['전종목.json']==hashlib.sha256(raw).hexdigest(),
                   '과거 전종목 날짜·해시 오류 '+d)
            q=json.loads(raw)
        history[d]=_daily(q,history.get(days[i-1],{}) if i else {},notes,d)
    return [history[d] for d in days]

def _breadth(hist,lookup,notes):
    _check(len(hist)==61,'시장폭 계산에 61일 필요')
    cap={c:r[3] for c,r in hist[-2].items() if r[3]>0}
    _check(cap and len(cap)>=len(hist[-2])*.95, '직전 시총 분모 오류')
    _check(min(map(len,hist))>=max(map(len,hist))*.75, '시장폭 이력 중 대량 누락')
    amounts=[sum(r[2] for r in t.values() if r[4]) for t in hist[-21:]]
    _check(min(amounts)>0,'거래대금 분모 오류')
    actual=[r for r in hist[-1].values() if r[4]]
    _check(len(actual)>0,'거래 종목 없음')
    down=sum(r[0]<r[1] for r in actual)
    # 마지막 60개 수정종가를 최종일 종가 1로 역산한다. 최초 기준일을 포함해 61일이 모두 유효해야 한다.
    n=up=0
    for code in hist[-1]:
        if not all(code in t and t[code][4] for t in hist):continue
        values=[1.]
        for tab in hist[:1:-1]:
            c,ref,*_=tab[code]
            values.append(values[-1]*ref/c)
        n+=1
        up+=math.fsum(values)<60-1e-10
    if n==0:notes.add('시장폭 60일 유효 표본 없음')
    # 종목별 기여를 전일 시총으로 가중한 뒤 20일 복리 연결
    contrib=defaultdict(float); linked=1.;equal=1.
    for old,new in zip(hist[-21:],hist[-20:]):
        returns={code:r[0]/r[1]-1 for code,r in new.items()
                 if r[4] and code in old and old[code][4] and old[code][3]>0}
        den=sum(old[c][3] for c in returns)
        _check(den>0,'업종 기여 시총 분모 없음')
        weights={c:v*old[c][3]/den for c,v in returns.items()}
        for c,v in weights.items():contrib[c]+=linked*v
        equal*=1+math.fsum(returns.values())/len(returns)
        linked*=1+math.fsum(weights.values())
    bygroup=Counter()
    for c,v in contrib.items():
        bygroup[lookup.get(c,('UNK',''))[0]]+=max(0,v)
    positive=sum(bygroup.values())
    missing=bygroup.pop('UNK',0)
    biggest=min(bygroup,key=lambda k:(-bygroup[k],k),default='')
    share=bygroup[biggest]/positive if positive and biggest else None
    sector=None if share is None else (True if share>=.50 else False if share+missing/positive<.50 else None)
    if sector is None:notes.add('업종집중 미확인, 가산 한도 미적용')
    leaders=sorted(cap,key=lambda c:(-cap[c],c))[:10]
    top=sum(max(contrib[c],0) for c in leaders)/positive if positive else None
    return cap,dict(거래종목=len(actual),당일거래대금=amounts[-1],전20일거래대금평균=sum(amounts[:-1])/20,
              거래대금배수=amounts[-1]*20/sum(amounts[:-1]),하락종목=down,하락비율=down*100/len(actual),
              유효수=n,상회율=up*100/n if n else None,최대업종코드=biggest,업종집중=sector,
              최대업종기여율=share*100 if share is not None else None,상위10기여율=top*100 if top is not None else None,
              대형주집중=top>=.5 if top is not None else None,동일가중20일=equal-1,시총가중20일=linked-1,
              양사기여20일=contrib['000660']+contrib['005930'])


def calculate(root,index,rows,previous,extras=None,*,lookup=None,legacy=False):
    """판단일을 포함한 마감선별.bars 결과와 당일 전종목을 사용한다. 외부 호출 및 저장은 하지 않는다."""
    root=Path(root)
    _check(len(index)>=140,'지수 140거래일 이력 필요')
    days=[dt.date.fromisoformat(r[0]).isoformat() for r in index]
    _check(days==sorted(set(days)), '지수 날짜 중복 또는 순서 오류')
    today=days[-1]
    prices=[_num(r[4],'코스피 종가',True) for r in index]
    prior=previous or {}
    prevday=prior.get('시장',{}).get('일자')
    if prevday:_check(prevday==days[-2],'직전일 지수와 확정 날짜 불일치')
    notes=set()
    if today<=SEED:notes.add('저장된 과거 전종목으로 산출')
    if '2026-09-14'<=today and days[-61]<=SEED:notes.add('2026-09-14 이후 저장 시세 간 차이 주의')
    phase=_trend(prices)
    state=prior.get('환경116',{})
    if state:
        _check(state.get('일자')==days[-2] and state.get('종가')==prices[-2], '직전 116 종가·날짜 불일치')
    else:
        for i in range(139,len(days)-1):
            state=_episode(state,days[i],_trend(prices[i-139:i+1]))
    flow=_episode(state,today,phase)
    if lookup is None:lookup=_wics(root,today)
    if not lookup:notes.add('전년 말 WICS 미확인, 미분류 한도 적용')
    history=_history(root,days[-61:],rows,notes,legacy=legacy)
    cap,width=_breadth(history,lookup,notes)
    risk=_riskdata(days,extras)
    x=dict(일자=today,동적한도기준일=days[-2],위험자료=risk,**phase,**flow,**width)
    x.update(_sentiment(x,risk))
    if x['패닉결측']:notes.add('패닉 보조자료 일부 미확인')
    x['조기']=_early(x)
    boost=x['최대업종코드'] if x['업종집중'] and x['코스피20일']>0 else ''
    x['분류']=_limits(cap,lookup,set(rows)|set(cap),boost)
    x['미분류수']=sum(c not in lookup for c in rows)
    x['주의']=sorted(notes)
    json.dumps(x,ensure_ascii=False,allow_nan=False)
    return x
