"""Paired 674-window bridge. Run from repository root with python -B -X utf8."""
import csv,inspect,hashlib,math,json
from pathlib import Path
from statistics import mean
from concurrent.futures import ProcessPoolExecutor
import grid as m
import e_long as e
base=m.out.parent/'14차_세부국면_스윙전환'
old=m.out.parent/'14차_04_스윙매수확대'/'완화'
out=m.out/'완화_E_단계비교'
out.mkdir(exist_ok=True)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(Path(m.__file__))==json.loads((e.out/'inputs.json').read_text(encoding='utf8'))['grid.py']
sig=['갭','횡보','증액','배정']
risk=['종목수','상관','여유','종목','업종','거래','계좌','비강세감액','충격','변동성','CVaR','효용','일일','누적']
etfs=['인버스','상승ETF']
labels=['기존 완화','갭 7→3%','횡보 주도주 해제','일반 상승 증액 해제','균등 배정','10종목','상관 0.8','위험 산정 여유 0.2%','종목 10·15·20%','업종 30%','거래당 E','계좌 10·3%','비강세 종목위험 감액 E','충격 예산','연환산 변동성 30%','5일 CVaR 5%','기대효용','일일 중단','누적 중단·재개','인버스 2배 심사','강한 상승 2배 ETF 30%']
main=sig+risk+etfs
label=dict(zip(['시작']+main,labels,strict=True))
paths={
 '신호먼저':main,
 '한도먼저':['거래']+[k for k in risk if k!='거래']+sig+etfs,
 '종목보다거래먼저':sig+['종목수','상관','여유','거래','종목','업종']+risk[6:]+etfs,
}
assert all(sorted(path)==sorted(main) for path in paths.values())
def prepare():
    # The on-disk engine stays unchanged. Add independent switches to its in-memory function.
    s=inspect.getsource(m.run)
    def edit(a,b):
        nonlocal s
        assert s.count(a)==1,a
        s=s.replace(a,b)
    edit('normal_long=False):','normal_long=False,active=None):')
    edit('off=set();skip_vol=skip_tail=skip_trim=False',"""off=set(rules)-active;skip_vol='변동성' in off;skip_tail='CVaR' in off;skip_trim=False""")
    edit("picks=signals(i,mode)","picks=signals(i,'횡보' in off)")
    edit("(soft and reg[i]=='일반 상승')","('증액' in off and reg[i]=='일반 상승')")
    edit('1.07 if soft else 1.03',"1.07 if '갭' in off else 1.03")
    edit('w=1+rs[i,c] if soft else 1',"w=1+rs[i,c] if '배정' in off else 1")
    edit('if soft and (st[i]',"if '배정' in off and (st[i]")
    edit('allow_long=strong or (normal_long and reg[i]==\'일반 상승\')',"allow_long=strong and '상승ETF' in active")
    edit("two if b.mirror[i] and not scope","two if '인버스' in active and b.mirror[i] and not scope")
    edit("if halt<0 and last<=", "if '누적' not in off and halt<0 and last<=")
    edit("and len(pos)<=10","and ('종목수' in off or len(pos)<=10)")
    # When the three selection tests are off the original algorithm always takes the full proposal.
    edit("if proposals:\n            base=", """if proposals and skip_vol and skip_tail and '효용' in off:
            alpha=1.
            for c,v in proposals.items():
                unit=bars[c][t][0]/bars[c][t][7]
                n=math.floor(v/unit)*f//100
                if n:fills[c]=n*unit
        elif proposals:
            base=""")
    ns=vars(m).copy();ns['rules']=main
    exec(compile(s,'bridge_E','exec'),ns)
    return ns['run']
run=prepare()
def save(name,x):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.DictWriter(fp,fieldnames=x[0]);w.writeheader();w.writerows(x)
def read(p):
    with p.open(encoding='utf-8-sig')as file:yield from csv.DictReader(file)
def references(f):
    src={}
    for a in ('현행','완화'):
        for x in read(base/'windows.csv'):
            if x['arm']==a and int(x['fill'])==f:src[a,x['start']]=x
    for x in read(old/'windows.csv'):
        if x['arm']=='갭7횡보60일반세부' and int(x['fill'])==f:
            src['원본',x['start']]=x
    for a in ('현행','완화'):
        for x in read(e.out/(a+str(f)+'_windows.csv')):
            if x['normal_long']=='0' and x['long_cap']=='30':src['E'+a,x['start']]=x
    assert len(src)==674*5
    return src
