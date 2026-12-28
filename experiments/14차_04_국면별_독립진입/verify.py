"""Check per-close liquidation NAV and benchmark, including never-filled windows."""
import csv,gzip,hashlib,json,statistics
from collections import Counter,defaultdict
from pathlib import Path
r=Path('공용데이터')
p=Path('results/comparisons/14차_04_국면별_독립진입')
def read(name):
    with (p/(name+'.csv')).open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
def src(name):
    with gzip.open(r/(name+'.csv.gz'),'rt',encoding='utf-8-sig') as f:yield from csv.DictReader(f)
a=json.loads((p/'audit.json').read_text(encoding='utf8'))
assert hashlib.sha256(Path(__file__).with_name('replay.py').read_bytes()).hexdigest()==a['script']
for k,h in a['inputs'].items():
    f=Path(k) if k.startswith('results') else r/k
    assert hashlib.sha256(f.read_bytes()).hexdigest()==h
w=read('windows');orders=read('orders');prices={};adj={}
codes={x['code']for x in orders}
for z in ['03확장','03보완']:
    for x in src(z+'/수정계수'):
        if x['code']in codes and x['factor']:adj[x['date'],x['code']]=float(x['factor'])
for y in (2024,2025,2026):
    for x in src('주가/'+str(y)):
        k=x['Date'],x['Code']
        if k in adj:prices[k]=float(x['Close'])*adj[k]
book=defaultdict(list)
for x in orders:book[x['fill'],x['arm'],x['start'],x['date']].append(x)
idx={z[0]:z[4]for z in json.loads((r/'지수/KOSPI.json').read_text(encoding='utf-8-sig'))}
ds=sorted(idx);groups=defaultdict(list)
for x in w:
    groups[x['fill'],x['arm']].append(x)
    start=ds.index(x['start']);cash=1e8;pos=Counter()
    assert ds[start+7]==x['end']
    for t,d in enumerate(ds[start:start+8],1):
        for o in book[x['fill'],x['arm'],x['start'],d]:
            n=float(o['qty']);q=n*float(o['price']);buy=float(o['flow'])<0
            cash+=-q*1.0015 if buy else q*.9985
            pos[o['code']]+=n if buy else -n
            assert cash>=-.01 and pos[o['code']]>=-1e-6
        value=cash+.9985*sum(n*prices[d,c] for c,n in pos.items() if n>1e-6)
        assert abs(value-float(x['day'+str(t)]))<.01
        if t in (3,5,8):
            assert abs(float(x['idx'+str(t)])-100*(idx[d]/idx[ds[start-1]]-1))<1e-9
            assert abs(float(x['r'+str(t)])-(value/1e6-100))<1e-7
    assert all(abs(n)<1e-6 for n in pos.values())
assert len(groups)==8 and len(w)==5392
for x in read('summary'):
    if x['part']!='전체':continue
    z=groups[x['fill'],x['arm']]
    assert len(z)==674 and [v['start']for v in z]==ds[ds.index('20240311'):ds.index('20261215')+1]
    for t in ('3','5','8'):
        for k in ('idx','r'):
            assert abs(statistics.mean(float(v[k+t]) for v in z)-float(x[k+t]))<1e-9
        assert abs(float(x['r'+t])-float(x['idx'+t])-float(x['vs_index'+t]))<1e-9
print('checked',len(w)*8,'daily NAVs',len(orders),'trades',len(groups),'panels')

