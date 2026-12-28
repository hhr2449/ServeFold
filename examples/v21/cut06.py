"""One locked six-slot intervention. Compare complete siblings, never rank overrides."""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json

import cut_group
import runstate
import study
from agent_input import observe
from agent_pair import _read_pair
from pair_records import context
from pair_select import choose
from agent_study import dump, emit
from components09 import components, compare_components
from decision05 import replay
from g06_signal import observe as signal
from pair_select import need
from research_api import receipt as origin
from sf_cut06 import decide, from_prefix
from sf_locked07 import certify
from sf_suffix06 import _audit_complete

HERE = Path(__file__).resolve().parent
FIXTURE = HERE/"studies/cut06"
LABELS = ("p0","p1")
EXTENSIONS = ["agent","agent-pair","fork-age","same-cut","fork-pair","route-receipt","locked06"]
REUSE = ["prefix-index","stream-report","agent","agent-pair","fork-age","template-read",
         "fork-templates","same-cut","fork-pair","route-receipt","cut-reuse","locked06"]


def public_frame():
    # Declared before any output exists. Inputs end at report(C), before
    # proposing C. A and B were already assigned in the same order at t=0.
    def view(j,t,prompt,counts):
        return dict(dispatch_id=j,id=j,attempt=0,tenant=0,model=0,prompt=prompt,
                    send_ns=t,sample_ns=0,offered=list(enumerate(counts)))
    confirmed = [(view(0,0,3,(0,0)),0,0),(view(1,0,1,(1,0)),1,1)]
    return from_prefix(confirmed,view(2,2,3,(1,1)),period_ns=0,delay_ns=2)


def observation():
    obs = observe(FIXTURE/"fork.json",FIXTURE/"locked.csv")
    spec = obs["declaration"]
    spec["arms"] = {
        prefix+label:dict(key="C",attempt=0,worker=p,branch=method)
        for method,prefix in (("fork",""),("replay","replay_")) for p,label in enumerate(LABELS)
    }
    return obs


def contract(plugin_hash):
    frame = public_frame()
    return dict(schema="ServeFold.locked/06",role="residual",policy_sha256=plugin_hash,
                source_sha256=study.digest(FIXTURE/"route05.c"),period_ns=0,delay_ns=2,
                original_sha256=study.digest(FIXTURE/"fork.json"),csv_sha256=study.digest(FIXTURE/"locked.csv"),
                source_binding="nominated binary, no compiler attestation",frame=frame,
                signal=signal(frame["view"],prefix_id=frame["prefix_id"],worker=1),
                prior=decide(frame),eligible_for_deployment=False)


def registry(meta,online):
    return dict(schema="ServeFold.pair/1",scope="persistent",namespace="g05-same-time-cut",
                reference_run="p0",policies=[],ids={k:n["id"] for k,n in meta["nodes"].items()},
                online_bindings={name:online for name in LABELS})


def prepare(folder,plugin,method,primary="p0"):
    obs = observation()
    dump(folder/"declared.json",obs["declaration"])
    obs["declaration_sha256"] = study.digest(folder/"declared.json")
    emit(folder,obs,"replay")  # generation steps, independent of PD fork vs replay
    spec = study.read_json(folder/"study.json")
    meta = study.read_json(folder/"agent.json")
    key = study.digest(plugin)
    dump(folder/"locked06.json",contract(key))
    dump(folder/"pair.json",registry(meta,["so21:inputs/"+key+plugin.suffix,0,2]))
    meta["builder_sha256"]["cut06.py"] = study.digest(Path(__file__))
    meta["pair_sha256"] = study.digest(folder/"pair.json")
    dump(folder/"agent.json",meta)
    spec["provenance"].update(pair="pair.json",declared="declared.json",locked06="locked06.json",
                              locked_trace=str(FIXTURE/"locked.csv"),locked_spec=str(FIXTURE/"fork.json"),
                              locked_plugin_source=str(FIXTURE/"route05.c"))
    prefix = "" if method=="fork" else "replay_"
    order = (primary,*(name for name in LABELS if name!=primary))
    spec["runs"] = {name:dict(spec["runs"][prefix+name],online=["so21:"+str(plugin),0,2],audit_g05=True)
                    for name in order}
    if method=="fork":
        for cfg in spec["runs"].values():
            cfg["share_prefix"] = True
    plan = study.Study(folder,spec)
    # This is an input-level proof, never an observation or policy input.
    dump(folder/"locked07.json",certify(plan))
    spec["provenance"]["input_bound07"] = "locked07.json"
    return plan


