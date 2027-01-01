"""Conservative parallel FCFS model based on the V25 reviewer's resident.py.

Complete independent requests, no physical cache table. A price receives no
projection if an allocation or the deepest possible prefix lacks a proof.
"""
from collections import defaultdict,deque

from .fixed import (BUDGET, CAP, CONFIG, LIMIT_NS, PAGE, _rates, crossing,
                    profile, series)
from .fork import Model as Graph

WIDTH=CONFIG['max_seqs']


def _match(a,b,limit):
    """Equal semantic page identifiers imply equality of the entire prefix."""
    lo,hi=0,limit
    while lo<hi:
        m=(lo+hi)//2
        if a.keys[m]==b.keys[m]:
            lo=m+1
        else:
            hi=m
    return lo


class _History:
    def __init__(self,jobs,index,audit):
        self.jobs=jobs
        self.index=index
        self.audit=audit
        self.events=[]
        self.entered=0
        self.retired=0
        self.completed=defaultdict(list)
        self.stats=dict(max_live_pages=0,active_hits=0,retired_hits=0,same_step_hits=0,
                        over_capacity_history_hits=0,all_private_pages=sum(j.pages for j in jobs))

        if index is not None:
            self.stats.update(frontier_calls=0,frontier_probes=0,frontier_hits=0)

    def lookup(self,i,running,progress,grants,rows,now):
        req=self.jobs[i]
        self.entered+=req.pages
        bound=self.entered-self.retired
        if bound>CAP:
            return None,dict(reason='capacity',live_bound_pages=bound,capacity_pages=CAP)
        self.stats['max_live_pages']=max(self.stats['max_live_pages'],bound)
        limit=(req.prompt-1)//PAGE
        if not limit:
            return 0,None

        # RUNNING grants and preceding admissions in this step already
        # published their complete pages. The output just sampled has not.
        upper=proved=old=0
        source='active_hits'
        for j in running:
            match=_match(req,self.jobs[j],min(limit,progress[j]//PAGE))
            proved=max(proved,match)
            old=max(old,min(match,(progress[j]-grants.get(j,0))//PAGE))
        upper=proved
        history=self.completed.get(req.keys[0],())
        for j,before in reversed(history):
            if proved==limit:
                break
            other=self.jobs[j]
            match=_match(req,other,min(limit,len(other.keys)))
            upper=max(upper,match)
            # Count everyone overlapping the provider's retirement through
            # this admission, including co-retirees and the applicant.
            if match>proved and self.entered-before<=CAP:
                proved=match
                source='retired_hits'
        if upper>proved:
            if self.index is None:
                return None,dict(reason='unknown_residency',possible_tokens=upper*PAGE,
                                 proved_tokens=proved*PAGE)
            resolved,event=self.index.resolve(i,now,proved,upper,progress,rows,running)
            if resolved is None:
                return None,event
            self.stats['frontier_calls']+=1
            self.stats['frontier_probes']+=len(event['queries'])
            if self.audit:
                self.events.append(event)
            if resolved>proved:
                source='frontier_hits'
                proved=resolved
        if proved:
            self.stats[source]+=1
            self.stats['over_capacity_history_hits']+=self.entered>CAP
            # A lower bound: don't attribute a new hit to this step in
            # the presence of any historical provider with that first page.
            if not history and proved>old:
                self.stats['same_step_hits']+=1
        return proved*PAGE,None

    def retire(self,finished):
        before=self.retired
        for i in finished:
            req=self.jobs[i]
            if req.keys:
                self.completed[req.keys[0]].append((i,before))
            self.retired+=req.pages


class Model:
    """Reuse the input prefix dictionary across prices, never execution state."""
    def __init__(self,case):
        graph=Graph(case)
        if any(graph.fanin):
            raise NotImplementedError('resident requires independent releases without completion edges')
        self.jobs=graph.jobs
        self.arrivals=tuple(sorted(graph.roots))
        self.totals=tuple(j.prompt+j.decodes for j in self.jobs)

    def run(self,prices,audit=False,frontier=False):
        if not isinstance(prices,list) or not prices or any(not isinstance(c,dict) for c in prices):
            raise ValueError('expected a nonempty JSON array of prices')
        index=None
        if frontier:
            from .frontier import Index
            index=Index(self.jobs)
        quotes=[self._run(profile(p),audit,index) for p in prices]
        accepted=[q for q in quotes if q['certified']]
        stats=dict(requests=len(self.jobs),prices=len(prices),audit=audit,certified=len(accepted),
                   logical_steps=sum(q['logical_steps'] for q in accepted),
                   segments=sum(q['stats']['segments'] for q in accepted))
        if frontier:
            stats.update(frontier=True,frontier_calls=sum(q['stats']['frontier_calls'] for q in accepted))
        return quotes,stats

    def _run(self,spec,audit,index):
        base,pt,dt,dk=_rates(spec)
        jobs=self.jobs
        history=_History(jobs,index,audit)
        stats=history.stats
        stats.update(max_width=0,segments=0)
        pending=deque(self.arrivals)
        rows=[dict(id=r.uid) for r in jobs]
        waiting=deque()
        running=[]
        progress=[0]*len(jobs)
        spans=[]
        now=steps=0

        while pending or waiting or running:
            if not running and not waiting:
                now=max(now,pending[0][0])
            while pending and pending[0][0]<=now:
                release,i=pending.popleft()
                rows[i].update(arrival_ns=release,submitted_ns=now)
                waiting.append(i)

            width=len(running)
            if (width and (not waiting or width==WIDTH)
                    and all(progress[i]>=jobs[i].prompt for i in running)):
                # Fixed-membership decode ends at the first completion or at
                # the first boundary where a pending arrival can be submitted.
                pref=0
                dec=width
                kv=sum(progress[i]+1 for i in running)
                first=base+width*dt+kv*dk
                slope=width*dk
                count=min(self.totals[i]-progress[i] for i in running)
                if pending:
                    delay=pending[0][0]-now
                    if series(first,slope,count)>=delay:
                        count=crossing(first,slope,delay)
                grants=dict.fromkeys(running,1)
                for i in running:
                    progress[i]+=count
            else:
                left=BUDGET
                grants={}
                pref=dec=kv=0
                for i in running:
                    if left==0:
                        break
                    if progress[i]<jobs[i].prompt:
                        take=min(left,jobs[i].prompt-progress[i])
                        pref+=take
                    else:
                        take=1
                        dec+=1
                        kv+=progress[i]+1
                    left-=take
                    grants[i]=take
                    progress[i]+=take
                while left and waiting and len(running)<WIDTH:
                    i=waiting.popleft()
                    hit,issue=history.lookup(i,running,progress,grants,rows,now)
                    if issue:
                        return dict(certified=False,profile=spec,step=steps+1,id=jobs[i].uid,
                                    start_ns=now,**issue)
                    take=min(jobs[i].prompt-hit,left)
                    pref+=take
                    left-=take
                    progress[i]=hit+take
                    grants[i]=take
                    running.append(i)
                    rows[i].update(admit_ns=now,hit_tokens=hit,cumulative_hit_tokens=hit,
                                   admission_hits=[[now,hit]],computed_tokens=self.totals[i]-hit,
                                   preemptions=0)
                first=base+pt*pref+dt*dec+dk*kv
                count=1
                slope=0

            end=now+series(first,slope,count)
            if end>=LIMIT_NS:
                return dict(certified=False,profile=spec,reason='precision_limit',step=steps+1,
                            through_step=steps+count,start_ns=now,end_ns=end)
            if audit:
                spans.append(dict(start_ns=now,grants=[[jobs[i].uid,k] for i,k in grants.items()],
                                  length=count,first_cost_ns=first,slope_ns=slope,
                                  price_shape=[pref,dec,kv]))
            steps+=count
            stats['segments']+=1
            stats['max_width']=max(stats['max_width'],len(running))
            now=end
            alive=[]
            finished=[]
            for i in running:
                if i in grants and progress[i]==jobs[i].prompt:
                    rows[i]['first_ns']=now
                if progress[i]==self.totals[i]:
                    rows[i]['finish_ns']=now
                    finished.append(i)
                else:
                    alive.append(i)
            history.retire(finished)
            running=alive

        answer=dict(certified=True,profile=spec,logical_steps=steps,rows=rows,stats=stats)
        if audit:
            answer['spans']=spans
            if index is not None:
                answer['frontier']=history.events
        return answer


def expand(quote):
    """Yield exact per-step grants, shapes and times from a certified audit."""
    if not quote['certified'] or 'spans' not in quote:
        raise ValueError('expected a certified resident or gaps quote with audit=True')
    index=0
    for s in quote['spans']:
        now=s['start_ns']
        p,d,k=s['price_shape']
        for j in range(s['length']):
            end=now+s['first_cost_ns']+j*s['slope_ns']
            index+=1
            yield dict(step=index,start_ns=now,end_ns=end,grants=s['grants'],price_shape=[p,d,k+j*d])
            now=end
