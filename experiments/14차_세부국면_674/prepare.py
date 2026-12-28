from pathlib import Path
import csv,hashlib,sys
r=Path(sys.argv[1]);folder=Path('공용데이터/세부국면');folder.mkdir(exist_ok=True)
src=next((r/'분류/시장국면').glob('2bbb1*/일별통합.csv'))
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(src).startswith('2bbb1')
cols='Date 신규 종가 유효수 상회율 동일가중20일 시총가중20일 양사기여20일 상위10기여율 최대업종코드 최대업종 최대업종기여율 업종미확인비중 양수기여합pp 거래대금배수 하락비율 VKOSPI V95 비율기준일 반대매매비율 반대95 과열업종대용수 과열업종대용 주가대조주의 동력 대체동력 테마과열 회복단계 시장폭분류 심리'.split()
rows=[]
for x in csv.DictReader(src.open(encoding='utf-8-sig')):
    if not '2022-01-03'<=x['Date']<='2026-12-24':continue
    y={k:x[k]for k in cols}
    if y['Date']<'2025-01-03':y['V95']=''
    if y['비율기준일']<'2025-01-03':y['반대95']=''
    if y['비율기준일']<'2022-01-03':y['비율기준일']=y['반대매매비율']=''
    if y['Date']<'2024-03-08':y['대체동력']=''
    rows.append(y)
assert len(set(x['Date']for x in rows))==len(rows)==1218
dst=folder/'시장관측.csv'
with dst.open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(rows)
assert list(csv.DictReader(dst.open(encoding='utf-8-sig')))==rows
with (folder/'자료목록.csv').open('w',encoding='utf-8-sig',newline='')as f:
    w=csv.writer(f);w.writerow('파일 출처 시작 종료 행수 SHA256 원본SHA256'.split());w.writerow([dst.name,src.relative_to(r).as_posix(),rows[0]['Date'],rows[-1]['Date'],len(rows),digest(dst),digest(src)])