def package():
    version = study.read_json(study.ROOT/"C22.json")
    need(version["core"]=="V22-intervene" and
         version["extensions"] in (EXTENSIONS+["fair08"],REUSE+["fair08"]),
         "requires the V22 intervention build")
    need(version["artifacts"].get("bin/"+study.BINARY.name)==study.digest(study.BINARY),
         "requires the program published with this package")
    for leaf in ("locked.csv","fork.json","route05.c"):
        name = "examples/v21/studies/cut06/"+leaf
        need(version["additions"][name]==study.digest(study.ROOT/name),f"changed {leaf}")


def check_inputs(root,runs,paths):
    package()
    need(set(runs)==set(LABELS),"expected p0 and p1")
    cfg = runs["p0"]
    method = cfg["branch"]
    need(method in ("fork","replay"),"unknown cut method")
    uri,period,delay = cfg["online"]
    need(uri.startswith("so21:inputs/") and (period,delay)==(0,2) and cfg["audit_g05"],
         "different plugin, receipt or report clock")
    plugin = root/uri[5:]
    key = study.digest(plugin)
    need(plugin.stem==key,"unbound frozen plugin")
    info = contract(key)
    need(study.read_json(root/paths["locked06"])==info,"different plugin, fixture or public frame")
    for part,field in (("locked_spec","original_sha256"),("locked_trace","csv_sha256"),
                       ("locked_plugin_source","source_sha256")):
        need(study.digest(root/paths[part])==info[field],f"changed {part}")
    meta = study.read_json(root/paths["agent"])
    obs = observation()
    declared = root/paths["declared"]
    obs["declaration_sha256"] = study.digest(declared)
    need(study.read_json(declared)==obs["declaration"] and meta["observation"]==obs
         and meta["mode"]=="replay","changed trace, Agent declaration or generation mode")
    for name in ("agent_input.py","agent_graph.py","agent_study.py","cut06.py"):
        need(meta["builder_sha256"][name]==study.digest(HERE/name),f"different builder {name}")
    need(study.read_json(root/paths["pair"])==registry(meta,cfg["online"])
         and study.digest(root/paths["pair"])==meta["pair_sha256"],"different pairing contract")
    for p,label in enumerate(LABELS):
        arm = runs[label]
        need(arm==dict(cfg,target=[2,p]) and arm["attempt"]==0
             and bool(arm.get("share_prefix"))==(method=="fork") and arm["execution"]=="step",
             f"{label}: expected exactly one change of worker")
    bound = certify(study.Study(root,dict(runs=runs)))
    need(study.read_json(root/paths["input_bound07"])==bound,"different locked input bound")
    return dict(info,input_bound07=bound)


def complete_group(root,m):
    runstate.check_manifest(study,root,m)
    spec = study.read_json(root/"study.json")
    runs = spec["runs"]
    need(m["complete"] and set(m["jobs"])==set(LABELS),"both committed pairs and reports required")
    info = check_inputs(root,runs,spec["provenance"])
    grouped = m["locked_launch"]=="group"
    need(grouped==("cut_group" in m),"missing or unexpected group invocation")
    for label,cfg in runs.items():
        need(("argv_role" in m["jobs"][label])==grouped,"wrong command provenance")
        if not grouped:
            runstate.check_cell(study,root,m,label,cfg)
    return info


def contrast_static(order,base,rows):
    """Post-commit comparison with G's hand calculation. No policy input."""
    path = FIXTURE/"locked06.expected.json"
    key = study.digest(path)
    version = study.read_json(study.ROOT/"C22.json")
    need(key==version["additions"][path.relative_to(study.ROOT).as_posix()],"changed G06 expectation")
    ref = study.read_json(path)
    need(ref["schema"]=="ServeFold.G06.static/1" and ref["scope"]=="hand_derived_only",
         "unrecognized G06 reference")
    checks = {}
    for label,seq in [("base",base)]+[(k+".changed",rows[k]["decisions"]) for k in order]:
        suffix = ref["suffixes"][ref["arm_projection"][label]]
        diff = None
        for d,expected in zip(seq,ref["common_prefix"]+suffix,strict=True):
            v = d["view"]
            n = dict(v["offered"])
            actual = [d["key"],v["send_ns"],v["sample_ns"],n[0],n[1],d["proposed"],
                      d["actual"],*d["tail_after_ns"]]
            if diff is None and actual!=expected:
                diff = dict(dispatch_id=v["dispatch_id"],expected=expected,observed=actual)
        last = seq[-1]
        words = [len(seq),last["view"]["send_ns"],last["view"]["sample_ns"],*last["tail_after_ns"]]
        checks[label] = dict(first_difference=diff,derived_final_words=words,
                             agrees=diff is None and words==ref["final_state"][label])
    return dict(source_sha256=key,scope="hand_derived_vs_reconstructed",
                columns=ref["decision_columns"],arms=checks)


