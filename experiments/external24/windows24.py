"""Compare four distinct AgentX trees in long-lived, independently started SDK processes."""
from time import perf_counter_ns as clock
START=clock()
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parent))
from bench24 import T0, T22, CONTRACT, FIELDS, sf_rows, save

TREES={0:T0, 22:T22,
       7:'4bec62f7f8d52f407c8ce0d47f3a153208d0a1ec15e13e8d8e2d728e98980b35',
       27:'888ea69c3c576e8a84dbfc580e62f84e5840a8382a1391f408c8ad5f36e6c961'}
ARMS=('aisim-min','sf-min','sf-full','aisim-full')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load_tree(path, i, sources=TREES):
    raw=path.read_bytes()
    if sha(raw)!=sources[i]:
        raise ValueError(f'not the qualified tree {i}')
    tree=json.loads(raw)
    people=[]
    for j,r in enumerate(tree['requests']):
        if 'requests' in r:
            people.extend(dict(id=f'outer:{j}:inner:{k}',p=q['in'],d=q['out'])
                          for k,q in enumerate(r['requests']))
        else:
            people.append(dict(id=f'outer:{j}',p=r['in'],d=r['out']))
    return tree,people


def collect(raw, users, external):
    if not external:
        return sf_rows(raw)
    result=json.loads(raw.read_bytes())
    rows={}
    if len(users)!=result['completed_requests']:
        raise ValueError('incomplete native result')
    for r in result['per_request']:
        name=r['agentic']['request_id'].split(':request:')[-1]
        if name in rows or r['terminal_status']!='completed' or r['readmission_count']:
            raise ValueError('unsupported receipt '+name)
        hit=sum(h['reused_input_tokens'] for h in r['admission_history'] if h['pool']=='prefill')
        def ns(key):
            return round(r[key]*1000000)
        rows[name]=dict(arrival=ns('arrival_time_ms'),admit=ns('prefill_admit_ms'),p=r['prefill_worker_idx'],
                        p_reuse=hit,p_work=r['input_length']-hit, d=r['decode_worker_idx'],
                        reserve=ns('destination_reserved_ms'),ready=ns('destination_activated_ms'),
                        decode=ns('decode_admit_ms'),source_released=ns('source_released_ms'),
                        first=ns('first_token_ms'),finish=ns('terminal_time_ms'),output=r['output_length'])
    return rows


def counters():
    cpu=switches=0
    for who in (resource.RUSAGE_SELF,resource.RUSAGE_CHILDREN):
        r=resource.getrusage(who)
        cpu+=round((r.ru_utime+r.ru_stime)*1e9)
        switches+=r.ru_nivcsw
    return cpu,switches


def worker(root, lib, arm):
    external=arm.startswith('aisim')
    full=arm.endswith('full')
    sys.path.insert(0,str(lib/'python'))
    sys.path.extend(p for p in os.environ.get('PYTHONPATH','').split(os.pathsep) if p)
    folder=root/arm
    folder.mkdir()
    before=clock()
    import agent_pd
    if external:
        import aisim as sdk
    else:
        import servefold as sdk
    imported=clock()
    if external:
        from aisim import _runtime
        execute=_runtime.run_replay_json
    else:
        execute=sdk.live24
    resolved=clock()
    result=dict(entry_ns=START,standard_ns=before-START,import_ns=imported-before,
                resolve_ns=resolved-imported,windows={})
    for i,digest in TREES.items():
        tick,sw=counters()
        start=clock()
        task=folder/str(i)
        task.mkdir()
        trace=root/'inputs'/f'{i}.jsonl'
        cfg=json.loads((root/'inputs'/f'{i}.json').read_bytes())
        tree,users=load_tree(trace,i)
        read=clock()
        if external:
            job=agent_pd.replay(cfg,trace,True,True)
            if full:
                job.update(capture_telemetry=True,telemetry_sample_interval_ms=1000)
        else:
            job=agent_pd.live(tree,1,1,True)
            assert all(job[k]==cfg[k] for k in ('p','d','wire','route','slo'))
            job.update(cfg,observability='full' if full else 'compact',audit=full)
        payload=json.dumps(job)
        config=task/'config.json'
        config.write_text(payload)
        compiled=clock()
        if external:
            raw=task/'native.json'
            raw.write_text(execute(payload))
        else:
            raw=task/'native'
            report=execute(config,raw,implementation='fast')
            assert report['completed']==len(users)
        returned=clock()
        observed=collect(raw,users,external)
        assert len(observed)==len(users)
        rows=[]
        for u in users:
            x=observed[u['id']]
            assert x['p_reuse']+x['p_work']==u['p'] and x['output']==u['d']
            passed=all(x[k]-x['arrival']<=cfg['slo'][limit]
                       for k,limit in [('first','ttft_ns'),('finish','e2e_ns')])
            rows.append(dict(id=u['id'],prompt=u['p'],output=u['d'],passed=passed,**{k:x[k] for k in FIELDS}))
        save(task/'answer.json',dict(tree_sha256=digest,completed=len(rows),requests=rows,
                                     drain_ns=max(r['finish'] for r in rows),passed=sum(r['passed'] for r in rows)))
        finished=clock()
        used,total=counters()
        result['windows'][i]=dict(read_ns=read-start,translate_ns=compiled-read,call_save_ns=returned-compiled,
                                  export_ns=finished-returned,wall_ns=finished-start,ready_ns=finished,
                                  cpu_ns=used-tick,involuntary=total-sw)
    result['end_ns']=clock()
    print(json.dumps(result))

