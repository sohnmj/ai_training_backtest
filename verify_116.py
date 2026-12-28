"""Offline regression test of the adopted 116 J-only 20% strategy."""
import csv
import os
import sys
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / 'experiments' / '14차_종목변동성_ETF'


def rows(path, fill):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return [r for r in csv.DictReader(f)
                if int(r['fill']) == fill and int(r.get('iv_cap', 20)) == 20]


def compare(actual, expected, label):
    for column, ref in expected.items():
        if column in ('variant', 'iv_cap'):
            continue
        value = actual[column]
        if str(value) == ref:
            continue
        try:
            if float(value) == float(ref):
                continue
        except (ValueError, TypeError):
            pass
        raise AssertionError((label, column, value, ref))


def verify_bear(r, fill):
    """Original two-pass 116 switch test, separate from the adopted stock strategy."""
    windows, orders = [], []
    for start in r.starts:
        def run(shadow):
            return r.run(start, start+7, '완화', fill, .90, .30, True, 'E',
                         long_cap=.30, normal_long=False, active=r.sc.active, shadow=shadow)
        signals = run(None)[3]
        result, ledger, _, _ = run({r.m.dn[t['signal']]: t['switch'] for t in signals})
        windows.append(dict(result, product='116 신호'))
        orders.extend(ledger)
    assert len(windows) == 87
    for table, data in [('windows', windows), ('ledger', orders)]:
        ref = rows(r.out / (table + '.csv'), fill)
        assert len(data) == len(ref), (table, len(data), len(ref))
        for n, pair in enumerate(zip(data, ref), 1):
            compare(*pair, ('bear', fill, table, n))
    print(f"{fill}% OK | original 116 | 87 windows | {len(orders)} orders")


def main():
    if not __debug__:
        raise RuntimeError('Run without -O. The strategy uses assertion checks.')
    os.chdir(ROOT)
    sys.path.insert(0, str(ENGINE))
    import inverse116_jcaps as caps
    for name in ('ETF전략', 'ETF계획', 'ETF시세', '장세116', '운용기준', '마감선별'):
        assert Path(sys.modules[name].__file__).resolve().parent == ENGINE / 'offline116' / '종목자료'
    m = caps.m
    assert len(m.starts) == 674 and m.CAP == 100_000_000 and m.fee == .0015
    assert caps.sc.active == {'상관', '종목', '상승ETF'}
    for fill in (100, 95):
        verify_bear(caps.r, fill)
        simulate = caps.runner(20)
        windows, orders = [], []
        # Recompute even the windows without a J signal. No control rows are reused.
        for start in m.starts:
            result, ledger, _, _ = simulate(
                start, start + 7, '완화', fill, .90, .30, True, 'E',
                long_cap=.30, normal_long=False, active=caps.sc.active,
                shadow={i: False for i in range(start - 1, start + 7)})
            assert abs(sum(float(t['flow']) for t in ledger) / 1e6 - float(result['r8'])) < 1e-6
            windows.append(result)
            orders.extend(ledger)
        for table, data in [('windows', windows), ('ledger', orders)]:
            ref = rows(caps.out / (table + '.csv'), fill)
            assert len(data) == len(ref), (table, len(data), len(ref))
            for n, pair in enumerate(zip(data, ref), 1):
                compare(*pair, (fill, table, n))
        summary, = rows(caps.out / 'summary.csv', fill)
        for key in ('r8', 'weight', 'long', 'inverse'):
            assert mean(float(x[key]) for x in windows) == float(summary[key]), key
        print(f"{fill}% OK | {len(windows)} windows | {len(orders)} orders | "
              f"8d {float(summary['r8']):+.6f}% | invested {float(summary['weight']):.6f}%")


if __name__ == '__main__':
    main()
