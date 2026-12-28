import csv
from pathlib import Path
from statistics import mean
from collections import Counter,defaultdict
p=Path('results/comparisons/14차_거래위험_단계완화')
def read(a,f,tag):
    with (p/(a+str(f)+'_'+tag+'.csv')).open(encoding='utf-8-sig')as file:return list(csv.DictReader(file))
groups=[(a,f)for f in [100,95]for a in ['현행','완화']]
def val(x,k):return float(x[k])
def num(x,k):return f"{val(x,k):.3f}"
def dif(x,k):return f"{val(x,'diff_'+k):+.3f}"
import json
from statistics import median
import math
def tab(h,body):
    return '\n'.join('| '+' | '.join(map(str,row))+' |' for row in [h.split(),['---']*len(h.split()),*body])
def fmt(x,k):return f'{val(x,k):.4f}'
def delta(x,k):return f"{val(x,'delta_'+k):+.4f}"
def close(x,y):assert abs(float(x)-y)<1e-7,(x,y)
def restore(series):
    loss=[1-v/max(series[:j+1])for j,v in enumerate(series)]
    if not max(loss):return '무낙폭',None,None
    low=loss.index(max(loss));target=max(series[:low])
    t=next((j for j in range(low+1,len(series))if series[j]>=target),None)
    return ('미회복',low,None)if t is None else ('회복',low,t-low)
index=json.loads(Path('공용데이터/지수/KOSPI.json').read_text(encoding='utf-8-sig'))
I=[r[4]for r in index];indexday={r[0]:j for j,r in enumerate(index)}
bench=[];agg=[];report=[]
for a,f in groups:
    rows=read(a,f,'summary')
    windows=read(a,f,'windows');orders=read(a,f,'ledger')
    log=Counter()
    for x in orders:log[x['test'],x['start']]+=val(x,'flow')
    reference={x['start']:val(x,'r8')for x in windows if x['test']=='1'}
    prev={r['test']:r for r in read(a,f,'summary')}
    assert len(rows)==7 and len(windows)==4718
    for x in windows:
        path=[1e8]+[val(x,'day'+str(k))for k in range(1,9)]
        close(x['r8'],log[x['test'],x['start']]/1e6)
        status,low,days=restore(path)
        assert x['status']==status and (x['duration']or None)==(str(days) if days else None)
        if a=='현행' and f==100 and x['test']=='1':
            j=indexday[x['start']];bench.append(restore(I[j-1:j+8]))
    for row in rows:
        g=[x for x in windows if x['test']==row['test']]
        assert len(g)==674 and len(set(x['start']for x in g))==674
        for k,k2 in [('r8','r8'),('weight','weight'),('avgdd','mdd')]:close(row[k],mean(val(x,k2)for x in g))
        close(row['worst'],max(val(x,'mdd')for x in g))
        u=[x for x in g if x['status']=='미회복'];draw=[x for x in g if x['status']!='무낙폭']
        close(row['unrate'],100*len(u)/len(draw))
        close(row['duration'],median(int(x['duration'])for x in draw if x['duration']))
        row['excess']=val(row,'r8')-val(row,'index')
        row['positive']=sum(val(x,'r8')-reference[x['start']]>1e-7 for x in g)
        row['negative']=sum(val(x,'r8')-reference[x['start']]< -1e-7 for x in g)
        row['meddd']=median(val(x,'mdd')for x in g)
        row['without_final']=100*(len(u)-int(row['lastlow']))/(len(draw)-int(row['lastlow']))
        agg.append(row)
    report+=['## '+a+' · 체결률 '+str(f)+'%','',
        tab('배수 8일평균 기본차 지수차 거래당 손익비 승률 상승참여 하락참여 방어율 미회복률 회복중앙일 비중 비중차',[[x['test'],fmt(x,'r8'),delta(x,'r8'),fmt(x,'excess'),*[num(x,k)for k in ['trade','ratio','win','up','down','defense','unrate']],x['duration'],num(x,'weight'),delta(x,'weight')]for x in rows]),'',
        tab('배수 낙폭발생 미회복 말일저점 말일제외미회복률 회복평균일 평균낙폭 기본차 최악낙폭 기본차 중앙낙폭',[[x['test'],x['draw'],x['unrecovered'],x['lastlow'],num(x,'without_final'),num(x,'mean_days'),num(x,'avgdd'),delta(x,'avgdd'),num(x,'worst'),delta(x,'worst'),num(x,'meddd')]for x in rows]),'',
        '### 마지막으로 매수 수량을 제한한 항목','']
    body=[]
    for x in rows:
        cnt=Counter(json.loads(x['final']))
        assert sum(cnt.values())==int(x['buys'])
        body.append([x['test'],x['buys'],*[cnt[k]for k in ('거래','종목','업종','계좌')],sum(cnt[k]for k in cnt if '변동성'in k or 'CVaR'in k),cnt['효용축소'],x['trim'],x['positive'],x['negative']])
    report+=[tab('배수 체결 거래위험 종목상한 업종상한 계좌한도 변동성·CVaR 효용 비강세감액 개선구간 악화구간',body),'',
        ' · '.join('['+label+']('+a+str(f)+'_'+k+'.csv)'for k,label in [('summary','요약'),('orders','수량 산정'),('ledger','매매 원장'),('windows','회복 시점과 순자산')]),'']
