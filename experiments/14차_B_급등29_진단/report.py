import csv
from pathlib import Path
from statistics import mean
from collections import Counter
dest=Path('results/diagnostics/14차_B_급등29_진단')
def read(name):
 with (dest/name).open(encoding='utf-8-sig') as f:return [{k:(v if k in ('arm','mode','hot') else float(v)) for k,v in r.items()} for r in csv.DictReader(f)]
rows=read('windows.csv');logs=read('daily.csv')
def m(g,k):return mean(r[k] for r in g)
summary=[]
for f in [95,100]:
 for label in ['B','nostop','nohalt','normal','recovery']:
    a=[r for r in rows if r['fill']==f and r['arm']==label]
    h=[r for r in a if r['idx']>10];l=[r for r in a if r['idx']< -5]
    assert len(h)==29 and len(l)==56
    t=dict(fill=f,arm=label,idx=m(h,'idx'),w=m(h,'w'),ret=m(h,'ret'),capture=100*m(h,'ret')/m(h,'idx'),dd=max(x['mdd'] for x in h),avg319=m(a,'ret'),w319=m(a,'w'),defense=100-100*m(l,'ret')/m(l,'idx'),count=sum(x['other'] for x in h))
    print(*[round(v,3) if isinstance(v,float) else v for v in t.values()])
    summary.append(t)
    if label!='B':continue
    print(Counter(r['first'] for r in h),[(k,round(m(h,k),3)) for k in ['before','after','residual','preidx']],[(k,sum(x[k] for x in h),sum(x[k]>0 for x in h)) for k in ('stop','freeze','half_state')])
    for mode in (1,2,3):
        g=[r for r in h if (1 if r['first']==1 else 2 if r['first'] else 3)==mode]
        if g:print(mode,len(g),*[round(m(g,k),3) for k in ['idx','preidx','w','ret','before','after','residual']])
    z=[x for x in logs if x['arm']==label and x['fill']==f]
    for strong in (True,False):
        g=[x for x in z if (x['mode']=='강한 상승')==strong]
        print(strong,len(g),m(g,'w'),m(g,'n'),sum(x['n']==10 for x in g),sum(x['lead']>0 for x in g),sum(x['leaders']==0 for x in g))
with (dest/'summary.csv').open('w',encoding='utf-8-sig',newline='') as fp:
 w=csv.DictWriter(fp,fieldnames=list(summary[0]));w.writeheader();w.writerows(summary)
