"""Optional one-time 2022–26 supplement from the user's local common library."""
from pathlib import Path
import csv, gzip, json, sys, re, hashlib, datetime as dt, io
from collections import defaultdict,Counter
base=Path('공용데이터')
root=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(root/'실행기반/lib'))
import pyarrow.parquet as pq
def rows(p):
    return csv.DictReader((gzip.open if p.suffix=='.gz' else open)(p,'rt',encoding='utf-8-sig'))
def unique(xs):
    u=set(v for v in xs if v not in ('',None))
    return next(iter(u)) if len(u)==1 else ''
def lookup(k):
    return next((root/'재무/실험입력').rglob(k))
files=[]
def save(name,source,header,data):
    data=sorted(set(data))
    assert data and all('20220101'<=x[0]<='20261224' for x in data)
    assert len(set(x[:3] if name!="수정계수" else x[:2] for x in data))==len(data)
    path=base/'03확장'/(name+'.csv.gz')
    path.parent.mkdir(exist_ok=True)
    buf=io.StringIO()
    w=csv.writer(buf);w.writerow(header.split());w.writerows(data)
    blob=gzip.compress(buf.getvalue().encode('utf-8-sig'),mtime=0)
    path.write_bytes(blob)
    assert sum(1 for x in rows(path))==len(data)
    files.append([path.relative_to(base).as_posix(),source,data[0][0],data[-1][0],len(data),len(set(x[1] for x in data)),len(blob),hashlib.sha256(blob).hexdigest()])
    print(files[-1][:-2],flush=True)
part=list(rows(base/'재무/분기공시_2022-2023.csv.gz'))+list(rows(base/'재무/분기공시.csv.gz'))
codes={x['Code'] for x in part}
raw=pq.read_table(next((root/'재무/연결별도').glob('*/rawfinance.parquet')),filters=[('period','=',20234)]).to_pylist()
cols=list(part[0])
bridge=[r for r in raw if r['Code'] in codes and '2024'<=str(r['public'])[:4]<='2026']
save('2023결산','재무/연결별도 rawfinance.parquet • 두 파일 사이 2023 결산','date code '+' '.join(cols),[(r['receipt'][:8],r['Code'],*[('' if r[k]==None or str(r[k])=='nan' else str(r[k])) for k in cols]) for r in bridge])
fin={(x['Code'],x['receipt'],x['scope']):x for x in part+bridge}
codes={x[0] for x in fin}
details={}
for r in rows(lookup('판정.csv')):
    key=r['종목코드'],r['접수번호'],r['범위']
    if key in fin:details[key]=r
groups={}
for p in sorted((root/'분류/실험입력').rglob('202[345]12*_G*.json')):
    data=json.loads(p.read_text(encoding='utf-8-sig'))
    for x in (data['list'] if isinstance(data,dict) else data):
        groups[str(int(p.name[:4])+1)+'0101',x['CMP_CD']]=x['IDX_CD']
save('분류','분류/실험입력 • 직전 연말 WICS 연도별 적용','date code wics',[(d,c,g) for (d,c),g in groups.items() if c in codes])
divs={}
for p in (root/'재무/연결별도').glob('*/*.parquet'):
    if p.stem not in codes: continue
    if 'bsns_year' not in pq.ParquetFile(p).schema.names:continue
    table=pq.read_table(p,columns=['rcept_no','account_id','account_nm','sj_div','fs_div','thstrm_amount','thstrm_add_amount'],filters=[('bsns_year','in',['2022','2023','2024','2025','2026']),('sj_div','in',['BS','IS','CIS'])])
    for r in table.to_pylist():
        k=p.stem,r['rcept_no'],r['fs_div']
        if k not in fin:continue
        name={'ifrs-full_Assets':'assets','ifrs-full_Liabilities':'debt','ifrs-full_ProfitLoss':'ni'}.get(r['account_id'])
        if name:
            val=(r['thstrm_add_amount'] if name=='ni' and not str(fin[k]['period']).endswith('4') else r['thstrm_amount'])
            if val:divs.setdefault(k,defaultdict(list))[name].append(val)
out=[]
for k,x in fin.items():
    if int(x['period'])>=20241:continue
    d=details.get(k,{})
    m=divs.get(k,defaultdict(list))
    out.append((k[1][:8],k[0],k[1],k[2],d.get('결산월',''),d.get('업종',''),'',*(unique(m[c]) for c in ('assets','debt','ni')),d.get('이자기준',''),d.get('이자금액TTM','')))
