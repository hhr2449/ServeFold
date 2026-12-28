"""Prepare a native C28 study in a new directory. Does not run the engine."""
import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_input import observe, require
from agent_graph import graph, scenarios
from servefold21 import Study
from study import command, digest, expand, DEFAULT, validate
from workload import replies

FILES = dict(templates="templates.txt", jobs="jobs.pd", rules="rules.flow",
             steps="retire.steps", cluster="cluster.cfg")
CLUSTER = ["2 2 10 20 1 1 least"] + ["16384 1 0 0 16 16"]*2 + ["16384 2 0 0"]*2 + ["1"]


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf-8", newline="\n")


def plans(i, n, attempts, policy, mode):
    # No recovered prefix labels in this profile. Allocate disjoint private prompts.
    yield f"tokens {i} " + " ".join(str((1 << 60)+(i << 20)+j) for j in range(n["prompt"]))
    width, accept, seed = policy["width"], policy["accept"], policy["seed"]
    for a in range(n["retry"]["max_retries"]+1):
        first = (1 << 58) + (i << 16) + a
        if mode == "generate":
            yield f"plan {i} {a} {width} {accept} {policy['stop_ppm']} {seed} {first}"
            continue
        # C28 supplies the legal stop-after pattern for actual grants. Rebind
        # only the attempt and seed; no recorded finish time enters the plan.
        for line in replies(i, attempts[a]["output"], policy["ceiling"], first, [], width, accept):
            fields = line.split()
            fields[2] = str(a)
            if fields[0] == "plan":
                fields[6] = str(seed)
            yield " ".join(fields)


def emit(root, observation, mode):
    config = observation["declaration"]
    nodes, index = graph(observation, mode)
    runs = scenarios(config, nodes)
    policy = config["generation"]
    servers = {t["server"] for n in nodes.values() for t in n["tools"]}
    count = len(servers)
    require(servers == set(range(count)), "number tool servers from zero without gaps")
    jobs, templates = ["1 1 0 1"], []
    rules = [str(count), f"stable-input {len(nodes)}"]
    with (root/FILES["steps"]).open("x", encoding="ascii", newline="\n") as steps, \
         (root/"identity.csv").open("x", encoding="utf-8", newline="") as keys:
        ids = csv.writer(keys)
        ids.writerow("id key kind source_id source_row parent_key ordinal".split())
        for key, n in nodes.items():
            i, parents = n["id"], n["parents"]
            p = nodes[parents[0]]["id"] if parents else -1
            ids.writerow([i,i,"seed","","",p if parents else "",""])
            shape = f"{n['prompt']} {policy['ceiling']}"
            jobs.append(f"{i} {p} {n['clock_ns']} {shape}")
            templates.append(f"-1 0 {shape} 0 0")
            rules.append(f"task {i} {i} {n['tenant']} {n['model']}")
            for other in parents[1:]:
                rules.append(f"edge {nodes[other]['id']} {i}")
            if n["when"] != "success":
                rules.append(f"when {i} {n['when']}")
            retry = n["retry"]
            if retry["timeout_ns"] >= 0 or retry["max_retries"]:
                rules.append(f"retry {i} {retry['timeout_ns']} {retry['max_retries']} {retry['backoff_ns']}")
            for t in n["tools"]:
                rules.append(f"tool {i} {t['server']} {t['duration_ns']} {t['timeout_ns']} {t['backoff_ns']}")
            for line in plans(i,n,index[key],policy,mode):
                print(line, file=steps)
    for o in config.get("objectives", []):
        i = nodes[o["root"]]["id"]
        t = nodes[o["terminal"]]["id"]
        rules.append(f"slo {i} {t} {o['model_ns']} {o['end_ns']}")
    for field, lines in (("templates",templates),("jobs",jobs),("rules",rules),("cluster",CLUSTER)):
        (root/FILES[field]).write_text("\n".join(lines)+"\n", encoding="ascii", newline="\n")

    hashes = {k:digest(root/v) for k,v in FILES.items()}
    hashes["identity"] = digest(root/"identity.csv")
    builder = {name:digest(Path(__file__).with_name(name))
               for name in ("agent_input.py","agent_graph.py","agent_study.py")}
    dump(root/"agent.json", dict(mode=mode, nodes=nodes, observation=observation,
                                  bindings_sha256=hashes, builder_sha256=builder, arms=runs))
    description = dict(common=dict(**FILES, host_pages=4, draft_ns=1, audit=True, execution="step"),
                       runs=runs, provenance=dict(identity="identity.csv", agent="agent.json"))
    for name, arm in expand(description).items():
        cfg = {**DEFAULT, **description["common"], **arm}
        validate(name,cfg)
        command(cfg)  # construct argv only
    dump(root/"study.json", description)


def prepare(declaration, source, out, mode):
    dest = Path(out).resolve()
    if dest.exists():
        raise FileExistsError(dest)
    observed = observe(declaration, source)
    with TemporaryDirectory(dir=dest.parent) as scratch:
        stage = Path(scratch)/"input"
        stage.mkdir()
        emit(stage, observed, mode)
        stage.rename(dest)
    return Study.load(dest/"study.json")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("declaration")
    cli.add_argument("csv")
    cli.add_argument("out")
    cli.add_argument("--mode", choices=("generate","replay"), required=True)
    args = cli.parse_args()
    print(prepare(args.declaration,args.csv,args.out,args.mode).directory/"study.json")
