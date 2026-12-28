"""Independently reconstruct all 3, 5 and 8-day NAVs from orders and the common prices."""
from pathlib import Path
import csv,gzip,json,hashlib,statistics,math
from collections import defaultdict,Counter
p=Path('results/comparisons/14차_03_독립진입_2022');base=Path('공용데이터')
def table(k):return list(csv.DictReader((p/(k+'.csv')).open(encoding='utf-8-sig')))
def read(k):
    with gzip.open(base/(k+'.csv.gz'),'rt',encoding='utf-8-sig') as f:yield from csv.DictReader(f)
inputs=json.loads((p/'inputs.json').read_text(encoding='utf8'))
for path,h in inputs['files'].items():assert hashlib.sha256((base/path).read_bytes()).hexdigest()==h
assert hashlib.sha256(Path(__file__).with_name('replay.py').read_bytes()).hexdigest()==inputs['code']
idx=json.loads((base/'지수/KOSPI.json').read_text());idx=[r for r in idx if '20220101'<=r[0]<='20261224'];days=[x[0] for x in idx]
windows=table('windows');summary=table('summary');orders=table('orders')
starts=days[days.index(inputs['first']):-7]
groups=defaultdict(list);ledger=defaultdict(list)
for w in windows:groups[w['fill'],w['arm']].append(w)
for o in orders:ledger[o['fill'],o['arm'],o['start']].append(o)
names={o['code']for o in orders}
factors={(o['date'],o['code']):float(o['factor'])for o in read('03보완/수정계수') if o['code']in names and o['date'][:4]>='2024'}
close={(o['Date'],o['Code']):int(o['Close'])*factors[o['Date'],o['Code']]for year in range(2024,2027) for o in read('주가/'+str(year)) if o['Code']in names and (o['Date'],o['Code'])in factors}
signals={r['date']:r for r in table('signals')}
assert all(r['eligible672']=='0' or d>=days[671] for d,r in signals.items())
assert all(r['기존20']==r['일반상승허용'] or r['regime']=='일반 상승' for r in signals.values())
for s in summary:
    f,a=s['fill'],s['arm'];group=groups[f,a]
    assert [w['start'] for w in group]==starts
    for h in [3,5,8]:
        k='r'+str(h)
        assert abs(statistics.mean(float(z[k]) for z in group)-float(s[k]))<1e-10
    for r in group:
        first=days.index(r['start'])
        assert days[first+7]==r['end']
        cash=1e8;hold={};entries=ledger[f,a,r['start']]
        for j in range(first,first+8):
            for o in entries:
                if o['date']!=days[j]:continue
                v=float(o['amount']);c=o['code'];qty=float(o['quantity'])
                assert math.isclose(v,qty*float(o['price'])*(-1.0015 if v<0 else .9985),abs_tol=.001)
                cash+=v
                if v<0:
                    assert (c,o['origin']) not in hold and c in signals[days[j-1]][a if not a.endswith('제외') else '돌파단독'].split()
                    assert (o['reason'] in ('추가','보충'))==any(key[0]==c for key in hold)
                    hold[c,o['origin']]=qty
                else:assert hold.pop((c,o['origin']))==qty
                assert cash>=-.01
            h=j-first+1
            if h in [3,5,8]:
                m=cash+sum(q*close[days[j],c]*.9985 for (c,_),q in hold.items())
                ret=100*(idx[j][4]/idx[first-1][4]-1) if a=='코스피' else m/1e6-100
                assert abs(ret-float(r['r'+str(h)]))<1e-7
        assert not hold
print('OK',len(summary),'groups',len(windows),'windows',len(windows)*3,'NAV checks',len(orders),'orders')

