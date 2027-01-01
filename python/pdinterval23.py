"""Exact integer intervals for the decision in an online P/D window."""
import onlinepd23 as pd


def _arms(w,pricing,axis,x):
    prices,gaps=pricing
    if axis=="local_at":w=w|dict(local_at=x)
    if axis=="p_first_ns":
        prices=[q|dict(prefill=x-q["reset"]) if i!=2 else q for i,q in enumerate(prices)]
    arms={r:pd.execute(w,(prices,gaps),r) for r in pd.RULES}
    return dict(arms=arms,**pd.rank(arms))

def intervals(clock,window,scan):
    """Split at the first possible sign change, including a single integer tie."""
    if set(scan)!={"field","min_ns","max_ns"}:
        raise ValueError("expected field, min_ns and max_ns")
    field,low,high=scan["field"],scan["min_ns"],scan["max_ns"]
    if field not in ("p_first_ns","local_at") or type(low) is not int or type(high) is not int or not 0<=low<=high:
        raise ValueError("invalid online interval")
    prices=pd.prices(clock,window,"staged")
    if field=="p_first_ns" and low<max(p["reset"] for p in prices[0][:2]):
        raise ValueError("P first word cannot precede enqueue")

    # A local type keeps one analysis independent of concurrent SDK calls.
    class Affine:
        # One unknown integer x. Never skip equality with a previously ordered pair.
        def __init__(self,a,b):
            self.a=a
            self.b=b
        def at(self,x):
            return self.a*x+self.b
        def __add__(self,o):
            if type(o) is int:return Affine(self.a,self.b+o)
            return Affine(self.a+o.a,self.b+o.b)
        __radd__=__add__
        def __neg__(self):return Affine(-self.a,-self.b)
        def __sub__(self,o):return self+-o
        def __rsub__(self,o):return -self+o
        def sign(self,o):
            z=self-o
            y=z.at(Affine.x)
            if z.a and y*z.a<=0:
                dist=max(1,(abs(y)+abs(z.a)-1)//abs(z.a))
                Affine.last=min(Affine.last,Affine.x+dist-1)
            return y
        def __eq__(self,o):return self.sign(o)==0
        def __lt__(self,o):return self.sign(o)<0
        def __gt__(self,o):return self.sign(o)>0
        def __le__(self,o):return self.sign(o)<=0
        def __ge__(self,o):return self.sign(o)>=0

    rows=[]
    decisions=[]
    pivot=low
    count=0
    def extend(table,item):
        if table and all(table[-1][k]==v for k,v in item.items()):
            table[-1]["max_ns"]=Affine.last
        else:
            table.append(dict(min_ns=pivot,max_ns=Affine.last,**item))
    while pivot<=high:
        Affine.x=pivot
        Affine.last=high
        g=_arms(window,prices,field,Affine(1,0))
        extend(rows,dict(deploy=g["deploy"],rank=g["rank"],ties=g["ties"],
                         order={r:v["order"] for r,v in g["arms"].items()},
                         ok={r:v["ok"] for r,v in g["arms"].items()}))
        extend(decisions,dict(deploy=g["deploy"]))
        count+=1
        pivot=Affine.last+1
    return dict(field=field,segments=count,decisions=decisions,details=rows)
