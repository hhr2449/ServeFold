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
    pack=getattr(a,'paths23',False)
    labels={}
    rows=[]
    for r in jobs:
        path=array.array('i')
        if not a.private:
            parent=-1
            for i,h in enumerate(r.hashes):
                key=(parent,r.row,r.model,None if i<r.shared else r.stream,h)
                k=4*labels.setdefault(key,len(labels))
                if not pack:
                    path.extend((k,k+1,k+2,k+3))
                elif not path or k!=parent+1:
                    # Keep endpoints of consecutive physical page IDs. A cut on
                    # any other row must also split this row's interval.
                    if path:path.append(parent+1)
                    path.append(k)
                parent=k+3
            if pack and path:path.append(parent+1)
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


def ordered23(data):
    """First-occurrence page IDs, in the original sample order, with no per-page dict."""
    n=len(data)
    order=sorted(range(n),key=data.__getitem__)
    prev=[-1]*n
    nxt=[-1]*n
    for a,b in zip(order,order[1:]):
        prev[b]=a
        nxt[a]=b
    # The largest common prefix with any earlier sample is attained by a
    # lexicographic neighbor among the remaining rows. Delete the latest row.
    def common(a,b):
        lo,hi=0,min(len(a),len(b))//64+1
        while lo+1<hi:
            mid=(lo+hi)//2
            if a[:64*mid]==b[:64*mid]:lo=mid
            else:hi=mid
        return lo
    witness=[(-1,0)]*n
    for i in reversed(range(n)):
        a,b=prev[i],nxt[i]
        if a>=0:
            witness[i]=(a,common(data[i],data[a]))
            nxt[a]=b
        if b>=0:
            length=common(data[i],data[b])
            if length>witness[i][1]:witness[i]=(b,length)
            prev[b]=a
    paths=[]
    total=0
    for i,(j,depth) in enumerate(witness):
        keys=paths[j][:depth] if depth else array.array('i')
        stop=total+len(data[i])//64-depth
        keys.extend(range(total,stop))
        total=stop
        paths.append(keys)
    return paths,total


def rollouts(a):
    rows=[]
    labels={}
    groups=set()
    ordered=getattr(a,'labels23',False)
    tokens=[]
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
            if ordered:
                tokens.append(p+d[:-4])
            elif not a.private:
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
    total=len(labels)
    if ordered:
        paths,total=ordered23(tokens)
        for i,path in enumerate(paths):rows[i]=rows[i]._replace(labels=path)
    return rows,total,dict(groups=len(groups),width=k)


def packed23(a):
    """Packed rollout lengths. Only a group's prompt is known to be common."""
    rows=[]
    previous={}
    groups=set()
    step=None
    pages=0
    with a.source.open('rb') as f:
        for slot,line in enumerate(islice(f,a.start,a.start+a.count)):
            x=json.loads(line)
            line_id=a.start+slot
            keys=('step','rank','dp_rank','local_index','tp_rank','n_sampling','input')
            if any(type(x[k]) is not int or x[k]<0 for k in keys):
                raise ValueError(f'expected nonnegative packed integers at row {line_id}')
            if step is None:
                step=x['step']
            uid='/'.join(str(x[k]) for k in keys[:4])
            if x['step']!=step or x['validate'] is not False or x['tp_rank']!=0 or uid in groups:
                raise ValueError(f'expected unique training groups on one step, TP rank 0 at row {line_id}')
            groups.add(uid)
            p,d=x['input'],x['output']
            if (not isinstance(d,list) or not d or len(d)!=x['n_sampling'] or not p or
                    any(type(v) is not int or v<1 or p+v>262144 for v in d)):
                raise ValueError(f'incomplete group or unsupported lengths at row {line_id}')
            lane=slot%a.lanes
            deps=[(i,0) for i in previous.get(lane,())]
            previous[lane]=range(len(rows),len(rows)+len(d))
            stop=pages+(0 if a.private else p//16)
            for j,v in enumerate(d):
                rows.append(Job(f'{line_id}/{uid}/{j}',uid,0,p,v,deps,array.array('i',range(pages,stop))))
            pages=stop
    if len(groups)!=a.count:
        raise ValueError('short packed group window')
    return rows,pages,dict(step=step,groups=len(groups),content='private' if a.private else 'within_group_prompt',
                           dependencies='simulated_lane_barriers',source='packed_lengths')


def encode_paths23(rows,n):
    """Partition [0,n) at the two endpoints of every maximal consecutive range."""
    cuts={0,n}
    for r in rows:cuts.update(r.labels)
    cuts=sorted(cuts)
    index={x:i for i,x in enumerate(cuts)}
    for r in rows:
        endpoints=iter(r.labels)
        runs=array.array('i')
        for start,end in zip(endpoints,endpoints,strict=True):
            runs.extend(range(index[start],index[end]))
        r.labels[:]=runs
    return array.array('i',(v-u for u,v in zip(cuts,cuts[1:])))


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
    elif a.kind=='packed':
        rows,n,detail=packed23(a)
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
        if getattr(a,'paths23',False):
            widths=encode_paths23(rows,n)
            f.write(struct.pack('<4siii',b'KVT1',1,n,len(widths)))
            f.write(widths.tobytes())
        else:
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
