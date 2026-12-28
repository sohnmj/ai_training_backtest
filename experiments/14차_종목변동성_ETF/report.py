import csv
from pathlib import Path
from statistics import mean
from collections import Counter,defaultdict
p=Path('results/comparisons/14차_종목변동성_ETF')
import json
from statistics import median
from itertools import groupby
def rows(path):
    with path.open(encoding='utf-8-sig') as file:yield from csv.DictReader(file)
def read(a,f,tag,folder=''):
    return list(rows(p/folder/(a+str(f)+'_'+tag+'.csv')))
groups=[(a,f)for f in [100,95]for a in ['현행','완화']]
def summ(g):
    return read(*g,'summary')+read(*g,'summary','국면')
def save(n,records):
    with (p/(n+'.csv')).open('w',encoding='utf-8-sig',newline='')as file:
        w=csv.DictWriter(file,fieldnames=records[0].keys());w.writeheader();w.writerows(records)
data=list(rows(p/'summary.csv'))
ph=list(rows(p/'phase_weight.csv'))
def group(g,e=1):return [x for x in data if (x['arm'],int(x['fill']))==g and int(x['etf'])==e]
def get(g,c,v=30,e=1):return next(x for x in group(g,e)if x['cap']==str(c) and int(x['vol'])==v)
def winner(g,k='r8',e=1):return max(group(g,e),key=lambda x:float(x[k]))
def metrics(x,keys):return ' '.join(f"{float(x[k]):.4f}" for k in keys.split())
def show(x):print(x['cap'],x['vol'],metrics(x,'r8 weight stock long day1_weight day8_weight active_pct active_weight median_weight cash weight50 peak_weight'))
L=[]
def add(t):L.append(t)
def table(header,body):
    add('| '+' | '.join(header.split())+' |')
    add('|'+'---|'*len(header.split()))
    for r in body:
        assert len(r)==len(header.split())
        add('| '+' | '.join(map(str,r))+' |')
    add('')
def ns(x,keys,n=2):return [f'{float(x[k]):.{n}f}' for k in keys.split()]
def label(x):return x['arm']+' '+x['fill']+'% · '+x['cap']+' / '+x['vol']
best=[winner(g)for g in groups]
assert all(x['252670']=='0' for x in data)
add("""# 8거래일 투자율과 수익률 검산

거래당 위험을 1.25배로 고정했다. 100% 체결 수익 1위는 현행 신호·기본 종목 상한·변동성 30%, 95% 체결에서는 현행 신호·강한 상승만 1.25배(A)·변동성 30%다. 동일 기간 코스피 평균 +0.9684%를 넘은 조합은 없다. 정식 채택은 보류한다.

## 1. 투자율

투자율은 매일 종가 보유 평가액을 현금 포함 순자산으로 나눈 뒤 674구간 × 8일을 평균한 값이다. 8일차는 만기 매도 직전이다. ETF는 매입 상품의 평가액으로 잡아 2배 노출을 다시 곱하지 않았다. 보유일 비율은 종가 잔고가 있는 관측치 비율, 보유일 투자율은 그날만의 평균이다. 무매수는 장중 체결이 한 번도 없는 구간 수다. 각 행은 신호·체결률별 수익 1위이며 모든 비율은 %다.
""")
table('신호·체결·상한/변동성 투자율 개별주 상승2배 인버스2배 현금 첫날 8일차 보유일비율 보유일투자율 무매수',[[label(x),*ns(x,'weight stock long inverse cash_weight day1_weight day8_weight active_pct active_weight'),x['cash']] for x in best])
add('현행 100% 수익 1위는 전체 관측의 46.37%가 종가 전액 현금이고, 보유일에도 평균 21.68%만 투자했다. 8일 평균 투자율의 구간 중앙값은 3.88%다. 5,392회 중 50% 이상 투자한 관측은 121회다. 같은 신호·변동성에서 종목 상한을 2배로 풀어도 무매수 200구간은 그대로다.\n')
add('### 전일 마감 국면별 실제 투자율\n\n각 거래일 직전 국면으로 다시 분류했다. 한 날짜가 여러 구간에 포함된다.\n')
def match(x):return {y['phase']:y for y in ph if all(y[k]==x[k]for k in ('arm','fill','vol','cap','etf'))}
names=['강한 상승','일반 상승','횡보','조정J','하락전환D','강한 하락']
table('전일국면 관측수 현행100%·기본 현행100%·A 현행95%·A 완화100%·A 완화95%·A',[[n,match(best[0])[n]['n_days'],*[ns(match(t)[n],'weight')[0] for t in [best[0],get(groups[0],'A'),best[2],best[1],best[3]]]]for n in names])
add("""## 2. 종목 상한과 변동성 한도의 개별·결합 효과

표 안은 **평균 8일 비용 후 수익률 / 평균 투자율**이며 단위는 %다. 첫 행은 변동성만, 첫 열은 종목 상한만 바꾼 결과다. 상한 배율을 매일 전일 정보로 정한다. 기존 10% 일반 상한, 강한 상승의 돌파 최초·전환 보충 15%, 주도주 추가 후 합산 20%에 곱한다. 업종 30%가 별도로 적용돼 명목 40%까지 모두 배정되지는 않는다. ETF는 10% 유지다.

| 구분 | 강한 상승 | 일반 상승 | 횡보 | 조정 J | 하락전환 D | 강한 하락 |
|---|---|---|---|---|---|---|
| A | 1.25 | 1 | 1 | 1 | 1 | 1 |
| B | 1.5 | 1.25 | 1 | 1 | 1 | 1 |
| C | 2 | 1.5 | 1.25 | 1.25 | 1 | 1 |
| D | 쏠림 돌파 1.5 또는 전반적 상승 1.25 | 동일 | 상대강도 0.8 이상 1.25 | 기술적 반등·추세 회복 1.25 | 1 | 1 |

D는 공포·패닉·과열 시 1배가 우선이고 나머지 미충족도 1배다. 국면 상한만 낮아졌을 때 강제 매도는 추가하지 않았다. 기존 감액 규칙은 유지했다. A는 강한 상승에서 일반 12.5%, 돌파 최초·보충 18.75%, 추가 후 25%다.
""")
for g in groups:
    add(f'### {g[0]} 신호 · {g[1]}% 체결\n')
    def cell(x):return ' / '.join([*ns(x,'r8',5),*ns(x,'weight')])
    table('상한배율 15% 20% 25% 30%',[[c,*[cell(get(g,c,v))for v in [15,20,25,30]]]for c in [1,1.25,1.5,2,'A','B','C','D']])
