"""Portable input bundles and queries over committed C28 evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import json

import study
from runstate import SCHEMA, clock_name, seal
from stable_input import InputIds


def inventory(root):
    return dict(schema="ServeFold.inputs/28", study_sha256=study.digest(root/"study.json"),
                inputs={p.name:study.digest(p) for p in (root/"inputs").iterdir()})


def check_bundle(root):
    if study.read_json(root/"bundle.json") != inventory(root):
        raise ValueError("input bundle changed")


def check_import(root, cases, paths):
    """Keep the source row attached to its imported population, even after overrides."""
    meta = study.read_json(root/paths["source"])
    if "bindings_sha256" not in meta:
        return  # Earlier import formats did not supply a binding.
    bound = meta["bindings_sha256"]
    if ("identity" in paths) != ("identity" in bound):
        raise ValueError("stable identity map added or removed after import")
    for name in ("observed","identity"):
        if name in bound and study.digest(root/paths[name]) != bound[name]:
            raise ValueError(f"changed import table {name}")
    # Freeze precedes study.json. Resolve keys from this import's permutation.
    parents = None
    if "identity" in bound:
        with (root/paths["identity"]).open(encoding="utf-8",newline="") as f:
            identity = list(csv.DictReader(f))
        logical = {int(r["key"]):int(r["id"]) for r in identity}
        turns = sorted((int(r["id"]),int(r["parent_key"]),int(r["ordinal"]))
                       for r in identity if r["kind"]=="follow")
        parents = []
        siblings = {}
        for child,key,ordinal in turns:
            if key not in logical or logical[key]>=child or ordinal!=siblings.get(key,0):
                raise ValueError(f"invalid follow parent or ordinal for logical request {child}")
            parents.append(logical[key])
            siblings[key] = ordinal+1
    checked = set()
    for label,cfg in cases.items():
        for field in ("jobs","templates"):
            # freeze has already hashed each file to inputs/<sha256>.<suffix>.
            if Path(cfg[field]).stem != bound[field]:
                raise ValueError(f"{label}: {field} no longer matches imported requests")
        if "identity" in bound and cfg.get("first_dispatch_id"):
            raise ValueError("stable input and first_dispatch_id are mutually exclusive")
        if cfg["rules"] in checked:
            continue
        checked.add(cfg["rules"])
        rules = [s.split() for s in (root/cfg["rules"]).read_text(encoding="utf-8").splitlines()]
        seeds = meta["base_requests"]
        markers = [r[1:] for r in rules if r[:1]==["stable-input"]]
        if markers != ([[str(seeds)]] if "identity" in bound else []):
            raise ValueError(f"{label}: changed stable-input layout")
        if parents is not None and [int(r[1]) for r in rules if r[:1]==["follow"]] != parents:
            raise ValueError(f"{label}: changed declared follow identity or parent")
        if meta["external_slo"]["mode"] == "fixed":
            limit = meta["external_slo"]["limit_ns"]
            actual = sorted(tuple(map(int,r[1:])) for r in rules
                            if r[:1]==["slo"] and seeds <= int(r[1]) < seeds+meta["count"])
            expected = [(i,i,limit,limit) for i in range(seeds,seeds+meta["count"])]
            if actual != expected:
                raise ValueError(f"{label}: external SLOs differ from the import")


def bundle(plan, directory):
    """Copy the existing freeze format, including plugin and nested fleet tables."""
    dest = Path(directory).resolve()
    if dest.exists():
        raise FileExistsError(dest)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)
        runs, _, _ = study.freeze(plan.spec, plan.directory, stage)
        for cfg in runs.values():
            study.command(cfg)
        # The initial JSON may contain absolute paths. Only publish relative frozen data.
        ready = stage/"export"
        ready.mkdir()
        for name in ("study.json", "inputs"):
            (stage/name).rename(ready/name)
        study.dump(ready/"bundle.json", inventory(ready))
        ready.rename(dest)
    return type(plan).load(dest/"study.json")


def receipt(results):
    m = study.read_json(results.directory/"manifest.json")
    if m.get("schema") != SCHEMA:
        raise ValueError("this query requires a C28 study")
    return {k:m[k] for k in ("study_id", "snapshot_sha256", "binary_sha256", "study_sha256",
                             "package_id", "parent", "extensions")}


def trace(results, arm, source_id, key, logical_id, follow):
    if sum(x is not None for x in (source_id, key, logical_id)) != 1:
        raise ValueError("specify exactly one source ID, stable key or logical ID")
    path = results.arm(arm)
    root = results.directory
    spec = study.read_json(root/"study.json")
    cfg = spec["runs"][arm.partition(".")[0]]
    provenance = spec["provenance"]
    identity = None
    if "identity" in provenance:
        ids = InputIds(root)
        if source_id is not None:
            key = ids.key(source_id)
        elif logical_id is not None:
            key = ids.by_logical.get(logical_id)
        logical_id = ids.logical(key)
        for ordinal in follow:
            key = ids.follow(key, ordinal)
            logical_id = ids.logical(key)
        identity = ids.by_key[key]
    elif key is not None or follow:
        raise ValueError("stable keys and follow paths require a stable CSV import")
    observed = None
    if "observed" in provenance:
        with (root/provenance["observed"]).open(encoding="utf-8",newline="") as file:
            for row in csv.DictReader(file):
                if (source_id is not None and row["source_id"] == source_id or
                        source_id is None and int(row["id"]) == logical_id):
                    if observed is not None:
                        raise ValueError("ambiguous external identity")
                    observed = row
        if observed:
            if logical_id is None:
                logical_id = int(observed["id"])
            if (int(observed["id"]) != logical_id or
                    identity and (identity["source_id"], identity["source_row"]) !=
                    (observed["source_id"], observed["source_row"])):
                raise ValueError("identity and observed rows disagree")
    if not observed and (source_id is not None or identity and identity["kind"] == "external"):
        raise ValueError("missing observed row for external request")
    source = study.read_json(root/provenance["source"]) if "source" in provenance else None
    injection = study.read_json(root/provenance["injection"]) if "injection" in provenance else None
    detail = study.request_data(path, logical_id)
    plugin = None
    if cfg.get("online") and cfg["online"][0].startswith("so21:") and detail["models"]:
        first = min(int(row["dispatch_id"]) for row in detail["models"])
        plugin = dict(policy=cfg["online"][0],first_dispatch_id=first,
                      callback_id=first if cfg.get("first_dispatch_id") else
                      int(identity["key"]) if identity else logical_id)
    return dict(**receipt(results), arm=arm, logical_id=logical_id,
                clock=clock_name(cfg), provenance=provenance, plugin=plugin, config_sha256=seal(cfg),
                source=source, injection=injection, observed=observed, identity=identity, detail=detail)


def audit_resources(results, arm, links, rerouted):
    from resource_ledger import audit
    path = results.arm(arm)
    root = results.directory
    cfg = study.read_json(root/"study.json")["runs"][arm.partition(".")[0]]
    if cfg.get("select_output") or not cfg.get("steps"):
        raise ValueError("resource audit requires detailed step output")
    if cfg.get("colocate") and not cfg.get("memory"):
        raise ValueError("paired resource audit requires a memory layout")
    topology = root/cfg["topology"].removeprefix("paths:") if cfg.get("share_links") else None

    def read(folder):
        return audit(folder,root/cfg["cluster"],topology,borrow=cfg.get("borrow",()),
                     pd_pages=cfg.get("pd_pages","whole"),
                     logical_page_bytes=None if cfg.get("memory") else cfg["page_bytes"])

    if (path/"suffix").is_dir():
        with TemporaryDirectory() as tmp:
            target = Path(tmp)/"arm"
            results.materialize(arm,target)
            report = read(target)
    else:
        report = read(path)
    output = dict(**receipt(results),arm=arm,report=report)
    if "owners" in report:
        output["owners"] = report["owners"]
    if links:
        from sf_exposure import from_ledger
        if topology is None:
            raise ValueError("link samples need shared paths")
        with topology.open(encoding="utf-8-sig") as f:
            count = int(next(f))
        if any(not 0 <= int(k) < count for k in links):
            raise ValueError("link outside the audited topology")
        cell,_,branch = arm.partition(".")
        output["exposure"] = from_ledger(report,output["study_id"],cell,branch or "single",
                                         links=links,rerouted=rerouted)
    elif rerouted:
        raise ValueError("specify links when excluding rerouted serials")
    return output


def decide_budget(results, grid, observations):
    from sf_budget import decide
    from sf_study import from_results
    origin = receipt(results)
    table = from_results(results, grid)
    if set(table["budget"]) != {"cards","pages","cost_nano"}:
        raise ValueError("pricing needs cards, pages and cost_nano limits")
    evidence = list(observations)
    report = decide(table, evidence)
    report.update(origin, grid_sha256=seal(grid), observations_sha256=seal(evidence))
    if "quote" in grid:
        report["quote"] = grid["quote"]
    return report


def audit_objectives(results, arm, minimum, analysis):
    """Independently rebuild G's mixed-study totals and optionally reconcile an analysis."""
    from objective_audit import audit
    root = results.directory
    origin = receipt(results)
    facts = audit(root,arm,minimum)
    answer = dict(**origin,report=facts,analysis_checked=False)
    if analysis is None:
        return answer
    folder = Path(analysis)
    meta = study.read_json(folder/"source.json")
    name = "objective_counts.csv"
    if (any(meta.get(k)!=origin[k] for k in ("study_id","package_id","study_sha256","binary_sha256"))
            or meta.get("minimum")!=minimum or
            meta.get("analyzer_release")!=study.digest(study.ROOT/"C22.json") or
            meta["manifest_sha256"]!=study.digest(root/"manifest.json") or
            meta["reports"].get(name)!=study.digest(folder/name) or
            meta["reports"].get("candidates.csv")!=study.digest(folder/"candidates.csv")):
        raise ValueError("foreign or changed objective analysis")
    candidates = [r for r in study.rows(folder,"objective_counts") if r["arm"]==arm]
    if len(candidates)!=1:
        raise ValueError(f"expected one objective count row for {arm}")
    expected = {k:facts[k] for k in ("objectives","minimum","samples","best_objectives")}
    expected["effective"] = len(facts["effective_keys"])
    expected.update(facts["totals"])
    expected.update({"best_"+k:v for k,v in facts["best_totals"].items()})
    for field,count in expected.items():
        if int(candidates[0][field])!=count:
            raise ValueError(f"{arm} {field}: ledger {count}, analysis {candidates[0][field]}")
    subset = [row for row in facts["ledger"] if row["best"]]
    reported = [row for row in study.rows(folder,"candidates") if row["arm"]==arm]
    if len(subset)!=len(reported):
        raise ValueError(f"{arm}: missing or extra candidate objective")
    for row,actual in zip(subset,reported):
        fields = ("root","terminal","model_limit_ns","end_limit_ns","occurrence",
                  "start_ns","winner","attempt","dispatch_id")
        expected = {k:str(row[k]) for k in fields}
        expected.update(minimum=str(minimum),fixed_joint=str(row["fixed"]),
                        group_joint=str(row["group"]),group_quality_joint=str(row["qualified"]))
        for field,value in expected.items():
            if actual[field]!=value:
                raise ValueError(f"{arm} objective {row['root']}/{row['terminal']} "
                                 f"occurrence {row['occurrence']}: {field} differs")
    answer.update(analysis_checked=True,counts_sha256=meta["reports"][name],
                  candidates_sha256=meta["reports"]["candidates.csv"])
    return answer


