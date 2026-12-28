"""Post-commit C06 audit. Does not create a pre-decision plan or select a deployment."""
from itertools import islice

from sf_cut06 import from_prefix


def _public_prefix(study,path,snapshot):
    # Compare the confirmed public prefix; do not inspect cut.txt live/pending.
    v = snapshot["view"]
    stop = v["dispatch_id"]
    pool = {}
    for row in study.rows(path,"pool"):
        j = int(row["dispatch_id"])
        if j>stop:
            break
        pool.setdefault(j,[]).append(row)
    prior = []
    choices = islice(study.rows(path,"decisions"),stop+1)
    offered = islice(study.rows(path,"dispatches"),stop+1)
    for j,(choice,dispatch) in enumerate(zip(choices,offered,strict=True)):
        if int(choice["dispatch_id"])!=j or int(dispatch["dispatch_id"])!=j:
            raise ValueError("missing or reordered decision")
        workers = pool[j]
        common = {(int(w["tenant"]),int(w["model"])) for w in workers}
        if len(common)!=1:
            raise ValueError("inconsistent pool identity")
        tenant,model = common.pop()
        view = {k:int(choice[k]) for k in ("dispatch_id","id","attempt","send_ns","sample_ns")}
        view.update(tenant=tenant,model=model,prompt=int(dispatch["prompt"]),
                    offered=[(int(w["worker"]),int(w["unfinished"])) for w in workers])
        proposed,actual = int(choice["proposed_instance"]),int(choice["actual_instance"])
        if (view["id"],view["attempt"],view["send_ns"],proposed,actual)!=tuple(
                int(dispatch[k]) for k in ("id","attempt","arrival_ns","proposed_p","actual_p")):
            raise ValueError("dispatch and decision disagree")
        if j==stop:
            rebuilt = from_prefix(prior,view,period_ns=snapshot["period_ns"],
                                  delay_ns=snapshot["delay_ns"],workers=len(snapshot["tail_before_ns"]))
            if rebuilt!=snapshot or proposed!=snapshot["proposals"]["residual"]:
                raise ValueError("different visible prefix or proposal")
            return proposed,actual
        prior.append((view,proposed,actual))
    raise ValueError("missing target proposal")


def audit_group(results,snapshot):
    """Require a complete E06 projection set and an earlier from_prefix frame."""
    if not results.complete:
        return dict(scope="postcommit_audit",status="refused",selected=None,
                    frame_id=snapshot["frame_id"],reason="incomplete_group")
    return _audit_complete(results,snapshot)


def _audit_complete(results,snapshot):
    import study
    from research_api import receipt
    refused = dict(scope="postcommit_audit",status="refused",selected=None,
                   frame_id=snapshot["frame_id"])
    origin = receipt(results)
    root = results.directory
    m = study.read_json(root/"manifest.json")
    launch = m.get("cut_group")
    if not launch or launch["exit"]!=0:
        return dict(refused,reason="need_committed_group_launch")
    native = m.get("native_success")
    if not native or any(native[k]!=launch[k] for k in ("exit","order","primary","argv")):
        return dict(refused,reason="native_and_projected_launch_differ")
    required = {"same-cut","fork-age","route-receipt"}
    missing = required-set(origin["extensions"])
    if missing:
        return dict(refused,reason="missing_group_extensions",missing=sorted(missing))
    runs = study.read_json(root/"study.json")["runs"]
    order = launch["order"]
    if (len(order)<2 or sorted(order)!=sorted(runs) or launch["primary"]!=order[-1]
            or m["jobs"].keys()!=runs.keys()):
        return dict(refused,reason="incomplete_projections")
    v = snapshot["view"]
    goals = base = None
    targets = {}
    rows = []
    for label in order:
        job = m["jobs"][label]
        cfg = runs[label]
        logical,worker = cfg["target"]
        if (job["state"]!="done" or job["exit"]!=0 or job["argv_role"]!="projection"
                or worker in targets or logical!=v["id"] or cfg.get("attempt",0)!=v["attempt"]
                or tuple(cfg["online"][1:])!=(snapshot["period_ns"],snapshot["delay_ns"])):
            return dict(refused,reason="different_target_clock_or_job",label=label)
        targets[worker] = label
        folder = root/"results"/label
        replay = list(study.rows(folder,"replay"))
        expected = (logical,v["attempt"],v["dispatch_id"],v["send_ns"])
        if [r["arm"] for r in replay]!=["base","changed"] or any(
                tuple(int(r[k]) for k in ("id","attempt","dispatch_id","at_ns"))!=expected
                for r in replay):
            return dict(refused,reason="different_native_cut",label=label)
        # The E06 manifest check binds all copied bases to one execution.
        for side in ("base","changed"):
            path = folder/side
            proposal,actual = _public_prefix(study,path,snapshot)
            if actual!=(proposal if side=="base" else worker):
                return dict(refused,reason="different_assignment",label=label)
            slo = list(study.rows(path,"slo"))
            keys = [(r["root"],r["terminal"],r["tenant"],r["model_limit_ns"],r["end_limit_ns"])
                    for r in slo]
            if not keys or (goals is not None and goals!=keys):
                return dict(refused,reason="different_or_missing_objectives",label=label)
            goals = keys
            outcome = dict(proposed=proposal,actual=actual,joint_ok=[int(r["joint_ok"]) for r in slo])
            if side=="base":
                if base is not None and base!=outcome:
                    return dict(refused,reason="different_projected_base")
                base = outcome
            else:
                rows.append(dict(outcome,label=label,target=worker,changed=actual!=proposal,
                                 eligible_for_deployment=False))
    if receipt(results)!=origin:
        return dict(refused,reason="changed_snapshot")
    return dict(refused,status="audited",origin=origin,declared_order=list(runs),
                order=order,primary=launch["primary"],
                one_process_argv=launch["argv"],ordered_goals=goals,base=base,projections=rows,
                scope_limit="public_prefix_assignments_and_objectives_only")
