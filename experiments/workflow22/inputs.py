"""Raw workload readers. Units in this module are nanoseconds and token positions."""
import array
from collections import Counter
from decimal import Decimal
import hashlib
from itertools import islice
import json
from pathlib import Path
import runpy
import struct
import sys
from typing import NamedTuple


class Job(NamedTuple):
    key: str
    group: str
    root: int
    prompt: int
    output: int
    deps: list
    labels: array.array


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def parquet(path,cols,batch):
    import pyarrow as pa
    import pyarrow.parquet as pq
    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)
    yield from pq.ParquetFile(path).iter_batches(batch_size=batch,columns=cols,use_threads=False)


def weka(a,pkg):
    lib=runpy.run_path(str(pkg/'experiments/external/weka.py'))
    it=parquet(a.source,['id','requests','block_size','hash_id_scope'],1)
    jobs=[]
    kinds=Counter()
    trees={}
    for rid,batch in enumerate(islice(it,a.start,a.start+a.count),a.start):
        play,=batch.to_pylist()
        play['requests']=[json.loads(x) for x in play['requests']]
        trees[rid]=str(play['id'])
        for r in play['requests']:
            for x in r.get('requests',[r]):
                if x['in']+x['out']>262144:
                    raise ValueError(f'WEKA row {rid} has a call over 262144 tokens')
        try:
            order=lib['schedule'](lib['graph'](play))
        except AssertionError as error:
            raise ValueError(f'unsupported WEKA tree {rid}: {error}') from error
        for r in order:
            kinds.update(kind for _,kind,_ in r.edges)
            r.row=rid
            jobs.append(r)
    if len(trees)!=a.count:
        raise ValueError('short WEKA window')
    # Bound is monotone when gaps are rescaled. Compute again because rounding
    # each edge before taking a maximum can change the order of two chains.
    scale=lambda t:t*1000000//a.speed
    for r in jobs:
        r.lower=max([scale(r.release)]+[p.lower+scale(g) for p,g in r.delay.items()])
    jobs.sort(key=lambda r:r.lower)
    ids={r:i for i,r in enumerate(jobs)}
    labels={}
    rows=[]
    for r in jobs:
        path=array.array('i')
        if not a.private:
            parent=-1
            for i,h in enumerate(r.hashes):
                key=(parent,r.row,r.model,None if i<r.shared else r.stream,h)
                k=4*labels.setdefault(key,len(labels))
                path.extend((k,k+1,k+2,k+3))
                parent=k+3
        edges=[(ids[p],scale(gap)) for p,gap in r.delay.items()]
        rows.append(Job(f'{r.row}/{r.name}',str(r.row),scale(r.release),r.p,r.d,edges,path))
    return rows,len(labels)*4,dict(plays=trees,edges_by_kind=kinds)


