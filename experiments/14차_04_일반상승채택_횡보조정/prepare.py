from pathlib import Path
import csv,json,sys,hashlib
src=Path(sys.argv[1])/'백테스트/공용데이터/주가/수급'
prior=Path('results/comparisons/14차_04_국면별_독립진입/signal_review.csv')
days=[x[0]for x in json.loads(Path('공용데이터/지수/KOSPI.json').read_text(encoding='utf-8-sig'))]
needed=set()
for row in csv.DictReader(prior.open(encoding='utf-8-sig')):
    if row['arm']=='횡보지지반등':
        i=days.index(row['signal'])
        needed.update((row['code'],d) for d in days[i-5:i])
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
target=Path('공용데이터/횡보수급');target.mkdir(exist_ok=True)
values={};refs={}
for p in sorted(src.glob('*/*.json')):
    if p.name[:6] not in {k[0]for k in needed}:continue
    for x in json.loads(p.read_text(encoding='utf-8-sig')):
        key=x['itemCode'],x['bizdate']
        if key not in needed:continue
        try:pair=tuple(int(str(x[k]).replace(',','')) for k in ['foreignerPureBuyQuant','organPureBuyQuant'])
        except (KeyError,ValueError):continue
        assert values.get(key,pair)==pair
        values[key]=pair;refs[key]=p
path=target/'직전5일.csv'
with path.open('w',encoding='utf-8-sig',newline='')as f:
    w=csv.writer(f);w.writerow(['code','date','foreign','institution','source','sha256'])
    for k,v in sorted(values.items()):w.writerow([*k,*v,refs[k].relative_to(src).as_posix(),digest(refs[k])])
with (target/'자료목록.csv').open('w',encoding='utf-8-sig',newline='')as f:
    w=csv.writer(f);w.writerow('파일 출처 시작 종료 행수 SHA256'.split());ds=[k[1]for k in values];w.writerow([path.name,'주가/수급 · 04 횡보 전일 이전 5일',min(ds),max(ds),len(ds),digest(path)])
assert len(list(csv.DictReader(path.open(encoding='utf-8-sig'))))==len(values)
print(len(values),len(needed))

