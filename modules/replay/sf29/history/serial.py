"""Opt-in serial certificate derived from the V25 reviewer's serial_index.py.

This module never changes the strict certificate. It accepts a different
submission step only when FCFS service order and exclusion are established.
"""
from bisect import bisect_left
from dataclasses import dataclass

from .fixed import BUDGET, CAP, LIMIT_NS, PAGE, _ceil, _rates, profile


def _common(u,v):
    # Every prefix u could publish, even with its generated tokens.
    # v still needs its last prompt position, including on a perfect match.
    up=u['prompt_ids']
    vp=v['prompt_ids']
    limit=min(len(up)+len(u['output_ids'])-1,len(vp)-1)
    for j in range(limit):
        if (up[j] if j<len(up) else u['output_ids'][j-len(up)])!=vp[j]:
            return j//PAGE
    return limit//PAGE


@dataclass(slots=True,frozen=True)
class Job:
    index:int
    uid:object
    root_ns:int
    parents:tuple
    prompt:int
    hit:int
    rounds:int
    prefills:int
    step:int
    shared:int

    def elapsed(self,rates,n):
        base,pt,dt,kv=rates
        m=min(n,self.prefills)
        z=n-m
        return n*base+pt*min(m*BUDGET,self.prompt-self.hit)+dt*z+kv*(z*self.prompt+z*(z+1)//2)

    def boundary(self,rates,delay):
        # Least number of complete rounds that covers delay, including ties.
        lo,hi=0,self.rounds
        while lo<hi:
            mid=(lo+hi)//2
            if self.elapsed(rates,mid)<delay:
                lo=mid+1
            else:
                hi=mid
        return self.elapsed(rates,lo)


class _Unsupported:
    def __init__(self,reason,step,uid=None):
        self.issue=dict(certified=False,reason=reason,step=step,id=uid)

    def quote(self,clock):
        return dict(self.issue,profile=profile(clock))


class Serial:
    def __init__(self,jobs):
        self.jobs=tuple(jobs)

    def quote(self,clock):
        spec=profile(clock)
        rates=_rates(spec)
        rows=[None]*len(self.jobs)
        starts=[]
        stops=[]
        witness=[]
        previous=None
        for j in self.jobs:
            release=max((rows[p]['finish_ns']+lag for p,lag in j.parents),default=j.root_ns)
            if release>=LIMIT_NS:
                return dict(certified=False,profile=spec,reason='release_limit',id=j.uid,
                            step=j.step,release_ns=release)
            if previous is not None:
                if (release,j.index)<(last_release,previous.index):
                    return dict(certified=False,profile=spec,reason='order',id=j.uid,step=j.step,
                                previous=previous.uid,previous_release_ns=last_release,release_ns=release)
                pages=_ceil(previous.prompt,PAGE)+_ceil(j.prompt,PAGE)-j.shared
                proof=dict(previous=previous.uid,id=j.uid,previous_last_start_ns=last_start,
                           release_ns=release,common_pages_upper=j.shared,required_pages_lower=pages,
                           capacity_pages=CAP)
                if release>last_start:
                    proof['rule']='after_last_start'
                elif pages>CAP:
                    proof['rule']='prompt_exclusion'
                else:
                    return dict(certified=False,profile=spec,reason='possible_pair',step=j.step,**proof)
                witness.append(proof)

            start=max(stops[-1],release) if stops else release
            end=start+j.elapsed(rates,j.rounds)
            if end>=LIMIT_NS:
                return dict(certified=False,profile=spec,reason='precision_limit',id=j.uid,
                            step=j.step,through_step=j.step+j.rounds-1,end_ns=end)

            # Release can occur during any earlier job, or in a new idle gap.
            # If it equals a completion, submission is at that same boundary.
            owner=bisect_left(stops,release)
            submitted=release
            if owner<len(stops) and release>starts[owner]:
                submitted=starts[owner]+self.jobs[owner].boundary(rates,release-starts[owner])
            rows[j.index]=dict(id=j.uid,arrival_ns=release,submitted_ns=submitted,
                              admit_ns=start,first_ns=start+j.elapsed(rates,j.prefills),finish_ns=end,
                              hit_tokens=j.hit,cumulative_hit_tokens=j.hit,admission_hits=[[start,j.hit]],
                              computed_tokens=j.prompt-j.hit+j.rounds-j.prefills,preemptions=0)
            starts.append(start)
            stops.append(end)
            previous=j
            last_release=release
            last_start=start+j.elapsed(rates,j.rounds-1)
        return dict(certified=True,profile=spec,rows=rows,witness=witness)


def _compile(case,audit):
    src=case['requests']
    rows=audit['rows']
    steps=audit['steps']
    idx={r['id']:i for i,r in enumerate(src)}
    parents=[[] for _ in src]
    for edge in case.get('links',{}).get('edges',()):
        parents[idx[edge['child']]].append((idx[edge['parent']],edge['lag_ns']))
    seen=set()
    jobs=[]
    at=0
    prior=(-1,-1)
    while at<len(steps):
        grants=steps[at]['grants']
        if len(grants)!=1:
            return _Unsupported('nonserial_step',at+1)
        uid=grants[0][0]
        i=idx[uid]
        req=src[i]
        row=rows[i]
        if row['preemptions'] or i in seen:
            return _Unsupported('preempted_or_split',at+1,uid)
        key=(row['arrival_ns'],i)
        if key<prior or any(p not in seen for p,_ in parents[i]):
            return _Unsupported('non_fcfs_seed',at+1,uid)
        p=len(req['prompt_ids'])
        h=row['hit_tokens']
        if not 0<=h<p or h%PAGE:
            return _Unsupported('unsupported_hit',at+1,uid)
        m=_ceil(p-h,BUDGET)
        n=m+len(req['output_ids'])-1
        for k in range(n):
            needed=min(p-h-k*BUDGET,BUDGET) if k<m else 1
            if at+k>=len(steps) or steps[at+k]['grants']!=[[uid,needed]]:
                return _Unsupported('nonserial_step',at+k+1,uid)
        shared=_common(src[jobs[-1].index],req) if jobs else 0
        jobs.append(Job(i,uid,req['arrival_ns'],tuple(parents[i]),p,h,n,m,at+1,shared))
        at+=n
        prior=key
        seen.add(i)
    if len(seen)!=len(src):
        raise ValueError('incomplete serial seed')
    return Serial(jobs)


def prepare_both(case, audit):
    """Validate the pair before compiling the optional V25 exclusion proof."""
    from ..native.contract import COMMIT
    from .fixed import require_fixed
    from .reprice import prepare

    plan = prepare(case, audit)
    require_fixed(case)
    profile(case["clock"])
    if plan.target != COMMIT[:8]:
        raise NotImplementedError("--serial requires an a772dcc2 reference")
    return plan, _compile(case, audit)
