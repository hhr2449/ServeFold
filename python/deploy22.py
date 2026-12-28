"""One-device page recommendation from four independent cost rules. Labels are opened separately."""
import argparse,json,tempfile,hashlib
from pathlib import Path
from free22 import domain,export,recommend,score,MODES
from device22 import digest

def fingerprint(task):
    return hashlib.sha256(json.dumps({k:task[k] for k in ("device","rows","pages")},sort_keys=True,separators=(",",":")).encode()).hexdigest()

def panel(profiles,task,binary):
    if set(profiles)!=set(MODES):raise ValueError("four frozen profiles required")
    if task.get("require_equal_output"):return dict(status="refused",reason="unpredicted_token_identity")
    reference=profiles["residual"]
    for rule,m in profiles.items():
        if m["mode"]!=rule or any(m[k]!=reference[k] for k in ("engine","alias","training","device","prior")):
            raise ValueError("incompatible cost evidence")
    if task.get("engine",reference["engine"])!=reference["engine"]:return dict(status="refused",reason="different_stack")
    rows=task["rows"];pages=task["pages"]
    reason=domain(reference,task["device"],rows,pages)
    if reason:return dict(status="refused",reason=reason)
    if not set(pages)<={144,216,288}:return dict(status="refused",reason="not_a_validated_capacity")
    if max(p+n for _,p,n,_ in rows)>16*(min(pages)-1):return dict(status="refused",reason="insufficient_pages")
    result={}
    with tempfile.TemporaryDirectory() as tmp:
        for rule,m in profiles.items():
            root=Path(tmp)/rule;root.mkdir()
            export(m,root/"step.bin")
            (root/"model.json").write_text(json.dumps(m))
            a=recommend(root,task["device"],rows,pages,task["ttft_ns"],task["e2e_ns"],binary)
            result[rule]=a["candidates"]
    choices={r:min((int(c) for c,v in u.items() if v["joint"]),default=None) for r,u in result.items()}
    valid=sorted(c for c in pages if all(q[str(c)]["joint"] for q in result.values()))
    status="recommended" if valid else "no_predicted_solution" if not any(choices.values()) else "abstained"
    return dict(status=status,choice=valid[0] if valid else None,common=valid,models=result,
                choices=choices,task=fingerprint(task),binary=digest(binary),training=reference["training"],
                objectives=[task["ttft_ns"],task["e2e_ns"]],requires_same_output=False)

def judge(decision,holdout):
    r=holdout["runs"].get(decision["task"])
    if r is None:return dict(status="refused",reason="no_matching_capture")
    actual={cap:score(v,*decision["objectives"]) for cap,v in r["times"].items()}
    feasible=sorted(int(c) for c,v in actual.items() if v["joint"])
    best=feasible[0] if feasible else None
    def assess(c):
        return dict(choice=c,correct=c==best,unsafe=c is not None and c not in feasible,miss=c is None and best is not None,
            extra=c-best if c in feasible else None,saved=max(map(int,actual))-c if c in feasible else None,
            different_outputs_vs_288=r["different"].get(str(c)))
    return dict(status="device_evidence",source=r["capture"],name=r["name"],measured=actual,feasible=feasible,best=best,
        models={m:assess(c) for m,c in decision["choices"].items()},selected=assess(decision["choice"]))

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    s=p.add_subparsers(dest="command",required=True)
    run=s.add_parser("select");run.add_argument("profiles",type=Path);run.add_argument("task",type=Path)
    run.add_argument("--binary",type=Path,default=Path(__file__).resolve().parents[1]/"bin/servefold-H")
    run.add_argument("--out",type=Path)
    check=s.add_parser("judge");check.add_argument("decision",type=Path);check.add_argument("labels",type=Path)
    a=p.parse_args(argv)
    if a.command=="select":
        z=panel(json.loads(a.profiles.read_text()),json.loads(a.task.read_text()),a.binary)
        if a.out:
            with a.out.open("x") as f:json.dump(z,f)
    else:
        d=json.loads(a.decision.read_text())
        if d["status"]=="refused":raise ValueError("outside decision domain")
        z=judge(d,json.loads(a.labels.read_text()))
    print(json.dumps(z))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