with (p/'summary.csv').open('w',encoding='utf-8-sig',newline='')as file:
    w=csv.DictWriter(file,fieldnames=agg[0].keys());w.writeheader();w.writerows(agg)
n=sum(x[0]!='무낙폭' for x in bench);u=sum(x[0]=='미회복'for x in bench);dur=median(x[2]for x in bench if x[2])
assert len(bench)==674
lines=['# 거래당 계획손실 한도 단계별 검산','',
'**현행·완화와 체결률 100%·95% 네 경우에서 모두 기본값을 앞선 단계는 1.25배다.** 현행 100%의 8일 평균은 1.5배가 가장 높았다. 1.25배에서 네 경우 모두 미회복률은 올라갔다. 전 구간 평균은 코스피 +0.9684%에 미달해 추가 검증 후보로만 둔다.','',
'## 실제 한도와 비교 범위','',
tab('배수 강한상승외 강한상승최초·보충 강한상승추가',[[x['test'],*[f"{float(x[k]):.3f}%" if x[k]else '해제' for k in ('ordinary','strong','add')]]for x in agg[:7]]),'',
'순자산 대비 주문 계획손실이다. 원래 공식에 쓰인 순자산의 99.8% 보수 계수와 기존 보유 위험 차감은 유지했다. 거래당 한도 해제는 이 주문 상한만 제거했다. 강한 상승 이외 기존 보유분 종목 합산 0.5% 초과 시 다음 시가 감액은 고정했다. 따라서 매수 때 허용한 위험이 커져도 다음 비강세일에 다시 줄 수 있다.','',
'2022년부터의 이력, 2024-03-11~2026-12-15 공통 674개 시작일, 매번 현금 1억 원, 다음 시가·8일차 종가 정산, 편도 0.15%, 매도 전량 체결이다. 현행과 완화의 기존 신호·배분·02 자격·65점·갭·2 ATR·60일선·계좌 위험·종목과 업종·상관·변동성·CVaR·충격·일일 및 누적 중단·감액·기대효용을 고정했다. 양쪽 모두 개별주 전용이며 실제 기업 악재 노출은 기존처럼 추가분 0인 모형이다. 실제 장중 호가와 주문 대기 상태는 재현하지 않았다.','',
'## 회복을 읽는 방법','',
'8일 내 최대낙폭이 발생한 구간에서 미회복 비율이 낮은 쪽을 우선하고, 같을 때 회복 구간의 소요일 중앙값이 짧은 쪽을 우선한다. 일별 비용 후 청산가치가 최대낙폭 직전의 최고 순자산 이상으로 처음 돌아온 날까지 저점 다음 거래일부터 센다. 첫 고점에는 초기자금을 포함한다. 최대낙폭이 같으면 처음 발생한 저점을 쓴다. 낙폭이 없는 구간은 별도 분류하고, 미회복 구간에는 임의 소요일을 주지 않는다. 말일 저점은 관찰 기회가 없으므로 미회복에 포함하되 이를 뺀 비율도 병기한다.','',
f'코스피도 같은 종가 시점으로 계산했다. 낙폭 발생 {n}개 중 미회복 {u}개({100*u/n:.2f}%), 회복한 구간의 중앙값은 {dur:g}거래일이다. 표 수익률·비중·낙폭·참여율은 %, 차이는 %p다. 손익비는 배수다.','',
'## 수량이 더 늘지 않는 이유','',
'완화안 100%에서 1배→2배로 올릴 때 거래당 위험이 마지막 한도였던 매수는 983건에서 183건으로 줄었다. 종목 상한은 327건에서 882건, 변동성·CVaR에 따른 축소는 97건에서 401건으로 늘었다. 비강세 감액도 714건에서 937건으로 증가했다. 현행과 완화, 두 체결률 모두 2배에서 2.5배로 올릴 때 평균 비중 증가는 0.05%p 미만이었다. 완화와 체결 변화로 이후 현금·보유 종목도 달라져 한도를 더 높여도 비중이 조금 줄 수 있다.','',
'수량 제한은 체결된 매수별로 최종 적용된 항목 하나를 센다. 최대로 주문할 수 있는 배분안이 변동성 또는 CVaR을 넘으면 그 아래 허용안에서 효용도 함께 비교한다. 감액은 매도 물량 건수다. 같은 날짜가 구간마다 반복되므로 독립된 사건 수와 다르다.','',
'[전체 28행](summary.csv) · [단계 실험](../../../experiments/14차_거래위험_단계완화/steps.py) · [재검산](../../../experiments/14차_거래위험_단계완화/check.py) · [한도별 독립 실험](../14차_위험한도_비중분해/결과.md)','']
(p/'결과.md').write_text('\n'.join(lines+report),encoding='utf8')
print(len(agg),len(bench),n,u,dur)

