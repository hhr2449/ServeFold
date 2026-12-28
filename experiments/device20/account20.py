"""Inspect evidence without executing code or extracting files from archives."""
from estimate20 import unpack, store, stamp, digest
import json, sys, tarfile, datetime
from pathlib import Path

def intake(path):
    data=unpack(path)
    with tarfile.open(path) as tar:
        times={Path(m.name).name:tar.extractfile(m).read().decode().strip()
               for m in tar if m.isfile() and m.name.endswith(('.utc','/status'))}
    if times['status']!='0' or 'done' not in data:raise ValueError('missing successful run')
    dt=datetime.datetime.fromisoformat
    span=(dt(times['end.utc'])-dt(times['start.utc'])).total_seconds()
    meta=[v for k,v in data.items() if k=='meta' or k.startswith('meta-')]
    devices={}
    for z in meta:
        if z['usable']!=288 or z['physical']!=289:raise ValueError('logical page accounting')
        p=z['cfg']['tensor_parallel_size']
        ranks=z['ranks'] if p==2 else [z]
        if p==2 and sorted(t['rank'] for t in ranks)!=[0,1]:raise ValueError('bad ranks')
        for r in ranks:
            key=r['alias']
            if key in devices:raise ValueError('duplicate physical device')
            devices[key]=dict(tp=p,pid=r['pid'],init_s=z['init_ns']/1e9,step_ns=0,steps=0,
                              warm_ns=0,max_alloc=0,forward_calls=0)
    cases=[]
    for k,w in sorted(data.items()):
        if 'frames' not in w:continue
        ff=w['frames']
        if any(f['start']>=f['end'] for f in ff) or any(f['end']>g['start'] for f,g in zip(ff,ff[1:])):
            raise ValueError('invalid worker timeline')
        service=sum(f['end']-f['start'] for f in ff)
        for r in w.get('ranks',[w]):
            dev=devices[r['alias']]
            if dev['tp']==2:
                if len(r['host_forward'])!=len(ff):raise ValueError('missing rank participation')
                dev['forward_calls']+=len(r['host_forward'])
            dev['max_alloc']=max(dev['max_alloc'],r.get('peak',r.get('peak_alloc',0)))
            if w['name'].startswith('warm'):dev['warm_ns']+=service
            else:
                dev['step_ns']+=service
                dev['steps']+=len(ff)
        for i,req in w['records'].items():
            if len(req['response'])!=w['rows'][int(i)][2]:raise ValueError('incomplete response')
        cases.append(dict(name=k,steps=len(ff),service_ns=service,n=len(w['records']),
                          end_ns=ff[-1]['end']-w['base'],preempt=sum(len(f['preempt']) for f in ff)))
    for dev in devices.values():
        dev['outside_step_s']=span-dev['init_s']-(dev['step_ns']+dev['warm_ns'])/1e9
    return dict(archive_sha256=digest(path),clock=times,wall_s=span,devices=devices,cases=cases)
if __name__=='__main__':
    result={}
    for name in sys.argv[2:]:
        p=Path(name)
        a=result[p.stem.split('.')[0]]=intake(p)
        print(p,a['wall_s'],[(alias,round(x['init_s'],2),x['steps'],round(x['step_ns']/1e9,3),x['forward_calls'])
                              for alias,x in a['devices'].items()])
    store(sys.argv[1],dict(runs=result,generated=stamp()))
