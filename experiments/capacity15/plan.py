"""Reproduce the V15 single-pool capacity study from the pinned Qwen B JSONL."""
import csv, json, resource, subprocess, sys, time
from array import array
from pathlib import Path
from itertools import islice
from decimal import Decimal
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'experiments/workload'))
import prepare

def cpu():
    child=resource.getrusage(resource.RUSAGE_CHILDREN)
    return time.process_time()+child.ru_utime+child.ru_stime

def build(name,offset,source,out,record):
    t=time.perf_counter()
    tree=prepare.Edge(None,b'')
    rows=[]
    with source.open('rb') as f:
        for line in islice(f,offset,offset+10000):
            r=json.loads(line)
            p=r['input_length']
            keys=r['hash_ids'][:p//16]
            assert len(keys)==p//16
            rows.append((round(r['timestamp']*1e9),p,r['output_length'],tree.insert(array('I',keys).tobytes())))
    assert len(rows)==10000
    facts=prepare.pack(out,name,{'qwen':tree},rows)
    record('pack-'+name,**facts,offset=offset,wall=time.perf_counter()-t)
    return out/facts['file']

def record(key,**d):
    print(json.dumps(dict(key=key,**d)),file=log,flush=True)
    print(key,d.get('wall'),flush=True)

def call(key,*args):
    t=time.perf_counter()
    c=cpu()
    cmd=list(map(str,[root/'servefold',*args]))
    result=json.loads(subprocess.check_output(cmd))
    record(key,cmd=cmd,wall=time.perf_counter()-t,cpu=cpu()-c,result=result)
    return result

def compare(name,arm,source):
    dest=out/(name+'-'+arm)
    cmd=['search',source,'--out',dest,'--grid',out/'grid.json','--engine','exact' if arm=='cert' else arm]
    if arm=='cert':cmd+=['--shared-width']
    call(dest.name,*cmd)
    data=dest/'surface.csv'
    result=call(dest.name+'-pick','pick',data,*limits)
    with data.open() as f:
        rows=sorted(csv.DictReader(f),key=lambda r:int(r['ordinal']))
    assert len(rows)==1024 and all(r['status'] in ('complete','reused') for r in rows)
    fields='n done hit initial_hits preempt admissions computed generated redo_tokens reprocessed steps p90_ttft_ns p90_e2e_ns finish_ns drain_ns'.split()
    return result,[tuple(r[k] for k in fields) for r in rows]

def select(name,source,order):
    ref=None
    for arm in order:
        actual=compare(name,arm,source)
        if ref:
            assert ref[1]==actual[1]
            for k in ('decision','feasible_seen'):assert ref[0][k]==actual[0][k]
            assert ref[0]['best']['ordinal']==actual[0]['best']['ordinal']
        ref=actual
    decision=call(name+'-ask','ask',source,'--engine','exact','--out',out/(name+'-query'),
                  '--grid',out/'grid.json','--shared-width',*limits)
    best=ref[0]['best']
    assert decision['best']['ordinal']==best['ordinal']
    return best

def validate(key,source,cell):
    flags=[s for k in ('pages','batch','budget','chunk') for s in ('--'+k,cell[k])]
    return call(key,'run',source,'--out',out/key,'--requests','--engine','exact',*flags)['result']

if __name__=='__main__':
    source,out=map(lambda x:Path(x).resolve(),sys.argv[1:])
    out.mkdir()
    t=time.perf_counter()
    c=cpu()
    log=(out/'events.jsonl').open('w')
    assert prepare.digest(source)=='68e3f98e2d601d60d0abf4b89bc8a3654372abab7b1cde6373a13d0054379d59'
    grid=dict(master_axes=dict(pages=[4352+544*i for i in range(16)],batch=[16,32,64,128],
                              budget=[512,1024,2048,4096],chunk=[0,64,128,256],policy=['fcfs']))
    (out/'grid.json').write_text(json.dumps(grid,indent=2))
    dev=build('dev',40000,source,out,record)
    standard=dict(pages=8704,batch=32,budget=2048,chunk=0)
    base=validate('standard',dev,standard)
    x,y=[(base[key]*105+99)//100 for key in ('p90_ttft_ns','drain_ns')]
    limits=['--ttft-ms',Decimal(x)/10**6,'--drain-s',Decimal(y)/10**9]
    record('freeze',ttft=x,drain=y)
    best=select('dev',dev,['reference','exact','cert'])
    record('chosen',cell=best)
    nxt=build('next',50000,source,out,record)
    for key,cell in [('chosen',best),('margin',dict(best,pages=best['pages']+544)),('standard',standard)]:
        validate('verify-'+key,nxt,cell)
    other=select('next',nxt,['cert','exact','reference'])
    record('end',oracle=other,wall=time.perf_counter()-t,cpu=cpu()-c)
