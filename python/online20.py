"""Single-cell, explicitly online routing for external arrivals."""
import argparse
from contextlib import nullcontext
import csv
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import time
from types import SimpleNamespace

import api18
import cluster
from engine import CORE
from workload import digest

BINARY = CORE.with_name("servefold-cluster")


@dataclass(frozen=True, slots=True)
class Worker:
    instance: int
    unfinished: int
    visible_prefix_pages: int


@dataclass(frozen=True, slots=True)
class Dispatch:
    dispatch_id: int
    request_id: int
    attempt: int
    send_ns: int
    sample_ns: int
    prompt: int
    workers: tuple[Worker, ...]


def parse_dispatch(line, size):
    dispatch, request, attempt, send, sample, prompt, n, *state = map(int, line.split()[1:])
    if n != size or len(state) != 2*n or not 0 <= sample <= send:
        raise ValueError("invalid online worker count, state or sample time")
    workers = tuple(Worker(i, state[2*i], state[2*i+1]) for i in range(n))
    return Dispatch(dispatch, request, attempt, send, sample, prompt, workers)


def override_arg(rule, n):
    if rule is None:
        return "-"
    if (not isinstance(rule, dict) or set(rule) != {"id", "instance"} or
            any(type(v) is not int or v < 0 for v in rule.values())):
        raise ValueError('override must be a single {"id":2,"instance":1} with nonnegative integers')
    if rule["instance"] >= n:
        raise ValueError(f"override instance must be in [0,{n})")
    return f"{rule['id']}:{rule['instance']}"


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key in override")
    return obj


def reference_choice(view, route):
    if route == "rr":
        return view.dispatch_id % len(view.workers)
    return min(view.workers, key=lambda w: (
        -w.visible_prefix_pages if route == "kv" else 0, w.unfinished, w.instance)).instance


def interact(cmd, payload, choose, n, views=None):
    """Drain stderr independently even when a policy fails during a dispatch."""
    calls = 0
    result = None
    with tempfile.TemporaryFile(mode="w+t") as errors, subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
            text=True, bufsize=1) as process:
        try:
            print(payload, file=process.stdin, flush=True)
            for line in process.stdout:
                if line.startswith("? "):
                    if result is not None or choose is None:
                        raise RuntimeError("unexpected router callback")
                    view = parse_dispatch(line, n)
                    if views is not None:
                        row = [view.request_id, view.attempt, view.dispatch_id, view.send_ns, view.sample_ns,
                               view.prompt, [[w.unfinished,w.visible_prefix_pages] for w in view.workers]]
                        views.write(json.dumps(row, separators=(",",":"))+"\n")
                    target = choose(view)
                    if type(target) is not int or not 0 <= target < n:
                        raise ValueError(f"dispatch {view.dispatch_id}: expected worker in [0,{n}), got {target!r}")
                    print(target, file=process.stdin, flush=True)
                    calls += 1
                elif result is None:
                    result = json.loads(line)
                else:
                    raise RuntimeError("expected exactly one native result")
        finally:
            process.stdin.close()
        if process.wait():
            errors.seek(0)
            raise ValueError(errors.read().strip() or f"engine exited with {process.returncode}")
    if result is None:
        raise ValueError("online engine returned no result")
    return result, calls


def resolve_policy(policy, base, seed, parameters):
    if policy is None:
        return None, {"name": "builtin"}
    if callable(policy):
        return policy, {"name": getattr(policy, "__qualname__", type(policy).__name__),
                        "source": "in-process", "resumable": False}
    path = (base / policy).resolve()
    # run_path reads the selected file on every invocation, including after a same-size edit.
    choose = runpy.run_path(str(path), init_globals={
        "SEED": seed, "PARAMETERS": json.loads(json.dumps(parameters, allow_nan=False))
    }).get("choose")
    if not callable(choose):
        raise ValueError(f"{path}: expected def choose(view) returning a worker index")
    return choose, {"name": path.name, "sha256": digest(path)}


def clock_path(model, base):
    if model in ("position", "stages"):
        return model
    if model == "rtx4090":
        return api18.ROOT / "profiles/rtx4090-qwen3-8b.bin"
    if isinstance(model, dict) and set(model) == {"profile"}:
        return (base / model["profile"]).resolve()
    raise ValueError('online model must be position, stages, rtx4090 or {"profile":"file.bin"}')


def lifetime(events, horizon):
    """One worker per generation, charged from creation through drain or the observation end."""
    starts, ends = {}, {}
    with events.open(newline="") as stream:
        for row in csv.DictReader(stream):
            i, t = int(row["instance"]), int(row["time_ns"])
            if row["kind"] == "create":
                starts[i] = t
            elif row["kind"] == "drained":
                ends[i] = t
    return sum(ends.get(i, horizon) - t for i,t in starts.items())


