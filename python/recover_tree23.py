"""Recover a J1 intervention ranking from existing, trusted frozen controls."""
import argparse
import json
from pathlib import Path
import shutil
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from api18 import load_config
from parents23 import rows, save
from workload import digest
import check_tree23
import j1_23 as j1


def read_arm(config):
    cfg = load_config(config)
    folder = config.with_suffix("")
    info = json.loads((folder/"identity.json").read_bytes())
    if "tree_tables" not in info:
        raise ValueError(f"{folder}: unbound tree records, rerun the original J1 controls before recovery")
    trace = config.parent/cfg["trace"]
    if (trace.suffix!=".kvt" or digest(trace)!=info["trace"] or digest(config)!=info["config"]
            or digest(j1.BINARY)!=info["binary"] or digest(folder/"arrivals.csv")!=info["arrivals_sha256"]
            or cfg.get("cancel_ns") or cfg.get("arrivals")!=info.get("arrivals")):
        raise ValueError(f"{config}: need the original J1 KVT, config, executable and uncancelled tree")
    return cfg,folder,info


def score(arm,t,e):
    totals = json.loads((arm/"summary.json").read_bytes())
    good = []
    n = finish = 0
    for row in rows(arm/"requests.csv"):
        if row["status"]!="ok":
            raise ValueError("all candidates must have completed fully")
        at,first,end = (int(row[k]) for k in ("arrival_ns","first_ns","finish_ns"))
        if first-at<=t and end-at<=e:
            good.append(int(row["id"]))
        n += 1
        finish = max(finish,end)
    if n!=totals["completed"] or n!=totals["requests"] or finish!=totals["drained_ns"]:
        raise ValueError("inconsistent request and summary records")
    return dict(good=len(good),passed=sorted(good),drain_ns=finish,paid_bytes=totals["paid_bytes"],
                requests_sha256=digest(arm/"requests.csv"),summary_sha256=digest(arm/"summary.json"))


def run(baseline,candidates,out,ttft_ns,e2e_ns,required_percent=95,ids=None):
    j1.number(ttft_ns,1,2**63-1)
    j1.number(e2e_ns,1,2**63-1)
    j1.number(required_percent,1,100)
    baseline,out = Path(baseline),Path(out)
    spec,base,identity = read_arm(baseline)
    if spec["arrivals"]!="parents" or "override" in spec:
        raise ValueError("baseline must be a natural parents run")
    reference = digest(base/"identity.json")
    plans = []
    for path in candidates:
        cfg,folder,info = read_arm(Path(path))
        if (cfg["arrivals"]!="frozen" or "override" not in cfg or info["frozen_from"]!=reference
                or info["tree_contract"]!=identity["tree_contract"] or info["trace"]!=identity["trace"]):
            raise ValueError(f"{path}: not a frozen intervention of this baseline")
        plans.append((cfg,folder))
    out.mkdir(parents=True)
    tree = out/"input.kvt"
    shutil.copyfile(baseline.parent/spec["trace"],tree)
    natural = score(base,ttft_ns,e2e_ns)
    checked = check_tree23.run(tree,base,out/"base-audit",ids=ids)
    if checked["verdict"]!="consistent":
        raise ValueError("natural baseline is inconsistent")
    n = checked["requests"]
    needed = (n*required_percent+99)//100
    entries = [dict(index=0,method="natural",frozen=natural,actual=natural)]
    for i,(cfg,folder) in enumerate(plans,1):
        before = score(folder,ttft_ns,e2e_ns)
        report = check_tree23.run(tree,folder,out/f"audit-{i}",ids=ids)
        if report["scope"]!="native_tree":
            raise ValueError(f"{folder}: cannot reuse an override or score with remapped physical request IDs")
        method = "reuse"
        after = before
        if report["verdict"]!="consistent":
            method = "rerun"
            plan = out/f"live-{i}.json"
            save(plan,spec|dict(trace=tree.name,override=cfg["override"]))
            result = out/f"live-{i}"
            j1.run(plan,result)
            after = score(result,ttft_ns,e2e_ns)
        entries.append(dict(index=i,override=cfg["override"],method=method,
                            first=report["first_dispatch_difference"],frozen=before,actual=after))
    def choose(mode):
        def order(r):
            d = r[mode]
            return (-d["good"],d["drain_ns"],d["paid_bytes"])
        return min(entries,key=order)
    old,new = choose("frozen"),choose("actual")
    prior,final = (set(x["actual"]["passed"]) for x in (old,new))
    report = dict(ttft_ns=ttft_ns,e2e_ns=e2e_ns,requests=n,needed=needed,
                  policy="max_joint_then_drain_then_paid_bytes",baseline_identity=reference,
                  candidates=entries,frozen_choice=old["index"],choice=new["index"],
                  feasible=len(final)>=needed,restored=sorted(final-prior),lost=sorted(prior-final))
    save(out/"summary.json",report)
    return report


def cli(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline",type=Path)
    p.add_argument("candidates",nargs="+",type=Path)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--ttft-ns",type=int,required=True)
    p.add_argument("--e2e-ns",type=int,required=True)
    p.add_argument("--required-percent",type=int,default=95)
    p.add_argument("--ids",type=Path)
    print(json.dumps(run(**vars(p.parse_args(argv))),indent=2))


if __name__=="__main__":
    cli(None)
