"""Select two-request generation using request zero's own calibration, in ns."""
import argparse
import json
from pathlib import Path
from timing22 import calibrate, choose, observations, predict, read

def prepare(capture):
    model=calibrate(capture)
    # Keep request zero separate from the later, often warm, serial invocation.
    for key,item in read(capture).items():
        if key=="done":continue
        for sample in item["rows"]:
            row=next(c for c in model["groups"][key]["cells"][sample["arm"]] if c["p"]==sample["p"])
            row["first0"]=observations(sample)["first"][0]
    return model

def recommend(model,group,device,p,n,deadline_ns,rule="first_only"):
    estimate=predict(model,group,device,p,n)
    if estimate["status"]=="refused":return estimate
    if rule not in ("first_only","neighbors","all_max","original"):
        raise ValueError("unknown calibration rule")
    predicted=estimate["arms"]
    admissions={}
    for arm,row in predicted.items():
        cells={r["p"]:r["first0"] for r in model["groups"][group]["cells"][arm]}
        xs=[a for a,_ in estimate["support"][arm]]
        a,b=xs[0],xs[-1]
        center=cells[a] if a==b else round(cells[a]+(p-a)*(cells[b]-cells[a])/(b-a))
        admissions[arm]=dict(first_only=center,neighbors=max(cells[a],cells[b]),
                             all_max=max(cells.values()),original=row["first"][0])[rule]
    checked={k:dict(first=[admissions[k]],last=r["last"]) for k,r in predicted.items()}
    answer=choose(checked,deadline_ns)
    return dict(estimate,admission_ns=admissions,rule=rule,first_limit_ns=deadline_ns,choice=answer,
                feasible=answer is not None,scope="predicted first response of request zero")

def cli(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture",type=Path)
    parser.add_argument("group");parser.add_argument("device")
    parser.add_argument("prompt",type=int);parser.add_argument("outputs",type=int)
    parser.add_argument("--first-ns",type=int,required=True)
    parser.add_argument("--rule",choices=["first_only","neighbors","original","all_max"],default="first_only")
    a=parser.parse_args(argv)
    result=recommend(prepare(a.capture),a.group,a.device,a.prompt,a.outputs,a.first_ns,a.rule)
    print(json.dumps(result,sort_keys=True))
    return 0
if __name__=="__main__":
    import sys
    raise SystemExit(cli(sys.argv[1:]))
