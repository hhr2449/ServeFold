"""Export an online study or a multi-window ranking for replay in another directory."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import zipfile

from api18 import load, save
from study20 import prepare, signature, software, study
from windows20 import ranking_protocol, read_studies, _windows
from workload import digest


def evidence(folder, plan):
    status = load(folder/"study.json")
    if status["status"] != "complete" or status["fingerprint"] != signature(plan):
        raise ValueError("a completed study matching the manifest is required")
    names = ["cells/"+case["name"] for case in plan["config"]["cases"]]
    if (status["intervention"] or {}).get("status") == "complete":
        names += ["control/same", "control/alternate", "control/same-diff", "control/alternate-diff"]
    checks = {}
    for name in names:
        root = folder/name
        checkpoint = load(root/"complete.json")
        for file in ("requests.csv","decisions.csv","events.csv","interaction.txt.events.csv",
                     "lifecycle.txt.events.csv","impact.csv","metrics.json","outside2048.bits","views.jsonl"):
            if file in checkpoint["sha256"]:
                value = digest(root/file)
                if value != checkpoint["sha256"][file]:
                    raise ValueError(f"source result changed at {name}/{file}")
                checks[name+"/"+file] = value
    checks["surface.csv"] = digest(folder/"surface.csv")
    keys = ("total","eligible","decision","ties","selected","intervention")
    return {"summary":{k:status[k] for k in keys},"digests":checks}


def encoded(value):
    return (json.dumps(value, sort_keys=True, allow_nan=False, indent=2)+"\n").encode()


def export_study(source, config, out, *, trace=None, include_trace=False):
    """Create a local replay ZIP. Source policy and any external clock/graph are included."""
    source, config, out = Path(source), Path(config).resolve(), Path(out)
    plan, trace, rows = prepare(config, trace)
    if plan != load(source/"manifest.json"):
        raise ValueError("software, policy, workload or configuration differs from the recorded study")
    expected = evidence(source, plan)
    params = deepcopy(plan["config"])
    assets = {"reference/surface.csv":source/"surface.csv"}
    if include_trace:
        name = "inputs/workload"+trace.suffix
        params["trace"] = name
        assets[name] = trace
    else:
        params.pop("trace", None)
    for case in params["cases"]:
        if "policy" in case:
            name = "policies/"+case["name"]+".py"
            assets[name] = Path(rows[case["name"]]["policy"])
            case["policy"] = name
    common = params["common"]
    if "lifecycle" in common:
        name = "inputs/lifecycle.txt"
        assets[name] = config.parent/common["lifecycle"]
        common["lifecycle"] = name
    if "interaction" in common:
        name = "inputs/interaction.json"
        assets[name] = config.parent/common["interaction"]
        common["interaction"] = name
    if isinstance(common.get("model"), dict):
        name = "inputs/profile.bin"
        assets[name] = config.parent/common["model"]["profile"]
        common["model"] = {"profile":name}
    data = {"config.json":encoded(params), "reference/expected.json":encoded(expected)}
    command = "servefold replay . --out ../reproduced"
    if not include_trace:
        command += " --trace /path/to/original"+trace.suffix
    data["README.txt"] = (
        "ServeFold local study replay\n\n"
        "Inspect the Python policies before running a trusted study. Use the same ServeFold build and "
        "Python version. From this extracted folder run\n\n"+command+"\n\n"
        "The workload SHA-256 is "+plan["trace_sha256"]+".\n"
        "Compare reference/surface.csv and the per-request digests in reference/expected.json.\n"
    ).encode()
    tag = dict(schema_version="1.0", original_fingerprint=signature(plan), software=plan["software"],
               trace_sha256=plan["trace_sha256"], includes_trace=include_trace,
               files={k:digest(v) for k,v in assets.items()})
    return write_archive(out, tag, assets, data)


def write_archive(out, tag, assets, data):
    tag["files"].update({k:hashlib.sha256(v).hexdigest() for k,v in data.items()})
    data["manifest.json"] = encoded(tag)
    with zipfile.ZipFile(out, "x", compression=zipfile.ZIP_DEFLATED) as z:
        for name, path in sorted(assets.items()):
            z.write(path, name)
        for name, content in sorted(data.items()):
            z.writestr(name, content)
    return dict(path=str(out), sha256=digest(out), includes_trace=tag["includes_trace"], files=len(data)+len(assets))


def replay(folder, out, *, trace=None):
    """Execute an inspected, extracted study using the same local build."""
    root = Path(folder).resolve()
    manifest = load(root/"manifest.json")
    if manifest["software"] != software():
        raise ValueError("software fingerprint differs; install the original build and Python version")
    for name, expected in manifest["files"].items():
        path = (root/name).resolve()
        if not path.is_relative_to(root) or digest(path)!=expected:
            raise ValueError(f"replay file changed: {name}")
    if manifest.get("kind") == "windows":
        return replay_windows(root, Path(out).resolve(), manifest, trace)
    if not manifest["includes_trace"] and trace is None:
        raise ValueError("provide --trace with SHA-256 "+manifest["trace_sha256"])
    config = root/"config.json"
    src = Path(trace).resolve() if trace else root/load(config)["trace"]
    if digest(src) != manifest["trace_sha256"]:
        raise ValueError("workload SHA-256 differs from the study")
    plan, _, _ = prepare(config, src)
    study(config, out, trace=src)
    actual = evidence(Path(out), plan)
    expected = load(root/"reference/expected.json")
    changed = sorted(k for k in set(actual["digests"]) | set(expected["digests"])
                     if actual["digests"].get(k) != expected["digests"].get(k))
    result = dict(match=actual == expected, summary_equal=actual["summary"]==expected["summary"],
                  checked_files=len(actual["digests"]), differences=changed,
                  original_fingerprint=manifest["original_fingerprint"])
    save(Path(out)/"replay.json",result)
    if not result["match"]:
        raise ValueError(f"replay mismatch; see {out}/replay.json")
    return result


RANKING_FILES = ("windows.json","cells.csv","candidates.csv","costs.csv")


def window_inputs(spec, hashes):
    if spec is None:
        raise ValueError("provide --trace with a JSON object mapping each window name to a local input")
    if isinstance(spec, dict):
        base, paths = Path.cwd(), spec
    else:
        path = Path(spec).resolve()
        base, paths = path.parent, load(path)
    if not isinstance(paths, dict) or set(paths) != set(hashes):
        raise ValueError("expected trace paths for exactly these windows: "+", ".join(hashes))
    inputs = {}
    for label, expected in hashes.items():
        path = (base/paths[label]).resolve()
        if digest(path) != expected:
            raise ValueError(f"{label}: workload SHA-256 differs from the study")
        inputs[label] = path
    return inputs


def export_windows(source, out, *, trace=None, include_trace=False):
    """Pack a finished windows ranking. Include each authorized input at most once."""
    source = Path(source).resolve()
    if not (source/"windows.json").is_file():
        raise ValueError("supply a windows ranking directory or pass --config for a single study")
    config = load(source/"config.json")
    report = load(source/"windows.json")
    contract, workloads, cells, origins = read_studies(config, source)
    if (contract != report["contract"] or workloads != report["workloads"] or
            report.get("ranking_protocol") != ranking_protocol(config,cells) or
            report.get("first_send_ns",dict.fromkeys(workloads)) != origins):
        raise ValueError("ranking inputs or clock differ from the completed studies")
    if trace is not None and not include_trace:
        raise ValueError("omit --trace unless packing authorized inputs with --include-trace")
    assets = {"reference/"+name:source/name for name in RANKING_FILES}
    included = {}
    if include_trace:
        for idx,(label,path) in enumerate(window_inputs(trace, workloads).items()):
            included[label] = f"inputs/window-{idx:04d}"+path.suffix
            assets[included[label]] = path
    version = software()
    data, checks = {}, {}
    for i,entry in enumerate(config["studies"]):
        key = f"study-{i:04d}"
        folder = source/entry["study"]
        plan = load(folder/"manifest.json")
        if plan["software"] != version:
            raise ValueError(f"{entry['window']}: export using the build that produced the study")
        checks[key] = evidence(folder, plan)
        params = deepcopy(plan["config"])
        params.pop("trace", None)
        for case in params["cases"]:
            if "policy" in case:
                name = case["name"]
                expected = plan["policy_sha256"][name]
                path = Path(load(folder/"cells"/name/"config.json")["policy"])
                if digest(path) != expected:
                    raise ValueError(f"{key}/{name}: policy source has changed")
                case["policy"] = f"policies/{expected}.py"
                assets[case["policy"]] = path
        common = params["common"]
        if isinstance(common.get("model"), dict):
            name = params["cases"][0]["name"]
            profile = Path(load(folder/"cells"/name/"config.json")["model"]["profile"])
            expected = plan["external"]["profile_sha256"]
            if digest(profile) != expected:
                raise ValueError(f"{key}: profile has changed")
            common["model"] = {"profile":"inputs/profile.bin"}
            assets["inputs/profile.bin"] = profile
        entry["study"] = key
        data[key+".json"] = encoded(params)
    data["config.json"] = encoded(config)
    data["reference/expected.json"] = encoded(checks)
    command = "servefold replay . --out ../reproduced"
    if not include_trace:
        command += " --trace ../traces.json"
        data["traces.example.json"] = encoded({w:f"inputs/window-{i:04d}.csv" for i,w in enumerate(workloads)})
    data["README.txt"] = (
        "ServeFold multi-window replay\n\nReview the policy code and local inputs. Use the same build and Python. "
        "If traces are external, copy traces.example.json to ../traces.json and set paths relative to it. "
        "From the extracted directory run\n\n"+command+"\n\n"
        "Inspect ../reproduced/replay.json and ../reproduced/ranking/.\n").encode()
    tag = dict(schema_version="1.0", kind="windows", software=version, workloads=workloads,
               includes_trace=include_trace, inputs=included, files={k:digest(v) for k,v in assets.items()})
    return write_archive(Path(out), tag, assets, data)


def replay_windows(root, out, manifest, trace):
    if manifest["includes_trace"]:
        if trace is not None:
            raise ValueError("this ranking contains inputs. Omit --trace")
        trace = {w:root/name for w,name in manifest["inputs"].items()}
    inputs = window_inputs(trace, manifest["workloads"])
    config = load(root/"config.json")
    expected = load(root/"reference/expected.json")
    out.mkdir(parents=True)
    changed, count = [], 0
    for i,item in enumerate(config["studies"]):
        name = item["study"]
        if name != f"study-{i:04d}":
            raise ValueError(f"invalid window study directory at index {i}")
        path = root/(name+".json")
        src = inputs[item["window"]]
        study(path, out/name, trace=src)
        actual = evidence(out/name, load(out/name/"manifest.json"))
        ref = expected[name]
        if actual["summary"] != ref["summary"]:
            changed.append(name+"/summary")
        for k in sorted(set(actual["digests"]) | set(ref["digests"])):
            count += 1
            if actual["digests"].get(k) != ref["digests"].get(k):
                changed.append(name+"/"+k)
    save(out/"studies.json", config)
    # The reference file was hashed before replay. A transfer study can have
    # disjoint populations with identical normalized traces. Preserve the
    # original window order and ID digests without exporting the raw IDs.
    populations = load(root/"reference/windows.json").get("populations")
    result = _windows(out/"studies.json", out/"ranking", populations)
    for name in RANKING_FILES:
        if digest(out/"ranking"/name) != manifest["files"]["reference/"+name]:
            changed.append("ranking/"+name)
    status = dict(match=not changed, differences=changed, checked_files=count+len(RANKING_FILES),
                  studies=len(config["studies"]), windows=len(inputs), decisions=result["decisions"])
    save(out/"replay.json", status)
    if changed:
        raise ValueError(f"multi-window replay mismatch; see {out}/replay.json")
    return status


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold export", description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("--config",type=Path,help="original config for one study. Omit for a windows ranking")
    p.add_argument("--trace",type=Path,help="one input, or a JSON map of window names to inputs")
    p.add_argument("--out",required=True,type=Path)
    p.add_argument("--include-trace",action="store_true")
    def export(source,config,**kwargs):
        if config is not None:
            return export_study(source,config,**kwargs)
        return export_windows(source,**kwargs)
    invoke(p, export, argv)


def replay_cli(argv):
    p = argparse.ArgumentParser(prog="servefold replay", description=replay.__doc__)
    p.add_argument("folder",type=Path,help="inspected directory with trusted Python policies")
    p.add_argument("--trace",type=Path,help="original input or JSON map of window names to inputs")
    p.add_argument("--out",required=True,type=Path)
    invoke(p, replay, argv)


def invoke(parser, fn, argv):
    try:
        print(json.dumps(fn(**vars(parser.parse_args(argv)))))
    except (KeyError, TypeError, ValueError, RuntimeError, OSError) as err:
        parser.error(str(err))
