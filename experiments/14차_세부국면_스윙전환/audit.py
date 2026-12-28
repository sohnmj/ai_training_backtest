from pathlib import Path
import csv
from collections import Counter,defaultdict
from statistics import mean,median
p=Path('results/comparisons/14차_세부국면_스윙전환/위험복원')
def read(n):
    with (p/(n+'.csv')).open(encoding='utf-8-sig')as file:yield from csv.DictReader(file)
allrows=list(read('summary'))
arms=list(dict.fromkeys(r['arm']for r in allrows))
def get(a,f=100,g='전체'):return next(x for x in allrows if x['arm']==a and x['fill']==str(f) and x['group']==g)
o=list(read('orders'));w=list(read('windows'));s={x['date']:x for x in read('signals')};d=list(read('daily'))
funds=('114800','252670')
def sel(rows,a,f=100):return [x for x in rows if x['arm']==a and x['fill']==str(f)]
import json
def readmore(n,sub):
    with (p/sub/(n+'.csv')).open(encoding='utf-8-sig')as file:yield from csv.DictReader(file)

def write(name,rows):
    with (p/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as file:
        cw=csv.DictWriter(file,fieldnames=rows[0]);cw.writeheader();cw.writerows(rows)
def avg(g,k):return mean(float(r[k])for r in g)
def stat(g):
    y=[float(x['r8']) for x in g];idx=[float(x['idx']) for x in g]
    loss=[float(x['mdd'])for x in g];il=[float(x['idxdd'])for x in g]
    return dict(n=len(g),avg=mean(y),median=median(y),avgdd=mean(loss),worst=max(loss),hit5=100*sum(v>=5 for v in y)/len(y),hit10=100*sum(v>=10 for v in y)/len(y),
                index=mean(idx),idxmed=median(idx),idx_avgdd=mean(il),idx_worst=max(il),idx5=100*sum(v>=5 for v in idx)/len(idx),idx10=100*sum(v>=10 for v in idx)/len(idx),
                excess=mean(y)-mean(idx),med_idx=median(y)-median(idx),dd_idx=mean(loss)-mean(il),worst_idx=max(loss)-max(il),invested=avg(g,'weight'))
def tab(head,body):
    return '\n'.join('| '+' | '.join(map(str,row))+' |' for row in [head.split(),['---']*len(head.split()),*body])
def pp(v):return f'{float(v):+.3f}'
def num(v):return f'{float(v):.3f}'
def verify(folder):
    cash=Counter();left=Counter();pl=Counter();path=defaultdict(list);saveq={}
    for x in readmore('daily',folder):
        k=x['fill'],x['arm'],x['start'];path[k].append(float(x['nav']))
        assert s[x['date']]['signal']==x['signal']
        if x['target']:assert not x['scope'] and s[x['date']]['regime']=='강한 하락'
    for x in readmore('orders',folder):
        k=x['fill'],x['arm'],x['start'];code=x['code'];flow=float(x['flow'])
        cash[k]+=flow;left[k,code]+=float(x['qty'])*(1 if flow<0 else -1)
        assert left[k,code]>=-1e-6
        if flow<0 and code not in funds:assert (x['signal'],code) in allowed
        if flow<0 and code in funds:assert s[x['date']]['target']==code
    for x in readmore('trades',folder):
        k=x['fill'],x['arm'],x['start'];pl[k]+=float(x['proceeds'])-float(x['paid'])
    assert max(map(abs,left.values()))<1e-6
    for x in readmore('windows',folder):
        k=x['fill'],x['arm'],x['start'];r=float(x['r8']);assert abs(cash[k]/1e6-r)<1e-7 and abs(pl[k]/1e6-r)<1e-7
        seq=[1e8]+path[k];assert len(seq)==9 and abs(seq[-1]-1e8-cash[k])<.01
        assert abs(max(100*(1-v/max(seq[:i+1]))for i,v in enumerate(seq))-float(x['mdd']))<1e-8
        saveq[k]=x
    assert len(saveq)==674*2*7
    return saveq
allowed={(x['signal'],x['code'])for x in csv.DictReader(Path('results/comparisons/14차_02한정_116/candidates.csv').open(encoding='utf-8-sig')) if x['explicit']=='1'and float(x['score'])>=65}
data={folder:verify(folder) for folder in ['','기업충격','이력250','ETF효용제외']}
tables=[];counts=[];attrib=[];diff=[];example=[]
for f in (100,95):
    baseline=sel(w,'현행',f)
    sets=[('전체','전체',baseline)]
    for axis in ['phase','sub','method','width','focus','mood','recovery','proxy','driver','flag']:
        sets.extend((axis,lab,[r for r in baseline if r[axis]==lab])for lab in dict.fromkeys(x[axis]for x in baseline))
    sets.extend(('year',year,[x for x in baseline if x['start'][:4]==year])for year in ('2024','2025','2026'))
    sets.extend(('offset',str(j),baseline[j::8])for j in range(8))
    for axis,label,g in sets:
        ctrl=stat(g)
        for arm in arms:
            r=stat([data[''][str(f),arm,x['start']]for x in g])
            tables.append(dict(fill=f,arm=arm,axis=axis,label=label,**r,**{'diff_'+key:r[key]-ctrl[key]for key in ('avg','median','avgdd','worst','hit5','hit10')}))
    def buys(a):return {(r['start'],r['date'],r['code']):r for r in sel(o,a,f)if float(r['flow'])<0}
    for a,v in [('현행','완화'),('완화','국면'),('국면','국면ETF'),('현행','국면ETF'),('국면ETF','동력대용ETF')]:
        first,second=buys(a),buys(v);cnt=Counter()
        for k in sorted(set(first)|set(second)):
            left,right=first.get(k,{}),second.get(k,{})
            why='신규' if not left else '누락' if not right else '경로변경' if left['reason']!=right['reason'] else '수량변경' if left['qty']!=right['qty'] else '동일'
            cnt[why]+=1
            if why!='동일':diff.append(dict(fill=f,original=a,change=v,start=k[0],date=k[1],code=k[2],status=why,oldreason=left.get('reason'),reason=right.get('reason'),oldqty=left.get('qty'),qty=right.get('qty')))
        counts.append([f,a+'→'+v,*[cnt[k] for k in ('신규','누락','경로변경','수량변경','동일')]])
    for a in arms:
        net=Counter()
        for r in sel(o,a,f):net[r['code']]+=float(r['flow'])/674e6
        pos=sum(v for v in net.values()if v>0)
        for c,v in net.most_common():attrib.append(dict(fill=f,arm=a,code=c,contribution=v,positive_share=100*max(0,v)/pos))
        assert abs(sum(net.values())-float(get(a,f)['r8']))<1e-7
write('segments',tables);write('buy_diff',diff);write('contribution',attrib)
def subset(f,axis,a):
    return [x for x in tables if x['fill']==f and x['axis']==axis and x['arm']==a]
def group(f,a,axis,label):return next(x for x in subset(f,axis,a) if x['label']==label)
lead=['현행','완화','국면','국면ETF']
def cross(f,axis,labels,selected=lead):
    body=[]
    for lab in labels:
        for arm in selected:
            x=group(f,arm,axis,lab)
            body.append([lab,arm,x['n'],pp(x['avg']),pp(x['median']),pp(x['diff_avg']),pp(x['index']),pp(x['excess']),num(x['avgdd']),pp(x['diff_avgdd']),num(x['worst']),pp(x['diff_worst']),f"{x['hit5']:.2f}",f"{x['hit10']:.2f}"])
    return tab('구분 전략 수 평균 중앙 현행차 지수 지수차 평균낙폭 현행차 최악낙폭 현행차 +5%율 +10%율',body)
lines=['# 8거래일 스윙 · 위험 한도 복원과 국면별 주문 비교','',
'**채택 판단은 보류다.** 기본 500일 이력에서 674개 구간의 수익률은 현행이 가장 높았고 95%·100% 체결 모두 코스피 평균을 밑돌았다. 완화안의 이점은 위험 한도를 복원하자 사라졌다. 국면별 전략은 강한 하락 손실을 줄였지만 상승 참여율을 더 낮췄다. 인버스는 심사만 이뤄졌다.','',
'[운용서의 조건·우선순위·한계](../../../../docs/14차_운용가이드/06_백테스트와_검증.md#risk-switch) · [모든 분류와 지수 차이](segments.csv) · [원장](orders.csv) · [일별 결정](daily.csv) · [시장 판단](signals.csv)','',
'각 구간은 1억 원 전액 현금으로 시작한다. 8거래일 비용 후 수익과 일별 청산가치 최대낙폭의 크기를 %로 표기한다. 차이는 표 머리글 바로 앞 지표의 %p 차이다. 낙폭 차이가 음수면 개선이다. 지수는 전일 종가부터 8일째 종가까지다. 달성률은 8일차 종가 기준이다. 주식 전략은 02 적격군에서만 골랐다.','',
'**전략명**　현행과 완화는 직전 비교의 개별주 두 안이다. 국면은 완화에서 시장별 주문을 바꾼 별도 전략이다. ETF를 붙인 행은 동일 주식 규칙에 인버스 선택기를 추가했다. 동력대용ETF는 국면ETF에서 공시 실적 대용을 추가한 보조 실험이다.','']
for f in (100,95):
    lines+=['## 매수 체결률 '+str(f)+'%','',cross(f,'전체',['전체'],arms),'',
    tab('안 거래당 손익비 승률 상승참여 하락참여 방어율 낙폭중앙 무매수율 비중 연속수익률',[[a,*[num(get(a,f)[k])for k in ['trade','ratio','win','up','down','defense','meddd','no_buy','weight','carry']]]for a in arms]),'',
    '연속 수익률은 현금과 보유분을 2024-03-11부터 2026-12-24까지 이월한 별도 검산이다. 중복 구간을 복리로 합치지 않는다. 거래당 수익률은 증액·감액을 합쳐 전량 청산까지의 비용 후 수익률을 단순 평균했다.','',
    '### 시작 직전 추세와 조정 세분류','',cross(f,'sub',['강한 상승','일반 상승','횡보','조정J','하락전환D','강한 하락']),'',
    '### 시작 시점의 매매 방식','',cross(f,'method',[x['label']for x in subset(f,'method','현행')],['현행','완화','국면ETF']),'',
    '각 행은 첫 주문 직전의 동일한 판정으로 묶고 8일 중에는 매일 신호를 바꿨다. 단일 신호의 인과효과로 읽지 않는다. 실제 주문일 기준 분포는 아래에 따로 표시했다.','',
    '### 연도와 비중복 검산','',cross(f,'year',['2024','2025','2026'],['현행','완화','국면ETF']),'']
    body=[]
    for offset in range(8):
        vals=[group(f,a,'offset',str(offset)) for a in ['현행','완화','국면ETF']]
        body.append([offset,vals[0]['n'],pp(vals[0]['index']),*[pp(x['avg'])for x in vals],*[num(x['worst'])for x in vals]])
    lines+=[tab('시차 표본 코스피 현행 완화 국면ETF 현행최악 완화최악 국면ETF최악',body),'',
    '첫 시작일을 0~7거래일씩 이동한 뒤 8일 간격으로 추렸다. 한 행 안에서는 중복이 없고 행 간에는 겹친다.','']
lines+=['## 국면별 판단','',
'| 시작 상태 | 제안 | 근거 |','|---|---|---|',
'| 전반적 상승·집중 상승 | 현행 유지, 집중 돌파 단독 전환 보류 | 확산상승과 집중돌파 표본 모두 현행보다 낮다. 집중에선 강한 비돌파 종목과 눌림을 놓칠 수 있다. |',
'| 혼재 상승 | 재검증 | 현행 대비 개선과 지수 미달이 함께 나타났다. |',
'| 횡보 | 완화안 한정 재검증 | 횡보 46개에서 상대강도 신규 허용이 두 체결률 모두 현행을 앞섰다. 추가 지지 조건을 붙인 국면안은 개선 폭이 작아졌다. |',
'| 조정 J·하락전환 D | J의 반등 경로 독립 검증, D는 보류 | J에서 국면안은 현행을 앞섰으나 D에서 뒤졌다. 반등 실패 청산을 포함한 거래 수와 변화를 분리할 필요가 있다. |',
'| 과열·공포·패닉 | 일괄 제한 보류 | 과열 눌림과 공포 대기의 기회비용이 크다. 패닉 시작 구간은 현행을 앞섰으나 지수 반등을 따라가지 못했다. |',
'| 강한 하락 | 주식 방어만 재검증, 인버스 보류 | 현금과 기존 주식 정리로 낙폭이 줄었다. ETF 체결이 없어 기본안의 개선을 인버스에 귀속할 수 없다. |','',
'## 실제 주문 변화','',tab('체결률 비교 신규 누락 경로변경 수량변경 동일',counts),'',
'시작일·거래일·종목이 같은 매수끼리 대조했다. 경로가 달라졌으면 수량이 달라도 경로 변경으로만 집계한다. 신규와 누락에는 이전 주문으로 현금·보유 상태가 달라진 영향이 포함된다. [차이 원장](buy_diff.csv)','']
for f in (100,95):
    log=sel(o,'국면ETF',f);cnt=Counter((x['method'],x['reason'])for x in log if float(x['flow'])<0)
    lines+=['### '+str(f)+'% 체결의 국면ETF 주문','',
        tab('판정 매수경로 체결건수 고유주문일',[[m,r,n,len({x['date']for x in log if x['reason']==r and x['method']==m})]for (m,r),n in sorted(cnt.items())]),'',
        tab('매도사유 물량건수 고유주문일',[[r,n,len({x['date']for x in log if x['reason']==r and float(x['flow'])>0})]for r,n in Counter(x['reason']for x in log if float(x['flow'])>0).items()]),'']
lines+=['## ETF 전환 검산과 민감도','',
'기본안은 코스피 2022년 이후 일봉과 실제 114800·252670의 시가·고가·저가·종가·거래량을 동일 날짜로 대조했다. 1,218거래일 누락 0건이다. ETF효용제외는 인버스의 기대효용 선택만 끈 진단이다. 그 결과는 정식 채택 비교에서 제외한다. 기업충격은 모든 개별주에 추가 5%p를 가정한다.','']
for f in (100,95):
    body=[]
    for folder in data:
        for a in ['현행','완화','국면','국면ETF']:
            rows=[x for (fill,arm,_),x in data[folder].items() if fill==str(f) and arm==a];q=stat(rows)
            down=stat([x for x in rows if x['phase']=='강한 하락'])
            l=[x for x in readmore('orders',folder)if x['arm']==a and int(x['fill'])==f and x['code']in funds]
            body.append([folder or '기본',a,pp(q['avg']),num(q['worst']),pp(down['avg']),num(down['worst']),*[sum(x['code']==c and float(x['flow'])<0 for x in l)for c in funds],sum(x['reason']=='전환매수'for x in l),sum(x['reason']=='반등'for x in l)])
    lines+=['### 민감도 '+str(f)+'% 체결','',tab('조건 전략 전체평균 최악 하락87평균 하락87최악 1배매수 2배매수 전환포함건 반등청산',body),'']
lines+=['[250일 이력](이력250/summary.csv) · [기업 추가 충격](기업충격/summary.csv) · [인버스 효용 제외 진단](ETF효용제외/orders.csv)','',
'## 종목 의존도','',
'종목별 매도대금에서 매입원가를 빼고 674개 초기 자금 합계로 나눴다. 양의 기여 중 상위 세 종목 몫을 계산했다. 제외 후 잔여 기여는 재투자 없는 산술 분해다. 해당 종목을 뺀 전략 재실행과 구분한다.','']
body=[]
for f in (100,95):
    for a in ['현행','완화','국면ETF']:
        rows=[x for x in attrib if x['fill']==f and x['arm']==a]
        body.append([f,a,len(rows),'·'.join(x['code']for x in rows[:3]),num(sum(x['positive_share']for x in rows[:3])),pp(sum(x['contribution']for x in rows[3:]))])
lines+=[tab('체결률 전략 종목수 상위3 종목비중 잔여기여',body),'',
'후보 설계와 비교에 같은 표본을 사용했다. 2024~2026년은 각각 부분 연도 또는 같은 장세의 반복 표본을 포함한다. 외부 미사용 표본의 성과는 확인되지 않았다.','',
'[기여 원장](contribution.csv) · [거래별 손익](trades.csv) · [일별 의사결정](daily.csv) · [구간 성과](windows.csv) · [연속 계좌](continuous.csv) · [입력 해시](inputs.json)','',
'저장소 루트에서 [risk.py](../../../../experiments/14차_세부국면_스윙전환/risk.py)를 기본, --shock, --250, --etf-test로 각각 실행하고 [audit.py](../../../../experiments/14차_세부국면_스윙전환/audit.py)를 실행한다. [한도 해제 선행 검산](../summary.csv)은 다른 설정이므로 직접 순위를 합치지 않는다.','']
(p/'결과.md').write_text('\n'.join(lines),encoding='utf8')
print(len(tables),body)

