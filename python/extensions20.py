"""Run trusted native policy extensions with one explicit JSON configuration."""
import argparse
import json
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace

from api18 import load, save
import cluster
from engine import CORE
import pd
from workload import digest


def command(cfg, trace, out, plugins, events):
    req = out / "requests.csv"
    event_path = "events.csv" if events else "-"
    kind = cfg["kind"]
    common = {"kind", "trace", "out", "extensions", "pool"}
    if kind == "policy":
        extra = cfg.keys() - common - {"apc", "admission"}
        if extra:
            raise ValueError(f"unsupported policy fields {sorted(extra)}")
        if plugins.keys() - {"scheduler", "admission", "model"}:
            raise ValueError("policy extensions are scheduler, admission and model")
        pool = cfg["pool"]
        if "instances" in pool or "affinity" in pool or "price" in pool:
            raise ValueError("policy accepts one worker with batch, budget, pages and chunk")
        cell = cluster.pool(dict(pool, instances=1))[0]
        admission, apc = cfg.get("admission", "grant"), cfg.get("apc")
        if admission not in ("grant", "known") or apc not in (None, "on", "off"):
            raise ValueError("policy requires grant or known admission, apc on or off")
        src, meta = cluster.prepare(SimpleNamespace(trace=trace, out=out, apc=apc))
        if meta.get("skipped"):
            raise ValueError("invalid lengths would change request IDs")
        return [CORE.with_name("servefold-policy"), src, meta["apc"], int(admission == "known"),
                *cell, *(plugins.get(k, "-") for k in ("scheduler", "admission", "model")), req, event_path]
    if kind != "host":
        raise ValueError("extend requires kind=policy or kind=host")
    extra = cfg.keys() - common - {"host_pages", "page_bytes", "link"}
    if extra:
        raise ValueError(f"unsupported host fields {sorted(extra)}")
    if plugins.keys() - {"eviction"}:
        raise ValueError("host supports eviction only")
    capacity, size, link = cfg["host_pages"], cfg["page_bytes"], cfg["link"]
    if (type(capacity) is not int or not 0 <= capacity <= 10**9 or type(size) is not int or
            not 1 <= size < 2**31 or link not in ("shared", "separate")):
        raise ValueError("invalid host_pages [0,1e9], page_bytes [1,2^31), or link shared/separate")
    if capacity == 0 and (events or plugins):
        raise ValueError("host_pages=0 disables host events and eviction; omit --events and extensions")
    pool = cfg["pool"]
    if pool["route"] == "fixed":
        raise ValueError("host needs an online PD route; use pd for a fixed route map")
    pd.configure(pool, out/"system.txt")
    with (out/"host.cfg").open("w") as file:
        print(capacity, size, link, event_path, file=file)
        if plugins:
            print(plugins["eviction"], file=file)
    if trace.suffix == ".kvt":
        src = trace
    elif trace.suffix == ".csv":
        src = out / "input.txt"
        pd.serialize(trace, src)
    else:
        raise ValueError("use a CSV or trusted KVT1 for host")
    return [CORE.with_name("servefold-pd"), src, "system.txt", "step", req, "-", "@host:host.cfg"]


def extend(config, trace=None, out=None, *, events=False):
    """Call the single-worker policy or PD host reference engine. Paths in JSON follow that file."""
    start = time.perf_counter()
    base = Path.cwd()
    if isinstance(config, (str, Path)):
        path = Path(config).resolve()
        base, config = path.parent, load(path)
    if not isinstance(config, dict):
        raise ValueError("extend requires a JSON object")
    trace = Path(trace).resolve() if trace else (base/config["trace"]).resolve()
    out = Path(out).resolve() if out else (base/config["out"]).resolve()
    if not isinstance(config.get("extensions", {}), dict):
        raise ValueError("extensions must map roles to trusted .so files")
    plugins = {k: (base/v).resolve() for k,v in config.get("extensions", {}).items()}
    hashes = {k: digest(p) for k,p in plugins.items()}
    out.mkdir(parents=True)
    cmd = command(config, trace, out, plugins, events)
    native = subprocess.run(list(map(str, cmd)), capture_output=True, text=True, cwd=out)
    if native.returncode:
        raise ValueError(native.stderr.strip() or f"native exit {native.returncode}")
    data = json.loads(native.stdout)
    run = dict(schema_version="1.0", kind=config["kind"], trace_sha256=digest(trace),
               engine_sha256=digest(cmd[0]), extensions=hashes, command=cmd, native=data,
               elapsed_s=time.perf_counter()-start, page_size=16)
    save(out / "config.json", config)
    save(out / "run.json", run)
    save(out / "summary.json", data)
    return data


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold extend", description=__doc__)
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--trace", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--events", action="store_true")
    args = p.parse_args(argv)
    try:
        print(json.dumps(extend(**vars(args))))
    except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
        p.error(str(exc))
