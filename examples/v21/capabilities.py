"""Profile boundaries and SDK/CLI adapters for C28-C04."""
from functools import cache
from pathlib import Path
import json

import study


@cache
def enabled():
    return frozenset(study.read_json(study.ROOT/"C22.json")["extensions"])


def require_extension(name, feature):
    if name not in enabled():
        flags = "--extension agent --extension agent-pair" if name=="agent-pair" else "--extension "+name
        raise ValueError(f"{feature} requires {flags} when preparing this package")


def validate_profile(label, cfg, provenance):
    if cfg.get("first_dispatch_id"):
        if "identity" in provenance:
            raise ValueError(f"{label}: first_dispatch_id conflicts with stable input keys")
        if "online" not in cfg:
            raise ValueError(f"{label}: first_dispatch_id requires an online so21: plugin")
    if "defer_suffix" in cfg:
        require_extension("suffix",f"{label} defer_suffix")
        if cfg["defer_suffix"] and (cfg.get("branch")!="fork" or not cfg.get("share_prefix")):
            raise ValueError(f"{label}: defer_suffix requires branch=fork and share_prefix=true")
    if cfg["execution"]=="adaptive":
        require_extension("adaptive",label)
    if "owners" in enabled() and (not cfg.get("steps") or cfg.get("select_output")):
        raise ValueError(f"{label}: owners requires steps and select_output=false for every run")
    if "pair" in provenance and "agent" not in provenance:
        raise ValueError(f"{label}: pair provenance requires the matching Agent registry")
    if "agent" in provenance:
        require_extension("agent",label)
        if "pair" in provenance:
            require_extension("agent-pair",label)
        if "identity" not in provenance or not cfg.get("steps"):
            raise ValueError(f"{label}: Agent needs its frozen identity and generation steps")
        bad = [k for k in ("first_dispatch_id","jitter","select_output") if cfg.get(k)]
        if bad:
            raise ValueError(f"{label}: unsupported Agent evidence options {bad}")


def check_agent(root, runs, paths):
    """Reject stale client assets before committing an expensive study."""
    meta = study.read_json(root/paths["agent"])
    if "builder_sha256" not in meta:
        raise ValueError("Agent input lacks builder_sha256. Regenerate with agent-input")
    if ("pair" in paths)!=("pair_sha256" in meta):
        raise ValueError("pair registry added or removed after Agent generation")
    if "pair" in paths:
        registry = study.read_json(root/paths["pair"])
        if "local" not in runs or "reference_run" in registry:
            if (registry.get("reference_run")!="p0" or registry["namespace"]!="g05-same-time-cut"
                    or set(runs)!={"p0","p1"} or set(registry["online_bindings"])!=set(runs)
                    or runs["p0"]["online"]!=runs["p1"]["online"]
                    or any(runs["p"+str(i)].get("target")!=[2,i] for i in (0,1))):
                raise ValueError("need local or the two registered locked06 overrides")
            from cut06 import check_inputs
            check_inputs(root,runs,paths)
        if study.digest(root/paths["pair"])!=meta["pair_sha256"]:
            raise ValueError("pair registry changed after generation")
        for name,expected in registry.get("online_bindings",{}).items():
            if name in runs and runs[name].get("online")!=expected:
                raise ValueError(f"{name}: online policy, plugin bytes, period or delay changed")
    for name,cfg in runs.items():
        for k in ("identity","templates","jobs","rules","steps","cluster"):
            frozen = paths[k] if k=="identity" else cfg[k]
            if Path(frozen).stem!=meta["bindings_sha256"][k]:
                raise ValueError(f"{name}: {k} changed since Agent generation")
        if name in meta["arms"]:
            from agent_graph import registered
            expected = registered(meta["arms"],name,cfg,paths)
            for field in ("target","attempt","branch","cancel"):
                if cfg.get(field)!=expected.get(field):
                    raise ValueError(f"{name}: changed declared Agent {field}")


def agent_input(declaration, source, directory, mode, controls):
    if mode not in ("generate","replay"):
        raise ValueError("select generate or replay explicitly")
    if controls is not None:
        require_extension("agent-pair","Agent controls")
        from pair_inputs import prepare
        return prepare(declaration,source,controls,directory,mode)
    require_extension("agent","Agent input")
    from agent_study import prepare
    return prepare(declaration,source,directory,mode)


def agent_pair(results, *, effects=False, **selection):
    require_extension("agent-pair","business-key pairing")
    from agent_pair import compare
    reader = None
    if effects:
        require_extension("stream-report","independent node effects")
        from pair_stream import iter_agent_pairs
        reader = iter_agent_pairs
    return compare(results.directory,effect_reader=reader,**selection)


