import csv
from pathlib import Path
from collections import defaultdict
out=Path('results/comparisons/14차_국면별_단일배정')
def read(f):
    with (out/(f+'.csv')).open(encoding='utf-8-sig') as stream:return list(csv.DictReader(stream))
ledger=defaultdict(float)
for r in read('orders'):ledger[r['start']]+=float(r['amount'])
for r in read('windows'):assert abs(float(r['r8'])-ledger[r['start']]/1e6)<1e-8
t=['''# 주도주 최초 갭 해제 후 단일 주문 배정

**전체 674개에선 고정 30%, 코스피 급등 43개에선 고정 70%의 평균이 가장 높았다.** 국면별 안은 고정 70%보다 두 표본 모두 수익이 낮고 최악 낙폭은 같다. 고정 30%와 비교하면 급등 때 수익이 0.769%p 높지만 전체 평균은 0.141%p 낮다. 급등 여부는 사후 구분이므로 당일 배정에 쓸 수 없다.

일반상승허용안에서 주도주 최초 시가 갭 상한만 없앴다. 20일 눌림과 중복되면 눌림이 우선이며 눌림·보충·추가는 +3% 제한을 지킨다. 주문 직전 후보가 한 종목일 때만 당일 가용 현금의 일부를 쓰고, 여러 종목이면 가용 현금을 균등 배분한다. 후보는 한 주 가능 여부를 확인하기 전에 센다. 전일 종가 국면을 매일 다시 판정한다. 주도주가 아닌 단일 주문에도 같은 비율을 쓴다.

매번 1억 원 현금 시작, 매수·매도 각각 0.15%, 정수 주 100% 체결, 2 ATR·갭 손절, 60일선 이탈 및 8일차 종가 청산을 유지했다. 상대강도 차등이나 ETF는 섞지 않았다. 2022년부터 이력을 쓰며 실제 시작일은 2024-03-11~2026-12-15다. 03의 부분 표본과 공시·금융·AI 검증 범위가 그대로다. 겹치는 8일 수익률의 산술평균이며 연속 운용 수익률이 아니다.

## 8거래일 비용 후 비교

수익은 평균 누적수익률, 낙폭은 초기자금과 일별 종가 청산가치를 기준으로 한 최대낙폭의 최악값이다. 차이는 국면별 안에서 각 고정안을 뺀 값으로 낙폭 차이가 양수면 국면별 안이 더 불리하다. 반올림 전 차이를 사용했다.

| 구분 | 구간 | 배정 | 수익 % | 최악 낙폭 % | 수익 차이 %p | 낙폭 차이 %p | 코스피 평균 % | 지수 미달 | 최악 시작일 |
|---|---:|---|---:|---:|---:|---:|---:|---:|---|''']
for x in read('summary'):
    a=x['share']=='state'
    t.append('| '+' | '.join([x['period'],x['n'],'국면별' if a else x['share']+'%',*[f'{float(x[k]):.3f}' for k in ('avg','worst')],*['—' if a else f'{float(x[k]):+.3f}' for k in ('state_minus_fixed','state_dd_minus_fixed')],f"{float(x['idx']):+.3f}",x['lag'],x['worst_start']])+' |')
t.append("""
급등은 코스피 8일 +10% 이상이다. 연도별로 봐도 국면별 안의 평균은 세 고정안보다 모두 낮다. 2025년에는 네 안 모두 지수에 미달했다.

## 국면별 안의 단일 후보와 실제 매수

| 전일 마감 | 배정 | 후보 1개 | 실제 체결 | 종목·날짜 중복 제거 | 급등 표본 체결 |
|---|---:|---:|---:|---:|---:|""")
for label,p in zip(['강한 상승','일반 상승','횡보','조정','강한 하락'],[70,50,30,30,100]):
    g=[x for x in read('sole') if x['regime']==label]
    assert all(int(x['pct'])==p for x in g)
    b=[x for x in g if float(x['spent'])>0]
    t.append(f"| {label if label!='조정' else '조정·하락전환'} | {p}% | {len(g)} | {len(b)} | {len(set((x['date'],x['code'])for x in b))} | {sum(int(x['hot'])for x in b)} |")
t.append("""
강한 하락에는 기존 매수 자격과 가용 현금 100% 배정을 유지했다. 41건 모두 체결됐지만 중복을 제거하면 6개 종목·날짜다. 고정안은 이 국면에도 지정한 비율을 쓰므로 두 안의 차이에 강한 하락 배정 차이도 포함된다. 횡보의 30%는 단일 주문이 없어 효과를 평가할 수 없다.

이전 고정안 3개를 재실행해 각각 674개 구간의 일별 수익까지 모든 열의 일치를 확인하고 원표를 재사용했다. 국면별 안의 수익은 매수·매도 원장 합계로도 대조했다. 운용 규칙에는 반영하지 않았다.

[요약](summary.csv) · [국면별 안 일별 성과](windows.csv) · [단일 주문 심사](sole.csv) · [체결](orders.csv) · [검산 코드](../../../experiments/14차_국면별_단일배정/replay.py) · [이전 갭·배정 비교](../14차_주도주갭_단일배정/결과.md) · [상대강도와 ETF](../14차_11_상대강도_ETF/결과.md) · [세부 국면](../../diagnostics/14차_세부국면_674/결과.md)
""")
(out/'결과.md').write_text('\n'.join(t),encoding='utf8')
