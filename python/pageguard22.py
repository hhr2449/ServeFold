"""Prospective fast-arm choice for a tight, simultaneous 16-token-page cohort."""
import argparse,json
from pathlib import Path
from specprice22 import feature

def choose(job):
    rows=job["rows"];cap=job["pages"]
    if not 1<=len(rows)<=12 or any(r["step"]!=0 or r["n"]<2 for r in rows):
        return dict(status="refused",reason="arrival_or_limit")
    if len({tuple(r["ids"][:16]) for r in rows})!=len(rows) or sum(len(r["ids"]) for r in rows)>384:
        return dict(status="refused",reason="sharing_or_chunking")
    def demand(progress):return sum((len(r["ids"])+progress(r)+15)//16 for r in rows)
    pre=demand(lambda r:0)
    if cap<pre or cap>288 or any(len(r["ids"])+r["n"]>min(cap*16,2048) for r in rows):
        return dict(status="refused",reason="admission_pressure")
    plain=demand(lambda r:r["n"]-1)
    verify=demand(lambda r:4)
    conflict=sum(feature(r["ids"])=="conflict" for r in rows)
    tight=plain<=cap<verify
    return dict(status="heuristic",pages=cap,prefill=pre,plain=plain,first_verification_bound=verify,
                conflicts=conflict,capacity="0" if tight else "3",
                guarded="0" if tight and 2*conflict>=len(rows) else "3")

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("task",type=Path)
    a=p.parse_args(argv);print(json.dumps(choose(json.loads(a.task.read_text()))))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
