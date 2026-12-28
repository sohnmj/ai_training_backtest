"""Build matched cohort and year tables from the verified daily-bar replay."""
from pathlib import Path
import csv, json
from collections import defaultdict,Counter
from statistics import mean,median
p=Path('results/comparisons/14차_03_독립진입_2022')
def table(k):return list(csv.DictReader((p/(k+'.csv')).open(encoding='utf-8-sig')))
a=table('windows');z=table('orders');s=table('signals')
prev={r['start']:r['end'] for r in csv.DictReader(Path('results/diagnostics/14차_B_급등29_진단/windows.csv').open(encoding='utf-8-sig'))}

assert len(prev)==319
d=[r[0]for r in json.loads(Path('공용데이터/지수/KOSPI.json').read_text(encoding='utf-8-sig'))if '20220101'<=r[0]<='20261224']
regs={d[d.index(r['date'])+1]:r['regime'] for r in s}
stats=[]
arms=list(dict.fromkeys(x['arm']for x in a))
assert all(x['end']==prev[x['start']] for x in a if x['start'] in prev)
for fill in ['95','100']:
    for label in ['전체','종전319','672이후','2024','2025','2026']:
        sets=defaultdict(dict)
        for x in a:
            if x['fill']!=fill:continue
            t=x['start']
            if label=='전체' or label=='종전319' and t in prev or label=='672이후' and t>d[671] or t.startswith(label):
                sets[x['arm']][t]=x
        if label=='종전319':assert set(sets['코스피'])==set(prev)
        for arm,g in sets.items():
            assert g.keys()==sets['코스피'].keys()
            row=dict(group=label,fill=fill,arm=arm,N=len(g))
            for k in ('r3','r5','r8'):
                row[k]=mean(float(x[k])for x in g.values())
                for other,key in [('기존20','old'),('코스피','KOSPI')]:
                    row['vs_'+key+k[-1]]=row[k]-mean(float(x[k])for x in sets[other].values())
            row.update(median8=median(float(x['r8'])for x in g.values()),worst=max(float(x['mdd'])for x in g.values()),weight=mean(float(x['weight'])for x in g.values()),no_buy=sum(int(x['buys'])==0 for x in g.values()) if arm!='코스피' else '',hit5=sum(float(x['r8'])>=5 for x in g.values()),hit10=sum(float(x['r8'])>=10 for x in g.values()))
            stats.append(row)
def export(name,data):
    with (p/name).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=data[0]);w.writeheader();w.writerows(data)
export('cohorts.csv',stats)
delta=[];extra=[]
for f in ['95','100']:
    net=Counter();base=Counter()
    for o in z:
        if o['fill']!=f or o['arm'] not in ('일반상승허용','기존20'):continue
        if o['pnl']:
            (net if o['arm']=='일반상승허용' else base)[o['code'],o['stock']]+=float(o['pnl'])/674000000
        elif o['arm']=='일반상승허용' and regs[o['date']]=='일반 상승' and o['reason']=='주도주':
            extra.append(o)
    for c,n in sorted(net.keys()|base.keys(),key=lambda k:base[k]-net[k]):
        delta.append(dict(fill=f,code=c,name=n,base=base[c,n],normal=net[c,n],diff_pp=net[c,n]-base[c,n]))
    change=next(x['vs_old8'] for x in stats if x['arm']=='일반상승허용' and x['group']=='전체' and x['fill']==f)
    assert abs(sum(x['diff_pp']for x in delta if x['fill']==f)-change)<1e-7
