from pathlib import Path
import csv
from collections import Counter,defaultdict
from statistics import mean,median
p=Path('results/comparisons/14차_04_스윙매수확대')
p=p/'완화'
def read(n):
    with (p/(n+'.csv')).open(encoding='utf-8-sig')as file:yield from csv.DictReader(file)
allrows=list(read('summary'))
arms=list(dict.fromkeys(r['arm']for r in allrows))
def get(a,f=100,g='전체'):return next(x for x in allrows if x['arm']==a and x['fill']==str(f) and x['group']==g)
win='갭7횡보60일반세부';alt='갭7횡보80일반세부'
from math import isclose
def chk(x,y):assert isclose(float(x),y,abs_tol=1e-7),(x,y)
def key(x):return x['arm'],x['fill'],x['start']
log=Counter();trades=defaultdict(list);paid=defaultdict(float);ret=defaultdict(float);carry=Counter()
for x in read('orders'):
    k=key(x)
    log[k]+=float(x['flow'])
    w=k+(x['code'],)
    if float(x['flow'])<0:paid[w]-=float(x['flow'])
    else:ret[w]+=float(x['flow'])
for x in read('trades'):
    k=key(x);w=k+(x['code'],)
    paid[w]-=float(x['paid']);ret[w]-=float(x['proceeds'])
    chk(x['ret'],100*(float(x['proceeds'])/float(x['paid'])-1))
    trades[k].append(float(x['ret']))
assert max(map(abs,paid.values()))<.001 and max(map(abs,ret.values()))<.001
for x in read('carry_orders'):carry[key(x)]+=float(x['flow'])
for x in read('continuous'):chk(x['r'],carry[key(x)]/1e6)
windows=list(read('windows'))
assert len(windows)==674*18*2
for x in windows:
    chk(x['r8'],log[key(x)]/1e6)
    assert len(trades[key(x)])==int(x['trades'])
for x in allrows:
    rows=[t for t in windows if t['arm']==x['arm'] and t['fill']==x['fill'] and x['group'] in ('전체',t['sub'],t['phase'],t['start'][:4])]
    assert len(rows)==int(x['n'])
    z=[v for r in rows for v in trades[key(r)]]
    if z:chk(x['trade'],mean(z));chk(x['win'],100*sum(v>0 for v in z)/len(z))
    if z and min(z)<0<max(z):chk(x['ratio'],mean(v for v in z if v>0)/-mean(v for v in z if v<0))
    chk(x['r8'],mean(float(t['r'])for t in rows))
    chk(x['worst'],max(float(t['mdd'])for t in rows))
    for name,sign in [('up',1),('down',-1)]:
        q=[r for r in rows if sign*float(r['idx'])>0]
        if q:chk(x[name],100*sum(float(r['r'])for r in q)/sum(float(r['idx'])for r in q))
    if x['down']:chk(x['defense'],100-float(x['down']))
def tab(head,body):
    return '\n'.join('| '+' | '.join(map(str,row))+' |' for row in [head,['---']*len(head),*body])
def metric(x,k):
    if x[k]=='':return '—'
    if k in ('buys','new','lost','n','first','trades','hit5','hit10'):return x[k]
    v=float(x[k])
    if k=='ratio':return f'{v:.3f}'
    if k in ('r3','r5','r8','delta','idx','excess','trade','carry','med'):return f'{v:+.3f}'
    return f'{v:.2f}'
def table(labels,keys,records):
    return tab(labels.split(),[prefix+[metric(r,k) for k in keys.split()] for prefix,r in records])
