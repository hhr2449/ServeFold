"""Offline mechanism accounting, signed paired evidence and adjacent-capacity reversals."""
import csv
import json
from pathlib import Path
import sys
from analyze import write


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def mechanisms(root):
    with (root/'raw/observations.jsonl').open() as f:
        rows = [json.loads(line) for line in f]
    cases = [r for r in rows if r['sha']]
    cols = ('case variant n pages batch budget chunk mode selected steps iterations jumps jump_steps '
            'fill_runs fill_rounds fill_visits group_jump group_fill changes invalidated reorders '
            'peak_live min_free failed preempt event_fallback paused pause_ranges pause_members '
            'single_pause partial offset_enter offset_resume restored_rows remin scanned '
            'consumes paid paid_spans run_s kernel_cpu_s rss_kb sha').split()
    write(root/'tables/mechanisms.csv',[{k:r.get(k) for k in cols} for r in cases])
    signed = []
    for name in ('internal','surfaces','decisions','factorial_summary','streams'):
        for row in read(root/'tables'/(name+'_ms.csv')):
            a,b,d,noise = (float(row[k]) for k in ('AB','BA','delta','AA'))
            wins = int(row['wins'])
            # Negative comparisons require the number strictly below zero.
            # With two strictly negative medians and a negative median of four,
            # ties are still possible. Read their four differences below.
            if name=='internal':
                def value(i,j):
                    return next(r[row['metric']] for r in rows if r['case']==row['case']
                                and r.get('label')==row['label'] and r['pair']==i and r['order']==j)
            elif name=='factorial_summary':
                matching = [r for r in read(root/'tables/factorial.csv') if all(
                    r[k]==row[k] for k in ('window','bound','capacity'))]
                def include(r):
                    nonzero = min(int(r['ttft']),int(r['finish'])) > 0
                    original = int(r['query'])<24
                    return dict(all=True, original=original, positive=original and nonzero,
                                zero=not nonzero, infeasible=nonzero and int(r['answer'])==-1,
                                feasible=int(r['answer'])!=-1)[row['subset']]
                def value(i,j):
                    return sum(float(r[row['metric']]) for r in matching if include(r)
                               and int(r['pair'])==i and int(r['order'])==j)
            else:
                match = {'surfaces':[('trace','case'),('label','label')],
                         'decisions':[('window','window'),('left','left')],
                         'streams':[('window','window')]}[name]
                matching = [r for r in read(root/'tables'/(name+'.csv'))
                            if all(r[k]==row[v] for k,v in match)]
                def value(i,j):
                    return next(float(r[row['metric']]) for r in matching
                                if int(r['pair'])==i and int(r['order'])==j)
            deltas = [(value(i,0)-value(i,1))*1000*(-1 if i in (2,3) else 1) for i in range(1,5)]
            losses = sum(v<0 for v in deltas)
            assert wins==sum(v>0 for v in deltas)
            result = ('B' if row['stable']=='True' else
                      'A' if losses>=3 and max(a,b)<0 and d < -noise else 'unclear')
            signed.append(dict(source=name, case=row.get('case',row.get('window')),
                contrast=row.get('label',row.get('left','mixed' if name=='factorial_summary' else 'stream')),
                subset=row.get('subset'),bound=row.get('bound'),capacity=row.get('capacity'),
                metric=row['metric'],AB1=deltas[0],BA1=deltas[1],BA2=deltas[2],AB2=deltas[3],
                delta_ms=d,noise_ms=noise,positive=wins,negative=losses,faster=result))
    write(root/'tables/directions.csv',signed)


def reversals(root):
    app = root/'application/application'
    limits = json.loads((app/'target.json').read_text())['limits_ns']
    output = []
    for window, jobs in [('development',('primary','delta')),('transfer',('posthoc','posthoc_delta'))]:
        rows = {int(r['ordinal']):r for job in jobs for r in read(app/job/'surface.csv')}
        assert set(rows)==set(range(10240))
        ok = lambda r: all(int(r[k])<=v for k,v in limits.items())
        for i in range(9920):
            a,b = rows[i],rows[i+320]
            assert all(a[k]==b[k] for k in ('batch','budget','chunk','policy'))
            for k in limits:
                if int(b[k])>int(a[k]):
                    output.append(dict(window=window,metric=k,ordinal_a=i,ordinal_b=i+320,
                        pages_a=a['pages'],pages_b=b['pages'],ns_a=a[k],ns_b=b[k],
                        increase_ns=int(b[k])-int(a[k]),lost_feasibility=ok(a) and not ok(b)))
    write(root/'tables/reversals.csv',output)
    for w in ('development','transfer'):
        for k in limits:
            part = [r for r in output if r['window']==w and r['metric']==k]
            print(w,k,len(part),sum(r['lost_feasibility'] for r in part),
                  max(part,key=lambda r:r['increase_ns'],default=None))


if __name__=='__main__':
    root = Path(sys.argv[1])
    mechanisms(root)
    reversals(root)
