import csv
from pathlib import Path
from statistics import mean
from collections import Counter,defaultdict
p=Path('results/comparisons/14차_위험한도_비중분해')
def read(a,f,tag):
    with (p/(a+str(f)+'_'+tag+'.csv')).open(encoding='utf-8-sig')as file:return list(csv.DictReader(file))
groups=[(a,f)for f in [100,95]for a in ['현행','완화']]
def val(x,k):return float(x[k])
def num(x,k):return f"{val(x,k):.3f}"
def dif(x,k):return f"{val(x,'diff_'+k):+.3f}"
def table(h,rows):
    return '\n'.join('| '+' | '.join(map(str,row))+' |'for row in [h.split(),['---']*len(h.split()),*rows])
def save(name,rows):
    with (p/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
def pct(v):return f'{v:.2f}'
def avg(g,k):return mean(val(x,k)for x in g)
def close(a,b):assert abs(a-b)<1e-7,(a,b)
ref=Path('results/comparisons/14차_세부국면_스윙전환/위험복원')
def rows(name):
    with (ref/(name+'.csv')).open(encoding='utf-8-sig')as file:return list(csv.DictReader(file))
base=rows('orders')
baseline={(x['arm'],int(x['fill']),x['start'],x['date']):float(x['nav'])for x in rows('daily') if x['arm']in ('현행','완화')}
results=[];days=[];summary=[];effects=[];stats=[];only=[];traces=[];evidence=[]
sections=[]
for a,f in groups:
    mm=read(a,f,'summary');tests={r['test']:r for r in mm};results+=mm
    g=read(a,f,'daily');z=read(a,f,'orders');cuts=read(a,f,'reductions')
    buy={(x['start'],x['date'],x['code']):x for x in base if x['arm']==a and int(x['fill'])==f and float(x['flow'])<0}
    valid=[x for x in z if val(x,'paid')>0]
    assert len(buy)==len(valid)
    for x in valid:
        r=buy[x['start'],x['date'],x['code']];close(val(r,'qty'),val(x,'qty'));close(-val(r,'flow'),val(x,'paid'))
    for x in g:close(baseline[a,f,x['start'],x['date']],val(x,'nav'))
    assert len(g)==5392
    check=defaultdict(list)
    for x in read(a,f,'windows'):check[x['test']].append(x)
    m=tests['복원'];u=tests['순차8']
    assert len(cuts)==int(m['cuts'])
    for x in mm:
        rr=check[x['test']] or check[next(r['test']for r in mm if x['off']==r['off'])]
        assert len(rr)==674
        for k,metric in [('weight','weight'),('r8','r8'),('avgdd','dd'),('worst','dd')]:
            close(val(x,k),avg(rr,metric)if k!='worst' else max(val(r,'dd')for r in rr))
            close(val(x,k)-val(m,k),val(x,'diff_'+k))
        if x['test'].startswith('유지'):
            only.append(dict(arm=a,fill=f,keep=x['test'][2:],**{k:val(x,k)-val(u,k)for k in ('weight','r8','avgdd','worst')}))
    both=[x for x in g if val(x,'weight')>0 and val(x,'free_weight')>0]
    held=[x for x in g if val(x,'weight')>0]
    missing=[x for x in g if val(x,'weight')==0 and val(x,'free_weight')>0]
    bound=Counter(x['last']for x in valid)
    blocked=Counter(x['last']for x in z if val(x,'paid')==0)
    red=Counter(x['reason']for x in cuts)
    for k in sorted(set(bound)|set(blocked)|set(red)):
        traces.append(dict(arm=a,fill=f,reason=k,filled=bound[k],blocked=blocked[k],cuts=red[k]))
    gap=sum(val(x,'free_weight')-val(x,'weight')for x in both)/len(g)
    gapall=val(u,'weight')-val(m,'weight')
    summary.append([a,f,pct(val(m,'weight')),pct(val(u,'weight')),len(held),pct(avg(held,'weight')),len(missing),pct(gap),pct(100*gap/gapall)])
    cnt=Counter(x['status']for x in g)
    no=defaultdict(list)
    for x in g:no[x['start']].append(x)
    ng=sum(not any(int(r['signal']) for r in q)for q in no.values())
    silent=sum(not any(int(r['buy'])for r in q)for q in no.values())
    days.append([a,f,*[cnt[k] for k in ['신호없음','증액부적격','조건제외','주문제약','당일청산','보유']],ng,silent])
    for j in range(1,9):
        cur=tests['순차'+str(j)];prev=tests['순차'+str(j-1)]if j>1 else m
        effects.append(dict(arm=a,fill=f,step=j,removed=' '.join(sorted(set(cur['off'].split())-set(prev['off'].split()))),**{k:val(cur,k)-val(prev,k)for k in ('weight','r8','avgdd','worst')}))
    header='해제항목 비중 비중차 8일 수익차 평균낙폭 차이 최악낙폭 차이 매수 감액'
    def perf(x):
        return [x['test'],*[q for k in ('weight','r8','avgdd','worst')for q in (num(x,k),dif(x,k))],x['buys'],x['cuts']]
    sections+=['## '+a+' · 체결률 '+str(f)+'%','',
        '모든 차이는 해당 전략과 체결률의 복원 기준 대비 %p다. 양의 낙폭 차이는 악화다. 보유감액은 보유분 강제 감액을 묶어 끈 실험이다. 기업전부노출은 공통 기본값에 충격을 가산한 민감도다.','',
        table(header,[perf(x) for x in mm if not x['test'].startswith('유지')]),'',
        '### 모든 한도 해제 후 하나만 유지','',
        '이 표의 차이는 전부 해제한 순차8 대비다. 별도의 위험 상한을 하나만 남겼을 때의 영향을 확인한다.','',
        table('유지항목 비중 비중차 8일 수익차 평균낙폭 차이 최악낙폭 차이',[[x['test'][2:],*[v for k in ('weight','r8','avgdd','worst')for v in (num(x,k),f"{val(x,k)-val(u,k):+.3f}")]]for x in mm if x['test'].startswith('유지')]),'',
        '### 주문·감액 사유','',table('항목 매수체결 수량0또는보류 감액물량',[[k,bound[k],blocked[k],red[k]]for k in sorted(set(bound)|set(blocked)|set(red))]),'',
        ' · '.join('['+lab+']('+a+str(f)+'_'+file+'.csv)'for lab,file in [('주문별 수량 근거','orders'),('감액 원장','reductions'),('일별 현금 상태','daily'),('구간 성과','windows')]),'']
save('summary',results);save('increment',effects);save('counts',traces);save('only',only)
print(summary,days)
lines=['# 8일 스윙의 평균 투자 비중이 낮아진 원인','',
'**한도를 복원한 상태에서 투자 비중을 가장 많이 줄인 개별 항목은 거래당 계획손실 한도다.** 이 한도만 끄면 비중은 늘지만 두 전략과 두 체결률에서 모두 평균 수익률이 낮아졌다. 반대로 강한 상승 외의 종목 위험 초과분 감액을 끄면 네 경우 모두 8일 평균이 높아졌다. 감액을 바꾸면 보유 위험이 커질 수 있어 이번에는 정식 한도를 바꾸지 않았다.','',
'## 현금으로 남은 이유','',
table('전략 체결률 복원비중 해제비중 보유관측수 보유시평균비중 복원만현금 양쪽보유일비중차 전체차이중비율',summary),'',
'매일 종가 기준으로 만기 정리 직전 투자 비중을 썼다. 각 행은 674개 구간 × 8일로 5,392개 관측이다. 복원만현금은 전부 해제하면 주식이 있지만 복원 후 전액 현금인 관측 수다. 양쪽보유일비중차는 같은 날 두 안 모두 보유한 경우의 비중 차 합계를 전체 5,392로 나눈 %p다. 보유 종목과 수량 모두 바뀔 수 있다.','',
table('전략 체결률 신호없음 증액부적격 조건제외 주문제약 당일청산 보유 무신호구간 무매수구간',days),'',
'처음 6개 상태는 일별로 서로 배타적이다. 보유 중이면 보유로 센다. 전액 현금일은 당일 매수 후 청산, 후보 신호 자체가 없음, 보유·증액 사전자격 미달, 가격·매도·거래 조건 제외, 그 외 주문 제약 순으로 분류한다. 주문 제약에는 정수 주 내림과 기대효용도 포함한다. 신호 없음은 02와 65점 및 경로를 통과한 신호가 해당일 없었다는 뜻이다. 이전 주문 차이까지 원인으로 돌리지 않는다. 마지막 두 열만 8일 구간 수다.','',
'100% 체결에서 현행의 무매수 244개 중 228개, 완화의 225개 중 209개는 8일 내내 신호가 없었다. 두 전략 모두 신호가 있었던 무매수 16개 중 8개는 위험 한도를 전부 풀면 보유가 생겼다. 가격·자격·체결 조건을 유지하면 나머지 8개는 여전히 현금이다.','',
'## 한도가 서로 가리는 경우','',
'- **거래와 종목**　완화 100%에서 각각 해제 시 비중 변화는 +1.193%p와 +0.592%p다. 둘을 함께 해제하면 +3.896%p지만 수익률은 0.062%p 하락한다. 계좌 3%·10%만 제거하면 비중 차이가 없다. 계좌 한도만 남기면 비중은 30.24%로 줄어 다른 제약이 사라졌을 때에는 효력이 있다.',
'- **변동성과 꼬리 손실**　거래·비강세 감액·계좌·종목·업종·종목 수·상관을 해제한 순차4에서 완화 100% 비중은 16.111%다. 여기서 변동성만 풀면 23.974%, CVaR만 풀면 16.147%, 둘을 함께 풀면 35.108%다. 두 항목의 개별 효과를 더해 설명할 수 없다. 최악 낙폭도 6.557%에서 17.006%로 늘었다.',
'- **수익률 변화**　현행·완화와 100%·95% 모두 거래당 한도나 상관 제한을 단독 제거하면 수익률이 하락했다. 종목 금액 상한, 비강세 감액 또는 효용을 단독 제거하면 수익률이 상승했다. 변동성은 완화 100%만 수익률이 소폭 올랐으나 네 경우 모두 최악 낙폭이 커졌다. 한도별 효과는 시장과 순서에 의존한다.',
'- **수량 산정**　완화 100%의 매수 1,443건 중 983건은 거래당 위험, 327건은 종목 금액 상한, 25건은 업종 한도, 97건은 변동성, 11건은 효용이 최종 배분을 제한했다. 주문 후보가 적어 상한까지 산 이후 현금이 남아도 자동 재분배하지 않는다. 계좌 한도와 거래당 한도를 함께 풀어도 여러 제약이 남는다.','',
'## 비교 방법','',
'기준은 [위험 복원](../14차_세부국면_스윙전환/위험복원/결과.md)의 개별주 현행과 완화다. 두 안에 ETF는 없다. 02 적격·65점, 거래 대상·진입 조건, 일반 상승 증액 여부, 주식별 손절선, 60일선 청산, 갭 제한, 현금 범위, 편도 0.15%와 매수 체결률을 원안별로 고정했다. 2024-03-11~2026-12-15 시작일에 현금 1억 원으로 매번 시작해 8거래일째 종가에 정산했다. 종가 청산가치로 최대낙폭을 계산했다. 복원 기준의 일별 순자산·체결 및 [모든 한도 해제](../14차_04_스윙매수확대/완화/결과.md)의 구간별 수익률·비중·낙폭을 기존 자료와 대조했다. 구간이 중첩되며 외부 표본 검증은 없다.','',
'| 표 항목 | 실제 코드에서 바꾼 내용 |','|---|---|',
'| 거래 | 주문별 2 ATR 계획손실 상한만 제거. 강한 상승은 0.9%·추가 1%, 그 외 0.5%. 증액 시 기존 위험 차감도 함께 제거하며 손절선은 유지 |',
'| 계좌 | 합산 10%·3%의 신규 제한과 계좌 초과분 감액 해제 |',
'| 종목·업종·종목수·상관 | 종목 10~20% 금액 상한, 업종 30%, 최대 10개, 60일 상관 0.8 제한을 각각 따로 해제. 업종은 보유분 축소도 해제 |',
'| 변동성·CVaR·충격 | 연 15%·5일 CVaR 5%·충격 5% 또는 9%를 각각 신규·보유 양쪽에서 해제. 충격을 통째로 끄면 그 예산에 연결된 축소 재개 상한도 작동하지 않는다 |',
'| 일일·누적 | 하루 −2% 또는 고점 −5%와 축소 재개·재중단을 각각 해제. 일봉 시가와 마감 관측으로 장중 경로는 미구현 |',
'| 비강세감액·보유감액 | 전자는 강한 상승 외 종목 위험 0.5% 초과분의 기존 보유 감액만 해제. 후자는 모든 보유 위험 감액을 끄되 새 주문에는 기존 상한 유지 |',
'| 효용·여유 | 효용은 γ=3의 선택을 끄고 나머지 위험 검사를 통과하는 최대 배정 비율 선택. 여유는 위험 산정 순자산 계수 0.998을 1로만 변경. 매매비용은 불변 |',
'| 유동성·수량 | 02 거래대금 자격은 유지. 별도 일거래대금 참여율 상한·호가 깊이·대기 잔량은 미구현. 정수 수량 내림·95% 체결 내림·가용 현금은 항상 유지. 정수미달은 산출 수량 0 또는 체결 내림 0 |',
'| 기업전부노출 | 당시 기업별 노출 자료가 없어 기본 추가분은 0이다. 별도 민감도로 모든 종목에 5%p 추가. 실제 기업별 독립 해제 효과는 식별 불가 |',
'| 거래종목·위험감액·위험종목 | 거래+종목 금액, 거래+비강세 감액, 거래+계좌+비강세 감액+종목 금액. 나머지 조합과 각 행별 정확한 해제 항목은 집계표 off 열에 기록 |','',
'주문 원장 bound는 현금·거래·계좌·종목·업종·충격 중 제안 금액의 최솟값을 만든 항목이다. last는 상관·가격·당일 매도·손실 중단 등 선행 차단 또는 최종 배분 축소·0주 원인이다. 여러 제약이 겹치면 먼저 작동한 항목을 센다. 변동성축소는 최대안이 변동성 검사에 걸린 경우로 낮은 배정안 중 효용이 함께 작용할 수 있다. raw_units는 마지막 정수화 직전 수량, qty는 수정주가 기준 체결 수량이다. 한도별 횟수와 수익률 차이의 인과관계는 단독 검산을 우선한다.','',
'## 순차 해제 단계','',
table('단계 추가해제',[[x['step'],x['removed']]for x in effects[:8]]),'',
'순차4변동만·순차4꼬리만은 순차4에서 각각 변동성·CVaR만 추가 해제한 분기다. 순차8은 전부 해제다. 순차1과 순차3은 동일한 독립 조합의 계산을 재사용한다.','',
'[전체 요약](summary.csv) · [직전 단계 대비 차이](increment.csv) · [사유별 건수](counts.csv) · [하나만 복원](only.csv) · [재현 코드](../../../experiments/14차_위험한도_비중분해/limits.py) · [검산 및 표 생성](../../../experiments/14차_위험한도_비중분해/report.py)','']
(p/'결과.md').write_text('\n'.join(lines+sections),encoding='utf8')