def audit(root):
    summary={}
    for i in TREES:
        answers={}
        details={}
        for arm in ARMS:
            task=root/arm/str(i)
            raw=task/'native' if arm.startswith('sf') else task/'native.json'
            files=[p for p in raw.rglob('*') if p.is_file()] if raw.is_dir() else [raw]
            answer=(task/'answer.json').read_bytes()
            answers[arm]=json.loads(answer)
            details[arm]=dict(sha256=sha(answer),answer_bytes=len(answer),
                              config_bytes=(task/'config.json').stat().st_size,
                              native_bytes=sum(f.stat().st_size for f in files),native_files=len(files))
            if arm=='aisim-full':
                assert 'telemetry' in json.loads(raw.read_bytes())
        for engine in ('sf','aisim'):
            if answers[engine+'-min']!=answers[engine+'-full']:
                raise ValueError(f'observation changed result {engine} {i}')
        ref=answers['aisim-min']
        local=answers['sf-min']
        difference=[]
        for x,y in zip(ref['requests'],local['requests'],strict=True):
            assert x['id']==y['id']
            if x!=y:
                difference.append(dict(id=x['id'],external=x,local=y))
        summary[i]=dict(equivalent=ref==local,changed=len(difference),first=difference[:1],
                        requests=ref['completed'],details=details)
    save(root/'audit.json',summary)
    print('paired',[(i,s['requests'],s['changed']) for i,s in summary.items()])


def launch(trees,lib,root):
    if len(os.sched_getaffinity(0))!=1 or not __debug__:
        raise ValueError('pin one CPU and retain assertions')
    root.mkdir()
    inputs=root/'inputs'
    inputs.mkdir()
    for i,digest in TREES.items():
        trace=(trees/f'{i}.jsonl').read_bytes()
        assert sha(trace)==digest
        (inputs/f'{i}.jsonl').write_bytes(trace)
        save(inputs/f'{i}.json',dict(CONTRACT,d_reservation='slots' if i==22 else 'pages'))
    ledger=dict(order=ARMS,trees=list(TREES),cpu=list(os.sched_getaffinity(0)),nice=os.nice(0),
                python=sys.version,driver=sha(HERE.read_bytes()),arms={})
    for arm in ARMS:
        cmd=[sys.executable,'-I','-B',str(HERE),'worker',str(root),str(lib),arm]
        t0,sw0=counters()
        start=clock()
        proc=subprocess.run(cmd,cwd=root,capture_output=True)
        end=clock()
        t1,sw1=counters()
        (root/(arm+'.log')).write_bytes(proc.stderr)
        if proc.returncode:
            sys.stderr.buffer.write(proc.stderr)
            proc.check_returncode()
        info=json.loads(proc.stdout)
        info.update(wall_ns=end-start,cpu_ns=t1-t0,involuntary=sw1-sw0,
                    startup_ns=info.pop('entry_ns')-start,exit_ns=end-info.pop('end_ns'))
        for window in info['windows'].values():
            window['ready_ns']-=start
        ledger['arms'][arm]=info
        save(root/'timing.json',ledger)
        print(arm,'wall',end-start,'cpu',t1-t0,'switches',sw1-sw0,flush=True)
    audit(root)


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:
        worker(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:
        p=argparse.ArgumentParser(description=__doc__)
        p.add_argument('trees',type=Path)
        p.add_argument('libexec',type=Path)
        p.add_argument('out',type=Path)
        args=p.parse_args()
        launch(args.trees.resolve(),args.libexec.resolve(),args.out.resolve())
