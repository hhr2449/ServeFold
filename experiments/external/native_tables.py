"""Recompute common metrics from raw per-request outputs. No cross-model timing ratios."""
from pathlib import Path
import csv
import json
import sys


def read(path):
    return json.loads(path.read_bytes())


def export(path, rows):
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0],lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def p90(values):
    return sorted(values)[(9*len(values)-1)//10]


def ref(dest):
    with next(dest.glob('result.*.csv')).open() as f:
        return [{k:int(v) for k,v in row.items()} for row in csv.DictReader(f)]


def ai(dest):
    rows=[]
    for row in read(dest/'result.json')['telemetry']['requests']:
        assert row['terminal_status']=='completed' and row['output_length']==row['requested_output_length']
        def ms(key):
            return round(row[key]*1e6)
        rows.append(dict(id=int(row['session_id'].split('_')[1])-1,send=ms('arrival_time_ms'),
                         admit=ms('first_admit_ms'),first=ms('first_token_ms'),finish=ms('terminal_time_ms'),
                         hit=sum(x['reused_input_tokens'] for x in row['admission_history']),
                         preempt=row['readmission_count']))
    return sorted(rows,key=lambda x:x['id'])


def blis(dest):
    data=read(dest/'process.stdout')
    rows=[]
    for row in data['request_rows']:
        assert row['fate']=='completed'
        t=row['arrival_us']
        rows.append(dict(id=int(row['session_id'][1:]),send=t*1000,first=(t+row['ttft_us'])*1000,
                         finish=(t+row['e2e_us'])*1000,ended=row['ended_us']*1000))
    return sorted(rows,key=lambda x:x['id'])


def summarize(base):
    totals=[]
    errors=[]
    for suite in ('native','diag'):
        for item in sorted((base/suite).iterdir()):
            if not item.is_dir():
                continue
            sf='sf' if suite=='native' else 'differential'
            truth=ref(item/sf)
            tools={'sf':truth,'aisim':ai(item/'aisim')}
            if suite=='native':
                tools['blis']=blis(item/'blis')
            for tag,rows in tools.items():
                root=item/(sf if tag=='sf' else tag)
                timing=read(root/'process.json')
                n=len(truth)
                assert len(rows)==n and all(r['id']==i for i,r in enumerate(rows))
                fields=['send','first','finish'] if tag=='blis' else ['send','admit','first','finish','hit','preempt']
                disagree=0
                first_id=''
                for i,(r,t) in enumerate(zip(rows,truth)):
                    diff=[k for k in fields if r[k]!=t[k]]
                    if diff:
                        disagree+=1
                        if first_id=='':
                            first_id=i
                    for k in diff:
                        errors.append(dict(case=item.name,tool=tag,id=i,field=k,servefold=t[k],actual=r[k],delta=r[k]-t[k]))
                preempt=(read(root/'process.stdout')['metrics']['preemptions']['value']
                         if tag=='blis' else sum(r['preempt'] for r in rows))
                totals.append(dict(case=item.name,tool=tag,n=n,fields=len(fields),rows_different=disagree,
                                   first_diff=first_id,ttft_ns=p90([r['first']-r['send'] for r in rows]),
                                   finish_ns=max(r['finish'] for r in rows),
                                   terminal_ns=max(r.get('ended',r['finish']) for r in rows),preempt=preempt,
                                   hit=sum(r['hit'] for r in rows) if tag!='blis' else '',
                                   wall_ns=timing['wall_ns'],cpu_ns=timing['cpu_ns'],rss_kib=timing['maxrss_kib'],
                                   pack_ns=read(root/'pack.json')['wall_ns'] if tag=='sf' else ''))
    export(base/'native_table.csv',totals)
    export(base/'native_diff.csv',errors)


if __name__=='__main__':
    summarize(Path(sys.argv[1]))
