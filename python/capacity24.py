"""Plan the smallest split deployment with a finite number of live24 executions."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import runpy
import subprocess
import tempfile

choice = runpy.run_path(str(Path(__file__).with_name("choice24.py")))
check, digest, write = (choice[k] for k in ("check", "digest", "write"))
SCHEMA = "ServeFold.capacity24/1"
ANCHOR = "2P2D-least"
SIZES = [(1,1),(1,2),(2,1),(2,2),(1,3),(3,1)]
METHODS = ("exact","first","ladder","full","own","common","catalog","verify","probe")


def prepare(cfg, replicate):
    check(cfg["schema"] == "ServeFold.live24/1" and cfg.get("deployment","split") == "split"
          and cfg.get("route","least") == "least" and "compare" not in cfg
          and "override" not in cfg and "pricing" not in cfg, "use a fixed-price split least base")
    check(cfg["requests"] and all(set(r) <= {"id","p","d","keys","parents","floor_ns"}
          for r in cfg["requests"]), "use one model request per user, no tools, retries or cancels")
    check(min(cfg["slo"]["ttft_ns"],cfg["slo"]["e2e_ns"]) > 0, "require positive joint SLO")
    cfg = dict(cfg)
    for key in ("p","d"):
        pool = cfg[key]
        check(bool(pool), "both pools are required")
        if replicate:
            check(all(row == pool[0] for row in pool), "--replicate requires homogeneous pools")
            cfg[key] = pool[:3] + [pool[0]] * max(0, 3-len(pool))
    return cfg


def grid(cfg):
    return {f"{p}P{d}D-{act}": (p,d,act) for p,d in SIZES
            if p <= len(cfg["p"]) and d <= len(cfg["d"])
            for act in (["least"] if p == 1 else ["least","prefix","move"])}


def template(cfg, meta):
    p,d,action = meta
    result = dict(p=cfg["p"][:p],d=cfg["d"][:d],route="prefix" if action=="prefix" else "least")
    if action == "move":
        result["override"] = dict(id=cfg["requests"][0]["id"],attempt=0,p=1)
    return result


def key(name, method):
    if method == "common" and not name.startswith("2P2D-"):
        return name+"-common"
    if method in ("own","common") and not name.endswith("-least"):
        return name+"-own"
    return name+"-live"


def anchor(tag):
    name, kind = tag.rsplit("-",1)
    if kind == "live":
        return None
    return (ANCHOR if kind == "common" else name.split("-")[0]+"-least")+"-live"


def order(candidates, method):
    if method in ("common","catalog"):
        check(ANCHOR in candidates, "common reference requires at least 2P2D")
    if method == "catalog":
        return list(dict.fromkeys(key(n,m) for m in ("full","own","common") for n in candidates))
    if method in ("common","own"):
        tags = [key(n,method) for n in candidates]
        return sorted(tags,key=lambda t: anchor(t) is not None)
    return [key(n,method) for n,(p,_,_) in candidates.items() if method != "ladder" or p==1]


def decide(candidates, method, budget, acquire, prior=None):
    """Only acquire() sees the execution source. Rounds cannot inspect unrevealed scores."""
    plan = order(candidates,method)
    known = {} if prior is None else dict(prior)
    if known:
        check(method in ("exact","first","full") and set(known) <= set(plan),
              "resume only supports live scores with exact, first or full")
    required = len(plan)-len(known)
    budget = required if budget is None else budget
    check(budget > 0 or budget==0 and known, "zero budget requires prior live results")
    stages = []
    if method in ("full","own","common","catalog"):
        check(budget >= required, f"{method} needs {required} new executions")
        stages = [plan]
    elif method == "exact":
        for count in (2,3,4):
            stage = [tag for tag in plan if sum(candidates[tag[:-5]][:2]) == count]
            if stage:
                stages.append(stage)
    elif method == "first" and known:
        # A verified action already proves feasibility for its entire size tier.
        limit = min((r["resources"] for r in known.values() if r["eligible"]), default=None)
        stages = [[tag] for tag in plan if limit is None or sum(candidates[tag[:-5]][:2]) < limit]
    else:
        stages = [[tag] for tag in plan]
    seen, scores = [], dict(known)
    for stage in stages:
        todo = [t for t in stage if t not in known]
        take = todo[:budget-len(seen)]
        if take:
            scores.update(acquire(take))
            seen.extend(take)
        if len(take) < len(todo) or any(scores[t]["eligible"] for t in stage):
            break
    ranked = {n:scores[key(n,method)] for n in candidates if key(n,method) in scores}
    winner = choice["choose"](ranked.values())
    live = {n for n in candidates if n+"-live" in scores}
    if winner is None:
        status = "no_solution" if len(live)==len(candidates) else "no_verified_choice"
        missing = [n for n in candidates if n not in live]
    else:
        size = ranked[winner]["resources"]
        missing = [n for n,(p,d,_) in candidates.items() if n not in live and p+d <= size]
        if winner not in live:
            status = "prediction"
        elif any(sum(candidates[n][:2]) < size for n in missing):
            status = "feasible"
        elif missing:
            status = "minimum_size"
        else:
            status = "optimal"
    return dict(method=method,budget=budget,choice=winner,status=status,unchecked=missing,
                closed=sum(t.endswith("-live") for t in seen),frozen=sum(not t.endswith("-live") for t in seen),
                reused=list(known),queries=seen,selected=ranked.get(winner))

def plan_batch(cfg, candidates, tags):
    jobs = []
    for tag in tags:
        name = tag.rsplit("-",1)[0]
        job = {"name":tag, "set":template(cfg,candidates[name])}
        old = anchor(tag)
        if old:
            job["freeze_from"] = old
        jobs.append(job)
    return dict(schema="ServeFold.batch24/1",base=cfg,candidates=jobs)


def freeze(cfg, people):
    requests = []
    for r in cfg["requests"]:
        fixed = dict(r,floor_ns=people[r["id"]]["arrival"])
        fixed.pop("parents",None)
        requests.append(fixed)
    return dict(cfg,requests=requests)


def execute(cli, plan, folder, batch, implementation):
    """Returns raw arm receipts, preserving the batch order and each arm's actual clock."""
    result = {}
    if batch:
        spec = folder/"batch.json"
        write(spec,plan)
        subprocess.run([cli,"batch24","--config",spec,"--out",folder/"out","--implementation",implementation],
                       check=True,stdout=subprocess.DEVNULL)
    for job in plan["candidates"]:
        tag = job["name"]
        cfg = dict(plan["base"],**job["set"])
        if "freeze_from" in job:
            cfg = freeze(cfg,result[job["freeze_from"]]["people"])
        if batch:
            out = folder/"out"/"arms"/tag
        else:
            spec, out = folder/(tag+".json"), folder/tag
            write(spec,cfg)
            subprocess.run([cli,"live24","--config",spec,"--out",out,"--implementation",implementation],
                           check=True,stdout=subprocess.DEVNULL)
        result[tag] = choice["collect"](out,cfg)
    return result


