"""Index every real KV routing price and positive width for one cold-start workload."""
from argparse import ArgumentParser
from bisect import bisect_left
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from math import inf
from pathlib import Path
import json,struct,subprocess,sys
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
from cluster import pool
from explore22 import budget,HOUR,number,ROOT
from online22 import classify,curve
from workload import digest

def read(path):
    return json.loads(path.read_bytes(),parse_float=Decimal)

def save(path,value):
    with path.open('x') as f:json.dump(value,f,indent=1)

def cut(c):
    p,q,side=c
    if side not in (0,1) or p<0 or q<0 or (not q and (not p or side)):
        raise ValueError("invalid rational cut")
    return (Fraction(p,q) if q else inf,side)

def example_price(bounds):
    (a,b,after),(c,d,_)=bounds
    # The mediant is strictly inside a nonempty interval with an open left end.
    value=Fraction(a+(c if d else 1),b+d) if after else Fraction(a,b)
    return [value.numerator,value.denominator]

def validate(receipt):
    """Reconstruct the next width's remaining prices, rejecting gaps and overlaps."""
    todo=[((0,0),(inf,0))]
    rows=receipt['witness']
    i=0
    width=0
    n=receipt['n']
    max_m=receipt.get('max_replicas',0)
    while todo and (not max_m or width<max_m):
        width+=1
        if width>n:raise ValueError("missing cold suffix")
        next_ranges=[]
        for low,high in todo:
            while low<high:
                if i==len(rows):raise ValueError("incomplete price surface")
                w=rows[i]
                a,b=map(cut,w['tight'])
                c,d=map(cut,w['spare'])
                if (i!=w['ordinal'] or w['active']!=width or w['done']!=n or w['span_ns']<0
                    or a!=low or not a<b<=high or c<a or d!=b):
                    raise ValueError("broken price partition")
                end=min(b,c)
                if a<end:
                    if next_ranges and next_ranges[-1][1]==a:
                        next_ranges[-1]=(next_ranges[-1][0],end)
                    else:next_ranges.append((a,end))
                low=b
                i+=1
        todo=next_ranges
    if not i or i!=len(rows) or i!=receipt['executions']:raise ValueError("unaccounted price rows")

def build(config,folder):
    path=Path(config).resolve()
    cfg=read(path)
    if cfg.keys()-{'trace','clock','period_ns','delay_ns','tp','gpu_hour_cost','template','method','index_bytes','max_replicas','actor_bytes'}:
        raise ValueError("unexpected pricing option")
    template=cfg['template']
    if template.keys()-{'pages','budget','batch','chunk'}:raise ValueError("need a single homogeneous template")
    (worker,)=pool(dict(template,instances=1))
    tp=number(cfg['tp'],'tp',2147483647)
    rate=Fraction(str(cfg['gpu_hour_cost']))
    if not tp or rate<=0:raise ValueError("positive TP and GPU-hour cost required")
    period,delay=(number(cfg[x],x) for x in ('period_ns','delay_ns'))
    limit=number(cfg.get('index_bytes',8388608),'index_bytes')
    bound=number(cfg['max_replicas'],'max_replicas',2147483647) if 'max_replicas' in cfg else 0
    if not bound and 'max_replicas' in cfg:raise ValueError("need positive max_replicas")
    memory=number(cfg.get('actor_bytes',0),'actor_bytes')
    method=cfg.get('method','steps')
    if method not in ('pairs','tails','steps'):raise ValueError("expected pairs, tails or steps")
    binary=ROOT/'bin/servefold-pick'
    trace=(path.parent/cfg['trace']).resolve()
    clock=cfg['clock']
    inputs=dict(config=digest(path),native=digest(binary),trace=digest(trace),sdk=digest(Path(__file__)))
    if clock not in ('position','stages'):
        prefix=''
        if clock.startswith('@'):
            prefix,clock=clock.split(':',1)
            if prefix not in ('@offline','@replay-offline'):raise ValueError("unsupported clock")
            prefix+=':'
        table=(path.parent/clock).resolve()
        inputs['clock']=digest(table)
        clock=prefix+str(table)
    folder=Path(folder)
    folder.mkdir(parents=True)
    body=folder/'native.in'
    body.write_text('1\n1 '+' '.join(map(str,worker))+' 0\n')
    cmd=list(map(str,[binary,trace,clock,method,period,delay,tp,limit,'prices','--surface22',folder/'times.bin',bound,memory]))
    with body.open('rb') as stdin,(folder/'native.json').open('xb') as stdout,(folder/'native.err').open('xb') as stderr:
        result=subprocess.run(cmd,stdin=stdin,stdout=stdout,stderr=stderr)
    if result.returncode:raise ValueError((folder/'native.err').read_text().strip())
    receipt=read(folder/'native.json')
    validate(receipt)
    if receipt['max_replicas']!=bound or receipt['tp']!=tp or receipt['actual']!=method:raise ValueError("different template settings")
    if (folder/'times.bin').stat().st_size!=16*sum(w['records'] for w in receipt['witness']):
        raise ValueError("incomplete price index")
    inputs.update(body=digest(body),receipt=digest(folder/'native.json'),times=digest(folder/'times.bin'))
    result=dict(schema='ServeFold.prices/2' if bound else 'ServeFold.prices/1',command=cmd,inputs=inputs,gpu_hour_cost=str(rate),
                template=worker,tp=tp,method=method,max_replicas=bound,actor_bytes=receipt['actor_bytes'],n=receipt['n'],executions=receipt['executions'])
    save(folder/'result.json',result)
    return result

