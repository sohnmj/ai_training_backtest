from pathlib import Path
from statistics import mean,median
from collections import Counter,defaultdict
import csv
OUT=Path('results/comparisons/14차_04_강한하락_인버스편입')
def read(n):
    with (OUT/(n+'.csv')).open(encoding='utf-8-sig')as f:return list(csv.DictReader(f))
w,d,o,s=map(read,['windows','daily','orders','signals'])
bear='강한 하락'
def avg(g,k):return mean(float(r[k])for r in g)
def count(g,k):return sum(int(r[k])>0 for r in g)
def filt(a,f,arm):return [r for r in a if r['arm']==arm and r['fill']==str(f)]
arms=['현행','인버스1배','인버스2배']
funds=['114800','252670']
# Audit the saved ledger and generate paired tables.
signals={x['session']:x for x in s}
daily={(r['fill'],r['arm'],r['start'],r['date']):r for r in d}
ledger=defaultdict(list)
for row in o:
    k=(row['fill'],row['arm'],row['start'])
    ledger[k].append(row)
    if row['code']in funds and float(row['flow'])<0:
        x=daily[k+(row['date'],)]
        assert x['regime']==bear and x['opportunity']=='0' and x['status']=='편입'
        assert signals[row['date']]['signal']==row['signal'] and signals[row['date']]['mirror']=='1'
assert len(daily)==len(w)*8==32352
for row in w:
    k=(row['fill'],row['arm'],row['start'])
    log=ledger[k]
    assert abs(sum(float(x['flow'])for x in log)/1e6-float(row['r8']))<1e-7
    assert abs(sum(float(x['pnl']or 0)for x in log if x['code']in funds)/1e6-float(row['etf_pnl']))<1e-7
    held=Counter()
    for x in log:
        held[x['code']]+=float(x['qty'])*(1 if float(x['flow'])<0 else -1)
    assert all(abs(q)<1e-6 for q in held.values())
    peak=1e8;dd=0
    for j in range(1,9):
        nav=float(row['day'+str(j)]);peak=max(peak,nav);dd=max(dd,100*(1-nav/peak))
    assert abs(dd-float(row['dd']))<1e-7

def table(head,rows):
    return '\n'.join(['| '+' | '.join(map(str,r))+' |' for r in [head,['---']*len(head),*rows]])