def check_b_transfer(path, b, cmd):
    # Only locked06: B is the sole multi-token output. Its FIFO command is
    # logged at issue. The retirement, P unlock and D publication follow C.
    tag = path.parent.name + "." + path.name
    with study.part_file(path, "cut").with_suffix(".txt").open(encoding="ascii") as src:
        cut = [line.split() for line in src if line.startswith(("P ", "D ", "dma ", "workflow "))]
    physical = [r for r in cut if r[0] != "workflow"]
    need(physical == [s.split() for s in ("P 0 1 1", "P 1 1 1", "D 0 1 0 0 0 0 0", "D 1 0 0 0 0 0 0",
                                            f"dma {cmd['serial']} 1 0")],
         f"{tag}: wrong physical occupancy or pending DMA at C")
    cursor, = (int(r[1]) for r in cut if r[0] == "workflow")
    need((b["dispatch_id"], b["actual"], b["d"], cmd["d"]) == (1, 1, 0, 0)
         and (cmd["queued_ns"], cmd["start_ns"], cmd["end_ns"]) == (1, 1, 31),
         f"{tag}: expected B from P1 to D0 over [1,31)")
    reservation, = study.rows(path, "reservations")
    fields = ("time_ns","id","p","d","prompt_pages","full_pages","hit_pages",
              "active_hit_pages","restored_pages","pd_pages")
    need(tuple(int(reservation[k]) for k in fields) == (1,1,1,0,1,1,0,0,0,1),
         f"{tag}: wrong B reservation")
    sizes = {r["file"]:int(r["bytes"]) for r in study.rows(path.parent, "prefix")}
    base = path.parent / "base"
    with (base / "events.csv").open("rb") as events:
        need(sizes["events.csv"] == len(events.readline()), f"{tag}: early physical retirement")
    for name in ("commands.csv", "reservations.csv"):
        need(sizes[name] == (base / name).stat().st_size, f"{tag}: {name} not in prefix")
    serial = str(cmd["serial"])
    timeline = list(study.rows(path, "timeline"))
    need(0 <= cursor < len(timeline) and timeline[cursor]["event"] == "dispatch"
         and timeline[cursor]["dispatch_id"] == "2",
         f"{tag}: workflow cursor does not resume at C")
    transfer = sorted((r["event"],int(r["time_ns"]),int(r["seq"]) < cursor,
                       r["serial"],r["dispatch_id"],r["id"],r["attempt"],r["d"])
                      for r in timeline if r["event"] in ("issue","retire"))
    owner = (serial,"1","1","0","0")
    need(transfer == [("issue",1,True,*owner), ("retire",31,False,*owner)],
         f"{tag}: B command missing on one side of the cut")
    seen = sorted((r["event"], r["id"], r["p"], r["serial"], int(r["time_ns"]))
                  for r in study.rows(path, "events") if r["serial"] == serial or r["id"] == "1")
    need(seen == [("publish","1","","",31), ("retire","","",serial,31), ("unlock","1","1","",31)],
         f"{tag}: B retirement, P1 release or D0 publication is missing or duplicated")
    summary, = study.rows(path, "flow_summary")
    final = [r for r in study.rows(path, "resources") if r["time_ns"] == summary["drained_ns"]]
    need(sorted((r["kind"],r["worker"]) for r in final) == [("D","0"),("D","1"),("P","0"),("P","1")],
         f"{tag}: missing final resources")
    for row in final:
        fields = ("used_p","outstanding") if row["kind"] == "P" else (
            "pinned","idle","write_locked","host_used","host_read_locked")
        need(all(int(row[k]) == 0 for k in fields), f"{tag}: retained pages or locks after drain")
    return dict(dispatch_id=1, serial=cmd["serial"], p=b["actual"], d=cmd["d"],
                retired_ns=cmd["end_ns"], drained_ns=int(summary["drained_ns"]))


