"""Optional G04 preparation. Uses the G03 client and C28 SDK, never starts a run."""
import argparse
from collections import defaultdict, deque
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_input import check_fields, integer, observe, require, unique
from agent_study import dump, emit
from servefold21 import Study
from study import digest, read_json


def waves(plan, definition):
    """Return the native directives and the actual predecessors used by gates."""
    if definition is None:
        return [], plan
    check_fields(definition, "mode cutoff_ns version members", "waves")
    mode = definition["mode"]
    require(mode in ("mixed-barrier","mixed-async"), "expected a mixed mode")
    limit = integer(definition["cutoff_ns"], "sample cutoff")
    version = integer(definition["version"], "version", 0, (1<<31)-1)
    members = definition["members"]
    require(isinstance(members,dict) and members and members.keys() <= plan.keys(), "unknown wave members")
    directives = [f"waves {mode} {limit} {version}"]
    groups = defaultdict(list)
    for k,n in plan.items():
        if k not in members:
            continue
        record = members[k]
        check_fields(record, "group policy", "sample")
        g = integer(record["group"], "group", 0, len(plan)-1)
        v = integer(record["policy"], "policy", 0, (1<<31)-1)
        require(len(n["parents"]) <= 1 and n["when"] == "success",
                f"{k}: sample consumers require at most one success parent")
        groups[g].append(k)
        directives.append(f"sample {n['id']} {g} {v}")

    expanded = dict(plan)
    for key in members:
        parents = plan[key]["parents"]
        if not parents or parents[0] not in members:
            continue
        p = parents[0]
        g = members[p]["group"]
        require(g != members[key]["group"], "sample depends on own wave")
        if mode == "mixed-barrier":
            # Primary parent remains first for the native nodes.csv check.
            expanded[key] = dict(plan[key], parents=[p]+[k for k in groups[g] if k != p])
    incoming = {k:len(n["parents"]) for k,n in expanded.items()}
    children = defaultdict(list)
    for k,n in expanded.items():
        for p in n["parents"]:
            children[p].append(k)
    ready = deque(k for k,v in incoming.items() if not v)
    while ready:
        for k in children[ready.popleft()]:
            incoming[k] -= 1
            if incoming[k] == 0:
                ready.append(k)
    require(not any(incoming.values()), "cycle introduced by a sample barrier")
    return directives, expanded


def prepare(declaration, source, controls, directory, mode, override=None):
    dest = Path(directory).resolve()
    if dest.exists():
        raise FileExistsError(dest)
    obs = observe(declaration, source)
    spec = obs["declaration"]
    options = json.loads(Path(controls).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    check_fields(options, "waves treatments policies", "controls")
    treatments = options.setdefault("treatments", {})
    if override:
        label,key,attempt,worker = override
        require(label not in treatments, "intervention already declared")
        treatments[label] = dict(key=key,attempt=int(attempt),worker=int(worker),branch="fork")
    require(not treatments or spec["scope"]=="persistent", "business-key treatments need persistent keys")
    arms = spec.setdefault("arms", {})
    require(not (arms.keys() & treatments.keys()), "duplicate intervention")
    arms.update(treatments)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)/"inputs"
        stage.mkdir()
        emit(stage, obs, mode)
        study = read_json(stage/"study.json")
        meta = read_json(stage/"agent.json")
        rules = stage/study["common"]["rules"]
        directives,_ = waves(meta["nodes"],options.get("waves"))
        if directives:
            with rules.open("a",encoding="ascii",newline="\n") as f:
                for line in directives:
                    print(line,file=f)
            meta["bindings_sha256"]["rules"] = digest(rules)
        online_bindings = {}
        for label, online in options.get("policies",{}).items():
            require(label.isascii() and label.replace("_","").isalnum() and
                    label.lower() not in {k.lower() for k in study["runs"]}, "invalid policy run name")
            require(isinstance(online,list) and len(online)==3, "expected [policy, period_ns, delay_ns]")
            policy, period, delay = online
            require(policy == "builtin" or policy.startswith("so21:"), "only builtin or so21 policies")
            integer(period,"report period")
            integer(delay,"report delay")
            binding = policy
            if policy.startswith("so21:"):
                path = (Path(controls).resolve().parent/policy[5:]).resolve(strict=True)
                policy = "so21:"+str(path)
                binding = "so21:inputs/"+digest(path)+path.suffix
            online_bindings[label] = [binding,period,delay]
            study["runs"][label] = dict(online=[policy,period,delay])
        # This separate file is the only G04 metadata required by the selector.
        directory_map = dict(schema="ServeFold.pair/1", scope=spec["scope"],
                             namespace=spec["namespace"], ids={k:n["id"] for k,n in meta["nodes"].items()},
                             waves=options.get("waves"), treatments=treatments,
                             policies=list(options.get("policies",{})),online_bindings=online_bindings)
        dump(stage/"pair.json",directory_map)
        meta["pair_sha256"] = digest(stage/"pair.json")
        meta["builder_sha256"]["pair_inputs.py"] = digest(Path(__file__))
        study["provenance"]["pair"] = "pair.json"
        dump(stage/"agent.json",meta)
        dump(stage/"study.json",study)
        stage.rename(dest)
    return Study.load(dest/"study.json")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("declaration","source","controls","directory"):
        cli.add_argument(field)
    cli.add_argument("--mode", choices=("replay","generate"), required=True)
    cli.add_argument("--override",nargs=4,metavar=("LABEL","KEY","ATTEMPT","P"))
    args = cli.parse_args()
    print(prepare(**vars(args)).directory/"study.json")