def qwen(a):
    rows=[]
    labels={}
    with a.source.open('rb') as f:
        for i,line in enumerate(islice(f,a.start,a.start+a.count),a.start):
            x=json.loads(line,parse_float=Decimal)
            t=int(x['timestamp']*1000000000)
            if not rows:
                first=t
            p=x['input_length']
            tags=x['hash_ids'][:p//16]
            if len(tags)!=p//16:
                raise ValueError(f'missing prompt blocks at line {i}')
            path=array.array('i')
            if not a.private:
                parent=-1
                for k in tags:
                    parent=labels.setdefault((parent,k),len(labels))
                    path.append(parent)
            rows.append(Job(f"{i}/{x['chat_id']}",str(i),(t-first)//a.speed,
                            p,x['output_length'],[],path))
    if len(rows)!=a.count:
        raise ValueError('short Qwen window')
    return rows,len(labels),dict(first_ns=first)


def polaris(a):
    sources=parquet(a.source,['uid','prompt_token_ids','response_token_ids'],16)
    for i,batch in enumerate(islice(sources,a.start,a.start+a.count),a.start):
        uid,p,d=batch.columns
        if len(uid)!=16 or len(set(uid.to_pylist()))!=1:
            raise ValueError(f'incomplete POLARIS group {i}')
        # Arrow arrays of int32 expose little-endian token IDs directly.
        def ids(col,j):
            v=col[j].values
            if str(v.type)!='int32':
                raise ValueError('expected int32 token lists')
            return v.buffers()[1].slice(4*v.offset,4*len(v)).to_pybytes()
        yield str(uid[0].as_py()),[(ids(p,j),ids(d,j)) for j in range(16)]


def ouro(a):
    # Source is eight local JSONL rank files. A truncated final line is never
    # used. One window must stay inside a step and keep all eight samples.
    selected={}
    for rank in range(8):
        with (a.source/('rank'+str(rank))).open('rb') as f:
            for line in f:
                if not line.endswith(b'\n'):
                    break
                x=json.loads(line)
                if x['step']>a.step:
                    break
                g=x['group_index']
                if x['step']!=a.step or not a.start<=g<a.start+a.count:
                    continue
                q=selected.setdefault(g,[])
                if g%8!=rank or x['generation']!=len(q) or len(x['tokens'])!=len(x['depths']):
                    raise ValueError((rank,g,x['generation']))
                q.append((array.array('i',x['prompt_tokens']).tobytes(),array.array('i',x['tokens']).tobytes()))
    for g in range(a.start,a.start+a.count):
        if len(selected.get(g,[]))!=8:
            raise ValueError(f'incomplete Ouro group {g} in step {a.step}')
        yield str(g),selected[g]


def rollouts(a):
    rows=[]
    labels={}
    groups=set()
    src=ouro if a.kind=='ouro' else polaris
    for idx,(uid,group) in enumerate(src(a)):
        if uid in groups:
            raise ValueError(f'repeated rollout group {uid}')
        groups.add(uid)
        k=len(group)
        first=len(rows)-k*a.lanes
        parents=[(i,0) for i in range(first,first+k)] if first>=0 else []
        for j,(p,d) in enumerate(group):
            if not p or not d or p!=group[0][0]:
                raise ValueError(f'inconsistent rollout prompt or empty output in {uid}')
            path=array.array('i')
            if not a.private:
                seq=p+d[:-4]
                # KVT stores prefix nodes. A repeated token block after a
                # different history must not alias its earlier occurrence.
                parent=-1
                for i in range(0,len(seq)-63,64):
                    parent=labels.setdefault((parent,seq[i:i+64]),len(labels))
                    path.append(parent)
            rows.append(Job(f'{uid}/{j}',uid,0,len(p)//4,len(d)//4,parents,path))
    if len(groups)!=a.count:
        raise ValueError('short rollout window')
    return rows,len(labels),dict(groups=len(groups),width=k)


def prepare(a,pkg,out):
    if sys.byteorder!='little' or array.array('i').itemsize!=4:
        raise ValueError('little endian int32 required')
    sources=[a.source/('rank'+str(i)) for i in range(8)] if a.kind=='ouro' else [a.source]
    raw={p.name:digest(p) for p in sources}
    if a.expected and list(raw.values())!=a.expected:
        raise ValueError('unexpected source digest')
    if a.kind=='weka':
        rows,n,detail=weka(a,pkg)
    elif a.kind=='qwen':
        rows,n,detail=qwen(a)
    else:
        rows,n,detail=rollouts(a)
    if a.private:
        # A distinct first block makes every descendant private on both engines.
        # Keep a real KVT label dictionary even when there are no cache hits.
        n=len(rows)
        for i,r in enumerate(rows):
            if r.prompt+r.output>16:
                r.labels.append(i)
    if not n:
        # Short prompts may have no complete pages. The graph reader still
        # needs an APC dictionary, even when no job references a node.
        n=1
    edges=sum(len(r.deps) for r in rows)
    times=[]
    trace=out/'trace.kvt'
    graph=out/'interaction.txt'
    with trace.open('wb') as f,graph.open('w') as g:
        f.write(struct.pack('<4siii',b'KVT1',1,n,n))
        f.write(b'\x01\x00\x00\x00'*n)
        f.write(struct.pack('<i',len(rows)))
        print(0,edges,0,0,0,0,0,1000,file=g)
        for i,r in enumerate(rows):
            t=max([r.root]+[times[j]+d for j,d in r.deps])
            if (times and t<times[-1]) or min(r.prompt,r.output)<1 or r.prompt+r.output>262144:
                raise ValueError(f'unsupported order or length at {r.key}')
            times.append(t)
            f.write(struct.pack('<q5i',t,r.prompt,r.output,-1,0,len(r.labels)))
            f.write(r.labels.tobytes())
            for j,d in r.deps:
                print(j,i,d,file=g)
    return rows,dict(kind=a.kind,source=raw,start=a.start,count=a.count,step=a.step,
                     speed=a.speed,lanes=a.lanes,private=a.private,detail=detail,n=len(rows),edges=edges,
                     tokens=sum(r.output for r in rows),task=digest(trace),graph=digest(graph))
