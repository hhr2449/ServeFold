"""One cold process per implementation, common AgentX input and identical delivered answer."""
from time import perf_counter_ns as clock
START=clock()
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys

HERE=Path(__file__).resolve()
T0='0c57331aba374ea06fd36c59af723ab92ad6ddc8e7d0ebccbb517665adaa0711'
T22='70f89a2fc9993979121f340522784f735d58f9211fed050a6d5fac9f1b952604'
CONTRACT=dict(p=[[32768,1,8000000,0,4096,4096]], d=[[32768,1,8000000,0]],
              wire=dict(page_bytes=16384,ns_per_page=16384),
              schema='ServeFold.live24/1', route='least', prefill_cache=True,first_token='D',
              slo=dict(ttft_ns=128000000,e2e_ns=8192000000))
FIELDS=['arrival','p','admit','p_reuse','p_work','reserve','d','ready','decode',
        'source_released','first','finish']


def save(path, obj):
    path.write_text(json.dumps(obj,sort_keys=True,separators=(',',':'))+'\n')


def sf_rows(root):
    def index(name):
        with (root/(name+'.csv')).open(newline='') as f:
            return {int(r['id']):r for r in csv.DictReader(f)}
    physical=index('requests')
    source=index('source')
    rows={}
    with (root/'prefill.csv').open(newline='') as f:
        for r in csv.DictReader(f):
            j=int(r['dispatch_id'])
            x=physical[j]
            assert r['attempt']=='0' and r['id'] not in rows
            rows[r['id']]=dict(arrival=int(x['arrival_ns']),p=int(x['p']),admit=int(x['admit_ns']),
                               p_reuse=16*int(r['reused_pages']),p_work=int(r['computed_tokens']),
                               reserve=int(x['reserve_ns']),d=int(x['d']),ready=int(x['ready_ns']),
                               decode=int(x['decode_ns']),source_released=int(source[j]['unlock_ns']),
                               first=int(x['first_ns']),finish=int(x['finish_ns']),output=int(x['output']))
    return rows


def worker(arm, root, lib, implementation):
    work=root/arm
    work.mkdir()
    sys.path[:0]=[str((lib if arm=='sf' else HERE.parents[2])/'python'),str(HERE.parent)]
    sys.path.extend(p for p in os.environ.get('PYTHONPATH','').split(os.pathsep) if p)
    parse_start=clock()
    cfg=json.loads((root/'case.json').read_bytes())
    trace=root/'tree.jsonl'
    tree=json.loads(trace.read_bytes())
    users=[]
    for i,r in enumerate(tree['requests']):
        if 'requests' in r:
            users.extend(dict(id=f'outer:{i}:inner:{j}',p=q['in'],d=q['out'])
                         for j,q in enumerate(r['requests']))
        else:
            users.append(dict(id=f'outer:{i}',p=r['in'],d=r['out']))
    assert (len(users)==31 and cfg==CONTRACT) or (len(users)==39 and cfg==dict(CONTRACT,d_reservation='slots'))
    loaded=clock()
    import agent_pd
    if arm=='sf':
        import servefold
    else:
        from aisim import _runtime
        from pdcompare24 import aisim
    imported=clock()
    if arm=='sf':
        job=agent_pd.live(tree,1,1,True)
        assert all(job[k]==cfg[k] for k in ('p','d','wire','route','slo'))
        job.update(cfg)
    else:
        job=agent_pd.replay(cfg,trace,True,True)
    config=work/'config.json'
    payload=json.dumps(job)
    config.write_text(payload)
    prepared=clock()
    if arm=='sf':
        raw=work/'native'
        result=servefold.live24(config,raw,implementation=implementation)
        assert result['completed']==len(users)
    else:
        raw=work/'native.json'
        raw.write_text(_runtime.run_replay_json(payload))
    returned=clock()
    if arm=='sf':
        observed=sf_rows(raw)
    else:
        observed=aisim(raw,users)
    assert len(observed)==len(users)
    rows=[]
    for u in users:
        x=observed[u['id']]
        assert x['p_reuse']+x['p_work']==u['p']
        if arm=='sf':
            assert x['output']==u['d']
        passed=all(x[key]-x['arrival'] <= cfg['slo'][limit]
                   for key,limit in [('first','ttft_ns'),('finish','e2e_ns')])
        rows.append(dict(id=u['id'],prompt=u['p'],output=u['d'],passed=passed,**{k:x[k] for k in FIELDS}))
    save(work/'answer.json',dict(status='complete',completed=len(rows),requests=rows,
                                 drain_ns=max(r['finish'] for r in rows),passed=sum(r['passed'] for r in rows)))
    end=clock()
    print(json.dumps(dict(entry_ns=START,imports_ns=parse_start-START,read_ns=loaded-parse_start,
                          backend_import_ns=imported-loaded,translate_ns=prepared-imported,
                          call_and_save_ns=returned-prepared,export_ns=end-returned,answer_ns=end)))


