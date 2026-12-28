from pathlib import Path
from collections import Counter,defaultdict
from statistics import mean
import math, csv, json, hashlib
out=Path('results/diagnostics/14차_세부국면_674');out.mkdir(parents=True,exist_ok=True)
R=Path('공용데이터')
folder=R/'세부국면'
def data(p):return csv.DictReader(p.open(encoding='utf-8-sig'))
path=folder/'시장관측.csv'
assert hashlib.sha256(path.read_bytes()).hexdigest()==next(data(folder/'자료목록.csv'))['SHA256']
def save(fn,rows):
    with (out/(fn+'.csv')).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
idx=[r for r in json.loads((R/'지수/KOSPI.json').read_text())if '20220103'<=r[0]<='20261224']
dates=[x[0]for x in idx];I=[x[4]for x in idx];N=len(I)
def ma(a,i,n):return sum(a[i+1-n:i+1])/n
def market(i):
    if i<139:return '미확인'
    c=I[i];a,b,h=[ma(I,i,n) for n in (20,60,120)]
    x,y,z=a-ma(I,i-5,20),b-ma(I,i-5,60),h-ma(I,i-20,120)
    dd=1-c/max(I[i-59:i+1])
    if c<min(a,b) and max(x,y)<0 and ((b<h and z<0) or dd>=.15): return '강한 하락'
    if (c<a and (x<0 or dd>=.05)) or (c<b and (y<0 or dd>=.10)):return '조정'
    if c>a>b>h and min(x,y,z)>0 and dd<.05:return '강한 상승'
    if c>b and y>0 and c>min(a,h):return '일반 상승'
    return '횡보'

obs={x['Date'].replace('-',''):x for x in data(path)}
assert list(obs)==dates
U='미확인'
def f(k):
    try:return float(x[k]) if math.isfinite(float(x[k])) else None
    except ValueError:return None
def vote(seq,n):
    a=seq.count(True)
    return True if a>=n else False if a+seq.count(None)<n else None
def ge(a,b):return None if a is None else a>=b
def lt(a,b):return None if a is None else a<b
def both(a,b):return True if True in (a,b) else None if None in (a,b) else False
def label(v):return U if v==None else '집중' if v else '비집중'
info={};active=False;ready=True;floor=0;comparison=Counter()
for i,t in enumerate(dates[:-1]):
    if i<60:continue
    x=obs[t]
    assert abs(I[i]-f('종가'))<.001
    p=I[i];d=1-p/max(I[i-59:i+1]);r20=p/I[i-20]-1;daily=p/I[i-1]-1
    m20=ma(I,i,20);b=f('상회율');eq=f('동일가중20일');cap=f('시총가중20일');pair=f('양사기여20일')
    breadth=U if None in (b,eq) else '전반적 상승' if r20>0 and eq>0 and b>=60 else '전반적 하락' if r20<0 and eq<0 and b<=40 else '혼재'
    pos=f('양수기여합pp');top=f('상위10기여율');industry=f('최대업종기여율');unknown=f('업종미확인비중')
    if not pos:top=industry=None
    large=ge(top,50);sector=ge(industry,50)
    if sector==False and (unknown==None or industry+unknown>=50):sector=None
    combo=U if None in (large,sector) else ('동시 집중' if large and sector else '대형주만 집중' if large else '업종만 집중' if sector else '양쪽 비집중')
    old=U if None in (cap,eq,b,pair) else ('집중상승' if cap>0 and r20>0 and sum([cap-eq>=.03,b<50,pair>=cap*.5])>=2 else '비해당')
    v=f('VKOSPI');v95=f('V95');ratio=f('반대매매비율');threshold=f('반대95')
    if x['비율기준일']:assert x['비율기준일'].replace('-','')<=dates[i-2]
    forced=None if None in (ratio,threshold) else ratio>=threshold
    vhigh=both(ge(v,30),None if None in (v,v95) else v>=v95)
    money=f('거래대금배수');down=f('하락비율')
    panic=vote([d>=.20,vhigh,lt(b,15),ge(money,2),forced,ge(down,90)],3)
    fear=vote([d>=.10,lt(b,30),daily<=-.03,ge(v,30)],2)
    heat=vote([r20>=.10,p>=m20*1.05,ge(b,75),ge(money,1.5)],3)
    mood=U
    for v0,lab in [(panic,'패닉'),(fear,'공포'),(heat,'과열')]:
        if v0 is None:break
        if v0:mood=lab;break
    else:
        if b is not None and 30<=b<=75 and abs(daily)<.03 and lt(money,1.5):mood='정상'
    if not active and d<.05:ready=True
    if not active and ready and d>=.10:active=True;ready=False;floor=p
    rec='관찰 밖'
    if active:
        floor=min(p,floor)
        above=all(I[q]>ma(I,q,20)for q in range(i-2,i+1)) and m20>ma(I,i-5,20)
        if above and ge(b,50):
            rec='추세 회복';active=False;ready=d<.05
        elif above and b is None:rec=U
        else:rec='기술적 반등' if p>=floor*1.05 else '하락 지속'
    new=market(i).replace('조정','조정·하락전환')
    if t>='20240308' and t<='20261214':
        for key,y in [('신규',new),('시장폭분류',breadth),('회복단계',rec),('심리',mood)]:
            if x[key].replace(' ','')!=y.replace(' ',''):comparison[key]+=1
    assert x['동력']==U and x['테마과열']==U
    pseudo=x['대체동력'] or U
    info[t]={'추세':new,'선행 동력':U,'시장 폭':breadth,'대형주 집중':label(large),'업종 집중':label(sector),'쏠림 조합':combo,'기존 집중상승':old,'시장 심리':mood,'업종 과열 대용':U if f('과열업종대용수')==None else ('해당' if f('과열업종대용수')>0 else '비해당'),'테마 과열':U,'급락 후 회복':rec,'공시 실적 대용':pseudo,'주가 대조 주의':x['주가대조주의']}
