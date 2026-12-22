"""Native stream paired experiments. Run from a prepared Linux snapshot."""
import hashlib
import json
import os
import resource
import shutil
import subprocess
import time
from pathlib import Path
from analyze import direction, write

OUT=Path('pairs_raw')
ORDERS=['AA','AB','BA','BA','AB','AA','AA','AA']
CHECK='n done generated admissions hit preempt computed virtual_ns p90_ttft p90_e2e steps initial_hits redo_tokens'.split()


def invoke(case, variant, dump=False):
    name, trace, pages, chunk, epoch, profile=case
    binary, mode, *flags=variant.split()
    cmd=['bin/'+binary, trace+'.kvt','stream',str(pages),'1',mode,'64','2048','1','0','0']
    if profile:
        cmd += [str(2**63-1)]*2+['profile.bin']
    if mode not in ('auto','1'):
        cmd += ['--reg=depth','--join=protect','--width=16384','--guard=gap']
    if epoch:
        cmd.append(f'--epoch=16,{epoch},256')
    cmd.extend(flags)
    prefix=str(OUT/(name+'-'+variant.replace(' ','_'))) if dump else '-'
    start=time.perf_counter()
    u0=resource.getrusage(resource.RUSAGE_CHILDREN)
    p=subprocess.run(cmd,input=f'{pages} 64 {chunk} {prefix}\n',capture_output=True,text=True)
    elapsed=time.perf_counter()-start
    u=resource.getrusage(resource.RUSAGE_CHILDREN)
    if p.returncode:
        raise RuntimeError((cmd,p.stderr))
    m=json.loads(p.stdout)
    path=Path(f'{prefix}.{pages}.{58 if mode=="auto" else mode}.csv')
    digest=hashlib.sha256(path.read_bytes()).hexdigest() if dump else ''
    return dict(case=name,variant=variant,cmd=cmd,chunk_requested=chunk,elapsed=elapsed,
                cpu=(u.ru_utime+u.ru_stime)-(u0.ru_utime+u0.ru_stime),sha=digest,**m)


def main():
    OUT.mkdir()
    cases=[
        ('fine','fine',2017,64,0,False),
        ('held','held',2335,64,0,False),
        ('profile','fine',2017,64,0,True),
        ('ouro','ouro',2048,64,512,False),
        ('chutes512','chutes',32768,64,512,False),
        ('chutes528','chutes',32768,64,528,False),
        ('qwen512','qwen',32768,64,512,False),
        ('qwen_static','development',4896,0,0,False)]
    plain='servefold '
    plans=[
        ('static', [('layout','1','71 --step'), ('array_pure','71 --step','71'),
                    ('span_pure','79 --step','79'),('array_mixed','71','82'),('span_mixed','79','81'),
                    ('compact_vs_span','82','81'),('simple_scan','85','82'),('C_to_F','71 --step','82')]),
        ('table',[('table_scan','71','85'),('table_span','79','81')]),
        ('dynamic',[('pause','offsets 73','73'),('compact_vs_auto','71','73')]),
        ('ouro',[('dynamic_tail','85','86'),('span_layout','71 --step','73 --step')]),
        ('shared',[('compact_vs_auto','71','auto'),('C_to_F','71 --step','auto')])]
    freeze=dict(orders=ORDERS,plans=plans,cases=cases,affinity=sorted(os.sched_getaffinity(0)),
                script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    (OUT/'plan.json').write_text(json.dumps(freeze,indent=2))
    summary=[]
    with (OUT/'observations.jsonl').open('w',buffering=1) as log:
        def emit(r):
            log.write(json.dumps(r)+'\n')
        for case in cases:
            name=case[0]
            checks={}
            def check(v):
                if v not in checks:
                    r=invoke(case,v,True)
                    emit(r)
                    if checks:
                        assert r['sha']==checks[plain+'1']['sha'],(name,v,r['sha'])
                    checks[v]=r
                return checks[v]
            truth=check(plain+'1')
            types=({'fine':['static'],'held':['static'],'profile':['table'],
                   'qwen_static':['shared'],'ouro':['dynamic','ouro']}.get(name,['dynamic']))
            if 'dynamic' in types:
                for binary in ('diagnostic','offsets-diagnostic'):
                    r=check(binary+' 73')
                    print(name,binary,'pause,partial,transitions',r['paused'],r['partial'],
                          r['offset_enter'],r['offset_resume'],flush=True)
            for group,variants in plans:
                if group not in types:
                    continue
                for label,a,b in variants:
                    convert=lambda x: x if x.startswith('offsets') else plain+x
                    opts={'A':convert(a),'B':convert(b)}
                    for v in opts.values():
                        check(v)
                    samples=[]
                    for i,pair in enumerate(ORDERS):
                        side=[]
                        for j,letter in enumerate(pair):
                            r=invoke(case,opts[letter])
                            emit(dict(r,label=label,pair=i,order=j,side=letter))
                            assert all(r[k]==truth[k] for k in CHECK),(name,label,i,j)
                            side.append(r)
                        samples.append(side)
                    for key in ['elapsed','cpu','run_s','kernel_cpu_s']:
                        def sample(i):
                            x,y=samples[i]
                            if i in (2,3):
                                x,y=y,x
                            return x[key]*1000,y[key]*1000
                        d=direction([sample(i) for i in (1,2,3,4)], [sample(i) for i in (0,5,6,7)])
                        summary.append(dict(case=name,label=label,mode_a=a,mode_b=b,metric=key,**d))
                    print(name,label,summary[-4]['ratio'],summary[-4]['stable'],flush=True)
                    write(OUT/'summary_ms.csv',summary)


if __name__=='__main__':
    main()