def inspect(cfg, candidates, tag, row, receipts, percent):
    name, kind = tag.rsplit("-",1)
    p,d,action = candidates[name]
    graph = choice["limits"](cfg)
    when = choice["timing"](graph,row["people"])
    old = anchor(tag)
    if old:
        base = receipts[old]["people"]
        check(all(x["arrival"]==base[k]["arrival"] for k,x in row["people"].items()),
              f"{tag}: reference clock mismatch")
    else:
        check(when["kind"]=="exact", f"{tag}: original release constraints violated")
    scored = choice["score"](dict(row,name=name,p=p,d=d,action=action,clock=kind),
                             cfg["slo"]["ttft_ns"],cfg["slo"]["e2e_ns"],percent)
    scored["release"] = when
    return scored


def load_receipt(path):
    previous = json.loads(path.read_bytes())
    check(previous["schema"] == SCHEMA, "not a capacity24 receipt")
    if "receipt_sha256" in previous:
        expected = previous.pop("receipt_sha256")
        check(digest(previous) == expected, "receipt contents changed")
    return previous


def checked_arm(previous, candidates, tag):
    name,clock = tag.rsplit("-",1)
    p,d,action = candidates[name]
    row = previous["arms"][tag]
    check(previous["runtime"] == dict(build=row["build"],version=row["version"]) and
          row["files"]["config.json"] == row["config_sha256"], f"{tag}: inconsistent runtime or config")
    check(all(-1 <= r["p"] < p and -1 <= r["d"] < d for r in row["people"].values()),
          f"{tag}: worker outside deployment")
    slo = previous["slo"]
    actual = choice["score"](dict(row,name=name,p=p,d=d,action=action,clock=clock),
                             slo["ttft_ns"],slo["e2e_ns"],previous["percent"])
    check(all(previous["scores"][tag][k]==v for k,v in actual.items()),
          f"{tag}: stored score disagrees with recorded users")
    return row