def audit(results):
    root = results.directory
    m = study.read_json(root/"manifest.json")
    info = complete_group(root,m)
    with study._read_prefixes():
        answer = _audit_snapshot(results,m,info)
    need(results.complete and study.read_json(root/"manifest.json")==m,
         "incomplete or changed snapshot at end of audit")
    return answer


def _audit_snapshot(results,m,info):
    root = results.directory
    ctx = context(root)
    frame = info["frame"]
    rows = {}
    common = None
    for p,label in enumerate(LABELS):
        selected = choose(ctx["spec"]["runs"],ctx["registry"],key="C",attempt=0,worker=p)
        need(selected["kind"]=="override" and selected["control"]==label+".base"
             and selected["treated"]==label+".changed","different locked pair")
        path = root/"results"/label
        pair = _read_pair(root,m,ctx,selected,path/"base",path/"changed")
        receipt = pair["receipt"]
        tx = pair["intervention"]
        need(receipt["snapshot_sha256"]==m["snapshot_sha256"] and receipt["cut"]==(2,2,0)
             and tx["treated"]==label+".changed" and tx["control"]==label+".base",
             "different comparison, dispatch or snapshot")
        decisions = {}
        b_physical = {}
        pending_b, = [a for a in pair["attempts"] if (a["key"],a["attempt"])==("B",0)]
        for side in ("control","treated"):
            path = root/"results"/Path(*tx[side].split("."))
            proof = replay(path,pair["attempts"],side,"residual",0,2,receipt["cut"])
            checkpoint = proof["checkpoint"]
            need(checkpoint["live"]==(1,1) and not checkpoint["queued"],"not the locked B cut")
            timeline = proof["decisions"]
            need([d["key"] for d in timeline]==["A","B","C","R","X","Y"],"different dispatch sequence")
            current = timeline[2]
            command, = pending_b[side]["pd_commands"]
            need(command["pages"]==1 and command["start_ns"]<=current["view"]["send_ns"]<command["end_ns"]
                 and timeline[1]["audit_only"]["unlock_ns"]==command["end_ns"],
                 "B's one-page transfer does not cross C or unlock at its end")
            b_physical[side] = check_b_transfer(path,pending_b[side],command)
            confirmed = [(d["view"],d["proposed"],d["actual"]) for d in timeline[:2]]
            visible = from_prefix(confirmed,current["view"],period_ns=0,delay_ns=2)
            need(visible==frame and list(current["tail_before_ns"])==frame["tail_before_ns"]
                 and current["proposed"]==frame["proposals"]["residual"]
                 and current["actual"]==(p if side=="treated" else current["proposed"]),
                 "different public history, proposal or actual assignment")
            if common is None:
                common = checkpoint
            need(common==checkpoint,"different plugin or native routing checkpoint")
            decisions[side] = proof
        goals = pair["objectives"]
        need([(r["root"],r["terminal"],r["model_limit_ns"],r["end_limit_ns"],r["occurrence"])
              for r in goals["claims"]]==[("C","C",6,6,0),("X","X",2,2,0)],
             "different objective order or deadlines")
        if info["input_bound07"]["status"]=="refused":
            need(goals["control"]<2 and goals["treated"]<2,
                 f"{label}: both goals met despite the frozen prefill bound, retain evidence")
        control = (decisions["control"],pair["work"]["control"],[r["control"] for r in goals["claims"]])
        if p==0:
            baseline = control
        else:
            need(control==baseline,"different original policies, bases or objective ledgers")
        rows[label] = dict(receipt=receipt,intervention=tx,objectives=goals,first=pair["first"],
                           b_transfer=pending_b["treated"]["pd_commands"], b_physical=b_physical,
                           decisions=decisions["treated"]["decisions"],eligible_for_deployment=False)
    group = m.get("cut_group")
    suffix = _audit_complete(results,frame) if group else None
    if group:
        need(suffix["status"]=="audited","F06 suffix audit refused this group")
    binding = origin(results)
    need(binding["snapshot_sha256"]==m["snapshot_sha256"],"study changed during comparison")
    order = list(study.read_json(root/"study.json")["runs"])
    actual = [group["argv"]] if group else [m["jobs"][k]["argv"] for k in order]
    # One list per committed native call, in physical rather than report order.
    physical = ([["base",*(k+".changed" for k in group["order"])]] if group else
                [[k+".base",k+".changed"] for k in order])
    method = study.read_json(root/"study.json")["runs"]["p0"]["branch"]
    native = components(root,m,method,group["order"] if group else order)
    static = contrast_static(order,baseline[0]["decisions"],rows)
    return dict(scope="locked06_forced_interventions",origin=binding,inputs=info,argv=actual,
                declaration_order=order,execution_order=group["order"] if group else order,
                committed_calls=physical,method=method,
                native_components=native,
                checkpoint_audit=common,base=baseline[0]["decisions"],cells=rows,
                suffix_audit=suffix,static_comparison=static,selected=None)