def online(config, trace=None, out=None, *, policy=None, override=None, events=False, views=False):
    """Route each request using a built-in or choose(Dispatch) callback, optionally forcing one action."""
    start = time.perf_counter()
    base = Path.cwd()
    if isinstance(config, (str, Path)):
        path = Path(config).resolve()
        base = path.parent
        config = api18.load_config(path)
    if not isinstance(config, dict):
        raise ValueError("online expects a JSON object")
    allowed = {"kind", "trace", "pool", "route", "model", "period_ns", "delay_ns", "slo",
               "apc", "admission", "policy", "out", "gpu_hour_cost", "seed", "parameters",
               "interaction", "lifecycle", "views", "first_send_ns", "publication", "advance23"}
    if config.keys() - allowed:
        raise ValueError(f"unknown online fields {sorted(config.keys() - allowed)}")
    if config.get("kind", "cluster") != "cluster":
        raise ValueError("online requires a cluster with external arrivals")
    trace = Path(trace).resolve() if trace else (base / config["trace"]).resolve()
    out = Path(out).resolve() if out else (base / config["out"]).resolve()
    pool = config["pool"]
    if isinstance(pool, str):
        pool = api18.load(base / pool)
    if "price" in pool or "affinity" in pool:
        raise ValueError("online does not apply static price or affinity gates; implement choose(view)")
    n, pages, capacity = api18.layout("cluster", pool, False)
    rows = cluster.pool(pool)
    rule = override_arg(override, n)
    route = config.get("route", "least")
    if route not in ("least", "rr", "kv"):
        raise ValueError("online route must be rr, least or kv")
    if policy is not None and "policy" in config:
        raise ValueError("specify policy either as an argument or in the config")
    target = policy if policy is not None else config.get("policy")
    if "policy" in config and target is None:
        raise ValueError("policy must name a trusted Python file or callable")
    if target is not None and "route" in config:
        raise ValueError("use one of route or policy, not both")
    seed, params = config.get("seed", 0), config.get("parameters", {})
    if type(seed) is not int or not isinstance(params, dict):
        raise ValueError("seed must be an integer and parameters a JSON object")
    if (target is None or callable(target)) and params:
        raise ValueError("parameters require a Python policy file")
    choose, plugin = resolve_policy(target, Path.cwd() if policy is not None else base, seed, params)
    if type(views) is not bool or type(config.get("views",False)) is not bool:
        raise ValueError("views must be boolean")
    views = views or config.get("views",False)
    if views and choose is None:
        choose = lambda view: reference_choice(view,route)
        plugin = {"name":route, "source":"python-reference", "views":True}
    period, delay = config.get("period_ns", 0), config.get("delay_ns", 0)
    if any(type(t) is not int or not 0 <= t < 2**63 for t in (period, delay)):
        raise ValueError("period_ns and delay_ns must be nonnegative int64")
    model = config.get("model", "position")
    admission = config.get("admission", "grant")
    apc = config.get("apc")
    clock = clock_path(model, base)
    graph = (base / config["interaction"]).resolve() if "interaction" in config else None
    life = (base / config["lifecycle"]).resolve() if "lifecycle" in config else None
    publication = config.get("publication","reserved")
    if publication not in ("reserved","completed"):
        raise ValueError("expected publication reserved or completed")
    if publication=="completed" and (choose is not None or life or graph):
        raise ValueError("completed publication requires static online built-in routing without pipe views")
    if "advance23" in config:
        if publication != "completed" or route != "kv":
            raise ValueError("advance23 needs completed publication and built-in kv routing")
        if config["advance23"] not in ("step", "delta", "jump", "wheel", "span", "ring"):
            raise ValueError("advance23 must be step, delta, jump, wheel, span or ring")
    first_send = config.get("first_send_ns",0)
    if "first_send_ns" in config:
        if type(first_send) is not int or not 0 <= first_send < 2**63:
            raise ValueError("first_send_ns must be a nonnegative int64")
        if graph or life or trace.suffix!=".csv":
            raise ValueError("first_send_ns needs a static pool with external CSV arrivals. KVT uses its own clock")
    if life and views:
        raise ValueError("lifecycle does not support --views. Omit views and use decisions.csv for the selected worker")
    if life and (graph or period or delay or choose is not None):
        raise ValueError("lifecycle requires external arrivals, immediate feedback and a built-in route")
    if graph:
        if model != "position" or period or delay or apc == "off":
            raise ValueError("graph requires position, immediate feedback and shared prefixes")
        if "owners" in api18.load(graph):
            raise ValueError("graph owners would override online actions; remove owners")
    if admission not in cluster.ADMISSION or apc not in (None, "on", "off"):
        raise ValueError(f"admission must be one of {cluster.ADMISSION}, apc on or off")
    slo = api18.thresholds(config.get("slo", {}))
    price = Fraction(str(config.get("gpu_hour_cost", 1)))
    if price < 0:
        raise ValueError("negative GPU price")
    out.mkdir(parents=True)
    src, meta, outputs = api18.prepare_cluster(trace, apc, out, first_send_ns=first_send)
    if meta.get("skipped"):
        raise ValueError("invalid lengths would change request IDs; import valid rows first")
    if route == "kv" and not meta["apc"]:
        raise ValueError("KV routing requires APC")
    if capacity < meta["min_pages"]:
        raise ValueError(f"pool.pages must be at least {meta['min_pages']} per instance")
    if override is not None and override["id"] >= meta["requests"]:
        raise ValueError("override id not present in this trace")
    payload = " ".join(map(str, [1, n, *(x for row in rows for x in row)]))
    requests = out / "requests.csv"
    engine, scenario = "reference", "-"
    if life:
        engine, scenario = "elastic20", out/"lifecycle.txt"
        scenario.write_bytes(life.read_bytes())
    if graph:
        engine = "kv-live-step"
        scenario = cluster.interaction(SimpleNamespace(engine=engine, interaction=graph, out=out), [rows])
    # Pipe callbacks select the target themselves. The ABI reserves route code 2 for them.
    bridge_route = "least" if choose is not None else route
    driver = "pipe" if choose is not None else ("published22" if publication=="completed" else "builtin")
    if "advance23" in config:
        suffix = config["advance23"]
        driver = "published23" if suffix == "span" else "published23-" + suffix
    cmd = [BINARY, src, str(meta["apc"]), str(cluster.ADMISSION.index(admission)), clock,
           str(cluster.ROUTES.index(bridge_route)), engine, str(period), str(delay), scenario, requests,
           "--online20", driver, out / "decisions.csv", rule]
    if events:
        cmd.append(out / "events.csv")
    prepared = time.perf_counter()
    view_file = out/"views.jsonl"
    with (view_file.open("x") if views else nullcontext()) as stream:
        result, calls = interact(cmd, payload, choose, n, stream)
    stop = time.perf_counter()
    if choose is not None and calls != meta["requests"]:
        raise RuntimeError(f"router called {calls} times for {meta['requests']} requests")
    cfg = dict(config, pool=pool, model=model, period_ns=period, delay_ns=delay,
               admission=admission, apc="on" if meta["apc"] else "off")
    if target is None:
        cfg["route"] = route
    if views:
        cfg["views"] = True
    trace_digest = digest(trace)
    info = dict(schema_version="1.0", input=meta, configs=[cfg], command=cmd, rows=[result],
                router=plugin, override=override, trace_sha256=trace_digest,
                sha256=trace_digest if src==trace else digest(src),
                engine_sha256=digest(BINARY), prepare_s=prepared-start, native_s=stop-prepared,
                callbacks=calls, visibility="online", page_size=16, length_admission=admission == "known")
    if views:
        info["views_sha256"] = digest(view_file)
        info["views_bytes"] = view_file.stat().st_size
    if isinstance(clock, Path):
        info["profile_sha256"] = digest(clock)
    metrics = api18.measure(info, "cluster", requests, outputs, slo, n, n, price)
    if life:
        info["lifecycle_sha256"] = digest(scenario)
        end = result["scale_end_ns"]
        allocated = lifetime(out/"lifecycle.txt.events.csv", end)
        metrics.update(scale_end_ns=end, gpu_ns=allocated, gpu_hours=allocated/3.6e12,
                       utilization=metrics["busy_ns"]/allocated if allocated else None,
                       cost=float(price*allocated/3600000000000), generations=n,
                       charge_basis="create to drain or scale_end_ns")
    if graph:
        info["interaction_sha256"] = digest(graph)
        metrics.update(flow_end_ns=result["flow_end_ns"], inference_finish_ns=result["finish_ns"])
    metrics.update(route="python" if target is not None else route, workers=n, pages=pages,
                   model="profile" if isinstance(model, dict) else model,
                   engine=engine, status="complete", kind="cluster")
    summary = dict(metrics=metrics, callbacks=calls, router=plugin, override=override,
                   elapsed_s=time.perf_counter()-start)
    for name, value in (("config", cfg), ("run", info), ("metrics", metrics), ("summary", summary)):
        api18.save(out / (name + ".json"), value)
    return summary


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold online", description=__doc__)
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--trace", type=Path)
    p.add_argument("--policy", type=Path, help="trusted Python file defining choose(view)")
    p.add_argument("--override", help='one forced dispatch, e.g. {"id":2,"instance":1}')
    p.add_argument("--events", action="store_true")
    p.add_argument("--views", action="store_true", help="log all worker views via Python reference callbacks")
    args = p.parse_args(argv)
    try:
        if args.override is not None:
            args.override = json.loads(args.override, object_pairs_hook=unique)
            if args.override is None:
                raise ValueError("expected an override object")
        print(json.dumps(online(**vars(args))))
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, ZeroDivisionError) as exc:
        p.error(str(exc))