export('contribution.csv',delta);export('normal_orders.csv',extra)
titles={'코스피':'코스피','기존20':'기존 20일 눌림 + 강한 상승 주도주','일반상승허용':'기존 + 일반 상승 주도주','5일교체':'눌림만 5일선으로 교체','10일교체':'눌림만 10일선으로 교체','돌파672추가':'기존 + 거래대금 동반 신고가 돌파(672일)','돌파672교체':'20일 눌림을 돌파로 교체(672일)','5일추가':'기존 + 5일 눌림','10일추가':'기존 + 10일 눌림','돌파추가':'기존 + 돌파(250일 가정)','돌파단독':'돌파 단독(250일 가정)','돌파672단독':'돌파 단독(672일)','5일단독':'5일 눌림 단독','10일단독':'10일 눌림 단독','20일단독':'20일 눌림 단독','돌파5월22제외':'돌파 단독(250일)에서 2026-05-22 삼성전기 제외','돌파삼성전기제외':'돌파 단독(250일)에서 삼성전기 제외'}
def matrix(label,fill,which):
    lines=['| 전략 | 3일 | 5일 | 8일 | 기존 대비 8일 | 코스피 대비 8일 | 8일 중앙값 | 최악 낙폭 | 무매수 |','|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for arm in which:
        x=next(r for r in stats if r['arm']==arm and r['group']==label and r['fill']==fill)
        lines.append('| '+titles[arm]+' | '+' | '.join(f'{x[k]:+.3f}%' for k in ('r3','r5','r8'))+f" | {x['vs_old8']:+.3f}%p | {x['vs_KOSPI8']:+.3f}%p | {x['median8']:.3f}% | {x['worst']:.2f}% | {x['no_buy']} |")
    return '\n'.join(lines)
primary=arms[:6]
text=['''# 03 진입 신호 독립 검산 · 2022~2026년 공용자료

**일반 상승장에 주도주 신규 진입을 여는 안만 후속 검증을 권한다.** 8일 비용 후 평균은 체결률 95%에서 기존보다 0.204%p, 100%에서 0.185%p 개선됐다. 코스피와의 차이는 +0.001%p, +0.006%p에 그쳤다. 3일에는 기존보다 낮고 5일에는 기존을 앞선다. 기존 20일 눌림을 5일 또는 10일로 당기거나 돌파 경로를 추가한 안은 전체 8일 평균이 낮았다.

**해석 범위**　개정 02를 확인 가능한 부분 표본으로 재구성한 정량 검산이다. 2022~2023년은 시세와 두 해 재무 비교에 썼다. 2024-03-08에 처음 두 기업 이상을 채점했고 주문일 기준 2024-03-11~2026-12-15의 674개 시작일을 구성했다. 마지막 평가는 2026-12-24다. 2022~2023년을 무매수 구간으로 집계하지 않았다. 2024-09-26이 지수 672번째 거래일이고 그 뒤 주문 가능한 신호일은 당일을 포함해 강한 상승 182일, 일반 상승 75일, 횡보 35일, 조정 169일, 강한 하락 85일이다.

## 1. 전체 674개 시작일

각 행은 3·5·8일 비용 후 평균 수익률을 나타낸다. 낙폭은 8일 최대 하락 폭의 최악값이고 무매수는 구간 수다. 5·10일 교체는 강한 상승 주도주를 유지했다. 20일은 기존안이다. 돌파는 기존 우선순위만으로는 매수하지 못하던 종목을 별도 경로로 허용했다. 독립 신호에 대한 이력 기준이 명시되지 않아 본표는 긴 쪽인 672일과 연속 61일을 적용했다. 250일 가정은 별도로 표시했다.''']
for f in ['95','100']:text.extend(['### 체결률 '+f+'%',matrix('전체',f,primary)])
text.append('''## 2. 연도별 차이와 집중도

8일 평균, 시작일의 연도 기준이다. 구간 끝이 다음 해에 걸리는 경우를 포함한다.

| 체결률 | 시작 연도 | 구간 수 | 기존 | 일반 상승 허용 | 5일 교체 | 10일 교체 | 돌파 추가(672일) | 코스피 |
|---|---|---:|---:|---:|---:|---:|---:|---:|''')
for f in ['95','100']:
    for y in ['2024','2025','2026']:
        by={x['arm']:x for x in stats if x['group']==y and x['fill']==f}
        text[-1]+=f"\n| {f}% | {y} | {by['코스피']['N']} | "+' | '.join(f"{by[a]['r8']:+.3f}%"for a in primary[1:]+['코스피'])+' |'
text.append('''일반 상승 주도주 주문은 95%에서 248건, 100%에서 227건이다. 중복 시작일을 제거하면 각각 93개 종목·체결일이다. 기존보다 8일 수익이 높은 구간과 낮은 구간은 각각 56대 67, 55대 64다. 일부 큰 이익이 평균을 끌어올렸다. 100% 체결에서 삼성전기 손익 차이가 전체 평균 개선 0.185%p 중 0.179%p다. 두 계좌 간 종목별 손익 차이로, 종목 제거 후 재배정한 성과와 구분한다. 최악 낙폭도 기존 21.81%에서 22.65%로 커졌다.

## 3. 종전 319개 시작일 대조

종전 B안 진단표에서 시작일과 종료일만 가져왔다. 319개 모두 같은 8거래일을 확인했다. 수익률과 매매는 새로 계산했다. 과거 319개는 전체의 부분집합으로 독립 검증 표본이 아니다.''')
for f in ['95','100']:text.extend(['### 종전 구간 · '+f+'%',matrix('종전319',f,primary+['돌파단독'])])
text.append('## 4. 신호 단독과 추가 진입의 구분\n\n단독은 다른 개별주 경로와 증액을 모두 끈 결과다. 추가는 기존 20일 눌림과 강한 상승 주도주를 유지한다. 250일 가정은 독립 돌파를 눌림과 같은 이력으로 본 민감도다. 두 삼성전기 제외 행은 초기 2024~2026 검산에서 발견한 집중도를 확인하는 사후 진단이다.')
for f in ['95','100']:text.extend(['### 추가 검산 · '+f+'%',matrix('전체',f,arms[6:])])
text.append('''## 5. 실행 기준과 한계

| 구분 | 적용 내용 |
|---|---|
| 입력 | 공모전 공용데이터에서 2022-01-03~2026-12-24의 1,218개 코스피 거래일만 사용했다. 이전 연도 시세·점수는 쓰지 않았다. 연도별 주가 5개와 지수, 분기공시를 읽고, 매매 프로그램 공용자료에서 감사 근거·계정·결산월·WICS·지정 정보·수정계수를 추출했다. 2023년 결산은 2024년 접수라 분할 파일에 빠져 있어 398건을 따로 연결했다. |
| 02 표본 | 주가에서 한 번이라도 코스피로 나타난 380개 코드 중 시점별 근거 확인 종목에 한정한다. 결산월 12월, 주간 명단 대용으로 직전 주 마지막 거래일 코스피 시세 존재, 당일 코스피, 보통주 코드·영업기업 분류, 직전 20일 거래대금 중앙값 100억 원 이상을 썼다. 채점 이력이 있는 기업은 총 61개, 연도별 17·47·60개다. 상장폐지 포함 전체 명단과 상품 분류의 완전한 시점 복원은 아니다. |
| 감사·거래 제한 | 최근 연간 사업보고서 당기 적정·계속기업 불확실성 없음의 구조화 근거, 기존 감사 대조 자료, 일부는 별도·연결 감사 본문의 적정 문구 및 불확실성 단락 자동 확인을 사용했다. 03확장 감사 자료에서 본문점검을 분리 표시했다. 거래정지·상태 표시와 보유한 투자경고·위험 공지 이후 20거래일을 차단하는 근사치다. 해제일, 상장심사, 정정 이력 및 개별 원문 전수 검증은 미완이다. |
| 재무 | 공시 다음 거래일부터 최신 180일 이내 자료로 자본·최근 4분기 영업이익·영업현금흐름 양수 및 이자보상 3배를 심사했다. 연간 + 당해 누적 − 전년 동기 누적으로 환산했다. 이자비용 미확인 시 양수 지급액으로 대용했다. 연간 공시 전 1분기에는 직전 공개 결산을 쓰고 4월부터 전년도 결산 미확인은 보류했다. 금융 22종목의 합산 자료만으로 분기별 흑자 수와 건전성 판정을 다 복원할 수 없어 보류했다. |
| 점수 | 재무 40·추세 30·위험 30, 동점 평균순위, 전년도 말 WICS와 사업별 코드 예외로 15개 산업군을 구성했다. 세부 사업부 매출·이익 원문 대조를 대신하는 근사다. 동종 5개 이상이면 전체와 동종 반반, 미만이면 전체만 사용했다. 위험 지표 등 계산을 위해 121개 연속 유효 일봉을 확인했다. 조사 60점·20개, 최종 65점을 유지했다. AI 원문 보정, 발표 일정, 핵심 계약 청산, ETF와 장중 호가 자료는 공통 제외했다. |
| 경로 | 종가 > 60일선 > 200일선이고 200일선이 20거래일 전보다 높아야 한다. 눌림은 유효 250봉, 전일 해당 선 이하에서 당일 종가가 선을 넘고 거래량이 직전 20일 평균을 초과한다. 주도주는 실거래 672일과 연속 61일, 종가 > 20일선 > 60일선, 60일선 상승과 20·60일 초과수익 양수를 유지한다. 일반 상승안에서만 일반 상승 신규를 열었다. 돌파는 당일 종가가 직전 20일 고가 최댓값, 종가×거래량이 직전 20일 평균을 각각 초과해야 한다. 별도 돌파는 모든 국면에서 검사하고 중복 주문은 합친다. |
| 주문 | 매번 현금 1억 원으로 시작해 비용 포함 가용 현금을 유효 주문에 균등 배분했다. 09시 05분 호가 대신 다음 시가에 정수 주로 매수하고 체결률은 주문 수량에 곱한 뒤 내렸다. 매도는 전량 체결 가정이다. +3% 초과 갭과 전일 60일선 이하 시가를 제외했다. 종목·업종·비중·상관·계좌 및 거래당 위험 한도와 손실 중단·감액은 해제했다. 증액은 강한 상승에서 두 시점 비용 후 이익이고 주도주로 재선정된 경우 1회다. |
| 청산과 평가 | 주문별 2 ATR 손절은 유지했다. 시가가 손절선 이하면 시가, 장중 도달 시 손절선, 종가 60일선 이탈은 다음 시가에 매도했다. 편도 0.15% 비용을 매수와 매도에 적용했다. 3·5일은 당일 종가에서 매도 비용을 차감해 평가하고 보유를 이어갔다. 8일에는 종가 청산했다. 코스피는 전일 종가에서 같은 평가일 종가까지의 지수 등락률이다. |
| 해석 | 시작일이 하루씩 겹치므로 같은 신호가 여러 번 반영된다. 수익률은 독립 구간의 평균으로 표시하며 누적수익률로 연결하지 않는다. 미체결·무매수 포함이다. 작은 차이는 호가·슬리피지와 자료 보완에 따라 달라질 수 있다. |

## 원표 및 재현

[비교표](cohorts.csv) · [요약](summary.csv) · [시작일별 결과](windows.csv) · [주문·청산](orders.csv) · [일반 상승 체결](normal_orders.csv) · [종목별 기여](contribution.csv) · [채점](screen.csv) · [신호](signals.csv) · [입력과 버전](inputs.json)

저장소 루트에서 [실행 코드](../../../experiments/14차_03_독립진입_2022/replay.py), [원장 대조](../../../experiments/14차_03_독립진입_2022/verify.py), [표 생성](../../../experiments/14차_03_독립진입_2022/report.py) 순으로 Python 3.12의 UTF-8 모드로 실행한다. 공용데이터의 03보완·03확장은 추출 완료한 입력이다. 최초 추출에만 매매 프로그램 공용자료가 필요하다. 종전 319개 날짜 대조는 [B안 구간 원표](../../diagnostics/14차_B_급등29_진단/windows.csv)를 사용한다. [2024년부터만 계산한 초기 비교](../14차_03_독립진입/summary.csv)는 준비 기간과 채점 가능 표본이 다르다.''')
(p/'결과.md').write_text('\n\n'.join(text)+'\n',encoding='utf8')
print(len(stats),len(extra),len(delta))