def benchmark(raw, lib, root, fast_reference):
    tree=raw.read_bytes()
    sha=hashlib.sha256(tree).hexdigest()
    if sha not in (T0,T22) or len(os.sched_getaffinity(0))!=1 or not __debug__:
        raise ValueError('requires the qualified tree, one CPU and assertions enabled')
    root.mkdir()
    (root/'tree.jsonl').write_bytes(tree)
    save(root/'case.json',CONTRACT if sha==T0 else dict(CONTRACT,d_reservation='slots'))
    order=['sf','aisim'] if int(sha[-1],16)&1 else ['aisim','sf']
    implementation='fast' if fast_reference or sha==T22 else 'plain'
    if fast_reference:
        assert sha==T0
        for name in ['tree.jsonl','case.json']:
            assert (fast_reference/name).read_bytes()==(root/name).read_bytes()
        order=['sf']
    result=dict(order=order,input_sha256=sha,python=sys.version,cpu=list(os.sched_getaffinity(0)),
                nice=os.nice(0),arms={})
    for arm in order:
        args=[sys.executable,'-I','-B',str(HERE),'worker',arm,str(root),str(lib),implementation]
        before=resource.getrusage(resource.RUSAGE_CHILDREN)
        start=clock()
        proc=subprocess.run(args,capture_output=True,cwd=root)
        stop=clock()
        after=resource.getrusage(resource.RUSAGE_CHILDREN)
        (root/(arm+'.log')).write_bytes(proc.stderr)
        if proc.returncode:
            sys.stderr.buffer.write(proc.stderr)
            proc.check_returncode()
        d=json.loads(proc.stdout)
        folder=root/arm
        files=[p for p in folder.rglob('*') if p.is_file() and p not in (folder/'answer.json',folder/'config.json')]
        d.update(process_start_ns=d.pop('entry_ns')-start,exit_ns=stop-d.pop('answer_ns'),
                 wall_ns=stop-start,cpu_ns=round(1e9*(after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime)),
                 involuntary=after.ru_nivcsw-before.ru_nivcsw, config_bytes=(folder/'config.json').stat().st_size,
                 native_files=len(files),native_bytes=sum(p.stat().st_size for p in files),
                 answer_sha256=hashlib.sha256((folder/'answer.json').read_bytes()).hexdigest(),
                 answer_bytes=(folder/'answer.json').stat().st_size)
        result['arms'][arm]=d
        print(arm,d,flush=True)
        save(root/'timing.json',result)
    result['implementation']=implementation
    result['equal']=(root/'sf/answer.json').read_bytes()==((fast_reference or root)/'aisim/answer.json').read_bytes()
    if fast_reference:
        def tables(base):
            return {f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in (base/'sf/native').glob('*.csv')}
        old, new=tables(fast_reference),tables(root)
        assert old and old==new
        result['same_csv']=new
    save(root/'timing.json',result)
    if not result['equal']:
        raise ValueError('different delivered answers')


if __name__=='__main__':
    if sys.argv[1:2]==['worker']:
        worker(sys.argv[2],Path(sys.argv[3]),Path(sys.argv[4]),sys.argv[5])
    else:
        p=argparse.ArgumentParser(description=__doc__)
        p.add_argument('tree',type=Path)
        p.add_argument('libexec',type=Path)
        p.add_argument('out',type=Path)
        p.add_argument('--fast-reference',type=Path,help='run only full-output fast against the two completed captures')
        a=p.parse_args()
        benchmark(a.tree.resolve(),a.libexec.resolve(),a.out.resolve(),a.fast_reference)
