import csv
from pathlib import Path
p=Path('results/comparisons/14차_종목변동성_ETF/감액')
with (p/'summary.csv').open(encoding='utf-8-sig') as file:
    data=list(csv.DictReader(file))
with (p/'비교표.csv').open('w',encoding='utf-8-sig',newline='') as file:
    w=csv.writer(file)
    w.writerow('신호 체결률% 변동성한도% 감액안 구간수 8일평균% A대비%p 총투자율% A대비총투자%p 개별주투자율% A대비개별주%p ETF투자율% 개별주1회평균매수원 A대비원 매수건수 보충추가건수 종목위험감액건수 평균낙폭% A대비평균낙폭%p 최악낙폭% A대비최악낙폭%p'.split())
    for x in sorted(data,key=lambda x:(-int(x['vol']),-int(x['fill']),x['arm']=='완화',x['policy'])):
        w.writerow([x[k] for k in 'arm fill vol policy n'.split()]+[round(float(x[k]),5)for k in 'r8 delta_r8 weight delta_weight stock delta_stock etf_weight'.split()]+[round(float(x[k]))for k in 'avg_buy delta_avg_buy buys add trims'.split()]+[round(float(x[k]),4) for k in 'avgdd delta_avgdd worst delta_worst'.split()])
