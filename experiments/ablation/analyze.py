"""Paired direction rule and descriptive factorial results. No timing interpolation."""
import csv
import statistics
from pathlib import Path
import sys

median = statistics.median


def direction(pairs, aa):
    deltas = [x-y for x,y in pairs]
    noise = median(abs(a-b) for a,b in aa)
    wins = sum(d>0 for d in deltas)
    ab,ba=median((deltas[0],deltas[3])),median(deltas[1:3])
    return dict(delta=median(deltas),AA=noise,ratio=median(x/y for x,y in pairs) if all(y for _,y in pairs) else '',
                wins=wins,AB=ab,BA=ba,stable=wins>=3 and min(ab,ba)>0 and median(deltas)>noise,
                A=median(x for x,_ in pairs),B=median(y for _,y in pairs))


def write(dest, rows):
    with open(dest,'w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def analyze(folder):
    with (folder/'factorial.csv').open() as f:
        rows=[{k:(v if k=='window' else float(v) if k.endswith('_s') else int(v))
               for k,v in r.items()} for r in csv.DictReader(f)]
    results, counts=[],[]
    for name in ('fine','held'):
        for bound in (0,1):
            for capacity in (0,1):
                all_rows=[r for r in rows if r['window']==name and r['bound']==bound and r['capacity']==capacity]
                subsets={'all':all_rows,'feasible':[r for r in all_rows if r['answer']!=-1]}
                if name=='fine':
                    subsets.update(original=[r for r in all_rows if r['query']<24],
                                   positive=[r for r in all_rows if r['query']<24 and r['ttft'] and r['finish']],
                                   zero=[r for r in all_rows if not r['ttft'] or not r['finish']],
                                   infeasible=[r for r in all_rows if r['answer']==-1 and r['ttft'] and r['finish']])
                for label, rr in subsets.items():
                    info=dict(window=name,subset=label,bound=bound,capacity=capacity)
                    for mixed in (0,1):
                        sample=[r for r in rr if r['pair']==1 and r['mixed']==mixed]
                        counts.append(dict(**info,mixed=mixed,n=len(sample),**{k:sum(r[k] for r in sample)
                            for k in 'logical fixed early actual actual_fixed simulated reused cross physical fill fill_visits rollbacks'.split()}))
                    for key in ('wall_s','cpu_s','kernel_s','kernel_cpu_s'):
                        def t(i,j):
                            return sum(r[key] for r in rr if r['pair']==i and r['order']==j)*1000
                        pairs=[(t(i,i in (2,3)), t(i,i not in (2,3))) for i in (1,2,3,4)]
                        aa=[(t(i,0),t(i,1)) for i in (0,5,6,7)]
                        results.append(dict(**info,metric=key,**direction(pairs,aa)))
    write(folder/'factorial_summary_ms.csv',results)
    write(folder/'factorial_counts.csv',counts)


if __name__=='__main__':
    analyze(Path(sys.argv[1]))
