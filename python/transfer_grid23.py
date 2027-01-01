"""Replay a fixed J1 policy across a finite grid of positive transfer thresholds."""
import argparse,csv,json,subprocess,sys
from pathlib import Path
from tempfile import TemporaryDirectory
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
import j1_23 as j
from workload import digest,inspect
from api18 import load_config

BINARY=j.ROOT/'bin/transfer_grid23'

def run(config,out,*,method='cover',detail='full'):
    config=Path(config).resolve()
    out=Path(out).resolve()
    cfg=load_config(config)
    points=cfg.pop('thresholds')
    if not isinstance(points,list) or not points or points!=sorted(set(j.number(q,1) for q in points)):
        raise ValueError('thresholds must be strictly increasing positive integers')
    if 'batch_alias' in cfg:
        raise ValueError('the threshold grid does not support batch_alias')
    if 'feedback_ns' in cfg:
        raise ValueError('the threshold grid needs external arrivals without feedback_ns')
    if 'min_pages' in cfg.get('transfer',{}) or 'advance23' in cfg:
        raise ValueError('the grid sets min_pages and uses a common buffered implementation')
    if method not in ('each','cache','cover') or detail not in ('full','compact'):
        raise ValueError('unknown grid method or output detail')
    src=(config.parent/cfg['trace']).resolve()
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as temp:
        trace=src
        if src.suffix=='.csv':
            trace,ids,origin=j.normalize_csv(src,temp)
        elif src.suffix!='.kvt':
            raise ValueError('need CSV or external KVT1')
        meta=inspect(trace)
        if not meta['apc'] or meta['tree_rows']:raise ValueError('need external input with APC enabled')
        payload=j.parameters(cfg,meta['requests'])+' '.join(map(str,[len(points),*points]))+'\n'
        stamp=dict(config=digest(config),input=digest(src),trace=digest(trace),binary=digest(BINARY),
                   sdk=digest(Path(__file__)),parameters=digest(Path(j.__file__)))
        cmd=[BINARY,trace,out,method,detail]
        if cfg.get('model')=='tp1-4090':
            domain=json.loads(j.DOMAIN.read_bytes())
            stamp.update(profile=digest(j.TP1),domain=digest(j.DOMAIN))
            if domain['profile']!=stamp['profile']:raise ValueError('clock profile changed')
            cmd.append(j.TP1)
        r=subprocess.run(cmd,input=payload,text=True,capture_output=True)
        if r.returncode:raise ValueError(r.stderr.strip())
        if src.suffix=='.csv':
            stamp.update(ids=digest(ids),origin_ns=origin)
            ids.rename(out/'ids.csv')
    result=json.loads(r.stdout)
    with (out/'index.csv').open() as f:
        ledger=[{k:int(v) for k,v in row.items()} for row in csv.DictReader(f)]
    if [row['min_pages'] for row in ledger]!=points:raise ValueError('missing grid output')
    sources={}
    for q,row in zip(points,ledger):
        folder=out/str(q)
        source=row['source']
        if not row['lo']<=source<=q<=row['hi']:raise ValueError('out-of-range certificate')
        hashes={p.name:digest(p) for p in folder.iterdir()}
        if source==q:
            sources[q]=dict(files=hashes,summary=json.loads((folder/'summary.json').read_bytes()))
        elif sources[source]['files']!=hashes:
            raise ValueError('grid materialization differs from source')
    if len(sources)!=result['executions'] or result['candidates']!=len(ledger):
        raise ValueError('incomplete index')
    stamp['index']=digest(out/'index.csv')
    result.update(inputs=stamp,method=method,detail=detail,sources=sources,thresholds=points)
    with (out/'result.json').open('x') as f:json.dump(result,f,indent=1)
    return result

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('config')
    p.add_argument('out')
    p.add_argument('--method',choices=('each','cache','cover'),default='cover')
    p.add_argument('--detail',choices=('full','compact'),default='full')
    r=run(**vars(p.parse_args(argv)))
    print(json.dumps({k:r[k] for k in ('candidates','executions','upper')}))
    return 0

if __name__=='__main__':sys.exit(cli(sys.argv[1:]))
