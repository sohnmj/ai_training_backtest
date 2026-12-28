import grid as m
from grid import out,dates,starts,mean,funds,fee
from concurrent.futures import ProcessPoolExecutor
import csv
from collections import defaultdict
from itertools import product
dest=out/'감액'
dest.mkdir(exist_ok=True)
def save(name,x):
    with (dest/(name+'.csv')).open('w',newline='',encoding='utf-8-sig') as file:
        w=csv.DictWriter(file,fieldnames=x[0].keys());w.writeheader();w.writerows(x)
def worker(g):
    arm,f=g;prefix=arm+str(f)+'_'
    def prev(k):
        for x in m.b.pinned(out/(prefix+k+'.csv')):
            if x['cap']=='1' and x['etf']=='1' and x['vol'] in ('15','30'):yield x
    cache=defaultdict(list);led=defaultdict(list);dec=defaultdict(list)
    for x in prev('windows'):
        cache[int(x['vol'])].append({k:float(v) if k in ('weight','stock','long','inverse','r8','r3','r5','idx','mdd','trades','longpnl','shortpnl') else v for k,v in x.items()})
    for x in prev('ledger'):
        led[int(x['vol'])].append({k:float(v)if k in ('price','qty','flow')else v for k,v in x.items()})
    for x in prev('etf'):dec[int(x['vol'])].append(x)
    summary=[];results=[];orders=[];decisions=[]
    for vol,policy in product((15,30),'ABCDE'):
        if policy=='A':
            group,log,etfs=cache[vol],led[vol],dec[vol]
        else:
            group=[];log=[];etfs=[]
            for s in starts:
                x,y,h,d=m.run(s,s+7,arm,f,1,vol/100,True,policy)
                group.append(x);log.extend(y);etfs.extend(d)
        assert sorted(x['start']for x in group)==[dates[s]for s in starts]
        for arr in group,log,etfs:
            for x in arr:x['policy']=policy
        stock=[x for x in log if x['code'] not in funds]
        buys=[x for x in stock if x['flow']<0]
        trims=[x for x in stock if x['reason']=='종목위험감액']
        def avg(k):return mean(x[k]for x in group)
        z=dict(arm=arm,fill=f,vol=vol,policy=policy,n=len(group),r8=avg('r8'),avgdd=avg('mdd'),worst=max(x['mdd'] for x in group),weight=avg('weight'),stock=avg('weight')-avg('long')-avg('inverse'),etf_weight=avg('long')+avg('inverse'),
           avg_buy=mean(x['price']*x['qty']for x in buys),buys=len(buys),add=sum(x['reason'] in ('추가','보충')for x in buys),trims=len(trims),trim_windows=len({x['start'] for x in trims}),trim_value=sum(x['qty']*x['price']for x in trims)/674,stock_pnl=avg('r8')-avg('longpnl')-avg('shortpnl'),etf_pnl=avg('longpnl')+avg('shortpnl'),long_orders=sum(x['code']=='122630' and x['flow']<0 for x in log),inverse_orders=sum(x['code']=='252670' and x['flow']<0 for x in log))
        if policy=='A':base=z;ref={x['start']:x for x in group}
        diffs=[x['r8']-ref[x['start']]['r8'] for x in group]
        z.update(improved=sum(d>1e-8 for d in diffs),worsened=sum(d< -1e-8 for d in diffs))
        for k in 'r8 avgdd worst weight stock avg_buy trims stock_pnl etf_pnl'.split():z['delta_'+k]=z[k]-base[k]
        summary.append(z);results.extend(group);orders.extend(log);decisions.extend(etfs)
        print(arm,f,vol,policy,round(z['r8'],6),flush=True)
    for k,arr in [('windows',results),('ledger',orders),('etf',decisions)]:save(prefix+k,arr)
    return summary
if __name__=='__main__':
    with ProcessPoolExecutor(max_workers=4)as executor:
        res=list(executor.map(worker,[(a,f) for f in (100,95)for a in ('현행','완화')]))
    save('summary',sum(res,[]))

