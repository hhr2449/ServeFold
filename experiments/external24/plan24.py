"""Real per-tree choice: SDK batch versus three independent AgentX Replay jobs."""
from time import perf_counter_ns as clock
START=clock()
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parent))
from windows24 import collect, counters, load_tree, save, sha, CONTRACT, FIELDS
from windows_input import SOURCES

WINDOWS=(0,22,10,25)
MENU={'link':(3072,8192),'balanced':(6144,16384),'chunk':(12288,32768)}


def settings(q, fee):
    return dict(p=[[32768,1,8000000,0,q,q]],wire=dict(page_bytes=16384,ns_per_page=fee))


def score(receipts,people,external):
    results={}
    for name,raw in receipts.items():
        observed=collect(raw,people,external)
        assert len(observed)==len(people)
        rows=[]
        for r in people:
            x=observed[r['id']]
            assert x['p_work']+x['p_reuse']==r['p'] and x['output']==r['d']
            passed=all(x[key]-x['arrival']<=CONTRACT['slo'][limit]
                       for key,limit in [('first','ttft_ns'),('finish','e2e_ns')])
            rows.append(dict(id=r['id'],prompt=r['p'],output=r['d'],passed=passed,**{k:x[k] for k in FIELDS}))
        results[name]=dict(passed=sum(r['passed'] for r in rows),drain_ns=max(r['finish'] for r in rows),rows=rows)
    rank={k:(-v['passed'],v['drain_ns']) for k,v in results.items()}
    return dict(winners=[k for k,v in rank.items() if v==min(rank.values())],cells=results)


def worker(root,lib,arm):
    external=arm=='aisim'
    sys.path.insert(0,str(lib/'python'))
    sys.path.extend(p for p in os.environ.get('PYTHONPATH','').split(os.pathsep) if p)
    work=root/arm
    work.mkdir()
    start=clock()
    import agent_pd
    if external:
        from aisim import _runtime
        invoke=_runtime.run_replay_json
    else:
        import servefold
        invoke=servefold.batch24
    imported=clock()
    data=dict(entry_ns=START,standard_ns=start-START,import_ns=imported-start,windows={})
    for i in WINDOWS:
        tick,sw=counters()
        start=clock()
        out=work/str(i)
        out.mkdir()
        source=root/'inputs'/f'{i}.jsonl'
        tree,people=load_tree(source,i,SOURCES)
        common=json.loads((root/'case.json').read_bytes())
        configs={k:settings(*v) for k,v in common['menu'].items()}
        cfg=common['contract']
        read=clock()
        if external:
            jobs={}
            for name in MENU:
                job=agent_pd.replay(cfg | configs[name],source,True,True)
                payload=json.dumps(job)
                (out/(name+'.config.json')).write_text(payload)
                jobs[name]=payload
        else:
            base=agent_pd.live(tree,1,1,True)
            base.update(cfg,observability='compact',audit=False,d_reservation='pages' if i==0 else 'slots')
            plan=dict(schema='ServeFold.batch24/1',base=base,candidates=[dict(name=k,set=configs[k]) for k in MENU])
        prepared=clock()
        results={}
        if external:
            for name,payload in jobs.items():
                path=out/(name+'.native.json')
                path.write_text(invoke(payload))
                results[name]=path
        else:
            target=out/'native'
            report=invoke(plan,target,implementation='fast')
            if report['status']!='complete':
                raise ValueError('batch failed: '+str(target))
            for name in MENU:
                results[name]=target/'arms'/name
        done=clock()
        answer=score(results,people,external)
        save(out/'answer.json',dict(tree_sha256=SOURCES[i],**answer))
        end=clock()
        used,sw2=counters()
        data['windows'][i]=dict(read_ns=read-start,translate_ns=prepared-read,call_save_ns=done-prepared,
                                export_ns=end-done,wall_ns=end-start,ready_ns=end,cpu_ns=used-tick,involuntary=sw2-sw)
    data['end_ns']=clock()
    print(json.dumps(data))


def compare(root):
    comparison={}
    for i in WINDOWS:
        files=[root/arm/str(i)/'answer.json' for arm in ['sf','aisim']]
        x,y=[json.loads(p.read_bytes()) for p in files]
        summary=dict(equal=files[0].read_bytes()==files[1].read_bytes(),winners=[x['winners'],y['winners']],cells={})
        for name in MENU:
            a,b=x['cells'][name],y['cells'][name]
            changes=[]
            for left,right in zip(a['rows'],b['rows'],strict=True):
                assert left['id']==right['id']
                if left!=right:
                    changes.append(dict(id=left['id'],sf=left,aisim=right))
            summary['cells'][name]=dict(passed=[a['passed'],b['passed']],drain_ns=[a['drain_ns'],b['drain_ns']],
                                        different=len(changes),first=changes[:1])
        comparison[i]=summary
        print(i,summary['winners'],[(r['different'],r['passed']) for r in summary['cells'].values()])
    save(root/'audit.json',comparison)


def launch(source,lib,root):
    if len(os.sched_getaffinity(0))!=1 or not __debug__:
        raise ValueError('pin one CPU and retain assertions')
    root.mkdir()
    (root/'inputs').mkdir()
    save(root/'case.json',dict(contract=CONTRACT,menu=MENU))
    for i in WINDOWS:
        raw=(source/f'{i}.jsonl').read_bytes()
        assert sha(raw)==SOURCES[i]
        (root/'inputs'/f'{i}.jsonl').write_bytes(raw)
    ledger=dict(python=sys.version,cpu=list(os.sched_getaffinity(0)),nice=os.nice(0),driver=sha(HERE.read_bytes()),
                order=['sf','aisim'],windows=WINDOWS,candidates=list(MENU),arms={})
    for arm in ledger['order']:
        cmd=[sys.executable,'-I','-B',str(HERE),'worker',str(root),str(lib),arm]
        cpu,sw=counters()
        start=clock()
        proc=subprocess.run(cmd,cwd=root,capture_output=True)
        end=clock()
        cpu2,sw2=counters()
        (root/(arm+'.log')).write_bytes(proc.stderr)
        if proc.returncode:
            sys.stderr.buffer.write(proc.stderr)
            proc.check_returncode()
        info=json.loads(proc.stdout)
        info.update(wall_ns=end-start,cpu_ns=cpu2-cpu,involuntary=sw2-sw,
                    startup_ns=info.pop('entry_ns')-start,exit_ns=end-info.pop('end_ns'))
        for w in info['windows'].values():
            w['ready_ns']-=start
        ledger['arms'][arm]=info
        save(root/'timing.json',ledger)
        print(arm,end-start,cpu2-cpu,sw2-sw,flush=True)
    compare(root)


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
