"""Run a versioned experiment and report capacity, latency and intervention outcomes."""
import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path

from api18 import load,load_config
from cluster22 import run as placement
from holdout22 import evaluate as holdout
from transfer22 import run as transfer
from paired22 import paired
from study20 import atomic_json, signature, study
from version20 import VERSION
from workload import digest

ROOT = Path(__file__).resolve().parents[1]


def budget_options(spec):
    if not isinstance(spec, dict) or spec.keys() - {"max_gpus", "max_gpu_ns", "max_cost"}:
        raise ValueError("budget accepts max_gpus, max_gpu_ns and max_cost")
    for name in ("max_gpus", "max_gpu_ns"):
        if name in spec and (type(spec[name]) is not int or spec[name] < 0):
            raise ValueError(name + " must be a nonnegative integer")
    if "max_cost" in spec and Fraction(str(spec["max_cost"])) < 0:
        raise ValueError("max_cost must be nonnegative")
    return spec


def concurrent_gpus(log):
    # Created generations remain charged until drained. A slot may be reused.
    events = []
    with log.open(newline="") as f:
        for row in csv.DictReader(f):
            if row["kind"] in ("create","drained"):
                events.append((int(row["time_ns"]),1 if row["kind"]=="create" else -1))
    peak = current = 0
    for _,delta in sorted(events):
        current += delta
        peak = max(peak,current)
    return peak


