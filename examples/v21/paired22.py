"""Two real arms plus a separate full replay, published from one immutable plan."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import components09
import cut_group
import runstate
import study
from research_api import receipt


def effect(path, point):
    dispatch, logical, attempt = point
    def chosen(arm):
        rows = [r for r in study.rows(path/arm,"decisions") if int(r["dispatch_id"])==dispatch]
        row, = rows
        if (int(row["id"]),int(row["attempt"]))!=(logical,attempt):
            raise ValueError("changed pending identity")
        return row
    a,b = chosen("base"),chosen("changed")
    for key in ("send_ns","sample_ns","proposed_instance","visible_prefix_pages"):
        if a[key]!=b[key]:
            raise ValueError(f"pre-intervention difference: {key}")
    def attempts(arm):
        return {(int(r["id"]),int(r["attempt"])):r for r in study.rows(path/arm,"models")}
    left,right = attempts("base"),attempts("changed")
    effects = [dict(id=i,attempt=n,base=left.get((i,n)),case=right.get((i,n)))
               for i,n in sorted(left.keys()|right.keys()) if left.get((i,n))!=right.get((i,n))]
    return dict(dispatch_id=dispatch,id=logical,attempt=attempt,send_ns=int(a["send_ns"]),
                sample_ns=int(a["sample_ns"]),proposed=int(a["proposed_instance"]),
                base_p=int(a["actual_instance"]),forced_p=int(b["actual_instance"]),
                route_changed=a["actual_instance"]!=b["actual_instance"],attempts=effects)


def equivalent(fork,replay):
    answer = cut_group.compare_results(fork,replay)
    if answer["group"]["study_id"]==answer["control"]["study_id"]:
        raise ValueError("need separate studies")
    def counters(results,source,method):
        root = results.directory
        m = study.read_json(root/"manifest.json")
        if m["snapshot_sha256"]!=source["snapshot_sha256"]:
            raise ValueError("snapshot changed during comparison")
        order = list(study.read_json(root/"study.json")["runs"])
        if "cut_group" in m:
            order = m["cut_group"]["order"]
        return components09.components(root,m,method,order),order
    left,a = counters(fork,answer["group"],"fork")
    right,b = counters(replay,answer["control"],answer["method"])
    same = a==b and answer["fork_grouped"]==answer["control_grouped"]
    answer.update(business_status="matched",same_native_schedule=same,
                  component_comparison=components09.compare_components(left,right,same))
    return answer


def binding(m):
    return {k:m[k] for k in ("study_id","original_sha256","study_sha256","inputs",
                              "package_id","binary_sha256","python")}


def initialize(out,plan,first):
    if out.exists() or out.is_relative_to(study.ROOT):
        raise ValueError("choose a new result directory outside the package")
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp)/"pair"
        stage.mkdir()
        members = {}
        for method in ("fork","replay"):
            spec = deepcopy(plan.spec)
            cfg, = spec["runs"].values()
            cfg["branch"] = method
            if method=="replay":
                cfg.pop("share_prefix")
            dest = stage/method
            runstate.initialize(study,dest,study.BINARY,spec,plan.directory)
            members[method] = binding(study.read_json(dest/"manifest.json"))
        if members["fork"]["inputs"]!=members["replay"]["inputs"]:
            raise ValueError("input assets changed between captures")
        a,b = [study.read_json(stage/m/"study.json") for m in members]
        cfg, = a["runs"].values()
        cfg.pop("share_prefix")
        cfg["branch"] = "replay"
        if a!=b:
            raise ValueError("settings changed between captures")
        header = dict(schema="ServeFold.counterfactual/1",first=first,members=members)
        study.dump(stage/"plan.json",dict(**header,plan_sha256=runstate.seal(header)))
        stage.rename(out)


def finish(out,describe,*,pause=False,read_only=False):
    plan = study.read_json(out/"plan.json")
    digest = plan.pop("plan_sha256")
    if (runstate.seal(plan)!=digest or plan["schema"]!="ServeFold.counterfactual/1"
            or plan["first"] not in ("fork","replay")):
        raise ValueError("changed counterfactual plan")
    first = plan["first"]
    order = [first,"replay" if first=="fork" else "fork"]
    results = {}
    # Check both members before spending even one new invocation.
    for name in order:
        root = out/name
        m = study.read_json(root/"manifest.json")
        if binding(m)!=plan["members"][name]:
            raise ValueError(f"foreign {name} study")
        result = results[name] = study.Results(root)
        if result.complete:
            continue
        if read_only:
            raise ValueError("incomplete counterfactual, use paired-resume")
        for label,cfg in study.read_json(root/"study.json")["runs"].items():
            job = m["jobs"].get(label)
            if job and job["state"]=="done":
                runstate.check_cell(study,root,m,label,cfg)
            else:
                runstate.check_pending(study,root,label,job)
    if not read_only:
        for name in order:
            result = results[name]
            if not study.read_json(result.directory/"manifest.json")["complete"]:
                runstate.execute(study,result.directory,study.BINARY,study_id=plan["members"][name]["study_id"])
            if pause:
                return dict(status="paused",plan_sha256=digest,completed=name,origin=receipt(result))
    match = equivalent(results["fork"],results["replay"])
    answer = describe(results["fork"])
    if (answer["snapshot_sha256"]!=match["group"]["snapshot_sha256"] or
            receipt(results["replay"])["snapshot_sha256"]!=match["control"]["snapshot_sha256"]):
        raise ValueError("study changed during paired query")
    return dict(status="complete",plan_sha256=digest,order=order,impact=answer,comparison=match)