def worker(f):
    src=references(f)
    cache={};groups=[];orders=[];windows=[];settings=[]
    assert m.CAP==100000000 and m.fee==.0015
    def case(active):
        if active in cache:return cache[active]
        cid=len(cache)
        state=' '.join(k for k in main if k in active)
        checks=[]
        if not active:checks=['완화','원본']
        if active==set(sig):checks=['현행']
        if active==set(main):checks=['E현행']
        if active==set(risk+etfs):checks=['E완화']
        batch=[]
        for s in m.starts:
            date=m.dates[s]
            x,y,_,_=run(s,s+7,'완화',f,1,.30,bool(set(etfs)&active),'E',long_cap=.30,active=active)
            ref=src['완화',date]
            assert x['start']==date and x['end']==ref['end'] and abs(float(ref['idx'])-x['idx'])<1e-7
            for name in checks:
                t=src[name,date]
                for k in ('r3','r5','r8','weight','mdd'):
                    assert abs(x[k]-float(t[k]))<1e-6,(name,date,f,k,x[k],t[k])
            assert abs(sum(t['flow']for t in y)/1e6-x['r8'])<1e-6
            assert 0<=x['long']+x['inverse']<=x['weight']+1e-7<=100.0001
            assert all(abs(t['flow']-t['price']*t['qty']*((1 if t['flow']>0 else -1)-m.fee))<.001 for t in y)
            for t in [x]+y:
                t.pop('arm');t.pop('cap');t.pop('vol');t.pop('etf')
                t['case']=cid
            batch.append(x);orders.extend(y)
        windows.extend(batch)
        assert len(batch)==674
        def avg(k):return mean(t[k]for t in batch)
        z=dict(case=cid,fill=f,n=len(batch),r8=avg('r8'),weight=avg('weight'),stock=avg('weight')-avg('long')-avg('inverse'),etf=avg('long')+avg('inverse'),long=avg('long'),inverse=avg('inverse'),idx=avg('idx'),no_buy=sum(t['trades']==0 for t in batch))
        assert all(math.isfinite(v) for v in z.values())
        settings.append(dict(**z,active=state,verified=' '.join(checks)))
        cache[active]=z
        return z
    # Verify both ends before interpreting intermediate states.
    for mask in [[],main,sig,risk+etfs]:
        print(f,mask[:1],case(frozenset(mask))['r8'],flush=True)
    for path,seq in paths.items():
        active=frozenset();first=prev=case(active);acc=0
        for j,k in enumerate(['시작']+seq):
            if j:active=active|{k}
            z=case(active)
            change={'delta_'+key:z[key]-prev[key]for key in ('r8','weight','stock','etf')}
            acc+=change['delta_r8']
            groups.append(dict(order=path,step=j,rule=k,label=label[k],**z,**change))
            prev=z
        assert abs(acc-(prev['r8']-first['r8']))<1e-10
    save(str(f)+'_windows',windows);save(str(f)+'_ledger',orders);save(str(f)+'_cases',settings)
    return groups
if __name__=='__main__':
    with ProcessPoolExecutor(max_workers=2)as executor:
        data=sum(executor.map(worker,[100,95]),[])
    save('summary',data)
    fields='순서 체결률% 단계 변경조건 표본수 수익률% 직전대비수익%p 총투자율% 직전대비총%p 개별주% 직전대비개별주%p ETF% 직전대비ETF%p 무매수구간'.split()
    save('비교표',[dict(zip(fields,[x['order'],x['fill'],x['step'],x['label'],x['n'],*[round(x[k],6)for k in 'r8 delta_r8 weight delta_weight stock delta_stock etf delta_etf'.split()],x['no_buy']],strict=True))for x in data])
    files=[Path(__file__),Path(m.__file__),Path(e.__file__),base/'windows.csv',old/'windows.csv',*(e.out/('현행'+str(f)+'_windows.csv') for f in (95,100))]
    (out/'inputs.json').write_text(json.dumps({p.as_posix():digest(p)for p in files},ensure_ascii=False,indent=2),encoding='utf8')
    print('OK',len(data))