class Prices:
    def __init__(self,folder,*,method=None):
        path=Path(folder)
        meta=read(path/'result.json')
        files=meta['inputs']
        if (meta['schema']!=('ServeFold.prices/2' if meta.get('max_replicas') else 'ServeFold.prices/1') or files['body']!=digest(path/'native.in')
            or files['receipt']!=digest(path/'native.json')):
            raise ValueError("unbound native receipt")
        receipt=read(path/'native.json')
        validate(receipt)
        self.n=receipt['n']
        self.k=self.n//10
        self.tp=receipt['tp']
        self.max_m=receipt.get('max_replicas',0)
        if self.max_m!=meta.get('max_replicas',0):raise ValueError("replica bound mismatch")
        self.rate=Fraction(meta['gpu_hour_cost'])
        self.witness=receipt['witness']
        kind=receipt['actual']
        if (self.n,self.tp,kind,len(self.witness))!=(meta['n'],meta['tp'],meta['method'],meta['executions']):
            raise ValueError("unbound template settings")
        self.method=method or ('curve' if kind=='tails' else kind)
        if (kind,self.method) not in (('pairs','pairs'),('tails','scan'),('tails','curve'),('steps','steps')):
            raise ValueError("incompatible price index")
        stamp=sha256()
        self.rows=[]
        self.regions=[]
        with (path/'times.bin').open('rb') as file:
            for w in self.witness:
                size=w['records']
                if not (size==self.n if kind=='pairs' else size==2*(self.k+1) if kind=='tails' else 1<=size<=self.k+1):
                    raise ValueError("invalid price block")
                block=file.read(size*16)
                if len(block)!=size*16:raise ValueError("truncated price index")
                stamp.update(block)
                points=list(struct.iter_unpack('<qq',block))
                if kind=='steps':
                    row=tuple(zip(*points))
                    if any(x>=y or e>=f for (x,e),(y,f) in zip(points,points[1:])):
                        raise ValueError("nonminimal staircase")
                elif kind=='tails':
                    a,b=points[:self.k+1],points[self.k+1:]
                    row=curve(a,b) if self.method=='curve' else (a,b)
                else:row=points
                self.rows.append(row)
                i,m=w['ordinal'],w['active']
                self.regions.append((m,i,'tight'))
                lo,hi=map(cut,w['spare'])
                if lo<hi:self.regions.append((m+1,i,'spare'))
            if file.read(1) or stamp.hexdigest()!=files['times']:raise ValueError("unbound price index")
        self.regions.sort(key=lambda x:(x[0],cut(self.witness[x[1]][x[2]][0])))
        self.identity=digest(path/'result.json')

    def accepts(self,i,t,e,joint):
        row=self.rows[i]
        if self.method!='steps':return classify(row,t,e,joint,self.k,self.method)
        minus_t,required=row
        pos=bisect_left(minus_t,-t)
        return pos<len(minus_t) and required[pos if joint else 0]<=e

    def ask(self,q):
        if q.keys()-{'ttft_ns','e2e_ns','criterion','budget'}:raise ValueError("unexpected query option")
        if q['criterion'] not in ('joint','separate'):raise ValueError("unknown criterion")
        t,e=(number(q[x],x) for x in ('ttft_ns','e2e_ns'))
        joint=q['criterion']=='joint'
        g,b=budget(q['budget'],self.rate)
        seen={}
        if self.max_m and g//self.tp>self.max_m:
            raise ValueError("question exceeds indexed replica range, specify a tighter max_gpus or rebuild")
        feasible=[]
        first=best=None
        ties=[]
        for m,i,field in self.regions:
            w=self.witness[i]
            unit=w['span_ns']*self.tp
            last=g//self.tp
            if unit:last=min(last,b//unit)
            if m>last:continue
            if i not in seen:seen[i]=self.accepts(i,t,e,joint)
            if not seen[i]:continue
            hi=last if field=='spare' else m
            region=dict(source=i,replicas=[m,hi],price=w[field],example_price=example_price(w[field]),gpu_ns_per_replica=unit)
            feasible.append(region)
            x=unit*m
            choice=dict(region=len(feasible)-1,replicas=[m,m if unit else hi])
            if first is None:first=dict(region=choice['region'],replicas=m,price=region['example_price'])
            if best is None or x<best:best=x;ties=[]
            if x==best:ties.append(choice)
        return dict(criterion=q['criterion'],ttft_ns=t,e2e_ns=e,max_gpus=g,max_gpu_ns=b,
                    status='feasible' if feasible else 'infeasible',feasible=feasible,first=first,
                    min_gpu_ns=best,cost=str(best*self.rate/HOUR) if feasible else None,ties=ties)

def cli(argv):
    p=ArgumentParser(description=__doc__)
    either=p.add_mutually_exclusive_group(required=True)
    either.add_argument('--config')
    either.add_argument('--index')
    p.add_argument('--queries')
    p.add_argument('--method',choices=('pairs','scan','curve','steps'))
    p.add_argument('--out',required=True)
    ns=p.parse_args(argv)
    if ns.config:
        if ns.queries or ns.method:p.error("specify storage in the config, ask after building")
        result=build(ns.config,ns.out)
        print(json.dumps(dict(executions=result['executions'],method=result['method'],n=result['n'])))
    else:
        if not ns.queries:p.error("--index requires --queries")
        idx=Prices(ns.index,method=ns.method)
        questions=read(Path(ns.queries))
        if not questions:p.error("empty question set")
        save(Path(ns.out),dict(index=idx.identity,queries={k:idx.ask(q) for k,q in questions.items()}))
    return 0

if __name__=='__main__':sys.exit(cli(sys.argv[1:]))