print('label differences',comparison)
# Select identical 8-day windows only after labels have been fixed.
axes=list(info[dates[-2]]);rows=[]
for w in data(Path('results/comparisons/14차_03_독립진입_2022/windows.csv')):
    if w['arm']!='일반상승허용' or w['fill']!='100':continue
    s=dates.index(w['start']);t=dates[s-1];assert dates[s+7]==w['end'] and t<w['start']
    bench=I[s-1:s+8];k=100*(bench[-1]/bench[0]-1)
    mdd=max(100*(1-z/max(bench[:j+1])) for j,z in enumerate(bench))
    rows.append(dict(signal=t,start=w['start'],end=w['end'],ret=float(w['r8']),kospi=k,mdd=float(w['mdd']),kospi_mdd=mdd,**info[t]))
assert len(rows)==len({x['start']for x in rows})==674
assert all(rows[j-1]['start']==rows[j]['signal']for j in range(1,len(rows)))
save('windows',rows)
def aggregate(rows):
    result=[]
    for axis in ['전체']+axes:
        bins=defaultdict(list)
        for x in rows:bins[x.get(axis,'전체')].append(x)
        assert sum(map(len,bins.values()))==len(rows)
        for sub,group in bins.items():
            v=dict(axis=axis,label=sub,n=len(group))
            for kind,agg,col in [('ret',mean,'ret'),('avgdd',mean,'mdd'),('worst',max,'mdd')]:
                a=agg(r[col]for r in group);k=agg(r['kospi' if col=='ret'else 'kospi_mdd']for r in group)
                v[kind]=a;v['idx_'+kind]=k;v['d_'+kind]=a-k
            v['worst_start']=max(group,key=lambda z:z['mdd'])['start']
            v['kospi_worst_start']=max(group,key=lambda z:z['kospi_mdd'])['start']
            result.append(v)
    return result
summary=aggregate(rows);save('summary',summary)
save('price_checked',aggregate([r for r in rows if r['주가 대조 주의']=='False']))
for r in summary:print(r['axis'],r['label'],r['n'],*(round(r[k],2)for k in ('ret','idx_ret','d_ret','d_avgdd','d_worst')))