def pct(x):return f'{x:+.3f}%'
def risk(x):return f'{x:.2f}%'
def diff(x):return f'{x:+.3f}%p'
lines=['# 강한 하락에서 인버스를 편입한 결과','',
'**현행 개별주 전략에 인버스를 기계적으로 추가하는 안은 두 배율 모두 보류한다.** 강한 하락으로 시작해도 8일 후 코스피가 오른 구간이 더 많았다. 2배는 지수 하락 구간의 손실을 일부 줄였지만 반등 구간에서 그보다 큰 손실을 냈다.','',
'## 비교 기준','',
'- [현행 개별주 검산](../14차_04_일반상승채택_횡보조정/windows.csv)의 일반 상승 주도주 허용 및 02 적격 후보를 고정했다. 신규 편입 상품은 KODEX 인버스 114800과 KODEX 200선물인버스2X 252670 중 하나다. 상승 ETF는 추가하지 않았다.',
'- [인버스 전용 조건](../../../docs/14차_운용가이드/03_진입신호와_AI최종확인.md#etf)에 따라 전일 코스피 종가 < 20일선 < 60일선 < 120일선, 세 선 모두 하락, 최근 60일 최저 종가 대비 반등 5% 미만을 요구했다. 20·60일선은 5일 전, 120일선은 20일 전과 비교했다. 47거래일의 신호가 모두 강한 하락에 해당했다.',
'- 개별주 신규·증액 대상이 없을 때만 가용 현금으로 정수 수량을 샀다. 가격 제한이나 미체결로 매수가 취소된 경우는 제외했다. 인버스 자체의 시가 갭 +3% 이하, 시가가 전일 60일선 위인 조건을 적용했다. 추가 매수는 없다.',
'- 추세 조건 종료, 개별주 기회 발생 또는 ETF 종가의 60일선 이탈 시 다음 시가에 매도했다. 상품 자체 2 ATR 손절선을 시가가 건너뛰면 시가로, 장중 닿으면 손절선으로 정산했다. 당일 재진입을 금지했다.',
'- 2022년부터 2026년까지 저장된 실제 일봉을 사용했다. 각 구간은 2024-03-11부터 2026-12-15까지 674개 시작일에 현금 1억 원으로 출발해 8일차 종가로 청산했다. 매수·매도 각 0.15%, 매수 체결률 100%와 95%, 매도 전량 체결이다. 일봉 시가가 09시 05분 호가를 대신한다. 실제 호가·부분 체결 순서·실시간 AI 판단은 재현하지 않았다.',
'- 한도 해제 비교여서 ETF에 잔여 현금을 전부 배정할 수 있다. 대회 모의운용의 ETF 10% 상한을 적용한 결과로 해석할 수 없다. 대회 주문 가능 여부는 검증 대상에서 제외했다.','',
'## 성과와 편입률','',
'수익률은 시작 자금 대비 비용 차감 누적수익률의 구간 평균이다. 코스피는 시작 직전 종가부터 평가일 종가까지다. 낙폭은 시작 자금과 매일 청산가치로 구한 최대낙폭의 크기다. 비중은 매일 종가 기준 만기 청산 직전까지의 투자금 비중이며 2배 상품에도 매입 자산 평가액을 한 번만 반영한다.','']
summary=[]
for f in (100,95):
    ref={r['start']:r for r in filt(w,f,arms[0])}
    assert len(ref)==674
    stocks=lambda a: Counter((r['start'],r['date'],r['code'],r['reason'])for r in filt(o,f,a)if r['code']not in funds and float(r['flow'])<0)
    assert stocks(arms[0])==stocks(arms[1])==stocks(arms[2])
    rows=[]
    for label in ['전체',bear]:
        for a in arms:
            g=[x for x in filt(w,f,a) if label=='전체' or x['phase']==bear]
            h=[ref[x['start']]for x in g]
            assert len(g)==(674 if label=='전체' else 87)
            delta=avg(g,'r8')-avg(h,'r8')
            worst=max(float(r['dd'])for r in g)
            rows.append([label,a,*[pct(avg(g,k))for k in ['r3','r5','r8']],diff(delta),diff(avg(g,'r8')-avg(g,'idx8')),risk(avg(g,'dd')),risk(worst),risk(avg(g,'weight')),risk(avg(g,'etf_weight'))])
            summary.append(dict(fill=f,group=label,n=len(g),arm=a,**{k:avg(g,k)for k in ['r3','r5','r8','idx3','idx5','idx8','dd','weight','etf_weight','etf_pnl']},delta=delta,worst=worst,first=count(g,'first'),first_etf=count(g,'first_etf'),with_etf=count(g,'etf_buys')))
        rows.append([label,'코스피',*[pct(avg(g,k))for k in ['idx3','idx5','idx8']],*['—']*6])
    lines+=['### 매수 체결률 '+str(f)+'%','',table(['시작 국면','전략','3일','5일','8일','8일 현행 대비','8일 지수 대비','평균 낙폭','최악 낙폭','투자 비중','인버스 비중'],rows),'']
with (OUT/'summary.csv').open('w',encoding='utf-8-sig',newline='')as file:
    writer=csv.DictWriter(file,fieldnames=summary[0].keys());writer.writeheader();writer.writerows(summary)
z=[[r for r in filt(w,100,a) if r['phase']==bear]for a in arms]
rows=[]
for a,g in zip(arms,z):
    q=[x for x in filt(d,100,a)if x['regime']==bear]
    assert len(q)==709
    rows.append([a,count(g,'first'),risk(100*count(g,'first')/87),count(g,'first_etf'),count(g,'etf_buys'),risk(avg(q,'weight')),risk(avg(q,'inverse'))])
