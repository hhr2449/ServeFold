"""Run an offline capacity decision with a stated evidence goal and acquisition cost."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

APP = Path(__file__).resolve().parents[2] / "python/capacity24.py"


def run(args):
    out = args.out
    out.mkdir(parents=True)
    stages = []
    batches = {}
    previous = None
    remaining = args.budget
    last = None

    def stage(method, candidate=None):
        nonlocal previous, remaining, last
        label = f"{len(stages)+1:02d}-{method}"
        path = out/(label+".json")
        cmd = [sys.executable,"-IB",APP,args.config,path,"--cli",args.cli,
               "--batch","--implementation",args.implementation,"--method",method,
               "--percent",str(args.percent)]
        if args.replicate:
            cmd.append("--replicate")
        if candidate:
            cmd.extend(["--candidate",candidate])
        if previous:
            cmd.extend(["--resume",previous])
        purchase = method in ("common","own")
        if not purchase:
            cmd.extend(["--budget",str(remaining)])
        if args.audit:
            cmd.extend(["--retain",out/label])
        subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL)
        last = json.loads(path.read_bytes())
        previous = path
        for i,round_tags in enumerate(last["rounds"]):
            for tag in round_tags:
                batches[tag] = Path(label)/str(i)/"out"
        d = last["decision"]
        if not purchase:
            remaining -= d["closed"]
        stages.append(dict(method=method,closed=d["closed"],frozen=d["frozen"],
                           choice=d["choice"],status=d["status"],queries=d["queries"],
                           verification=d.get("verification")))

    def satisfied():
        status = stages[-1]["status"]
        return (status in ("optimal","no_solution")
                or status=="minimum_size" and args.goal!="optimal"
                or status=="feasible" and args.goal=="feasible")

    if args.candidate:
        stage("probe",args.candidate)
    else:
        stage(args.nominate)
        if stages[-1]["choice"]:
            stage("verify")
    if remaining and args.fallback and not stages[-1]["choice"] and stages[-1]["status"]!="no_solution":
        stage("probe",args.fallback)
    if remaining and not satisfied():
        stage("exact" if args.goal=="optimal" else "first")

    d = last["decision"]
    selected = d["choice"]
    summary = dict(base_sha256=last["base_sha256"],runtime=last["runtime"],goal=args.goal,
                   satisfied=satisfied(),choice=selected,status=d["status"],unchecked=d["unchecked"],
                   shortlist_closed=0 if args.candidate else stages[0]["closed"],
                   shortlist_frozen=0 if args.candidate else stages[0]["frozen"],
                   live_budget=args.budget,live_used=args.budget-remaining,
                   audit_calls=0,stages=stages,last_receipt=previous.name)
    if selected:
        summary["selected"] = d["selected"]
        if args.audit:
            tag = selected+"-live"
            folder = batches[tag]
            subprocess.run([args.cli,"study24","replay",out/folder,"--arm",tag,"--out",out/"audit"],
                           check=True,stdout=subprocess.DEVNULL)
            summary.update(audit_calls=1,selected_batch=str(folder),
                           audit=json.loads((out/"audit/audit.json").read_bytes())["status"])
    with (out/"decision.json").open("x",encoding="utf8") as f:
        json.dump(summary,f,ensure_ascii=False,indent=2)
        f.write("\n")
    return {k:v for k,v in summary.items() if k not in
            ("selected","runtime","stages","unchecked","base_sha256")}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--cli",type=Path,required=True)
    start = p.add_mutually_exclusive_group()
    start.add_argument("--candidate",help="start with one historical or user-selected action")
    start.add_argument("--nominate",choices=("common","own"),default="common",
                       help="generate a new nomination, charging every reference and frozen arm")
    p.add_argument("--fallback",help="one named action to try when no feasible action is known")
    p.add_argument("--goal",choices=("feasible","minimum","optimal"),default="minimum")
    p.add_argument("--budget",type=int,required=True,help="additional live evaluations after nomination")
    p.add_argument("--percent",type=int,default=95)
    p.add_argument("--replicate",action="store_true")
    p.add_argument("--implementation",choices=("plain","fast"),default="fast")
    p.add_argument("--audit",action="store_true",help="retain native batches and replay the selected live arm")
    args = p.parse_args()
    if args.budget < 1 or not 1 <= args.percent <= 100:
        p.error("require a positive verification budget and percent in 1..100")
    try:
        print(json.dumps(run(args)))
    except (OSError,subprocess.CalledProcessError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
