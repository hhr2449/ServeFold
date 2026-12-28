"""Validate the exact risk boundary, including dispatch at an exact round end."""
from pathlib import Path
import runpy
import sys
import csv
import json
import servefold as sf

HERE=Path(__file__).resolve().parent
g=runpy.run_path(str(HERE/'pair_guard.py'))
resources=runpy.run_path(str(HERE/'policy.py'))['resources']
metrics=runpy.run_path(str(HERE/'twins.py'))['metrics']

def check(u,v,t):
    m,lower,wait=g['contexts'](129,145,t,8,1024,128,32768)
    assert u>=lower
    x=g['close_pair'](129,145,8,m,wait,u,v)
    return [[x['a'],x['b']],[x['separate_a'],x['separate_b']]]

def main(earlier,out):
    out.mkdir(exist_ok=True)
    old=json.loads((earlier/'result.json').read_bytes())
    for key,u,v in (('short',2,100),('long',990,100),('adjacent',990,99)):
        assert check(u,v,11_000_000)==[old[key][arm]['latencies'] for arm in ('kv','alternate')]
    bounds=[g['recommend'](129,145,11_000_000,8,1024,b,closed=True) for b in (99,100,128,1024)]
    assert [x['action'] for x in bounds]==[None,1,1,None]
    assert g['recommend'](129,145,11_000_000,8,1024,128)['reason']=='open_workload'
    t=15_208_515
    pick=g['recommend'](129,145,t,8,1024,128,closed=True)
    assert pick['incumbent_min_output']==3
    u,v=pick['witnesses'][0]['a_output'],128
    src=out/'trace.csv'
    with src.open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(['arrival_ns','input_length','output_length','prefix'])
        w.writerow([0,129,u,'1 2 3 4 5 6 7 8'])
        w.writerow([t,145,v,'1 2 3 4 5 6 7 8 9'])
    actual=[]
    for j in range(2):
        dest=out/str(j)
        if not dest.exists():
            sf.online(dict(resources(2),route='kv'),trace=src,out=dest,
                      override=dict(id=1,instance=1) if j else None,views=True)
        snap=json.loads((dest/'views.jsonl').read_text().splitlines()[1])
        assert snap[6]==[[1,8],[0,0]]
        actual.append(metrics(dest))
    assert check(u,v,t)==[x['latencies'] for x in actual]
    obj=dict(old_matched=6,ceilings=[99,100,128,1024],verdict=bounds,equality=pick,observed=actual)
    (out/'result.json').write_text(json.dumps(obj,indent=2)+'\n')
    print([x['reason'] for x in bounds],actual)

if __name__=='__main__':
    main(*map(Path,sys.argv[1:]))