def execution_pair(results, left, right):
    """Compare physical output for two cells differing only in the requested execution."""
    if not results.complete:
        raise ValueError("execution comparison requires a complete study")
    root = results.directory
    origin = receipt(results)
    spec = study.read_json(root/"study.json")
    jobs = study.read_json(root/"manifest.json")["jobs"]
    rates = spec.get("rates") or {}
    if left not in jobs or right not in jobs:
        raise ValueError("provide two cell names, without arm suffixes")
    a,b = (dict(spec["runs"][k]) for k in (left,right))
    x,y = a.pop("execution"),b.pop("execution")
    if a!=b or rates.get(left)!=rates.get(right) or x==y or not {x,y}<={"step","feedback","adaptive"}:
        raise ValueError("only execution may change between the cells")
    if not a.get("steps") or not a.get("no_feedback_stats"):
        raise ValueError("use identical steps and no_feedback_stats=true in both cells")
    modes, fallback = {}, []

    def records(name, requested):
        target = root/"results"/name
        files = jobs[name]["outputs"]
        prefix = "results/"+name+"/"
        data = {"stdout":files[name+".stdout"]}
        modes[name] = {}
        if a.get("branch"):
            # The timing and length of execution.csv depend on the selected mode.
            data["prefix"] = {r["file"]:int(r["bytes"]) for r in study.rows(target,"prefix")
                              if r["file"]!="execution.csv"}
        for arm in (("base","changed") if a.get("branch") else ("single",)):
            path = target if arm=="single" else target/arm
            row, = study.rows(path,"execution")
            modes[name][arm] = row
            if row["effective"] != requested:
                fallback.append([name,arm,row["reason"]])
            data[arm+"/generation_mode"] = (row["draft_token_ns"],row["explicit_content"])
        for file, digest in files.items():
            if not file.startswith(prefix):
                continue
            local = file[len(prefix):]
            if local not in ("replay.csv","copy.csv","prefix.csv") and Path(local).name!="execution.csv":
                data[local] = digest
        return data

    first,second = records(left,x),records(right,y)
    different = [k for k in sorted(first.keys() | second.keys()) if first.get(k)!=second.get(k)]
    return dict(**origin, left=left, right=right, modes=modes, fallback=fallback,
                different=different, same_outputs=not different, matched=not different and not fallback)