def online_result(spec, base, directory, resume, max_new):
    if spec.keys() - {"kind", "study", "trace", "budget", "objective"}:
        raise ValueError("unknown online research option")
    budget = budget_options(spec.get("budget", {}))
    objective = spec.get("objective", "p90_e2e_ns")
    if objective not in ("p90_e2e_ns", "cost", "gpu_ns", "joint"):
        raise ValueError("objective must be p90_e2e_ns, cost, gpu_ns or joint")
    path = directory / "online"
    trace = base / spec["trace"] if "trace" in spec else None
    result = study(base / spec["study"], path, trace=trace, resume=resume, max_new=max_new)
    meta = load(path / "manifest.json")
    common = meta["config"]["common"]
    price = Fraction(str(common.get("gpu_hour_cost", 1)))
    choices = []
    with (path / "surface.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            gpu_ns = int(row["gpu_ns"])
            gpus = int(row["workers"])
            if "lifecycle" in common:
                gpus = concurrent_gpus(path/"cells"/row["name"]/"lifecycle.txt.events.csv")
            cost = price * gpu_ns / 3600000000000
            joint = int(row["slo_good"])
            p90 = int(row["p90_e2e_ns"])
            reasons = []
            if row["feasible"] != "True":
                reasons.append("slo")
            for name, value in (("max_gpus", gpus), ("max_gpu_ns", gpu_ns), ("max_cost", cost)):
                if name in budget and value > Fraction(str(budget[name])):
                    reasons.append(name)
            value = {"cost": cost, "gpu_ns": gpu_ns, "p90_e2e_ns": p90, "joint": -joint}[objective]
            choices.append((value, dict(name=row["name"], gpus=gpus, generations=int(row["workers"]), gpu_ns=gpu_ns,
                            joint=joint, requests=int(row["requests"]), cost=str(cost), p90_e2e_ns=p90,
                            excluded_by=reasons)))
    complete = result["status"] == "complete"
    qualified = [(v, c) for v,c in choices if not c["excluded_by"]] if complete else []
    best = min((v for v,_ in qualified), default=None)
    ties = [c["name"] for v,c in qualified if v == best]
    decision = "partial" if not complete else "infeasible" if not ties else "tie" if len(ties)>1 else "optimal"
    artifacts = ["online/" + name for name in ("manifest.json","surface.csv","study.json")]
    intervention = result["intervention"]
    if intervention and intervention["status"] == "complete":
        artifacts += ["online/control/" + arm + "-diff/comparison.json" for arm in ("same", "alternate")]
    return dict(status=result["status"], decision=decision, selected=ties[0] if len(ties)==1 else None,
                ties=ties, objective=objective, budget=budget, evaluated=len(choices), total=result["total"],
                candidates=[c for _,c in choices], intervention=intervention, fingerprint=result["fingerprint"],
                input_sha256=meta["trace_sha256"], clock=meta["clock"],
                budget_scope="simulated service per candidate", new_cells=result["new_cells"],
                reused=result["reused"]), artifacts


def placement_result(spec, base, directory):
    if set(spec) != {"kind", "plan"}:
        raise ValueError("placement requires kind and plan; set service budgets inside the plan")
    work = directory / "placement"
    result = placement(base / spec["plan"], work)
    artifacts = [str(p.relative_to(directory)) for p in sorted(work.rglob("*")) if p.is_file()]
    result["status"] = "complete"
    return result, artifacts


def holdout_result(spec, base, out):
    """Compare deployment rules on paired rows without access to a device."""
    if set(spec) - {"kind","manifest","suite","method","ttft_ns","e2e_ns"}:
        raise ValueError("unknown holdout option")
    manifest = base / spec["manifest"]
    db = load(manifest)
    params = {k:spec[k] for k in ("suite","method","ttft_ns","e2e_ns") if k in spec}
    scores = {rule:holdout(db,rule=rule,**params) for rule in ("p90","joint")}
    rows = []
    for a,b in zip(scores["p90"]["groups"],scores["joint"]["groups"],strict=True):
        marginal, joint = a["choice"], b["choice"]
        def actual(choice):
            if choice is None:
                return None
            observed = b["actual"][choice]
            return dict(ok=observed["n"]-observed["failed"],n=observed["n"],
                        feasible=observed["joint"])
        rows.append(dict(suite=b["suite"],task=b["task"],method=b["method"],
                         p90=marginal,joint=joint,best_joint=b["best"],
                         marginal_observed=actual(marginal),joint_observed=actual(joint),
                         changed=marginal!=joint,joint_unsafe=b["unsafe"],joint_miss=b["miss"]))
    atomic_json(out/"scores.json",scores)
    return dict(status="complete",input_sha256=digest(manifest),ttft_ns=scores["joint"]["ttft_ns"],
                e2e_ns=scores["joint"]["e2e_ns"],summary=scores["joint"]["summary"],
                changes=sum(x["changed"] for x in rows),groups=rows),["scores.json"]


def scale_result(spec,base,source,out):
    from api18 import simulate, thresholds
    from recheck22 import recheck
    if spec.keys()-{"kind","config","trace","reviews"}:
        raise ValueError("scale accepts config, trace and reviews only")
    if not isinstance(spec.get("reviews"),list) or not spec["reviews"]:
        raise ValueError("supply a nonempty list of review limits")
    for rule in spec["reviews"]:
        thresholds(rule)
    cfg=base/spec["config"]
    plan=load_config(cfg)
    if plan["kind"]!="cluster" or "grid" in plan or "trace" in plan:
        raise ValueError("scale requires one cluster config without a nested trace or grid")
    work=out/"run"
    result=simulate(cfg,trace=source,out=work,summary_only=True,analysis="archive")
    m=result["metrics"]
    scores=recheck(work,spec["reviews"])
    analysis=load(work/"000000/analysis.json")
    atomic_json(out/"scores.json",scores)
    (out/"model.json").write_bytes(cfg.read_bytes())
    return dict(status="complete",metrics=m,domain=analysis.get("length_domain"),
                reviews=scores["results"],table_sha256=scores["archive_sha256"]),[
                    str(f.relative_to(out)) for f in sorted(work.rglob("*")) if f.is_file()]+["scores.json","model.json"]


def research(config, *, out, resume=False, max_new=None, trace=None, html=None):
    """Run one configured study. Only a completed, uniquely best candidate is recommended."""
    path = Path(config).resolve()
    if html is not None and Path(html).exists():
        raise ValueError("specify a new HTML report path")
    spec = load_config(path)
    out = Path(out).resolve()
    if not isinstance(spec,dict) or spec.get("kind") not in ("online", "placement", "paired", "holdout", "transfer", "scale"):
        raise ValueError("expected research kind online, paired, holdout, scale, transfer or placement")
    if trace is not None and spec["kind"] not in ("transfer","scale"):
        raise ValueError("--trace is for transfer or scale studies")
    if spec["kind"] in ("placement","holdout","scale") and (resume or max_new is not None):
        raise ValueError("resume and max_new require online, paired or transfer candidates")
    bundle = ROOT / "bundle.json"
    revision = load(bundle)["source"] if bundle.is_file() else None
    identity = dict(schema=1, version=VERSION, source=revision, config_sha256=digest(path))
    if spec["kind"] in ("transfer","scale"):
        if trace is not None and "trace" in spec:
            raise ValueError("trace supplied twice")
        if trace is None and not spec.get("trace"):
            raise ValueError("supply a local trace via --trace or the research config")
        source = Path(trace).resolve() if trace is not None else (path.parent/spec["trace"]).resolve()
        identity["trace_sha256"] = digest(source)
    if spec["kind"] == "paired":
        identity["study_sha256"] = digest(path.parent/spec["study"])
    lock = out / "research.lock.json"
    if resume:
        if load(lock) != identity:
            raise ValueError("research inputs or version changed, choose a new result directory")
    else:
        out.mkdir(parents=True)
        atomic_json(lock, identity)
    if spec["kind"] == "scale":
        report, artifacts = scale_result(spec,path.parent,source,out)
        (out/"config22.json").write_bytes(path.read_bytes())
        artifacts.append("config22.json")
    elif spec["kind"] == "transfer":
        report, files = transfer(spec,path.parent,source,identity["trace_sha256"],out,max_new)
        artifacts = [str(f.relative_to(out)) for f in files]
        (out/"config22.json").write_bytes(path.read_bytes())
        if digest(out/"config22.json")!=identity["config_sha256"]:
            raise ValueError("transfer config changed during execution")
        artifacts.append("config22.json")
    elif spec["kind"] == "holdout":
        report, artifacts = holdout_result(spec,path.parent,out)
    elif spec["kind"] == "placement":
        report, artifacts = placement_result(spec, path.parent, out)
    elif spec["kind"] == "paired":
        report, artifacts = paired(spec, path.parent, out, resume, max_new)
    else:
        report, artifacts = online_result(spec, path.parent, out, resume, max_new)
    index = dict(**identity, kind=spec["kind"], result=report,
                 artifacts={name:digest(out/name) for name in artifacts})
    index["id"] = signature(index)
    atomic_json(out / "index22.json", index)
    if html is not None:
        from report22 import report as render
        render(out, html)
    return index


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold research", description=__doc__,
        epilog="For a single transfer intervention, set intervention.window (e.g. w1), "
               "external_id and source_row from that window's ids.csv. Join requests.csv "
               "to ids.csv by window and id, never row order. Offline CSV walkthrough in "
               "libexec/servefold/docs/transfer22.md under the installation directory.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--trace", type=Path, help="transfer uses CSV or Qwen B JSONL. Scale uses KVT or CSV")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--html", type=Path, help="verify evidence and write an offline report to a new file")
    parser.add_argument("--max-new", type=int)
    try:
        print(json.dumps(research(**vars(parser.parse_args(argv))), allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as e:
        parser.error(str(e))
