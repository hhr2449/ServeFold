"""Offline, optional PyArrow conversion. The exported study uses only the installed SDK."""
import argparse
import csv
import hashlib
import json
import runpy
from collections import Counter
from pathlib import Path

SHA='74b2679bf6a2786df097fa059c06f9d6b47cf8b4073680427e7a4a0d2d0121d6'

def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for data in iter(lambda:f.read(1<<20),b''):
            h.update(data)
    return h.hexdigest()

def convert(src,loader,out):
    import pyarrow.parquet as pq
    if digest(src)!=SHA:
        raise ValueError('expected WEKA 0000.parquet')
    weka=runpy.run_path(str(loader))
    jobs=[]
    kinds=Counter()
    for play_id,batch in enumerate(pq.ParquetFile(src).iter_batches(batch_size=1,use_threads=False)):
        if play_id not in (1,2,7,8):
            continue
        play,=batch.to_pylist()
        play['requests']=[json.loads(row) for row in play['requests']]
        seq=weka['schedule'](weka['graph'](play))
        for r in seq:
            kinds.update(kind for _,kind,_ in r.edges)
            r.play_id=play_id
            jobs.append(r)
        if play_id==8:
            break
    # Earliest is the max-plus lower bound with zero service. Stable ordering keeps
    # every predecessor before its child when both have the same lower bound.
    jobs.sort(key=lambda r:r.earliest)
    index={r:i for i,r in enumerate(jobs)}
    labels={}
    edges=[]
    out.mkdir(parents=True)
    with (out/'trace.csv').open('w',newline='') as f,(out/'ids.csv').open('w',newline='') as g:
        trace=csv.writer(f)
        ids=csv.writer(g)
        trace.writerow(['arrival_ns','input_length','output_length','prefix'])
        ids.writerow(['id','external_id','play','stream','turn','model','observed_ms','root_ns'])
        for i,r in enumerate(jobs):
            pages=[]
            for j,h in enumerate(r.hashes):
                scope=None if j<r.shared else r.stream
                key=(r.play_id,r.model,scope,h)
                base=4*labels.setdefault(key,len(labels))
                pages.extend(range(base,base+4))
            trace.writerow([r.earliest*10**6,r.p,r.d,' '.join(map(str,pages))])
            ids.writerow([i,f'{r.play_id}/{r.name}',r.play_id,r.stream,r.turn,r.model,r.t,r.release*10**6])
            for pred,gap in r.delay.items():
                if index[pred]>=i:
                    raise ValueError('noncausal edge')
                edges.append([index[pred],i,gap*10**6])
    (out/'graph.json').write_text(json.dumps(dict(after=edges))+'\n')
    summary=dict(source_sha256=SHA,loader_sha256=digest(loader),code_sha256=digest(Path(__file__)),
                 input={f:digest(out/f) for f in ('trace.csv','ids.csv','graph.json')},
                 jobs=len(jobs),plays=dict(Counter(r.play_id for r in jobs)),inferred=dict(kinds),
                 edges=len(edges),multi_parent=sum(len(r.delay)>1 for r in jobs),
                 outputs=sum(r.d for r in jobs),models=len({r.model for r in jobs}),
                 assumptions='per-play clocks start at zero, model scoped roots, shared 64 to four P16 labels, single service model')
    (out/'agent.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(summary)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('source',type=Path)
    p.add_argument('loader',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    convert(a.source,a.loader,a.out)
