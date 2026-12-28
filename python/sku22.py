"""Pure forward cost providers. Coordinates are iteration totals, durations are ns."""
from pathlib import Path
import argparse,json,bisect
from collections import defaultdict

SCHEMA="ServeFold.forward22/1"
METHODS=("linear","nearest","upper")
def key5(shape):
    b,p,k,d,r=shape
    if any(type(x)!=int or x<0 for x in shape):raise ValueError("nonnegative integer totals required")
    if b and p>=b and d==r==0:return b,p,k
    if d and b==p==k==0:return d,0,r
    return None

def between(points,x):
    keys=sorted(points)
    i=bisect.bisect_left(keys,x)
    if i<len(keys) and keys[i]==x:return [x],False
    if not i or i==len(keys):return [keys[0] if not i else keys[-1]],True
    return keys[i-1:i+1],False

def combine(points,x,method):
    if len(points)==1:return next(iter(points.values()))
    a,b=sorted(points)
    if method=="nearest":return points[a if x-a<=b-x else b]
    if method=="upper":return max(points.values())
    return (points[a]*(b-x)+points[b]*(x-a))/(b-a)

class Provider:
    def __init__(self,model):
        if model["schema"]!=SCHEMA or model["unit"]!="ns" or model["tp"]!=2:
            raise ValueError("wrong forward table")
        self.meta={k:v for k,v in model.items() if k!="points"}
        self.tables=defaultdict(lambda:defaultdict(dict))
        self.exact={}
        for b,p,k,ns in model["points"]:
            if (b,p,k) in self.exact or b<=0 or k<0 or p<0 or ns<=0:raise ValueError("invalid cell")
            self.exact[b,p,k]=ns
            self.tables[b if p else 0][p or b][k/b]=(ns,[b,p,k])
    def quote(self,shape,method="linear"):
        if method not in METHODS:raise ValueError("unknown estimator")
        key=key5(shape)
        if key is None:return dict(status="refused",reason="not_a_pure_forward")
        if key in self.exact:return dict(status="measured",ns=self.exact[key],anchors=[key])
        b,p,k=key
        table=self.tables.get(b if p else 0)
        if not table:return dict(status="refused",reason="unsupported_batch")
        x=p or b;y=k/b
        xs,outside=between(table,x)
        if outside:return dict(status="refused",reason="outside_width")
        vals={};anchors=[]
        for a in xs:
            levels=table[a]
            ys,tail=between(levels,y)
            outside|=tail
            vals[a]=combine({t:levels[t][0] for t in ys},y,method)
            anchors.extend(levels[t][1] for t in ys)
        return dict(status="extrapolated" if outside else "estimated",ns=round(combine(vals,x,method)),
                    method=method,anchors=anchors)

def decide(providers,shape,limit,method="linear",allow_edges=False):
    if limit<0 or not providers:raise ValueError("budget and at least one provider required")
    names=[p.meta["sku"] for p in providers]
    if len(set(names))!=len(names):raise ValueError("duplicate device")
    if any(len({p.meta[field] for p in providers})!=1 for field in ("model","revision","backend","collector")):
        return dict(status="refused",reason="incompatible_sources")
    quotes={p.meta["sku"]:p.quote(shape,method) for p in providers}
    if any(q["status"]=="refused" or (not allow_edges and q["status"]=="extrapolated") for q in quotes.values()):
        return dict(status="refused",reason="unsupported_grid",quotes=quotes)
    choice=next((k for k,q in quotes.items() if q["ns"]<=limit),None)
    return dict(status="recommended" if choice else "infeasible",choice=choice,quotes=quotes)

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("profiles",nargs="+",type=Path);p.add_argument("--shape",nargs=5,type=int,required=True)
    p.add_argument("--limit-ns",required=True,type=int);p.add_argument("--method",choices=METHODS,default="linear")
    p.add_argument("--allow-edges",action="store_true")
    a=p.parse_args(argv)
    print(json.dumps(decide([Provider(json.loads(f.read_text())) for f in a.profiles],
                             a.shape,a.limit_ns,a.method,a.allow_edges)))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
