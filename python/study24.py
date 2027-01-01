"""Choose a live split deployment and replay one sealed arm with full diagnostics."""
import argparse
import json
from pathlib import Path

import batch24
import entry24
import inspect24
from live24 import need


def read(path):
    return json.loads(path.read_bytes())


def save(path, data):
    with Path(path).open("x", encoding="utf8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def load(root):
    receipt, summary = inspect24.checked_result(root)
    need("arms" in receipt, "provide a batch24 root, not one arm")
    plan = read(root / "config.json")
    need(plan["schema"] == "ServeFold.batch24/1", "expected a batch24 plan")
    need([c["name"] for c in plan["candidates"]] == list(summary["arms"]), "candidate order mismatch")
    impl = receipt["implementation"]
    binary = entry24.native(impl)
    identity = entry24._identity(binary,impl)
    for field, value in identity.items():
        need(receipt[field] == value, f"{field} mismatch. Use the build and implementation that ran this batch.")
    need(receipt["batch_frontend"] == entry24.digest(Path(batch24.__file__)), "batch frontend differs")
    return receipt, plan, summary


def vote(root, state, percent):
    need(type(percent) is int and 1 <= percent <= 100, "percent must be an integer in 1..100")
    receipt, plan, summary = state
    base = plan["base"]
    n = len(base["requests"])
    required = (n*percent+99)//100
    limits = None
    rows, failures, frozen = [], [], []
    settings = {}
    for c in plan["candidates"]:
        name = c["name"]
        if "freeze_from" in c:
            frozen.append(name)
            continue
        arm = summary["arms"][name]
        if arm["status"]!="complete":
            failures.append(dict(name=name,error=arm["error"]))
            continue
        cfg = dict(base, **c.get("set",{}))
        need(cfg.get("deployment","split")=="split", "selection requires split deployments with equal worker cost")
        need("slo" in cfg, f"{name}: set both SLOs")
        if limits is None:
            limits = cfg["slo"]
        need(limits == cfg["slo"], "compare candidates with the same two SLOs")
        result = arm["summary"]
        need(result["logical"]==n, f"{name}: incomplete logical denominator")
        p, d = len(cfg["p"]), len(cfg["d"])
        passed = result["passed"]
        rows.append(dict(name=name,p=p,d=d,workers=p+d,passed=passed,eligible=passed>=required,
                         outcomes=result["outcomes"],drain_ns=result["drain_ns"]))
        settings[name] = dict(route=result["route"],override_applied=result["override_applied"],
                              inflight_kv=result["inflight_kv"],host_pages=result["host_pages"],
                              decode_skip=result["decode_skip"],d_order=result["d_order"],
                              wire_clock=result["wire_clock"])
    best = min((r for r in rows if r["eligible"]),key=lambda r:(r["workers"],-r["passed"]),default=None)
    status = "incomplete" if failures else "selected" if best else "infeasible"
    return dict(schema="ServeFold.selection24/1",version=receipt["version"],source=receipt["source"],
                implementation=receipt["implementation"],receipt_sha256=entry24.digest(root/"receipt24.json"),
                percent=percent,logical=n,need=required,slo=limits,status=status,
                order="fewest P+D, then most joint passes, then input order",
                choice=best["name"] if status=="selected" else None,
                best_observed=best["name"] if best else None,live=rows,settings=settings,failed=failures,excluded_frozen=frozen)


def pick(folder, out, *, percent=95):
    """Rank all live candidates in one verified batch at the same joint deadlines."""
    root = Path(folder)
    result = vote(root,load(root),percent)
    save(out,result)
    return result


def verify_results(original, full, prev, now, mode):
    ignore = {"config_sha256","observability","audit"}
    mismatch = sorted(k for k in (prev.keys() | now.keys()) - ignore if prev.get(k)!=now.get(k))
    check = {}
    # load() has checked each original digest and run() just sealed the new run.
    # Files added by an analyst do not participate in either observation contract.
    old = read(original/"receipt24.json")["files"]
    fresh = read(full/"receipt24.json")["files"]
    projected = {"requests":("attempts.csv","dispatch.csv","drain.csv"),
                 "compact":("work.csv","drain.csv")}.get(mode,())
    for name, digest in old.items():
        if not name.endswith(".csv") or name in projected:
            continue
        if fresh.get(name)!=digest:
            mismatch.append(name)
        else:
            check[name] = "identical"
    for name in projected:
        need(name in old, f"missing projected evidence {name}")
    for key in ("logical.csv","tools.csv","models.csv"):
        need(key in check or key in mismatch, f"missing core evidence {key}")
    if mode in ("requests","compact"):
        from projection24 import project
        check.update(project(original,full,mismatch,mode))
    return check,mismatch


def replay(folder, out, *, selection=None, arm=None):
    """Recompute exactly one candidate at full observability with ownership audit enabled."""
    root, target = Path(folder), Path(out)
    need((selection is None)!=(arm is None), "choose exactly one selection file or arm")
    state = load(root)
    receipt, plan, summary = state
    if selection is not None:
        proposal = read(Path(selection))
        need(proposal == vote(root,state,proposal["percent"]), "selection differs from this verified batch")
        need(proposal["status"]=="selected", "no final choice. Specify a completed arm to inspect it.")
        arm = proposal["choice"]
    need(receipt["arms"].get(arm)=="complete","choose a completed arm by its exact name")
    original = root/"arms"/arm
    cfg = read(original/"config.json")
    before = summary["arms"][arm]["summary"]
    mode = cfg.get("observability","full")
    target.mkdir(parents=True)
    full = target/"full"
    actual = entry24.run(dict(cfg,observability="full",audit=True),full,implementation=receipt["implementation"])
    tables, differences = verify_results(original,full,before,actual,mode)
    report = dict(schema="ServeFold.replay24/1",version=receipt["version"],source=receipt["source"],
                  implementation=receipt["implementation"],arm=arm,freeze_from=summary["arms"][arm].get("freeze_from"),
                  batch_sha256=entry24.digest(root/"receipt24.json"),original_sha256=entry24.digest(original/"receipt24.json"),
                  replay_sha256=entry24.digest(full/"receipt24.json"),previous_observability=mode,
                  passed=actual["passed"],logical=actual["logical"],drain_ns=actual["drain_ns"],
                  compared=tables,differences=differences,status="different" if differences else "matched")
    save(target/"audit.json",report)
    need(not differences,f"replay differed. See {target/'audit.json'}")
    return report


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold study24", description=__doc__)
    sub = parser.add_subparsers(dest="command",required=True)
    choose = sub.add_parser("pick", help="select the smallest feasible live deployment")
    choose.add_argument("--percent",type=int,default=95)
    check = sub.add_parser("replay",help="rerun one arm with full diagnostics")
    source = check.add_mutually_exclusive_group(required=True)
    source.add_argument("--selection",type=Path)
    source.add_argument("--arm")
    for p in (choose,check):
        p.add_argument("folder",type=Path)
        p.add_argument("--out",type=Path,required=True)
    a = vars(parser.parse_args(argv))
    result = (pick if a.pop("command")=="pick" else replay)(**a)
    print(json.dumps(result,ensure_ascii=False))
