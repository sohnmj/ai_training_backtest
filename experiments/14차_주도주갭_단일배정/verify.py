"""Reconcile new experiments against original inputs, trade lots and index closes."""
from pathlib import Path
import csv, json, gzip,hashlib,math
from collections import Counter,defaultdict
from statistics import mean,median
p=Path('results/comparisons/14차_주도주갭_단일배정')
def csvs(root,k):return list(csv.DictReader((root/(k+'.csv')).open(encoding='utf-8-sig')))
def read(k):return csvs(p,k)
s=read('summary');z=[x for x in read('decisions') if x['sole']=='100' and x['gap']=='3']
b=Path('results/comparisons/14차_03_독립진입_2022')
screen=csvs(b,'screen');sig=csvs(b,'signals')

def write(name,rs):
    with (p/(name+'.csv')).open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.DictWriter(f,fieldnames=rs[0]);w.writeheader();w.writerows(rs)
base=Path('공용데이터')
meta=json.loads((p/'inputs.json').read_text(encoding='utf8'))
for k,h in meta['files'].items():
    path=Path(k) if k.startswith('results') else base/k
    assert hashlib.sha256(path.read_bytes()).hexdigest()==h
assert hashlib.sha256(Path(__file__).with_name('replay.py').read_bytes()).hexdigest()==meta['script']
def source(name):
    with gzip.open(base/(name+'.csv.gz'),'rt',encoding='utf-8-sig')as f:yield from csv.DictReader(f)
idx=json.loads((base/'지수/KOSPI.json').read_text());d=[x[0]for x in idx];n={k:i for i,k in enumerate(d)}
market={r['date']:r['regime']for r in sig}
paths={(r['date'],r['code']):r['leader']=='True' and '20' not in r['pull'].split('/') and market[r['date']] in ('강한 상승','일반 상승') for r in screen}
ords=read('orders');codes={x['code']for x in ords}
fac={(r['date'],r['code']):float(r['factor']) for r in source('03보완/수정계수') if r['code'] in codes}
bars={(r['Date'],r['Code']):[float(r[k])*fac[r['Date'],r['Code']] for k in ['Open','Close']]for y in (2024,2025,2026) for r in source('주가/'+str(y)) if (r['Date'],r['Code'])in fac}
trades=defaultdict(list);executed=defaultdict(list)
for a in ords:
    key=a['gap'],a['sole'],a['start'],a['date']
    trades[key].append(a)
    if float(a['amount'])<0:executed[key].append(a)
windows=read('windows')
assert len(windows)==674*16
root=[];detail=[];reason=defaultdict(Counter)
for x in windows:
    g,r,u=x['gap'],x['sole'],x['start'];s0=n[u]
    wealth=1e8;peak=wealth;dd=0;pos={};first=0;weights=[]
    assert abs((idx[s0+7][4]/idx[s0-1][4]-1)*100-float(x['idx']))<1e-8
    for j in range(8):
        t=d[s0+j];prev=d[s0+j-1];key=(g,r,u,t);endvalue=0
        for a in trades[key]:
            c=a['code'];v=float(a['amount']);px=float(a['price']);qty=float(a['qty']);lot=c,a['entry']
            assert abs(qty*px*(-1.0015 if v<0 else .9985)-v)<.002
            if v<0:
                assert lot not in pos
                if a['reason']=='주도주':
                    assert paths[prev,c]
                    first=first or j+1
                cap=g if a['reason']=='주도주' else '3'
                assert cap=='off' or px<=bars[prev,c][1]*(1+int(cap)/100)+.00001
                assert abs(px-bars[t,c][0])<.001
                pos[lot]=qty,a['reason']
            else:
                if a['reason']=='종료' and pos[lot][1] in ['주도주','추가','보충']:endvalue+=px*qty
                assert pos.pop(lot)[0]==qty
            wealth+=v
            assert wealth>=-.001
        mv=sum(v[0]*bars[t,c][1] for (c,e),v in pos.items())
        nav=wealth+mv*.9985;peak=max(peak,nav);dd=max(dd,100*(1-nav/peak))
        assert abs((nav/1e6-100)-float(x['day'+str(j+1)]))<1e-7
        if j==7:
            total_end=sum(float(a['price'])*float(a['qty']) for a in trades[key] if a['reason']=='종료')
            weights.append(100*endvalue/(wealth+total_end*.0015))
        else:
            weights.append(100*sum(v[0]*bars[t,c][1]for (c,e),v in pos.items() if v[1] in ['주도주','추가','보충'])/(wealth+mv))
    assert not pos and abs(dd-float(x['dd']))<1e-7
    assert abs(wealth/1e6-100-float(x['r8']))<1e-7
    if float(x['idx'])>=10:
        detail.append(dict(gap=g,sole=r,start=u,index=x['idx'],r8=x['r8'],under=int(float(x['idx'])>float(x['r8'])),first=first,lead_weight_d1_8=mean(weights),new=x['new_lead']))
write('hot',detail)
hotgroup=[]
for g,r in sorted({(x['gap'],x['sole'])for x in detail}):
    for label in ['전체','미달','상회']:
        group=[q for q in detail if q['gap']==g and q['sole']==r and (label=='전체'or int(label=='미달')==q['under'])]
        hotgroup.append(dict(gap=g,sole=r,group=label,n=len(group),first_day=sum(x['first']==1 for x in group),late=sum(x['first']>1 for x in group),never=sum(x['first']==0 for x in group),leader_weight=mean(x['lead_weight_d1_8']for x in group),buys=mean(float(x['new'])for x in group),avg=mean(float(x['r8'])for x in group),idx=mean(float(x['index'])for x in group)))
write('hot_leaders',hotgroup)
for o in z:
    if o['path']!='주도주':continue
    key=('3','100',o['start'],o['date'])

    prevtrades=[a for j in range(n[o['start']],n[o['date']])for a in trades[('3','100',o['start'],d[j])] if a['code']==o['code']]
    held=sum(1 if float(a['amount'])<0 else -1 for a in prevtrades)>0
    lab='기보유' if held else o['status']
    for cohort in ['전체',o['start'][:4]]+(['급등'] if float(o['idx8'])>=10 else []):reason[cohort][lab]+=1
result=[dict(sample=cohort,held=q['기보유'],new=q['주도주'],gap=q['갭'],no_cash=q['현금부족'],other=sum(q.values())-q['기보유']-q['갭']-q['주도주']-q['현금부족'])for cohort,q in reason.items()]
write('reasons',result)
print('reconciled',len(windows),len(windows)*8,len(ords));print(result)
for x in hotgroup:
    if x['gap']=='3'and x['sole']=='100' or x['gap']=='off' and x['group']=='전체':print(x)

