"""Cold serial price paths. No trace seed, native imports or execution.

Derived from the V25 reviewer's fork.py and E25's runs.py. Each branch carries a queue of
cached publications at rest. Clocks and dependency frontiers remain private.
"""
from bisect import bisect_left
from dataclasses import dataclass
from heapq import heapify,heappop,heappush

from .fixed import (BUDGET, CAP, CLOCK, LIMIT_NS, PAGE, _ceil, _rates,
                    crossing, profile, series, validate)


@dataclass(frozen=True,slots=True)
class Request:
    uid:object
    prompt:int
    decodes:int
    keys:tuple
    prompt_pages:int
    pages:int

    def excludes(self,other):
        need=self.prompt_pages+other.prompt_pages-CAP
        if need<=0:
            return False
        # A distinct prefix at the required depth rules out every deeper hit.
        available=min(len(self.keys),(other.prompt-1)//PAGE)
        return need>available or self.keys[need-1]!=other.keys[need-1]


def _pages(pool,req,depth):
    # Keys may have multiple publications, whose order is independent of LRU.
    oldest={}
    for key,tag in pool:
        if key not in oldest or tag<oldest[key]:
            oldest[key]=tag
    used=set()
    own=[]
    for key in req.keys[:(req.prompt-1)//PAGE]:
        if key not in oldest:
            break
        tag=oldest[key]
        own.append((key,tag))
        used.add(tag)
    hits=len(own)
    # Hit pages leave the queue. New allocations consume anonymous slots
    # first, then eviction order. New partial pages return to the front.
    keep=CAP-req.pages
    rest=[item for item in pool if item[1] not in used][-keep:] if keep else []
    first_tag=depth*CAP
    own.extend((req.keys[j],first_tag+j) for j in range(hits,len(req.keys)))
    rest.extend(reversed(own))
    return rest,hits*PAGE


class _Pool:
    """E25's interval representation while every resident key is unique.

    A tuple lists newest-first slices of immutable request page chains.
    Duplicates switch that path to a list of oldest-first tagged pages.
    """
    def __init__(self,jobs):
        self.jobs=jobs
        self.overlap={}
        self.memo={}
        self.calls=self.moves=self.pages=self.max_runs=0

    def _common(self,a,b):
        if (a,b) not in self.overlap:
            left,right=self.jobs[a].keys,self.jobs[b].keys
            lo,hi=0,min(len(left),len(right))
            while lo<hi:
                m=(lo+hi)//2
                if left[m]==right[m]:
                    lo=m+1
                else:
                    hi=m
            self.overlap[a,b]=lo
        return self.overlap[a,b]

    def transfer(self,pool,i,depth):
        self.calls+=1
        if type(pool) is list:
            self.moves+=1
            self.pages+=1
            return _pages(pool,self.jobs[i],depth)
        state=pool,i
        if state in self.memo:
            return self.memo[state]
        self.moves+=1
        req=self.jobs[i]
        limit=(req.prompt-1)//PAGE
        common=[self._common(src,i) for src,_,_ in pool]
        hits=0
        # Only a continuous chain from position zero is a hit.
        spans=sorted((lo,min(hi,c,limit)) for (_,lo,hi),c in zip(pool,common) if lo<c and lo<limit)
        for lo,hi in spans:
            if lo>hits:
                break
            hits=max(hits,hi)
        keep=CAP-req.pages
        result=[(i,0,len(req.keys))] if req.keys else []
        for (src,lo,hi),c in zip(pool,common):
            if keep==0:
                break
            lo=max(lo,min(c,hits))
            if lo>=hi:
                continue
            if lo<c:
                # An aligned last page or disconnected suffix would survive
                # alongside a new copy. All older keys are still distinct,
                # so any distinct tags earlier than depth*CAP preserve ties.
                old=[k for a,l,h in pool for k in self.jobs[a].keys[l:h]]
                tagged=[(k,j) for j,k in enumerate(reversed(old))]
                self.pages+=1
                return _pages(tagged,req,depth)
            end=min(hi,lo+keep)
            result.append((src,lo,end))
            keep-=end-lo
        self.max_runs=max(self.max_runs,len(result))
        answer=tuple(result),hits*PAGE
        self.memo[state]=answer
        return answer


@dataclass(frozen=True,slots=True)
class _Service:
    start:int
    first:int
    full_cost:int
    decode_cost:int
    slope:int

    def submit(self,arrival):
        # First round boundary >= arrival. The terminal prefill can be shorter.
        if arrival<=self.first:
            return min(self.first,self.start+_ceil(arrival-self.start,self.full_cost)*self.full_cost)
        n=crossing(self.decode_cost,self.slope,arrival-self.first)
        return self.first+series(self.decode_cost,self.slope,n)


class _Path:
    def __init__(self,model,spec):
        self.spec=spec
        self.rates=_rates(spec)
        self.ready=model.roots.copy()
        self.remaining=model.fanin.copy()
        self.bound=[0]*len(model.jobs)
        self.rows=[None]*len(model.jobs)
        self.timeline=[]
        self.stops=[]
        self.order=[]
        self.steps=0
        self.exclusions=0
        self.failure=None

    def _reject(self,reason,req,**why):
        self.failure=dict(certified=False,profile=self.spec,reason=reason,id=req.uid,
                          service_index=len(self.order)+1,**why)
        return False

    def advance(self,model,hit):
        arrival,i=heappop(self.ready)
        r=model.jobs[i]
        base,pt,dt,dk=self.rates
        start=max(arrival,self.stops[-1] if self.stops else 0)
        work=r.prompt-hit
        m=_ceil(work,BUDGET)
        first=start+base*m+pt*work
        t=base+dt+dk*(r.prompt+1)
        end=first+series(t,dk,r.decodes)
        if end>=LIMIT_NS:
            return self._reject('precision_limit',r,end_ns=end)
        full=base+pt*BUDGET
        if self.ready:
            upcoming,j=self.ready[0]
            last=first+series(t,dk,r.decodes-1) if r.decodes else start+full*(m-1)
            if upcoming<=last:
                other=model.jobs[j]
                if not r.excludes(other):
                    return self._reject('possible_pair',r,next_id=other.uid,
                                        next_release_ns=upcoming,last_start_ns=last,
                                        required_shared_pages=max(0,r.prompt_pages+other.prompt_pages-CAP))
                self.exclusions+=1

        # Unrevealed children have an unfinished parent and cannot appear
        # before end. Only expose them after the above proof succeeds.
        for j,lag in model.children[i]:
            self.bound[j]=max(self.bound[j],end+lag)
            if self.bound[j]>=LIMIT_NS:
                return self._reject('release_limit',r,next_id=model.jobs[j].uid,
                                    release_ns=self.bound[j])
            self.remaining[j]-=1
            if not self.remaining[j]:
                heappush(self.ready,(self.bound[j],j))

        owner=bisect_left(self.stops,arrival)
        submit=self.timeline[owner].submit(arrival) if owner<len(self.stops) else arrival
        self.timeline.append(_Service(start,first,full,t,dk))
        self.stops.append(end)
        self.steps+=m+r.decodes
        self.order.append(r.uid)
        self.rows[i]=dict(id=r.uid,arrival_ns=arrival,submitted_ns=submit,admit_ns=start,
                          first_ns=first,finish_ns=end,hit_tokens=hit,admission_hits=[[start,hit]],
                          cumulative_hit_tokens=hit,computed_tokens=work+r.decodes,preemptions=0)
        return True

    def answer(self):
        if self.failure is not None:
            return self.failure
        return dict(certified=True,profile=self.spec,service_order=self.order,
                    logical_steps=self.steps,exclusions=self.exclusions,rows=self.rows)


class Model:
    """Compile a complete fixed PR input graph. No fee is inferred from outcomes."""
    def __init__(self,case):
        graph=validate(case if 'clock' in case else dict(case,clock=CLOCK))
        self.roots=[(r['arrival_ns'],i) for i,r in enumerate(graph.rows) if not graph.parents[i]]
        heapify(self.roots)
        self.fanin=list(map(len,graph.parents))
        self.children=[tuple((j,graph.parents[j][i]) for j in graph.children[i])
                       for i in range(len(graph.rows))]
        self.jobs=[]
        vocab={}
        for r in graph.rows:
            p=len(r['prompt_ids'])
            d=len(r['output_ids'])-1
            words=r['prompt_ids']+r['output_ids'][:-1]
            parent=0
            keys=[]
            for a in range(0,p+d-PAGE+1,PAGE):
                parent=vocab.setdefault((parent,tuple(words[a:a+PAGE])),len(vocab)+1)
                keys.append(parent)
            self.jobs.append(Request(r['id'],p,d,tuple(keys),_ceil(p,PAGE),_ceil(p+d,PAGE)))
        self.prefixes=len(vocab)

    def run(self,prices):
        """Return (answers in input price order, resource work counters)."""
        if not isinstance(prices,list) or not prices or any(not isinstance(c,dict) for c in prices):
            raise ValueError('expected a nonempty JSON array of prices')
        paths=[_Path(self,profile(c)) for c in prices]
        resource=_Pool(self.jobs)
        groups=[((),paths)]
        widths=[]
        visits=0
        for depth in range(len(self.jobs)):
            children=[]
            for pool,members in groups:
                buckets={}
                for path in members:
                    buckets.setdefault(path.ready[0][1],[]).append(path)
                visits+=len(members)
                for i,bucket in buckets.items():
                    future,hit=resource.transfer(pool,i,depth)
                    live=[path for path in bucket if path.advance(self,hit)]
                    if live:
                        children.append((future,live))
            groups=children
            widths.append(len(groups))
            if not groups:
                break
        answers=[path.answer() for path in paths]
        stats=dict(requests=len(self.jobs),prices=len(prices),prefixes=self.prefixes,
                   certified=sum(q['certified'] for q in answers),transfers=resource.moves,
                   history_branches=resource.calls,cache_hits=resource.calls-resource.moves,
                   page_transfers=resource.pages,max_intervals=resource.max_runs,
                   individual_visits=visits,groups_by_depth=widths,distinct_orders=len(groups))
        return answers,stats
