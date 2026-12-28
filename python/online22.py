"""Read a completed index once and answer new SLO/budget questions without any simulation."""
from argparse import ArgumentParser
from bisect import bisect_left
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json,struct,sys
from pathlib import Path
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
from explore22 import budget,number,HOUR
from workload import digest

def curve(first,end):
    # First r IDs miss TTFT. Need the (K-r+1)th largest remaining E2E.
    rank={idx:i for i,(_,idx) in enumerate(end)}
    deleted=bytearray(len(end))
    j=len(end)-1
    required=[end[j][0]]
    for _,idx in first[:-1]:
        k=rank.get(idx,len(end))
        if k<len(end):deleted[k]=1
        if k>=j:
            j-=1
            while deleted[j]:j-=1
        required.append(end[j][0])
    return ([-x for x,_ in first],required)

def classify(row,t,e,joint,k,method):
    if method=='pairs':
        if joint:return sum(a>t or b>e for a,b in row)<=k
        return sum(a>t for a,b in row)<=k and sum(b>e for a,b in row)<=k
    if method=='scan':
        left,right=row
        if left[-1][0]>t or right[-1][0]>e:return False
        if not joint:return True
        return len({i for x,i in left if x>t}|{i for x,i in right if x>e})<=k
    deadlines,required=row
    r=bisect_left(deadlines,-t)
    return r<=k and required[r if joint else 0]<=e

class Index:
    def __init__(self,folder,*,method=None):
        path=Path(folder)
        meta=json.loads((path/'result.json').read_bytes())
        kind=meta['method']
        self.method=method or ('curve' if kind=='tails' else 'pairs')
        if (kind,self.method) not in (('pairs','pairs'),('tails','scan'),('tails','curve')):
            raise ValueError("incompatible saved index and query strategy")
        files=meta['inputs']
        if digest(path/'native.json')!=files['receipt'] or digest(path/'native.in')!=files['body']:
            raise ValueError("unbound replay receipt")
        receipt=json.loads((path/'native.json').read_bytes())
        n=meta['n']
        self.k=n//10
        self.price=Fraction(meta['gpu_hour_cost'])
        rows={}
        spans={}
        count=n if kind=='pairs' else 2*(self.k+1)
        stamp=sha256()
        with (path/'times.bin').open('rb') as stream:
            for w in receipt['witness']:
                if w['done']!=n:raise ValueError("incomplete index")
                block=stream.read(count*16)
                stamp.update(block)
                if len(block)!=count*16:raise ValueError("truncated index")
                pairs=list(struct.iter_unpack('<qq',block))
                if kind=='pairs':entry=pairs
                else:
                    a,b=pairs[:self.k+1],pairs[self.k+1:]
                    entry=curve(a,b) if self.method=='curve' else (a,b)
                rows[w['ordinal']]=entry
                spans[w['ordinal']]=w['span_ns']
            if stream.read(1) or stamp.hexdigest()!=files['times']:raise ValueError("index identity mismatch")
        self.rows=rows
        self.pools=[(name,m*meta['tp'],spans[j],j)
                    for (name,m),j in zip(meta['pools'],receipt['source'],strict=True)]
        self.identity=digest(path/'result.json')
    def ask(self,q):
        if q.keys()-{'ttft_ns','e2e_ns','criterion','budget'}:raise ValueError("unexpected query option")
        if q['criterion'] not in ('joint','separate'):raise ValueError("unknown criterion")
        t=number(q['ttft_ns'],'ttft_ns')
        e=number(q['e2e_ns'],'e2e_ns')
        joint=q['criterion']=='joint'
        g,b=budget(q['budget'],self.price)
        feasible={}
        seen={}
        for name,cards,span,j in self.pools:
            if cards>g or span*cards>b:continue
            if j not in seen:seen[j]=classify(self.rows[j],t,e,joint,self.k,self.method)
            if seen[j]:feasible[name]=cards*span
        best=min(feasible.values(),default=None)
        ties=[k for k,v in feasible.items() if v==best]
        return dict(criterion=q['criterion'],ttft_ns=t,e2e_ns=e,max_gpus=g,max_gpu_ns=b,
                    feasible=list(feasible),first=next(iter(feasible),None),min_gpu_ns=best,
                    cost=str(best*self.price/HOUR) if feasible else None,ties=ties,
                    status='infeasible' if not feasible else ('tie' if len(ties)>1 else 'optimal'))

def cli(argv):
    p=ArgumentParser(description=__doc__)
    p.add_argument('--index',required=True)
    p.add_argument('--queries',required=True)
    p.add_argument('--out',required=True)
    p.add_argument('--method',choices=('curve','scan','pairs'))
    ns=p.parse_args(argv)
    index=Index(ns.index,method=ns.method)
    queries=json.loads(Path(ns.queries).read_bytes(),parse_float=Decimal)
    answers={k:index.ask(q) for k,q in queries.items()}
    with Path(ns.out).open('x') as file:
        json.dump(dict(index=index.identity,queries=answers),file,indent=1)
    return 0
if __name__=='__main__':sys.exit(cli(sys.argv[1:]))