save('계정','재무/연결별도 + 실험입력 판정.csv','date code receipt scope month industry wics assets debt net inttype ttm_int',out)
audit={};excerpts={}
for p in sorted(list(lookup('000660.parquet').parent.glob('*.parquet'))+list((root/'재무/연결별도').glob('*/*.parquet'))):
    if 'sectionLeaf' not in pq.ParquetFile(p).schema.names:continue
    if p.stem not in codes:continue
    table=pq.read_table(p,columns=['rceptNo','period','sectionLeaf','contentRaw'],filters=[('period','in',['2023Q4','2024Q4','2025Q4'])])
    for r in table.to_pylist():
        rid=r['rceptNo']
        if not rid or not '20240101'<=rid[:8]<='20261224':continue
        if '독립된' in str(r['sectionLeaf']) and '감사보고서' in str(r['sectionLeaf']):
            text=re.sub(r'\s+','',re.sub('<[^>]*>','',r['contentRaw'] or ''))
            if len(text)>1100 and '감사의견' in text[:280] and '감사의견근거' in text and '감사인' in text:
                opinion=text.split('감사의견근거')[0]
                if (opinion.count('공정하게표시하고있습니다')>=2 and '연결재무제표' in opinion and '재무제표를감사' in opinion
                    and not any(w in text for w in ['계속기업관련중요한불확실성','계속기업에관련된중요한불확실성','계속기업으로서의존속능력에대한유의적의문','한정의견','의견거절','부적정의견'])):
                    excerpts[p.stem,rid]=['적정','본문점검','적정','본문점검']
        if '외부감사' not in str(r['sectionLeaf']):continue
        fields={a:re.sub(r'\s+','',re.sub('<[^>]*>','',b)) for a,b in re.findall(r'(?is)<T[EU][^>]*?OPN_(CMT1_[AC]|UCT1_[AC])"[^>]*>(.*?)</T[EU]>',r['contentRaw'] or '')}
        if fields:audit[p.stem,rid]=[fields.get(x,'') for x in ('CMT1_A','UCT1_A','CMT1_C','UCT1_C')]
for r in rows(next((root/'공시/실험입력').rglob('annual.csv'))):
    if r['fy'] in ('2024','2025') and r['Code'] in codes:
        z={a[0]:a[1:3] for a in json.loads(r['structured'] or '[]')}
        if z:audit.setdefault((r['Code'],r['rid']),z.get('A',['',''])+z.get('C',['','']))
for k,v in excerpts.items():audit.setdefault(k,v)
for x in rows(next((root/'공시/실험입력').rglob('audit.csv'))):
    if x['fiscal_year'] in ('2023','2024','2025') and x['passed']=='1' and x['opinion']=='적정|적정' and x['going_concern']=='미해당|미해당':
        audit[x['Code'],x['source'][-14:]]=['적정','미해당','적정','미해당']
for r in rows(base/'03보완/감사.csv.gz'):audit.pop((r['code'],r['receipt']),None)
save('감사','사업보고서 OPN·독립감사보고서 본문 보조 판독 및 audit.csv','date code receipt opinion uncertainty consolidated c_uncertainty',[(rid[:8],c,rid,*v) for (c,rid),v in audit.items() if (c,rid,'CFS') in fin or (c,rid,'OFS') in fin])
panel=next((root/'주가/계산패널').glob('*/시세.parquet'))
out=[]
for chunk in pq.ParquetFile(panel).iter_batches(batch_size=50000,columns=['Date','Code','factor','managed','flag','Open']):
    for d,c,f,managed,flag,op in zip(*(col.to_pylist() for col in chunk.columns)):
        if d.year in (2022,2023) and c in codes:
            out.append((d.strftime('%Y%m%d'),c,f or '',int(bool(managed)),int(bool(flag)),op))
save('수정계수','주가/계산패널 시세.parquet • 기존 가격에 연결하지 않고 조정계수와 상태만 사용','date code factor managed flag open',out)
notices=next((root/'분류').rglob('보통주지정.csv'))
save('지정','시장국면/보통주지정.csv','date code title',[(x['Date'].replace('-',''),x['Code'],x['Title']) for x in rows(notices) if x['Date'][:4] in ('2022','2023') and x['Code'] in codes])
p=base/'자료목록.csv'
old=list(csv.reader(p.open(encoding='utf-8-sig')))
with p.open('w',encoding='utf-8-sig',newline='') as f:
    csv.writer(f).writerows([r for r in old if not r[0].startswith('03확장/')]+files)