def joint_price(results, grid, choices, observations, rerouted):
    require_extension("joint-price","joint calibration")
    from research_api import receipt
    from runstate import seal
    from sf_joint_sdk import assess
    origin = receipt(results)
    spec = study.read_json(results.directory/"study.json")
    if grid.get("mode")!="listed" or not grid.get("worlds"):
        raise ValueError("joint-price requires listed worlds with named cells")
    for key,p in choices.items():
        if p["metric"] in ("target","window") and p["reference"][0] not in grid["worlds"]:
            raise ValueError(f"{key}: unknown reference world {p['reference'][0]}")
    if not {"cards","pages"} <= spec["budget"].keys():
        raise ValueError("joint-price requires cards and pages in the committed budget")
    if "quote" not in grid and (spec["rates"] is None or "cost_nano" not in spec["budget"]):
        raise ValueError("joint-price needs worker rates and cost_nano, or an explicit quote")
    for world in grid["worlds"].values():
        for label in world["runs"].values():
            name,_,arm = label.partition(".")
            if name not in spec["runs"]:
                continue  # sf_joint reports uncommitted cells explicitly.
            c = spec["runs"][name]
            if arm not in (("base","changed") if c.get("branch") else ("",)):
                raise ValueError(f"{label}: use an existing arm of {name}")
            missing = [k for k in ("memory","wire_routes","share_links") if not c.get(k)]
            if not c["topology"].startswith("paths:"):
                missing.append("topology=paths:FILE")
            if "tensor_prices" in grid and not c.get("clock","").startswith("tensor:"):
                missing.append("clock=tensor:FILE")
            if missing:
                raise ValueError(f"{label}: joint-price requires {', '.join(missing)}")
    evidence = list(observations)
    answer = assess(results,grid,evidence,choices=choices,rerouted=rerouted)
    if answer["snapshot_sha256"]!=origin["snapshot_sha256"]:
        raise ValueError("snapshot changed during pricing")
    answer.update(origin,grid_sha256=seal(grid),choices_sha256=seal(choices),
                  observations_sha256=seal(evidence),rerouted_sha256=seal(rerouted or {}))
    return answer


def external_device(results,arm,number,target,model_names,limits):
    require_extension("joint-price","external device projection")
    unknown = limits.keys()-{"deadline_ns","card_budget_ns","max_cards"}
    if unknown:
        raise ValueError(f"unknown external device limits {sorted(unknown)}. Use ns or card-ns")
    from research_api import receipt
    from sf_device import from_arm
    origin = receipt(results)
    device = from_arm(results,arm,number,target=target,model_names=model_names,**limits)
    if receipt(results)!=origin:
        raise ValueError("snapshot changed during external projection")
    return dict(**origin,arm=arm,round=number,target=target,model_names=model_names,
                limits=limits,external_device=device)


def query(args):
    if args.command=="agent-input":
        plan = study.Study.from_agent(args.declaration,args.source,args.directory,
                                      mode=args.mode,controls=args.controls)
        print(plan.directory/"study.json")
        return
    results = study.Results(args.source)
    if args.command=="deploy":
        answer = results.deploy(args.reference,*args.others)
    elif args.command=="external-device":
        require_extension("joint-price","external device projection")
        profile = study.read_json(args.profile)
        if not {"target","model_names"}<=profile.keys():
            raise ValueError("provide an explicit target and model_names in the device profile")
        answer = results.external_device(args.arm,args.number,target=profile["target"],
                                         model_names=profile["model_names"],**profile.get("limits",{}))
    elif args.command=="agent-pair":
        require_extension("agent-pair","business-key pairing")
        from pair_select import NotPairable
        try:
            answer = results.agent_pair(treated=args.treated,control=args.control,key=args.key,
                                        worker=args.worker,attempt=args.attempt,effects=args.e_effects)
        except NotPairable as exc:
            answer = dict(status="not_pairable",reason=str(exc))
    else:
        require_extension("joint-price","joint calibration")
        from sf_study import load, samples
        answer = results.joint_price(load(args.grid),choices=load(args.choices),
                                     observations=samples(args.samples) if args.samples else ())
    payload = json.dumps(answer,ensure_ascii=False,indent=2)
    if args.out:
        with args.out.open("x",encoding="utf-8") as file:
            file.write(payload+"\n")
    else:
        print(payload)


def register_queries(sub):
    for name in ("deploy","agent-input","agent-pair","joint-price","external-device"):
        p = sub.add_parser(name)
        p.set_defaults(func=query)
        if name=="agent-input":
            p.add_argument("declaration",type=Path)
            p.add_argument("source",type=Path)
            p.add_argument("directory",type=Path)
            p.add_argument("--mode",choices=("generate","replay"),required=True)
            p.add_argument("--controls",type=Path)
            continue
        p.add_argument("source",type=Path)
        p.add_argument("--out",type=Path)
        if name=="deploy":
            p.add_argument("reference")
            p.add_argument("others",nargs="*")
        elif name=="external-device":
            p.add_argument("arm")
            p.add_argument("number",type=int)
            p.add_argument("profile",type=Path)
        elif name=="agent-pair":
            p.add_argument("--treated")
            p.add_argument("--control")
            p.add_argument("--key")
            p.add_argument("--worker",type=int)
            p.add_argument("--attempt",type=int,default=0)
            p.add_argument("--e-effects",action="store_true")
        else:
            p.add_argument("grid",type=Path)
            p.add_argument("choices",type=Path)
            p.add_argument("--samples",type=Path)