def query(args):
    results = study.Results(args.source)
    if args.command == "trace":
        value = results.trace(args.arm,source_id=args.source_id,key=args.key,
                              logical_id=args.id,follow=args.follow)
    elif args.command == "execution-pair":
        value = results.execution_pair(args.left,args.right)
    elif args.command == "objectives":
        value = results.audit_objectives(args.arm,minimum=args.minimum,analysis=args.analysis)
    elif args.command == "resources":
        from resource_ledger import Mismatch
        try:
            value = results.audit_resources(args.arm,links=args.link,rerouted=args.rerouted)
        except Mismatch as error:
            raise ValueError(json.dumps(error.detail,ensure_ascii=False)) from error
    else:
        from sf_study import load, samples
        rows = samples(args.samples) if args.samples else ()
        value = results.decide_budget(load(args.grid),rows)
    payload = json.dumps(value,ensure_ascii=False,indent=2)
    if args.out:
        with args.out.open("x",encoding="utf-8") as file:
            file.write(payload+"\n")
    else:
        print(payload)


def register(sub):
    export = sub.add_parser("bundle",help="export self-contained inputs without running a cell")
    export.add_argument("study",type=Path)
    export.add_argument("--out",type=Path,required=True)
    export.set_defaults(func=lambda a: print(study.Study.load(a.study).bundle(a.out).directory/"study.json"))
    for name,help_text in (("trace","join source provenance and one request"),
                           ("objectives","audit stable mixed objectives and optional analysis"),
                           ("execution-pair","compare output and expose native fallback"),
                           ("resources","audit a physical arm and its links"),
                           ("budget","price a committed deployment grid")):
        cmd = sub.add_parser(name,help=help_text)
        cmd.add_argument("source",type=Path)
        cmd.add_argument("--out",type=Path)
        if name == "budget":
            cmd.add_argument("grid",type=Path)
            cmd.add_argument("--samples",type=Path)
        elif name == "execution-pair":
            cmd.add_argument("left")
            cmd.add_argument("right")
        else:
            cmd.add_argument("arm")
        if name == "trace":
            keys = cmd.add_mutually_exclusive_group(required=True)
            keys.add_argument("--source-id")
            keys.add_argument("--id",type=int)
            keys.add_argument("--key",type=int)
            cmd.add_argument("--follow",type=int,action="append",default=[])
        if name == "resources":
            cmd.add_argument("--link",type=int,action="append",default=[])
            cmd.add_argument("--rerouted",type=int,action="append",default=[],metavar="SERIAL")
        if name == "objectives":
            cmd.add_argument("--minimum",type=int,default=9)
            cmd.add_argument("--analysis",type=Path)
        cmd.set_defaults(func=query)
