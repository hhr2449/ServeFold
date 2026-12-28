"""Search a bounded family of synthetic routing inputs and independently rerun the first loss."""
import argparse
import csv
import json
from pathlib import Path
import random
import shutil

from api18 import ROOT, save
from compare20 import compare
from online20 import online
from study20 import study
from workload import digest

COMMON = dict(pool=dict(instances=2,batch=4,budget=32,pages=32),
              model="position",admission="grant",apc="on",slo=dict(ttft_ms=25,e2e_ms=100))
CASES = [{"name":"least","route":"least"},
         {"name":"capped","policy":"capped.py","parameters":{"slack":1}}]


def generate(rng):
    rows, t = [], 0
    for i in range(rng.randint(4, 8)):
        if i:
            t += rng.choice((0,1,7,13,21))*1000000
        p, d = rng.choice((17,33,49,65)), rng.choice((1,4,16,32))
        base = rng.randrange(2)*4
        labels = " ".join(str(base+j) for j in range(p//16))
        rows.append((t,p,d,labels))
    return rows


def write_trace(path, rows):
    with path.open("x", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(("arrival_ns","input_length","output_length","prefix"))
        writer.writerows(rows)


def total(folder):
    with (folder/"requests.csv").open() as f:
        return sum(int(r["finish"])-int(r["send"]) for r in csv.DictReader(f))


def evaluate(folder, rows, seed, common):
    trace = folder/"workload.csv"
    folder.mkdir()
    write_trace(trace, rows)
    scores = {}
    for case in CASES:
        cfg = dict(common, seed=seed, **{k:v for k,v in case.items() if k!="name"})
        if "policy" in cfg:
            cfg["policy"] = str(folder.parent/"capped.py")
        out = folder/case["name"]
        m = online(cfg, trace, out)["metrics"]
        scores[case["name"]] = dict(p90=m["p90_e2e_ns"], sum=total(out), hit=m["hit_tokens"])
    first = None
    with (folder/"least/decisions.csv").open() as a, (folder/"capped/decisions.csv").open() as b:
        for x,y in zip(csv.DictReader(a),csv.DictReader(b),strict=True):
            if x["id"] != y["id"] or x["send_ns"] != y["send_ns"]:
                raise ValueError("unpaired dispatch input")
            if x["actual_instance"]!=y["actual_instance"] and first is None:
                first = dict(id=int(y["id"]), least=int(x["actual_instance"]),
                             capped=int(y["actual_instance"]), visible=int(y["visible_prefix_pages"]))
    a,b = scores["least"],scores["capped"]
    qualifies = bool(first and first["visible"]>0 and
                     100*b["p90"]>105*a["p90"] and b["sum"]>a["sum"])
    return dict(trace=digest(trace),scores=scores,first=first,qualifies=qualifies)


def counterexample(out, *, seed=20, limit=64, batch=4):
    """Find a strictly slower run with a positive visible prefix, retaining every attempted input."""
    if type(seed) is not int or type(limit) is not int or not 1<=limit<=64:
        raise ValueError("use an integer seed and 1 to 64 attempts")
    if type(batch) is not int or batch not in (1,4):
        raise ValueError("choose batch 1 for serialized or 4 for concurrent service")
    common = dict(COMMON, pool=dict(COMMON["pool"],batch=batch))
    out = Path(out).resolve()
    out.mkdir(parents=True)
    policy = out/"capped.py"
    shutil.copyfile(ROOT/"examples/online20/capped.py",policy)
    summary = dict(seed=seed,limit=limit,common=common,policy_sha256=digest(policy),status="not_found",attempts=[])
    rng = random.Random(seed)
    for attempt in range(1,limit+1):
        folder = out/f"case-{attempt:03d}"
        row = evaluate(folder, generate(rng), seed, common)
        summary["attempts"].append(row)
        if not row["qualifies"]:
            continue
        fresh = random.Random(seed)
        for _ in range(attempt):
            rows = generate(fresh)
        write_trace(out/"witness.csv",rows)
        if digest(out/"witness.csv")!=row["trace"]:
            raise ValueError("witness regeneration failed")
        choice = row["first"]
        config = dict(seed=seed,trace="witness.csv",common=common,cases=CASES,events=True,
                      intervention=dict(case="capped",id=choice["id"],instance=choice["least"]))
        save(out/"witness.json",config)
        observed = study(out/"witness.json",out/"rerun")
        for name in row["scores"]:
            actual = out/"rerun/cells"/name
            for file in ("requests.csv","decisions.csv"):
                if digest(actual/file)!=digest(folder/name/file):
                    raise ValueError(f"witness differs on {name}/{file}")
        report = compare(out/"rerun/cells/least",out/"rerun/cells/capped",out/"impact",**COMMON["slo"])
        forced = out/"rerun/control/alternate"
        summary.update(status="reproduced", case=attempt, intervention=observed["intervention"],
                       paired_effect=report["effect"], crossing=report["crossing"],
                       single_change_restores_all=digest(forced/"requests.csv")==digest(folder/"least/requests.csv"),
                       after_change_sum=total(forced))
        break
    save(out/"search.json",summary)
    return summary


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold counterexample",description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--seed",type=int,default=20)
    parser.add_argument("--limit",type=int,default=64)
    parser.add_argument("--batch",type=int,choices=(1,4),default=4)
    try:
        r = counterexample(**vars(parser.parse_args(argv)))
        print(json.dumps(dict(status=r["status"],tested=len(r["attempts"]),case=r.get("case"))))
    except (OSError,ValueError,RuntimeError) as err:
        parser.error(str(err))
