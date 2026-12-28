"""Independent interval validation including ties at every candidate breakpoint."""
import struct,subprocess,tempfile,json,itertools,random
from pathlib import Path
from fractions import Fraction
exe=Path(__file__).resolve().parents[1]/'bin/servefold-cluster'
rng=random.Random(6311)
regions=points=singletons=0
def cut(x):
    p,q,a=x
    return (Fraction(p,q) if q else float('inf'),a)
def contains(r,m,price):
    a=r['actors_used']
    if a>m:return False
    lo,hi=map(cut,r['tight' if m==a else 'spare'])
    return lo<=(price,0)<hi
with tempfile.TemporaryDirectory() as td:
    for i in range(8):
        n=15
        p=Path(td)/'w.kvt'
        with p.open('wb') as f:
            f.write(struct.pack('<4s7i',b'KVT1',1,6,3,1,2,3,n))
            src=[]
            for j in range(n):
                root=rng.randrange(3)
                width=root+1
                # One synchronous cohort launches per 5 ms. A worker grants
                # all same-tick prompts together. Its pages become visible
                # at the next strictly later tick. No release can evict.
                t=j//3*5000000
                src.append((t,root,width))
                f.write(struct.pack('<qiiiiii',t,width*16+1,1,-1,0,1,root))
        data=subprocess.check_output(list(map(str,[exe,p,1,1,'stages',5,'kv-prices',0,0,'-','-'])),
                                     input='1 1 16 2048 512 0',text=True)
        table=list(map(json.loads,data.splitlines()))
        regions+=len(table)
        for row in table:
            x,y=map(cut,row['tight'])
            singletons+=x[0]==y[0]
        prices=sorted({Fraction(k,h) for h in (1,2,3) for k in range(n+1)})
        probes=prices+[(x+y)/2 for x,y in zip(prices,prices[1:])]+[Fraction(n+1)]
        tapes={}
        for m,w in itertools.product(range(1,n+2),probes):
            keys=[set() for _ in range(m)]
            load=[0]*m
            add=[]
            tape=[]
            hits=0
            last=-1
            for t,k,d in src:
                if t!=last:
                    for j,z in add:keys[j].add(z)
                    add.clear();load=[0]*m;last=t
                j=min(range(m),key=lambda j:load[j]*w.denominator-w.numerator*(d if k in keys[j] else 0))
                hits+=16*d*(k in keys[j] or (j,k) in add)
                load[j]+=1;add.append((j,k));tape.append(j)
            x,=[r for r in table if contains(r,m,w)]
            assert x['hit_tokens']==hits and max(tape)+1==x['actors_used']
            assert tapes.setdefault(tuple(tape),x['ordinal'])==x['ordinal']
            points+=1
        assert len(table)==len(tapes)==len(set(tapes.values()))
print(json.dumps(dict(regions=regions,points=points,singletons=singletons)))
