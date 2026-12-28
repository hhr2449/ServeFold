"""From a public Qwen B file, freeze historical choices and deploy a one-shot router."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import runpy
import servefold as sf

HERE=Path(__file__).resolve().parent
MODULE=runpy.run_path(str(HERE/'policy.py'))
Online,resources,offer=[MODULE[k] for k in ('Online','resources','offer')]
N=2048
WINDOWS=((49152,1),(73728,1),(139264,8),(151552,8))
MACHINES=(2,3,4)

def sha(p):
    d=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1<<20),b''):
            d.update(block)
    return d.hexdigest()

def rows(p):
    with p.open(newline='') as f:
        return list(csv.DictReader(f))

def load(p):
    return json.loads(p.read_bytes())

def save(p,data):
    with p.open('x') as f:
        json.dump(data,f,indent=2)
        f.write('\n')

def extract(raw,folder,start,n,digest):
    if not folder.exists():
        sf.ingest(raw,folder,format='qwen-b',start=start,limit=n)
    m=load(folder/'manifest.json')
    if (m['source_sha256']!=digest or m['start']!=start or sha(folder/'trace.csv')!=m['trace_sha256']
        or sha(folder/'ids.csv')!=m['ids_sha256'] or len(rows(folder/'ids.csv'))!=n):
        raise ValueError('source, window or identity changed')
    return folder/'trace.csv'

def train(data):
    def quantiles(values):
        z=sorted(values)
        return [z[(i*len(z)-1)//4] for i in (1,2,3)]
    lengths={}
    for r in data:
        lengths.setdefault(str(int(r['input_length']).bit_length()),[]).append(int(r['output_length']))
    return {'lengths':{k:quantiles(v) for k,v in lengths.items() if len(v)>=16},
            'global':quantiles([int(r['output_length']) for r in data])}

def prepare(data,folder,speed,private=False):
    src=folder/'trace.csv'
    if src.exists():
        return src
    folder.mkdir(parents=True,exist_ok=True)
    with src.open('x',newline='') as f:
        w=csv.DictWriter(f,fieldnames=data[0].keys())
        w.writeheader()
        for x in data[:N]:
            w.writerow(dict(x,arrival_ns=int(x['arrival_ns'])//speed,prefix='' if private else x['prefix']))
    return src

def simple(name):
    def choose(view):
        return offer(view.prompt,[x.unfinished for x in view.workers],
                     [x.visible_prefix_pages for x in view.workers])[name]
    choose.__qualname__=name
    return choose

def execute(path,src,m,name,override=None,private=False):
    cfg=resources(m)
    if private:
        cfg.update(apc='off')
    user=None
    if name in ('kv','least'):
        cfg['route']=name
    elif name in ('credit','capped'):
        user=simple(name)
    else:
        user=name
    if not (path/'run.json').exists():
        sf.online(cfg,trace=src,out=path,policy=user,override=override,views=True)
    meta=load(path/'run.json')
    if meta['trace_sha256']!=sha(src) or meta['override']!=override or meta['views_sha256']!=sha(path/'views.jsonl'):
        raise ValueError('stale receipt')
    return load(path/'metrics.json')['slo_good']

def cheapest(grid):
    return min((int(k) for k,v in grid.items() if 20*v>=19*N),default=None)

def lock_history(raw,out,history):
    out.mkdir(parents=True,exist_ok=True)
    trace=extract(raw,history or out/'history',0,4096,sha(raw))
    records=rows(trace)
    signature=dict(source=load(trace.parent/'manifest.json')['source_sha256'],dev=sha(trace),
                   script={p:sha(HERE/p) for p in ('policy.py','offer.py','campaign.py','FREEZE.md')},
                   cluster=sha(Path(sf.__file__).resolve().parents[1]/'bin/servefold-cluster'))
    lock=out/'lock.json'
    if lock.exists():
        old=load(lock)
        if old['identity']!=signature:
            raise ValueError('locked sources changed')
        return old
    plan={'identity':signature,'prior':train(records),'forecasts':{}}
    for speed in (1,8):
        forecasts={}
        for kind in ('shared','private'):
            folder=out/'train'/str(speed)/kind
            private=kind=='private'
            src=prepare(records,folder,speed,private)
            forecasts[kind]={m:execute(folder/f'm{m}',src,m,'capped',private=private) for m in MACHINES}
        linear=(2 if forecasts['shared'][2]*20>=19*N else 3) if speed==1 else None
        forecasts['choice']=dict(simulator=cheapest(forecasts['shared']),no_cache=cheapest(forecasts['private']),
                                  linear=linear,always2=2,always3=3,always4=4,refuse=None)
        plan['forecasts'][str(speed)]=forecasts
    save(lock,plan)
    return load(lock)

def window(source,out,lock,start,speed):
    root=out/str(start)
    root.mkdir(exist_ok=True)
    original=extract(source,root/'raw',start,N,lock['identity']['source'])
    trace=prepare(rows(original),root,speed)
    online=Online(lock['prior'],root/'proposal')
    execute(root/'deployed',trace,2,online)
    cut=root/'proposal/choice.json'
    if cut.exists():
        choice=load(cut)
        base=choice['offer']['base']
        if choice['chosen']==base:
            execute(root/'other',trace,2,'kv',dict(id=choice['id'],instance=choice['offer']['alternate']))
        else:
            execute(root/'other',trace,2,'kv')
    elif not (root/'no_cut.json').exists():
        save(root/'no_cut.json',dict(stale=online.unobserved,high_risk=online.too_expensive))
    for rule in ('least','credit'):
        execute(root/rule,trace,2,rule)
    capacity={m:execute(root/f'capped{m}',trace,m,'capped') for m in MACHINES}
    if not (root/'grid.json').exists():
        save(root/'grid.json',dict(start=start,speed=speed,n=N,capacity=capacity,best=cheapest(capacity),
                                  trace=sha(trace),lock=sha(out/'lock.json')))
    print(start,speed,capacity,load(cut)['status'] if cut.exists() else 'no trigger',flush=True)

def main(source,out,history=None,only_train=False):
    locked=lock_history(source,out,history)
    print('history',locked['forecasts'],flush=True)
    if only_train:
        return
    for start,speed in WINDOWS:
        window(source,out,locked,start,speed)
    runpy.run_path(str(HERE/'score.py'))['main'](out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--history',type=Path,help='reuse a previously imported first 4096 rows')
    p.add_argument('--only-train',action='store_true')
    a=p.parse_args()
    main(a.source.resolve(),a.out.resolve(),a.history.resolve() if a.history else None,a.only_train)