lines=['# 단기 스윙 매수 제한 완화 검산','',
'**8거래일 평균 1위는 두 체결률 모두 갭7횡보60일반세부다.** 100% 체결 +1.468%, 95% 체결 +1.445%다. 거래당 수익률과 손익비는 현행보다 낮다. 같은 표본으로 조건을 선택했으므로 별도 기간에서 확인하기 전까지 검증 후보로 둔다.','',
'## 조건과 비교 범위','',
'- 개별주 현행은 02 적격·감사 확인, 60점·조사 20개·최종 65점, 20일선 눌림 및 일반·강한 상승 주도주다. ETF는 제외했다. 2022년 이후 이력, 2024-03-11~2026-12-15 시작, 매번 현금 1억 원, 다음 시가 체결, 편도 0.15%, 매수 수량 내림·매도 전량 체결, 8일차 종가 정산이다. 공통 위험 한도는 이전 검산과 같이 해제했다.',
'- 갭5·7은 개별주 신규·증액의 전일 종가 대비 시가 상한을 +3%에서 각각 +5%·+7%로 바꾼다. 시가가 전일 60일선보다 높아야 한다. 물량별 2 ATR·갭 손절, 종가 60일선 이탈 청산을 유지한다.',
'- 횡보60·80은 횡보에서도 종목 주도주 요건을 그대로 충족하고 S가 0.60·0.80 이상이면 신규 심사한다. S는 02 채점 종목군 안에서 20·60일 코스피 초과수익률의 백분위 평균이다. 눌림이 중복되면 눌림으로 유지한다. 조정·강한 하락의 주도주 신규는 닫아 둔다.',
'- 일반은 강한 상승에서만 허용하던 보충·추가를 일반 상승에도 허용한다. 보유 종목의 주도주 재선정과 전일 종가·다음 시가 양쪽 비용 후 이익을 요구한다. 전량 청산 전 1회 한도다.',
'- 현행은 균등 배정, 상대강도는 1+S로 배정한다. 세부는 폭이 혼재하며 대형주·업종 중 하나라도 집중된 상승일, 전반적 하락일, 하락전환 D 또는 강한 하락일에만 (1+S)²로 차등을 키운다. 다른 날에는 1+S다. 각 가중치를 합계로 나눠 당일 가용 현금을 나눈다. 후보가 하나면 동일하다. 가중치와 완화 폭은 이번 실험 가정이다.',
'- 18개 안에 현행과 배분 대조군을 포함했다. 사후에 본 전면 해제 결과는 이 순위에서 제외했다. 미확인을 정상으로 바꾸지 않았다. 실제 09시 05분 호가·AI 판단을 재현하지 않았다. 각 구간은 중복되며 신호는 전일 종가까지만 사용한다.','',
'## 체결률별 순위','',
'단위는 %이며 차이는 %p, 손익비는 배수다. 거래는 종목별 최초 매수부터 전량 매도까지 합쳤다. 손익비와 승률은 함께 보며 승률 하한은 없다. 코스피 평균 +0.968%, 최대낙폭 최악 21.18%·중앙 2.88%다. 상승 392개·하락 281개에서 각각 평균 수익률 비율을 썼다. 보합 1개를 참여율에서 뺐다. 방어율은 100%에서 하락 참여율을 뺀 값이다.','']
for f in (100,95):
    rank=sorted([get(a,f)for a in arms],key=lambda x:-float(x['r8']))
    assert rank[0]['arm']==win
    records=[([j,r['arm']],r) for j,r in enumerate(rank,1)]
    lines+=['### 매수 체결률 '+str(f)+'%','',table('순위 조건 8일 현행차 지수차 거래당 손익비 승률 상승참여 하락참여 방어율 낙폭최악 낙폭중앙','r8 delta excess trade ratio win up down defense worst meddd',records),'',
    table('순위 조건 3일 5일 8일중앙 +5% +10% 무매수율 비중 종료거래 신규체결차이 기존체결누락 연속수익률','r3 r5 med hit5 hit10 no_buy weight trades new lost carry',records),'']
lines+=['신규 체결과 누락은 현행 대비 시작일·주문일·종목 기준의 차이다. 현금 소진과 기존 포지션 변화가 포함된다. 연속 수익률은 2024-03-11~2026-12-24까지 매일 현금과 보유분을 이월하고 마지막 종가에 청산한 별도 모의계좌다. 8일마다 청산하지 않으며 같은 기간 코스피는 +95.74%다.','',
'## 횡보 시작 구간과 연도별 차이','',
'횡보 시작 46개 중 코스피 상승 26개, 하락 20개다. 100% 체결 1위 안의 횡보 신규는 고유 17거래일, 4종목에 몰렸다. 0.60은 이 표본에서 횡보 주도주 진입에 별다른 제약이 없었다. 0.80은 첫날 매수가 13개로 줄었다. 방어율이 100%를 넘으면 지수가 내린 구간에서 전략 평균은 양수다. 반대로 상승 참여율이 음수면 지수가 오른 구간에서 전략 평균은 음수다.','']
for f in (100,95):
    lines+=['### '+str(f)+'% 체결의 시작 상태별 비교','',table('구분 조건 표본 첫날매수 8일 코스피 거래당 손익비 승률 상승참여 하락참여 방어율 최악낙폭','n first r8 idx trade ratio win up down defense worst',[([g,a],get(a,f,g))for g in ('횡보','강한 상승','일반 상승','조정J','하락전환D','강한 하락','2024','2025','2026') for a in (['현행',win,alt] if g=='횡보' else ['현행',win])]),'']
lines+=['[성과 집계](summary.csv) · [구간](windows.csv) · [매매 원장](orders.csv) · [종료 거래](trades.csv) · [이월 계좌](continuous.csv) · [이월 매매](carry_orders.csv) · [입력 해시](inputs.json)','',
'저장소 루트에서 `python -B -X utf8 experiments/14차_04_스윙매수확대/expand.py --moderate` 실행 후 같은 폴더의 `report.py`를 실행한다.','']
(p/'결과.md').write_text('\n'.join(lines),encoding='utf8')
print(len(windows),len(allrows),'verified')

