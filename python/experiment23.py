"""Select a routing policy, check later windows and rerun a single dispatch."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from api18 import load
import j1_23
from outcome23 import compare, evaluate, select, transfer, original_instance, verify_identity
from prepare23 import PACKER, prepare, target, validate
from study20 import atomic_json, signature, software
from version20 import VERSION
from workload import digest


def program(plan):
    identity = software()
    identity["files"]["bin/j1_23"] = digest(j1_23.BINARY)
    if plan["candidates"][0]["model"] == "tp1-4090":
        for path in (j1_23.TP1,j1_23.DOMAIN):
            identity["files"][path.relative_to(j1_23.ROOT).as_posix()] = digest(path)
    return dict(version=VERSION, **identity)


def frozen(root):
    record = load(root/"inputs.json")
    claimed = record.pop("fingerprint")
    if signature(record) != claimed or record["version"] != VERSION or record["packer_sha256"] != digest(PACKER):
        raise ValueError("study input fingerprint or packing program differs")
    plan = record["plan"]
    validate(plan)
    for i,m in enumerate(record["windows"]):
        d = root/f"w{i}/input"
        if load(d/"manifest.json") != {k:v for k,v in m.items() if k not in ("window","kvt_sha256")}:
            raise ValueError(f"w{i}: input manifest changed")
        for name,key in (("ids.csv","ids"),("trace.csv","trace"),("window.kvt","kvt")):
            if digest(d/name) != m[key+"_sha256"]:
                raise ValueError(f"w{i}: changed {name}")
    if "intervention" in plan:
        p = plan["intervention"]
        if target(p, root/f"w{p['window']}/input") != record["target"]:
            raise ValueError("intervention target differs from the frozen request")
    return dict(record, fingerprint=claimed)


def hashes(folder):
    return {f.name:digest(f) for f in sorted(folder.iterdir()) if f.is_file() and f.name != "complete.json"}


def check_inputs(cell, config, kvt, files):
    identity = load(cell/"identity.json")
    actual = {"config": digest(config), "source":kvt, "trace":kvt, "binary":files["bin/j1_23"]}
    if "examples/f23/tp1.txt" in files:
        actual.update(profile=files["examples/f23/tp1.txt"], domain=files["examples/f23/tp1-domain.json"])
    for k,v in actual.items():
        if identity[k] != v:
            raise ValueError(f"{config}: native {k} identity differs from the frozen plan")


def execute(folder, candidate, fingerprint, kvt, files, point=None, *, control=False):
    """Commit each complete cell with its exact inputs. Leave uncommitted work out of rankings."""
    name = candidate["name"]
    spec = {k:v for k,v in candidate.items() if k != "name"}
    spec["trace"] = "../input/window.kvt"
    if point:
        spec["override"] = dict(id=point["id"], instance=point["instance"])
    label = ("same" if control else "alternate") if point else "base-"+name
    config = folder/"plans"/(label+".json")
    dest = folder/label if point else folder/"cells"/name
    key = signature([fingerprint,folder.name,label,spec])
    if dest.exists():
        seal = load(dest/"complete.json")
        if seal["key"] != key or load(config) != spec or seal["files"] != hashes(dest):
            raise ValueError(f"{dest}: completed candidate changed")
        check_inputs(dest, config, kvt, files)
        return seal
    config.parent.mkdir(exist_ok=True)
    atomic_json(config, spec)
    dest.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)/"run"
        try:
            j1_23.run(config,stage)
        except (ValueError,OSError) as err:
            raise ValueError(f"{folder.name}/{label}: {err}") from err
        check_inputs(stage, config, kvt, files)
        seal = dict(key=key,files=hashes(stage))
        atomic_json(stage/"complete.json",seal)
        stage.rename(dest)
    return seal


def commit_lock(path, value):
    if path.is_file():
        if load(path) != value:
            raise ValueError("development lock differs from the measured development window")
    else:
        atomic_json(path,value)


def experiment(config, out, *, trace=None, resume=False, stop_after_development=False):
    """Pass a config file to start. To continue a frozen run use config=None and resume=True."""
    root = Path(out)
    if resume:
        if config is not None or trace is not None:
            raise ValueError("resume reads the frozen inputs in --out. Omit --config")
        if (root/"result.json").exists():
            raise ValueError("study already completed. Use --replay into a new directory")
        inputs = frozen(root)
    else:
        if config is None:
            raise ValueError("provide --config or use --resume")
        inputs = prepare(config,root,trace=trace)
    plan = inputs["plan"]
    code = program(plan)
    fingerprint = signature([inputs["fingerprint"],code])
    software_file = root/"program.json"
    if software_file.exists() and load(software_file) != code:
        raise ValueError("resume requires the same software and Python")
    if not software_file.exists():
        atomic_json(software_file,code)
    results = []
    seals = {}
    point = inputs["target"]
    intervention = None
    for i,m in enumerate(inputs["windows"]):
        d = root/f"w{i}"
        cells = []
        bound = (fingerprint, m["kvt_sha256"], code["files"])
        for c in plan["candidates"]:
            key = f"w{i}/cells/{c['name']}"
            seals[key] = execute(d,c,*bound)
            cells.append(evaluate(root/key,d/"input/ids.csv",plan["slo"],c))
        winner = select(cells)
        row = dict(window=i,start=m["start"],origin_ns=m["origin_ns"],speed=m.get("speed",1),cells=cells,best=winner)
        if i == 0:
            lock = winner
            snapshot = dict(fingerprint=fingerprint,development=row)
            commit_lock(root/"development.json", snapshot)
            if stop_after_development:
                return dict(status="development_only",**snapshot)
        else:
            row["locked"] = transfer(lock,cells)
        results.append(row)
        if point and point["window"] == i:
            c = next(c for c in plan["candidates"] if c["name"] == point["candidate"])
            original = seals[f"w{i}/cells/{c['name']}"]
            same = dict(point,instance=original_instance(d,point))
            control = execute(d,c,*bound,same,control=True)
            seals[f"w{i}/same"] = control
            verify_identity(d,point,original,control)
            seals[f"w{i}/alternate"] = execute(d,c,*bound,point)
            intervention = compare(d,point,c,plan["slo"])
            intervention["impact_sha256"] = digest(d/"impact.csv")
    joint = []
    for group in zip(*(w["cells"] for w in results),strict=True):
        joint.append(dict(candidate=group[0]["candidate"],feasible=all(c["feasible"] for c in group),
                          gpu_ns=sum(c["gpu_ns"] for c in group)))
    result = dict(status="complete",version=VERSION,clock=plan["candidates"][0]["model"],fingerprint=fingerprint,slo=plan["slo"],
                  windows=results, development=lock, hindsight=select(joint), intervention=intervention,
                  evidence={k:signature(v) for k,v in seals.items()})
    from report23 import render
    render(result,root/"report.html",plan)
    result["report_sha256"] = digest(root/"report.html")
    atomic_json(root/"completion.json",dict(result=signature(result),program=signature(code)))
    atomic_json(root/"result.json",result)
    return result


def verify23(source):
    """Check the frozen plan, development lock and native receipts without simulating."""
    source = Path(source)
    expected = load(source/"result.json")
    inputs = frozen(source)
    code = load(source/"program.json")
    fingerprint = signature([inputs["fingerprint"],code])
    if expected["fingerprint"] != fingerprint or expected["slo"] != inputs["plan"]["slo"]:
        raise ValueError("results disagree with the frozen study")
    snapshot = dict(fingerprint=fingerprint,development=expected["windows"][0])
    if load(source/"development.json") != snapshot or snapshot["development"]["best"] != expected["development"]:
        raise ValueError("development lock differs from the recorded outcome")
    if load(source/"completion.json") != dict(result=signature(expected),program=signature(code)):
        raise ValueError("completed result or program receipt changed")
    if digest(source/"report.html") != expected["report_sha256"]:
        raise ValueError("report.html changed")
    cells = {}
    for i,m in enumerate(inputs["windows"]):
        for c in inputs["plan"]["candidates"]:
            cells[f"w{i}/cells/{c['name']}"] = (i,"base-"+c["name"])
        if inputs["target"] and inputs["target"]["window"] == i:
            for action in ("same","alternate"):
                cells[f"w{i}/{action}"] = (i,action)
    if cells.keys() != expected["evidence"].keys():
        raise ValueError("incomplete cell evidence for the frozen plan")
    for key,(i,label) in cells.items():
        claimed = expected["evidence"][key]
        cell = source/key
        check_inputs(cell,source/f"w{i}/plans/{label}.json",inputs["windows"][i]["kvt_sha256"],
                     code["files"])
        seal = load(cell/"complete.json")
        if signature(seal) != claimed or hashes(cell) != seal["files"]:
            raise ValueError(f"source evidence changed at {key}")
    if expected["intervention"]:
        w = inputs["target"]["window"]
        if digest(source/f"w{w}/impact.csv") != expected["intervention"]["impact_sha256"]:
            raise ValueError("source impact.csv changed")
    return dict(fingerprint=fingerprint, checked_cells=len(cells), status="verified")


def replay23(source, out):
    """Re-execute from a complete, trusted frozen study without the original CSV."""
    source, out = Path(source),Path(out)
    if out.exists():
        raise ValueError("choose a new replay directory")
    inputs = load(source/"inputs.json")
    if load(source/"program.json") != program(inputs["plan"]):
        raise ValueError("replay requires the original program and Python")
    verify23(source)
    expected = load(source/"result.json")
    out.mkdir(parents=True)
    shutil.copyfile(source/"inputs.json",out/"inputs.json")
    for i in range(len(inputs["windows"])):
        name = f"w{i}/input"
        shutil.copytree(source/name,out/name)
    actual = experiment(None,out,resume=True)
    diff = [k for k in expected["evidence"] if actual["evidence"].get(k) != expected["evidence"][k]]
    check = dict(match=actual==expected,changed_cells=diff,checked_cells=len(expected["evidence"]),
                 fingerprint=actual["fingerprint"])
    atomic_json(out/"replay.json",check)
    if not check["match"]:
        raise ValueError(f"replay differs. See {out}/replay.json")
    return check


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold experiment", description=__doc__, allow_abbrev=False)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--config", type=Path)
    g.add_argument("--resume", action="store_true", help="resume from inputs already frozen in --out")
    g.add_argument("--replay", type=Path, help="recompute a complete trusted study into a new --out")
    g.add_argument("--verify", type=Path, help="check a completed directory without simulating")
    p.add_argument("--trace", type=Path, help="override the study trace, relative to the current directory")
    p.add_argument("--out", type=Path)
    p.add_argument("--stop-after-development",action="store_true")
    a = p.parse_args(argv)
    try:
        if a.trace and not a.config:
            p.error("--trace requires --config")
        if a.verify:
            if a.out or a.stop_after_development:
                p.error("--verify only reads an existing complete directory")
            print(json.dumps(verify23(a.verify)))
            return
        if not a.out:
            p.error("provide --out for execution")
        if a.replay:
            if a.stop_after_development:
                p.error("replay verifies all windows. Omit --stop-after-development")
            result = replay23(a.replay,a.out)
        else:
            result = experiment(a.config,a.out,trace=a.trace,resume=a.resume,stop_after_development=a.stop_after_development)
        print(json.dumps(result,ensure_ascii=False))
    except (OSError,ValueError) as exc:
        p.error(str(exc))
