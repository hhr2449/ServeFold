"""Exact deadline sensitivity of paired compare_arrivals studies. No simulation."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path


def load_arms(tables):
    """Read same-baseline propagation tables, in order of action preference."""
    labels, arms = ["base"], []
    for name, path in tables:
        with path.open() as f:
            rows = list(csv.DictReader(f))
        if not rows or any(int(r["id"])!=i for i,r in enumerate(rows)):
            raise ValueError("need a complete propagation table ordered by physical request ID")
        for role in ("base","live","frozen"):
            data = []
            for r in rows:
                at,first,end,pages = (int(r[role+"_"+k]) for k in (
                    "arrival_ns","first_ns","finish_ns","transfer_pages"))
                data.append((first-at,end-at,end,pages))
            if role=="base" and arms:
                if arms[0]!=data:
                    raise ValueError("natural policy outcomes differ between studies")
            else:
                arms.append(data)
        labels.append(name)
    return labels,arms


def inputs(studies):
    reference = None
    for i,root in enumerate(studies,1):
        summary = json.loads((root/"summary.json").read_bytes())
        base = json.loads((root/"base/identity.json").read_bytes())
        path = root/"propagation.csv"
        hashes = summary["sha256"]
        if sha256(path.read_bytes()).hexdigest()!=hashes["propagation"]:
            raise ValueError(f"{root}: propagation digest changed")
        key = hashes["trace"],hashes["binary"],base["tree_contract"]
        if reference is not None and key!=reference:
            raise ValueError("use the same input tree, executable and natural policy settings")
        reference = key
        yield f"action{i}-id{summary['target']}",path


def intervals(arms,axis):
    # Success sets are constant from a breakpoint up to the next one (exclusive).
    changes = {1:[]}
    for a,data in enumerate(arms):
        for i,r in enumerate(data):
            changes.setdefault(max(1,r[axis]),[]).append((a,i))
    bits = [0]*len(arms)
    cuts = sorted(changes)
    for lo,hi in zip(cuts,cuts[1:]+[None]):
        for a,i in changes[lo]:
            bits[a] |= 1<<i
        yield lo,hi,tuple(bits)


def clamp(goal,lo,hi):
    return max(goal,lo) if hi is None else max(lo,min(goal,hi-1))


def analyze(labels,arms,ttft,e2e,percent=95,nearest=False):
    if min(ttft,e2e)<=0 or not 1<=percent<=100:
        raise ValueError("use positive integer deadlines and a required percentage in 1..100")
    n = len(arms[0])
    need = (n*percent+99)//100
    cost = [(max(r[2] for r in data),sum(r[3] for r in data)) for data in arms]
    live = [0,*range(1,len(arms),2)]
    frozen = [0,*range(2,len(arms),2)]

    def choose(counts,indices):
        return min(range(len(labels)),key=lambda k:(-counts[indices[k]],cost[indices[k]]))

    def score(t,e):
        ids = [{i for i,r in enumerate(data) if r[0]<=t and r[1]<=e} for data in arms]
        counts = [len(g) for g in ids]
        x,y = choose(counts,live),choose(counts,frozen)
        a,b,p = ids[live[x]],ids[live[y]],ids[frozen[y]]
        return dict(ttft_ns=t,e2e_ns=e,
                    live_good=[counts[k] for k in live],frozen_good=[counts[k] for k in frozen],
                    live_choice=labels[x],frozen_choice=labels[y],
                    frozen_choice_actual=len(b),lost_count=len(a)-len(b),
                    lost_ids=sorted(a-b),gained_ids=sorted(b-a),
                    false_good_ids=sorted(p-b),false_bad_ids=sorted(b-p),
                    false_accept=len(b)<need<=len(p))

    out = dict(requests=n,needed=need,labels=labels,live_cost=[cost[k] for k in live],
               frozen_cost=[cost[k] for k in frozen],reference=score(ttft,e2e))
    if not nearest:
        return out
    best = {}
    end_ranges = list(intervals(arms,1))
    boxes = 0
    for l,h,first in intervals(arms,0):
        t = clamp(ttft,l,h)
        dt = abs(t-ttft)*e2e
        for r,s,last in end_ranges:
            boxes += 1
            counts = [(x&y).bit_count() for x,y in zip(first,last)]
            a,b = choose(counts,live),choose(counts,frozen)
            actual = counts[live[b]]
            unsafe = actual<need<=counts[frozen[b]]
            if a==b and not unsafe:
                continue
            e = clamp(e2e,r,s)
            de = abs(e-e2e)*ttft
            key = max(dt,de),dt+de,t,e
            for event,occurs in (("switch",a!=b),("loss",counts[live[a]]>actual),("false_accept",unsafe)):
                if occurs and (event not in best or key<best[event][0]):
                    best[event] = key,[l,h],[r,s]
    out["rectangles"] = boxes
    out["nearest"] = answers = dict(switch=None,loss=None,false_accept=None)
    for event,((dist,_,t,e),first,last) in best.items():
        answers[event] = dict(relative_distance=[dist,ttft*e2e],ttft_interval=first,
                              e2e_interval=last,point=score(t,e))
    return out


def run(studies,ttft_ns,e2e_ns,required_percent=95,nearest=False):
    return analyze(*load_arms(inputs(map(Path,studies))),ttft_ns,e2e_ns,required_percent,nearest)


def cli(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("studies",nargs="+",type=Path)
    p.add_argument("--ttft-ns",type=int,required=True)
    p.add_argument("--e2e-ns",type=int,required=True)
    p.add_argument("--required-percent",type=int,default=95)
    p.add_argument("--nearest",action="store_true",help="enumerate all deadline rectangles for small studies")
    print(json.dumps(run(**vars(p.parse_args(argv))),indent=2))


if __name__=="__main__":
    cli(None)
