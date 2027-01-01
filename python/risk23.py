"""Sensitivity to paired stage residuals. No independent per-stage draws."""
from queue23 import select,RULES
from device23 import STAGES

def shifts(model):
    for case in model["stress"]:
        anchors=[]
        for a,delta in zip(model["anchors"],case[:2],strict=True):
            anchors.append(dict(kv=a["kv"],**{s:a[s]+delta[s] for s in STAGES}))
        local=[dict(tokens=a["tokens"],**{s:a[s]+d for s,d in case[2].items()}) for a in model["local"]]
        yield model|dict(anchors=anchors,local=local)

def sensitivity(model,case):
    central=select(model,case)
    if central["status"]=="refused":return central
    scenarios=[select(m,case) for m in shifts(model)]
    rows={}
    for rule in RULES:
        v=[s["arms"][rule] for s in scenarios]
        margins=[min(case["ttft_ns"]-max(a["ttft"]),case["e2e_ns"]-max(a["e2e"])) for a in v]
        rows[rule]=dict(failed=sum(x<0 for x in margins),min_slack_ns=min(margins),
            max_slack_ns=max(margins),winner=sum(s["rank"]==rule for s in scenarios),
            orders=sorted(set(tuple(x["paths"][rule]["order"]) for x in scenarios)))
    priority=sorted(RULES,key=lambda r:(len(central["arms"][r]["bad"]),central["arms"][r]["priority"]))
    candidate=next((r for r in priority if rows[r]["failed"]==0 and not central["arms"][r]["bad"]),None)
    return dict(status="sensitivity",central=central["deploy"],rank=central["rank"],
          robust=candidate,scenarios=len(scenarios),details=rows)

def cli(argv):
    import json,argparse
    from pathlib import Path
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("model",type=Path);p.add_argument("case",type=Path)
    a=p.parse_args(argv)
    print(json.dumps(sensitivity(json.loads(a.model.read_bytes()),json.loads(a.case.read_bytes()))))
    return 0

if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
