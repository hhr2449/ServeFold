"""Exact one-move SLO certificate for a closed, isolated two-request episode.

A starts at zero in an empty instance, B arrives later and sees A unfinished.
Both machines otherwise idle. The shared prefix is fixed (no extension by
sampled tokens). Position clock, P16, batch >=2 and token budget 768.
Lengths below are contractual output ceilings, never realized responses.
"""
from bisect import bisect_left,bisect_right
import argparse
import json

def price(x):
    return 40_000*x+x*(x+1)//2

def alone(p,d):
    return 5_000_000*d+price(p+d-1)

def contexts(a,b,t,h,limit_a,limit_b,pages):
    if not (0<a<=768 and 0<b<=768 and t>0 and h>0 and 16*h<=min(a,b-1)
            and limit_a>0 and limit_b>0):
        return None
    if (a+limit_a+14)//16+(b+limit_b+14)//16>pages or max(a+limit_a,b+limit_b)>262144:
        return None
    launched=1+bisect_left(range(1,limit_a+1),t,key=lambda d:alone(a,d))
    if launched>limit_a or alone(a,limit_a)<=t:
        return None
    wait=alone(a,launched)-t
    lower=launched+int(wait==0)
    return launched,lower,wait

def close_pair(a,b,h,m,wait,u,v):
    # u and v are hypothetical support points evaluated offline.
    overlap=min(u-m,v)
    first_slot=a+m-1
    add_a=price(b+overlap-1)-price(h*16) if overlap else 0
    add_b=price(first_slot+overlap)-price(first_slot)
    start_b=wait+alone(b,1)-price(h*16)
    return dict(a=alone(a,u)+add_a,b=wait+alone(b,v)-price(h*16)+add_b,
                first_b=start_b+(40_000+first_slot+1 if overlap else 0),
                separate_a=alone(a,u),separate_b=alone(b,v),separate_first_b=alone(b,1))

def recommend(a,b,t,h,limit_a,limit_b,*,closed=False,pages=32768,
              ttft_ns=250_000_000,e2e_ns=5_000_000_000):
    if not closed:
        return dict(action=None,reason='open_workload')
    state=contexts(a,b,t,h,limit_a,limit_b,pages)
    if state is None:
        return dict(action=None,reason='outside_contract')
    m,lower,wait=state
    if alone(b,1)>ttft_ns or alone(b,limit_b)>e2e_ns:
        return dict(action=None,reason='newcomer_not_protected')
    # Separating never delays A. At fixed v=max, the last u for which
    # A would pass alone maximizes the chance that A loses eligibility.
    last=bisect_right(range(1,limit_a+1),e2e_ns,key=lambda d:alone(a,d))
    witnesses=[]
    if last>=lower and alone(a,1)<=ttft_ns:
        x=close_pair(a,b,h,m,wait,last,limit_b)
        if x['a']>e2e_ns:
            witnesses.append(dict(person='incumbent',a_output=last,b_output=limit_b,**x))
    y=close_pair(a,b,h,m,wait,limit_a,limit_b)
    if y['first_b']>ttft_ns or y['b']>e2e_ns:
        witnesses.append(dict(person='newcomer',a_output=limit_a,b_output=limit_b,**y))
    z=close_pair(a,b,h,m,wait,lower,1)
    return dict(action=1 if witnesses else None,
        reason='weak_joint_dominance' if witnesses else 'no_strict_slo_gain',
        incumbent_min_output=lower,launched=m,wait_ns=wait,extra_misses_upper=0,
        newcomer_worst_delay_ns=z['separate_b']-z['b'],witnesses=witnesses)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('a','b','t','h','limit_a','limit_b'):
        p.add_argument(k,type=int)
    p.add_argument('--closed',action='store_true')
    print(json.dumps(recommend(**vars(p.parse_args())),indent=2))
