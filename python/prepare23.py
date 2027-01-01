"""Freeze cold windows, original identities and shared-page paths for a routing study."""
import argparse
import csv
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from api18 import load_config
from ingest20 import ingest, qwen_windows
from j1_23 import parameters
from study20 import signature, atomic_json
from version20 import VERSION
from workload import digest, pack_csv, inspect

ROOT = Path(__file__).resolve().parents[1]
PACKER = ROOT / "bin/servefold"


def fields(obj, where, required, optional=()):
    if not isinstance(obj, dict):
        raise ValueError(f"{where}: expected a JSON object")
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(f"{where}: missing {sorted(missing)}, unsupported {sorted(extra)}")


def integer(x, name, lo=0, hi=2**63-1):
    if type(x) is not int or not lo <= x <= hi:
        raise ValueError(f"{name}: expected an integer from {lo} to {hi}")
    return x


def validate(plan):
    fields(plan, "study", ("trace", "format", "windows", "candidates", "slo"), ("intervention",))
    if not isinstance(plan["trace"], str) or not plan["trace"] or plan["format"] not in ("csv","qwen-b"):
        raise ValueError("provide trace and format csv or qwen-b")
    for k in ("windows", "candidates"):
        if not isinstance(plan[k], list) or not plan[k]:
            raise ValueError(f"{k} must be a nonempty list")
    end = 0
    for i, span in enumerate(plan["windows"]):
        fields(span, f"windows[{i}]", ("start","limit"), ("speed",))
        integer(span.get("speed",1), "speed", 1)
        end = integer(span["start"], f"windows[{i}].start", end) + integer(span["limit"], "limit", 1)
    pool_sizes = {}
    clock = None
    for i,c in enumerate(plan["candidates"]):
        fields(c, f"candidates[{i}]", ("name","pool","model","route"), ("transfer","cache","advance23","feedback_ns","batch_alias"))
        name = c["name"]
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}",name) or name in pool_sizes:
            raise ValueError(f"candidates[{i}].name must be a distinct 1-64 character ASCII label")
        fields(c["pool"], f"{name}.pool", ("instances","pages","batch","budget"))
        pool_sizes[name] = integer(c["pool"]["instances"], f"{name}.instances", 2, 4)
        for k in ("pages","batch","budget"):
            integer(c["pool"][k], f"{name}.{k}", 1)
        if c["route"] not in ("rr","least","kv"):
            raise ValueError(f"{name}: choose rr, least or kv")
        if clock is not None and c["model"] != clock:
            raise ValueError("candidates must use the same clock")
        clock = c["model"]
        if "transfer" in c and not isinstance(c["transfer"],dict):
            raise ValueError(f"{name}.transfer must be a JSON object")
        parameters({k:v for k,v in c.items() if k != "name"}, 1)
    slo = plan["slo"]
    fields(slo, "slo", ("ttft_ns","e2e_ns","required_percent"))
    integer(slo["ttft_ns"], "ttft_ns")
    integer(slo["e2e_ns"], "e2e_ns")
    integer(slo["required_percent"], "required_percent", 1, 100)
    if "intervention" in plan:
        p = plan["intervention"]
        fields(p, "intervention", ("window","candidate","instance"), ("source_row","external_id"))
        w = integer(p["window"], "window", 0, len(plan["windows"])-1)
        if not isinstance(p["candidate"], str) or p["candidate"] not in pool_sizes:
            raise ValueError("intervention.candidate must name a candidate")
        if "external_id" not in p and ("source_row" not in p or plan["format"] != "qwen-b"):
            raise ValueError("select an external_id or a source_row on the pinned Qwen B trace")
        if "external_id" in p and (not isinstance(p["external_id"],str) or not p["external_id"]):
            raise ValueError("intervention.external_id must be a nonempty string")
        if "source_row" in p:
            span = plan["windows"][w]
            integer(p["source_row"], "source_row", span["start"], span["start"]+span["limit"]-1)
        integer(p["instance"], "instance", 0, pool_sizes[p["candidate"]]-1)


def target(point, folder):
    with (folder/"ids.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if (row["external_id"] == point["external_id"] if "external_id" in point
                    else int(row["source_row"]) == point["source_row"]):
                origin = int(row["source_row"])
                if point.get("source_row", origin) != origin:
                    raise ValueError(f"intervention.source_row disagrees with ids.csv, expected {origin}")
                return dict(point, id=int(row["id"]), external_id=row["external_id"], source_row=origin,
                            source_arrival_ns=int(row["source_arrival_ns"]))
    raise ValueError(f"intervention target not found in window {point['window']}")


def prepare(config, out, *, trace=None):
    """Convert a CSV or pinned Qwen B source into independent KVT1 inputs."""
    config, out = Path(config), Path(out)
    plan = load_config(config)
    validate(plan)
    if out.exists():
        raise FileExistsError(f"{out} exists. Choose a new study directory")
    source = Path(trace) if trace is not None else config.parent / plan["trace"]
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp)/"study"
        imported = qwen_windows(source,plan["windows"],stage) if plan["format"] == "qwen-b" else None
        index = []
        selected = None
        for i,span in enumerate(plan["windows"]):
            d = stage/f"w{i}/input"
            meta = imported[i] if imported else ingest(source, d, format=plan["format"], **span)
            if i and meta["source_sha256"] != index[0]["source_sha256"]:
                raise ValueError("source changed between windows")
            pack_csv(d/"trace.csv", d/"window.kvt", True, PACKER)
            info = inspect(d/"window.kvt")
            if info["requests"] != meta["requests"] or info["shared_ids"] != meta["shared_ids"]:
                raise ValueError(f"w{i}: packed request or shared path counts differ from the imported window")
            index.append(dict(window=i, **meta, kvt_sha256=digest(d/"window.kvt")))
            if plan.get("intervention",{}).get("window") == i:
                selected = target(plan["intervention"], d)
        frozen = dict(plan, trace=source.name)
        identity = dict(version=VERSION, plan=frozen, windows=index, target=selected,
                        packer_sha256=digest(PACKER))
        record = dict(identity, fingerprint=signature(identity))
        atomic_json(stage/"inputs.json",record)
        stage.rename(out)
    return record


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold prepare23", description=__doc__, allow_abbrev=False)
    p.add_argument("--config", required=True)
    p.add_argument("--trace", help="override input relative to the current directory")
    p.add_argument("--out", required=True)
    try:
        print(json.dumps(prepare(**vars(p.parse_args(argv))), ensure_ascii=False))
    except (OSError,ValueError) as exc:
        p.error(str(exc))