add('현행 100%에서 변동성 15→20%로 수익률이 0.0522%p, 20→30%로 0.0134%p 상승했다. 30%에서 강한 상승만 상한을 높인 A의 수익 차이는 기본 대비 100% 체결 −0.0046%p, 95% +0.0014%p다. 투자율 최고는 완화 신호 고정 2배·30%로 100% 체결 13.07%, 95% 체결 12.45%다.\n')
add('## 3. 수익률 우선 평가\n\n신호별 수익 1위다. 순위는 반올림 전 평균 수익률로 정했다. 각 체결률에서 1위 동률은 없었다.\n')
table('설정 8일평균 중앙값 코스피차%p 거래당 손익비 승률 상승참여 하락참여 방어 미회복 회복일 평균낙폭 최악낙폭 +5%건 +10%건',[[label(x),*ns(x,'r8 med excess',4),*ns(x,'trade ratio win up down defense unrate duration avgdd worst'),x['hit5'],x['hit10']]for x in best])
add("""거래당은 같은 종목의 최초 진입부터 증액·부분 매도를 합쳐 전량 청산한 1건 단위다. 손익비는 평균 이익률을 평균 손실률 절댓값으로 나눴다. 참여율은 코스피 양·음 구간별 전략 수익률 합을 지수 수익률 합으로 나눈 값이며 방어율은 100%에서 하락 참여율을 뺀 값이다. 미회복률은 낙폭 발생 구간 중 만기까지 최대낙폭 직전 고점을 회복하지 못한 비율이다. 회복일은 회복한 구간의 저점 이후 거래일 중앙값이다. 마지막 날이 저점이면 회복을 관찰할 기간이 없다. 낙폭은 최초 현금 포함 일별 청산가치 기준 양수 크기다.

## 4. 잔여 현금과 ETF

직전 거래당 위험 28개 비교에서는 ETF가 빠졌다. 이전 별도 실험의 체결 실적과 구분한다. 이번에는 개별주 매수·증액 예약과 비용을 먼저 빼고 미체결 예약금은 재사용하지 않았다. 개별주 재원이 필요하면 기존 상승 ETF를 줄였다. 전일 강한 상승에서 122630, 지수 종가 < 20일선 < 60일선 < 120일선이고 세 선 하락·60일 저점 대비 반등 5% 미만이며 개별주 주문 검토 대상이 없을 때 252670을 심사했다. 개별주 갭 탈락만으로 인버스를 사지 않았다. 자체 60일선·상승 갭 3%·2 ATR·위험 한도·효용을 적용했다. ETF 중복 보유·증액은 없다.
""")
table('설정 ETF제외수익 포함수익 차이%p 직접손익%p 개별주변화%p ETF제외투자율 포함투자율 상승매수 고유일 구간수 인버스매수',[[label(x),*ns(get(g,x['cap'],30,0),'r8',4),*ns(x,'r8 etf_delta longpnl stock_delta',4),*ns(get(g,x['cap'],30,0),'weight'),*ns(x,'weight'),*[x[k]for k in ('122630','122630_days','122630_wins','252670')]]for g,x in zip(groups,best)])
add("""각 수익 1위에서 인버스 역배열 관측 376회 중 개별주 우선 18회, 상승 갭 초과 32회, 현금 유지 대비 기대효용 미개선 326회로 체결이 없었다. 고정 상한 1배·변동성 15%와 30%에서 인버스 기대효용 조건만 생략하면 125회(고유 41일) 매수했고 두 신호 모두 8일 평균이 100% 체결 때 0.00865%p, 95% 때 0.00856%p 하락했다. 이 진단은 순위에서 제외했다.

## 5. 재현과 한계

- 2022~2026년 자료에서 2024-03-11~2026-12-15 공통 시작일마다 1억 원 현금으로 초기화했다. 마지막 평가는 2026-12-24다. 전일 신호, 다음 시가 대용 체결, 매수 정수 수량 95%·100%, 매도 전량 체결, 양방향 각각 0.15%, 8일차 종가 청산이다. 코스피는 직전 종가부터 8일차 종가까지여서 첫 시가 갭도 포함한다. 겹치는 구간의 평균이며 연속 운용 복리 수익률과 다르다.
- 현행은 상승 주도주·기존 눌림, 갭 3%, 강한 상승 수익 중 보충·추가 1회다. 완화는 갭 7%, 횡보 상대강도 0.60 이상 주도주, 일반 상승 수익 중 보충·추가 1회, 상대강도 차등 배정이다. 02 적격 및 65점 요건을 공통 적용했다.
- 강한 상승 최초·보충 1.125%, 추가 1.25%, 그 외 0.625%다. 비강세 보유 감액은 0.5%를 유지했다. 계좌 10%·3%, 업종 30%, 10종목, 상관 0.8, 60일 연환산 변동성, 5일 CVaR 5%, 시장 충격 예산 5%·9%, 손실 중단과 효용 비교를 적용했다. ETF 충격은 2배다. 기업별 미확인 추가 충격은 0으로 처리했고 실제 AI 재심사·호가·09시 05분 가격은 재현하지 못했다. 같은 자료에 여러 조합을 비교해 작은 우열은 불안정하다.
- ETF 제외·기본 상한·변동성 15%에서 직전 1.25배 결과와 674구간 일별 잔고가 일치했다. 본 비교 256조건의 개별주 매수 353,124건을 당시 02 후보와 대조해 예외 0건이다. 매도 후 잔량, 원장 손익, 일별 평가액·투자율·낙폭, ETF 잔여 현금도 검증했다.
- [전체 순위와 투자율](summary.csv) · [전일 국면별 투자율](phase_weight.csv) · [원장 검증](audit.csv) · [국면 상한 원장](국면/현행100_ledger.csv) · [인버스 진단](인버스진단/현행100_summary.csv)
- 저장소 루트에서 [실험 코드](../../../experiments/14차_종목변동성_ETF/grid.py)를 기본, `--phase`, `--inverse-check` 순서로 실행한 뒤 [원장 검증](../../../experiments/14차_종목변동성_ETF/audit.py)과 [보고서 집계](../../../experiments/14차_종목변동성_ETF/report.py)를 실행한다.
""")
(p/'결과.md').write_text('\n'.join(L),encoding='utf8')