lines+=['### 매수와 보유의 차이','',
'100% 체결 기준으로 첫날과 8일 이내 매수는 강한 하락 시작 87개 구간에서 센다. 마지막 두 열은 674개 구간의 모든 거래일 중 직전 마감 기준 강한 하락인 709개 관측치다. 같은 날짜가 여러 번 포함된다.','',
table(['전략','첫날 매수','첫날 매수율','첫날 인버스','8일 중 인버스 매수 구간','강한 하락일 총 투자 비중','그중 인버스 비중'],rows),'',
'첫날 87건 중 40건은 추세 조건 미달, 3건은 개별주 우선이었다. 나머지 44건 중 1배는 2건, 2배는 4건이 시가 갭에서 제외됐다. 기존 개별주 첫날 매수 6건은 모두 유지됐다.','',
'## 손익이 갈린 이유','',
'아래 지수 방향은 손익 설명에만 사용했다. 진입 시점에는 이후 8일의 방향을 알 수 없다. 기여도는 인버스 순손익을 초기 자금으로 나눈 값의 평균이다. 개별주 수량 변화로 전략 간 수익률 차이와 소폭 다르다.','']
both=set.intersection(*[{r['start'] for r in g if int(r['first_etf'])}for g in z[1:]])
rows=[]
for label,fn in [('코스피 상승',lambda r:float(r['idx8'])>0),('코스피 하락',lambda r:float(r['idx8'])<0),('두 상품 모두 첫날 진입',lambda r:r['start']in both),('2026-12-01 포함 구간 제외',lambda r:not r['start']<='20261201'<=r['end'])]:
    m=[[r for r in g if fn(r)]for g in z]
    rows.append([label,len(m[0]),pct(avg(m[0],'idx8')),*[pct(avg(g,'r8'))for g in m],*[diff(avg(g,'etf_pnl'))for g in m[1:]]])
lines+=[table(['사후 분해 · 100% 체결','구간','코스피','현행','1배','2배','1배 기여','2배 기여'],rows),'',
'2배 인버스 갭 손절 6건 중 5건은 같은 2026-12-01 시가에 발생했다. 아래 기여도는 매도 사유별 해당 물량의 매수부터 매도까지 순손익을 87개 전체에 나눈 값으로, 갭 자체로 발생한 손실만을 뜻하지 않는다. 해당 날짜가 걸친 7구간을 제외해도 두 배율 모두 현행에 뒤졌다.','']
rows=[]
for a in arms[1:]:
    log=[r for r in filt(o,100,a) if r['code']in funds and r['pnl'] and r['start']in {x['start']for x in z[0]}]
    for reason in sorted(set(x['reason']for x in log)):
        t=[x for x in log if x['reason']==reason]
        rows.append([a,reason,len(t),len(set(x['date']for x in t)),diff(sum(float(x['pnl']) for x in t)/87/1e6)])
lines+=[table(['상품','청산 사유','건수','고유 매도일','기여도'],rows),'',
'구간이 겹치고 신호가 일부 시기에 집중돼 있다. 47개 신호일 중 2024년 29일, 2025년 2일, 2026년 16일이다. 87개 구간을 독립적인 하락장 87회로 해석하거나 수익률을 이어 곱하지 않는다.','',
'## 재현과 검산','',
'저장소 루트에서 [replay.py](../../../experiments/14차_04_강한하락_인버스편입/replay.py)와 [report.py](../../../experiments/14차_04_강한하락_인버스편입/report.py)를 순서대로 실행한다. 기존 현행 매매 원장 5,090건과 일별 평가액 10,784개를 대조했다. 세 전략의 개별주 매수 시작일·주문일·종목·경로가 체결률별로 일치했다. 4,044개 구간별 매매대금·잔량·낙폭과 ETF 자격을 확인했다.','',
'[입력 해시](inputs.json) · [신호](signals.csv) · [주문](requests.csv) · [체결](orders.csv) · [일별](daily.csv) · [구간](windows.csv) · [집계](summary.csv)','']
(OUT/'결과.md').write_text('\n'.join(lines),encoding='utf8')
print('OK',len(w),len(o),len(both))

