"""Matched fixed-clock capacity tasks for AISim Rust Replay and ServeFold."""
import csv
import json
from pathlib import Path
import sys
from time import perf_counter_ns

from aisim_replay import config, convert
from measure import digest, freeze, launch, pairs, save, stats
from native_tools import fixed, MAX, SF
from workflow import p90

CAPS = (16384,32768)
BATCHES = (8,16)
LIMITS = (500_000_000,2_000_000_000)
FILES = ['code/aisim_task.py','code/aisim_replay.py','code/workflow.py','code/measure.py','code/native_tools.py',
         'ai/aisim/_runtime.abi3.so',SF,'fixed.bin']
PARAMS = dict(caps=CAPS,batches=BATCHES,budget=2048,apc=False,block=16,limits_ttft_drain_ns=LIMITS,
              policy='sync FCFS',fixed_ms=[5,5],tie_order='pages,batch',
              output='id,send,admit,first,finish,hit,preempt')


def ns(ms):
    return round(ms*1_000_000)


def native(result, expected):
    visits = json.loads(result)['telemetry']['requests']
    rows = []
    for r in visits:
        rid = int(r['session_id'].split('_')[1])-1
        assert r['terminal_status']=='completed'
        assert (ns(r['arrival_time_ms']),r['input_length'],r['output_length'])==expected[rid]
        hits = sum(x['reused_input_tokens'] for x in r['admission_history'])
        rows.append((rid,ns(r['arrival_time_ms']),ns(r['first_admit_ms']),ns(r['first_token_ms']),
                     ns(r['terminal_time_ms']),hits,r['readmission_count']))
    return sorted(rows)


def product(path, expected):
    with path.open() as f:
        rd=csv.reader(f)
        assert next(rd)==(PARAMS['output']+',computed').split(',')
        return [tuple(map(int,r[:-1])) for r in rd]


def task(method, src, dest, retain=False):
    expected = [tuple(map(int,r.split()[1:4])) for r in src.read_text().splitlines()]
    assert len(expected)==512 and max((p+d+15)//16 for _,p,d in expected)*max(BATCHES)<=min(CAPS)
    if method=='A':
        from aisim import _runtime
        data=dest/'requests.jsonl'
        convert(src,data)
    else:
        data=dest/'requests.kvt'
        launch(dest,[SF,'--pack',src,data,0],'pack')
    observations = []
    for batch in BATCHES:
        if method=='B':
            prefix=dest/f'raw-{batch}'
            launch(dest,[SF,data,prefix,','.join(map(str,CAPS)),1,0,batch,2048,0,0,0,MAX,MAX,'fixed.bin'],f'sf-{batch}')
            info = [json.loads(line) for line in (dest/f'sf-{batch}.stdout').read_text().splitlines()]
            assert all(x['done']==len(expected) and x['generated']==sum(d for _,p,d in expected) for x in info)
        for cap in CAPS:
            stamp=f'{cap}-{batch}'
            if method=='A':
                spec=config(str(data),cap,batch,2048,False)
                spec['telemetry_sample_interval_ms']=1_000_000_000
                raw=_runtime.run_replay_json(json.dumps(spec))
                if retain:
                    (dest/(stamp+'.raw.json')).write_text(raw)
                    save(dest/(stamp+'.spec.json'),spec)
                rows=native(raw,expected)
            else:
                rows=product(dest/f'raw-{batch}.{cap}.0.csv',expected)
            assert [r[0] for r in rows]==list(range(len(expected)))
            assert all(send<=admit<=first<=end and hit==pre==0 for _,send,admit,first,end,hit,pre in rows)
            with (dest/(stamp+'.csv')).open('w') as out:
                wr=csv.writer(out,lineterminator='\n')
                wr.writerow(PARAMS['output'].split(','))
                wr.writerows(rows)
            ttft = p90([r[3]-r[1] for r in rows])
            drain = max(r[4] for r in rows)-rows[-1][1]
            observations.append(dict(batch=batch,pages=cap,p90_ttft_ns=ttft,drain_ns=drain,
                                     feasible=ttft<=LIMITS[0] and drain<=LIMITS[1]))
    winner=min([(r['pages'],r['batch']) for r in observations if r['feasible']],default=None)
    save(dest/'decision.json',dict(cells=observations,best=winner))
    print(json.dumps(dict(winner=winner)))


def signatures(dest):
    files = ['decision.json']+[f'{p}-{b}.csv' for p in CAPS for b in BATCHES]
    return {name:digest(dest/name) for name in files}


def study(src,out):
    fixed(Path('fixed.bin'))
    files = [*FILES,src]
    control=out/'control'
    freeze(control,files,PARAMS)
    cmds={m:['python3','-B','code/aisim_task.py','run',m,src,'{dest}'] for m in ['A','B']}
    for method in ('A','B'):
        dest=control/method
        dest.mkdir()
        launch(dest,[*cmds[method][:-1],dest,'retain'])
    reference=signatures(control/'A')
    exact=reference==signatures(control/'B')
    save(control/'comparison.json',dict(exact=exact,reference=reference))
    if exact:
        timing=out/'pairs'
        raw=pairs(timing,cmds,files,PARAMS)
        assert all(signatures(timing/row['dest'])==reference for row in raw)
        save(timing/'stats.json',[stats(raw,key) for key in ('wall_ns','cpu_ns')])
    print(src,exact,flush=True)


if __name__=='__main__':
    if sys.argv[1]=='run':
        task(sys.argv[2],Path(sys.argv[3]),Path(sys.argv[4]),len(sys.argv)==6)
    else:
        study(sys.argv[1],Path(sys.argv[2]))