def resume(stage):
    if not stage.exists():
        return cut_group.resume(stage)
    m = study.read_json(stage/"manifest.json")
    runstate.check_manifest(study,stage,m)
    if not m["complete"]:
        spec = study.read_json(stage/"study.json")
        check_inputs(stage,spec["runs"],spec["provenance"])
        need(m["locked_launch"]=="independent","not an independent study")
        runstate.execute(study,stage,study.BINARY,study_id=m["study_id"])
    return study.Results(stage)


def run_locked(argv):
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("out",type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plugin",type=Path,help="new group with nominated G05 residual library")
    mode.add_argument("--resume",action="store_true",help="finish projections/reports or read the completed study")
    cli.add_argument("--primary",choices=LABELS,help="first declared worker, consumed last in a group")
    control = cli.add_mutually_exclusive_group()
    control.add_argument("--replay",action="store_true",help="two independent replay pairs")
    control.add_argument("--group-replay",action="store_true",help="one base, two full replay overrides")
    control.add_argument("--independent-fork",action="store_true",help="two independent fork pairs")
    cli.add_argument("--against",type=Path,help="read-only comparison with a published control")
    args = cli.parse_args(argv)
    fresh = args.replay or args.group_replay or args.independent_fork or args.primary
    if (fresh and not args.plugin) or (args.against and not args.resume):
        cli.error("method and order need --plugin, --against needs --resume")
    package()
    dest = args.out.resolve()
    if dest.is_relative_to(study.ROOT):
        cli.error("keep results outside the installed package")
    stage = dest.with_name(dest.name+".pending")
    raw = stage.with_name(stage.name+".building")
    if args.against and not dest.is_dir():
        cli.error("--against requires an already published group")
    if sum(path.exists() for path in (dest,stage,raw))>1:
        cli.error("conflicting published and private attempts")
    if args.resume:
        results = study.Results(dest) if dest.exists() else resume(stage)
    else:
        if dest.exists() or stage.exists() or raw.exists():
            cli.error("destination or group already exists")
        with TemporaryDirectory(dir=dest.parent) as tmp:
            method = "replay" if args.replay or args.group_replay else "fork"
            plan = prepare(Path(tmp),args.plugin.resolve(strict=True),method,args.primary or "p0")
            results = plan.run(stage) if args.replay or args.independent_fork else cut_group.run(plan,stage)
    answer = audit(results)
    if results.directory==stage:
        if dest.exists():
            raise FileExistsError(dest)
        stage.rename(dest)
    if args.against:
        control = study.Results(args.against)
        other = audit(control)
        need(other["origin"]["study_id"]!=answer["origin"]["study_id"],"same study used as control")
        matched = cut_group.compare_results(results,control)
        a,b = answer["committed_calls"],other["committed_calls"]
        aligned = matched["fork_grouped"]==matched["control_grouped"]
        if aligned:
            need(a==b and matched["method"]=="replay","different native arm order or method")
        matched.update(fork_calls=a,control_calls=b,
                       same_native_schedule=aligned,
                       scope="logical_outputs_same_schedule" if aligned else "logical_outputs_only",
                       timing_evidence=None)
        need(matched["group"]["snapshot_sha256"]==answer["origin"]["snapshot_sha256"] and
             matched["control"]["snapshot_sha256"]==other["origin"]["snapshot_sha256"],
             "changed study between arm audit and comparison")
        matched["business_status"] = "matched"
        matched["component_comparison"] = compare_components(
            answer["native_components"],other["native_components"],aligned)
        key = ("group_" if matched["control_grouped"] else "independent_")+matched["method"]
        answer[key] = matched
    return answer


if __name__=="__main__":
    print(json.dumps(run_locked(None),ensure_ascii=False,indent=2))
