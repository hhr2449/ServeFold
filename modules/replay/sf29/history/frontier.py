"""Optional prefix residency bounds from V25 D26 and the reviewer's frontier.py.

A lexical sweep folds shared prefixes at event depths. It never simulates
page slots and never truncates a prefix merely because proof is inconclusive.
"""
from bisect import bisect_left

from .fixed import PAGE, CAP
from .resident import WIDTH,_match


class _Sweep:
    """Paths with a common prefix are contiguous in semantic-key order."""
    def __init__(self):
        self.depth=[0]
        self.counts=[[0,0,0,0]]
        self.low=self.high=self.edges=0

    def mark(self,h,touch,fresh,possible,birth):
        if not h:
            return
        i=bisect_left(self.depth,h)
        if i==len(self.depth) or self.depth[i]!=h:
            self.depth.insert(i,h)
            self.counts.insert(i,[touch,fresh,possible,birth])
        else:
            v=self.counts[i]
            v[0]+=touch
            v[1]+=fresh
            v[2]+=possible
            v[3]+=birth

    def close(self,common):
        # Beyond this LCP no future path can share the current suffix.
        while self.depth[-1]>common:
            end=self.depth.pop()
            start=max(common,self.depth[-1])
            t,f,h,b=self.counts.pop()
            if not (0<=f<=t<=h and f<=b and (not h or b)):
                raise ValueError('invalid resident prefix accounting')
            self.low+=(end-start)*max(int(t>0),f)
            self.high+=(end-start)*min(h,b)
            self.edges+=1
            self.mark(start,t,f,h,b)


class Index:
    """Static order only. The guard uses the current price's actual progress."""
    def __init__(self,jobs):
        self.jobs=jobs
        self.order=[]
        prev=None
        for j in sorted(range(len(jobs)),key=lambda j:jobs[j].keys):
            r=jobs[j]
            common=0 if prev is None else _match(prev,r,min(len(prev.keys),len(r.keys)))
            self.order.append((j,common))
            prev=r

    def resolve(self,i,now,low,high,progress,rows,live):
        # A candidate must come from a completed holder: the conservative
        # lower bound already includes every prefix held by a live request.
        req=self.jobs[i]
        tail=sum(progress[j]%PAGE!=0 for j in live)
        finished={j:r['finish_ns'] for j,r in enumerate(rows) if 'finish_ns' in r}
        eligible=[(j,_match(req,self.jobs[j],min(high,progress[j]//PAGE))) for j in finished]
        queries=[]
        event=dict(id=req.uid,start_ns=now,initial_tokens=[low*PAGE,high*PAGE],queries=queries)
        while low<high:
            d=(low+high+1)//2
            holder=max((j for j,h in eligible if h>=d),key=finished.get)
            stamp=finished[holder]
            sweep=_Sweep()
            for j,common in self.order:
                sweep.close(common)
                full=progress[j]//PAGE
                if not full:
                    continue
                # Complete or currently alive. All releases at stamp are
                # one batch. Include every co-retiree on the upper side.
                late=int(j not in finished or finished[j]>stamp)
                same=j!=holder and finished.get(j)==stamp
                seen=rows[j]['hit_tokens']//PAGE
                sweep.mark(full,late,late,int(late or same),1)
                sweep.mark(seen,0,-late,0,-1)
                if j==holder:
                    # The candidate and its ancestors, counted once even
                    # when the holder hit somebody else's publication.
                    sweep.mark(d,1,0,1,0)
            sweep.close(0)
            lower=sweep.low+tail
            upper=sweep.high+WIDTH
            query=dict(depth=d,provider=self.jobs[holder].uid,released_ns=stamp,
                       lower_pages=lower,upper_pages=upper,edges=sweep.edges)
            queries.append(query)
            if lower>CAP:
                high=d-1
            elif upper<=CAP:
                low=d
            else:
                return None,dict(reason='bracket',possible_tokens=high*PAGE,
                                 proved_tokens=low*PAGE,**query)
        event['hit_tokens']=low*PAGE
        return low,event