def run(args):
    cfg = prepare(json.loads(args.config.read_text(encoding="utf-8-sig")),args.replicate)
    candidates = grid(cfg)
    check(1 <= args.percent <= 100,"percent must be 1..100")
    check(not args.out.exists(),"use a new output path")
    result = dict(schema=SCHEMA,base_sha256=digest(cfg),candidates=candidates,
                  slo=cfg["slo"],percent=args.percent,rounds=[],arms={},scores={})
    protocol = {k:v for k,v in cfg.items() if k not in ("requests","source")}
    result["protocol_sha256"] = digest([protocol,candidates,args.percent])
    result["requests_sha256"] = digest(cfg["requests"])
    if args.history:
        observed, training, runtime = [], [], None
        used = {result["requests_sha256"]}
        for path in args.history:
            old = load_receipt(path)
            check(old["protocol_sha256"] == result["protocol_sha256"] and old["slo"]==cfg["slo"]
                  and old["percent"]==args.percent,
                  "history requires the same prices, deployment grid, settings and SLO")
            check(old["requests_sha256"] not in used, "duplicate or target workload in history")
            used.add(old["requests_sha256"])
            if runtime is None:
                runtime = old["runtime"]
            check(old["runtime"] == runtime, "mixed history versions")
            scores = old["scores"]
            check(all(n+"-live" in scores for n in candidates), "history needs all live candidates")
            users = [checked_arm(old,candidates,n+"-live")["people"].keys() for n in candidates]
            check(all(ids==users[0] for ids in users), "history mixes different request sets")
            observed.append(dict(candidates={n:dict(live=scores[n+"-live"]) for n in candidates}))
            training.append(old["base_sha256"])
        selected = choice["select_all"](observed)
        answer = dict(method="history",choice=selected,status="prediction" if selected else "no_common_choice",
                      closed=0,frozen=0,training_closed=len(observed)*len(candidates))
        result.update(mode="history",decision=answer,history=training,training_runtime=runtime)
        write(args.out,result)
        return answer
    def archive_at(path):
        archive = load_receipt(path)
        check(archive["base_sha256"] == result["base_sha256"] and archive["slo"]==cfg["slo"]
              and archive["requests_sha256"]==result["requests_sha256"],
              "replay needs exactly the same graph, users, pools and parameters")
        return archive

    def include(rows):
        scores = {}
        for tag,row in rows.items():
            identity = dict(build=row["build"],version=row["version"])
            check(result.setdefault("runtime",identity)==identity,"mixed versions")
            scores[tag] = inspect(cfg,candidates,tag,row,result["arms"],args.percent)
            result["arms"][tag] = row
        result["scores"].update(scores)
        return scores

    prior = {}
    if args.resume:
        previous = archive_at(args.resume)
        prior = include({k:checked_arm(previous,candidates,k) for k in previous["arms"] if k.endswith("-live")})
        check(prior,"no live results to resume")
        result["prior"] = dict(receipt_sha256=digest(previous),closed=len(prior),
                               ignored_frozen=len(previous["arms"])-len(prior))
    if args.replay:
        archive = archive_at(args.replay)

    def acquire(tags):
        if args.replay:
            rows = {t:checked_arm(archive,candidates,t) for t in tags}
        else:
            plan = plan_batch(cfg,candidates,tags)
            if args.retain:
                subdir = args.retain / str(len(result["rounds"]))
                subdir.mkdir(parents=True)
            with (nullcontext(subdir) if args.retain else tempfile.TemporaryDirectory(prefix="capacity24-")) as path:
                rows = execute(args.cli.resolve(),plan,Path(path),args.batch,args.implementation)
        result["rounds"].append(tags)
        return include(rows)

    if args.method in ("verify","probe"):
        name = args.candidate if args.method=="probe" else previous["decision"]["choice"]
        check(name in candidates, "expected a candidate in the base deployment grid")
        if args.method=="verify":
            check(previous["percent"] == args.percent, "verify requires the same percent")
            selected = previous["decision"]["selected"]
            source = name+"-"+selected["clock"]
            checked_arm(previous,candidates,source)
            check(selected==previous["scores"][source], "nomination does not match stored action")
        tag = name+"-live"
        fresh = tag not in prior
        check(args.budget is None or args.budget >= int(fresh), "insufficient verification budget")
        actual = acquire([tag])[tag] if fresh else prior[tag]
        decision = decide(candidates,"exact",0,acquire,prior | {tag:actual})
        decision.update(method=args.method,budget=int(fresh) if args.budget is None else args.budget,
                        queries=[tag] if fresh else [],closed=int(fresh),reused=list(prior))
        decision["verification"] = dict(candidate=name,accepted=actual["eligible"],
                                        actual=actual["passed"],need=actual["need"])
        if args.method=="verify":
            predicted = previous["decision"]["selected"]
            before, after = set(predicted["misses"]), set(actual["misses"])
            decision["verification"].update(predicted=predicted["passed"],
                                            gained=sorted(before-after),lost=sorted(after-before))
    else:
        decision = decide(candidates,args.method,args.budget,acquire,prior)
    mode = "batch24" if args.batch else "live24"
    if args.replay or not decision["queries"]:
        mode = "replay"
    result.update(decision=decision,mode=mode)
    result["receipt_sha256"] = digest(result)
    write(args.out,result)
    return {k:decision[k] for k in ("method","choice","status","closed","frozen")}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config",type=Path)
    ap.add_argument("out",type=Path)
    source = ap.add_mutually_exclusive_group()
    source.add_argument("--cli",type=Path,help="installed servefold executable")
    source.add_argument("--replay",type=Path,help="reveal only the requested arms of a matching catalog")
    source.add_argument("--history",type=Path,nargs="+",help="recommend from earlier full catalogs with no target runs")
    ap.add_argument("--resume",type=Path,help="reuse only already verified live arms for the same base")
    ap.add_argument("--retain",type=Path,help="keep native results by round in this new folder")
    ap.add_argument("--batch",action="store_true",help="submit each round as one batch24 plan")
    ap.add_argument("--implementation",choices=("plain","fast"),default="plain")
    ap.add_argument("--method",choices=METHODS,default="exact")
    ap.add_argument("--candidate",help="probe one named candidate, for example 1P3D-least")
    ap.add_argument("--budget",type=int,help="maximum number of evaluated arms")
    ap.add_argument("--percent",type=int,default=95)
    ap.add_argument("--replicate",action="store_true",help="extend each homogeneous pool to three replicas")
    args = ap.parse_args()
    if (args.method=="probe") != (args.candidate is not None):
        ap.error("--method probe and --candidate must be supplied together")
    if args.method=="verify" and not args.resume:
        ap.error("verify requires --resume with a previous nomination")
    if not (args.cli or args.history or args.replay or args.resume and args.budget==0):
        ap.error("supply --cli, --replay, --history or --resume with --budget 0")
    if (args.batch or args.retain) and not args.cli:
        ap.error("--batch and --retain require --cli")
    if args.retain and args.retain.exists():
        ap.error("--retain requires a new path")
    if args.history and (args.budget is not None or args.resume or args.method != "exact"):
        ap.error("--history is a separate policy with zero target executions")
    try:
        print(json.dumps(run(args)))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
