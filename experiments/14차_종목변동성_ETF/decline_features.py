"""Observed forward strength, not a tradable filter or portfolio experiment."""
from pathlib import Path
from statistics import mean,median
from collections import Counter,defaultdict
import csv
import soft_inverse as ref
from soft_inverse import b,m
out=ref.out/'116_진입전환청산'/'눌림금지_1배한정'
def save(name,items):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as fp:
        w=csv.DictWriter(fp,fieldnames=items[0]);w.writeheader();w.writerows(items)
dates=m.dates;idx=m.I
K={r[0]:r for r in m.b.idx}
starts=[s for s in m.starts if m.reg[s-1]=='강한 하락']
assert len(starts)==87
cut={x['start']:x for x in b.read(ref.out/'windows.csv') if x['fill']=='100'}
assert set(cut)=={dates[s]for s in starts}
records=[]
for s in starts:
    i=s-1
    ks=idx[s+7]/K[dates[s]][1]-1
    for c,q in m.pool[i].items():
        if (i,c)not in m.master or float(q['total'])<65: continue
        h=m.bars[c];assert all(j in h and min(h[j][:5])>0 for j in range(i-60,s+8))
        def p(j):return h[j][3]
        def ma(j,n):return mean(p(k) for k in range(j-n+1,j+1))
        def ret(n):return p(i)/p(i-n)-1
        def rel(n):return ret(n)-(idx[i]/idx[i-n]-1)
        def tv(j):return h[j][5]
        dn=[j for j in range(i-19,i+1)if idx[j]<idx[j-1]]
        green=sum(p(j)>p(j-1)for j in dn)/len(dn)
        pos=min(ret(20),ret(60))>0
        strong=min(rel(20),rel(60))>0
        raw=p(s+7)/h[s][0]-1
        after=(1+raw)*(1-m.fee)/(1+m.fee)-1
        r=dict(시작=dates[s],판단일=dates[i],종목=c,종목명=q['name'],업종=q['industry'],연도=dates[s][:4],
           지수8일=100*ks,지수전일종가대비8일=100*(idx[s+7]/idx[i]-1),종목8일=100*raw,비용후8일=100*after,
           첫날지수=100*(idx[s]/K[dates[s]][1]-1),첫날종목=100*(p(s)/h[s][0]-1),
           종합점수=float(q['total']),재무점수=float(q['financial']),추세점수=float(q['trend_score']),위험점수=float(q['risk_score']),
           수익5일=100*ret(5),수익20일=100*ret(20),수익60일=100*ret(60),초과20일=100*rel(20),초과60일=100*rel(60),
           하락일상승빈도=100*green,최근5일거래대금배율=mean(tv(j)for j in range(i-4,i+1))/mean(tv(j)for j in range(i-19,i+1)),
           전일상승=int(ret(1)>0),단기상승=int(ret(5)>0),중기실제상승=int(pos and strong),중기상대우위=int(strong),
           이십일선위=int(p(i)>ma(i,20)),육십일선위=int(p(i)>ma(i,60)),이십일선상승=int(ma(i,20)>ma(i-5,20)),
           눌림=int('20' in q['pull'].split('/')),신고가=int(q['breakout']=='True'),상대강도상위=int(m.rs[i,c]>=.8),
           최근거래대금증가=int(mean(tv(j)for j in range(i-4,i+1))>mean(tv(j)for j in range(i-19,i+1))),
           하락일절반상승=int(green>=.5))
        records.append(r)
assert len(records)==325
save('02적격_관찰자료',records)
stats=[];names=[]
for title,sub,key in [('전체',records,'종목8일'),('같은8일지수하락',[r for r in records if r['지수8일']<0],'종목8일'),('강한하락첫날지수하락',[r for r in records if r['첫날지수']<0],'첫날종목')]:
    print(title,len(sub),len({r['시작']for r in sub}),sum(r[key]>0 for r in sub),sum(r['비용후8일']>0 for r in sub))
    for name,n in Counter(r['종목명']for r in sub).most_common():
        group=[r for r in sub if r['종목명']==name]
        names.append(dict(대상=title,종목명=name,관측=n,상승=sum(r[key]>0 for r in group),평균등락률=mean(r[key]for r in group)))
    for feature in list(records[0])[list(records[0]).index("전일상승"):]:
        v=[r for r in sub if r[feature]];u=[r for r in sub if not r[feature]]
        if not v or not u:continue
        def rate(a):return 100*mean(r[key]>0 for r in a)
        stats.append(dict(대상=title,판단일특징=feature,충족수=len(v),충족상승수=sum(r[key]>0 for r in v),충족상승률=rate(v),미충족수=len(u),미충족상승수=sum(r[key]>0 for r in u),미충족상승률=rate(u),충족평균수익률=mean(r[key]for r in v),미충족평균수익률=mean(r[key]for r in u)))
        print(feature,len(v),round(rate(v),1),round(rate(u),1),round(mean(r[key]for r in v),1),round(mean(r[key]for r in u),1))
save('상승종목_특징비교',stats);save('상승종목_종목별',names)

