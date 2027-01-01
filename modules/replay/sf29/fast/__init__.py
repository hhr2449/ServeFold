"""Independent C++ Fast backend. No native engine or native results imported."""
from graphlib import TopologicalSorter
from hashlib import sha256
import json
import os
from shlex import quote
from pathlib import Path
from struct import pack
import subprocess

VERSION = "V30-fast.3"
TARGETS = ("a772dcc2", "e14cdc39", "0.31.0", "0.30.0")
_LIMIT = (2**21)*10**9
_PRICES = ("base_ns", "prefill_token_ns", "decode_token_ns", "decode_kv_ns")


def _binary(page):
    primary = Path(os.environ.get("SF29_FAST", Path(__file__).with_name("fast29"))).resolve()
    if page == 32:
        return primary
    if page == 64:
        return primary.with_name("fast29-p64")
    raise NotImplementedError("Fast supports 32 or 64 positions per page")


def _source_id():
    src = Path(__file__).with_name("src")
    index = sha256()
    for pattern in ("*.cpp", "*.hpp"):
        for path in sorted(src.glob(pattern)):
            index.update(f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n".encode())
    return index.hexdigest()


def info(page=32):
    """Inspect installation without executing the engine."""
    exe = _binary(page)
    available = exe.is_file() and os.access(exe, os.X_OK)
    return dict(version=VERSION, page_size=page, available=available, executable=str(exe), source_sha256=_source_id(),
                binary_sha256=sha256(exe.read_bytes()).hexdigest() if available else None)


def _fields(obj, required, optional=()):
    if not isinstance(obj, dict) or required - obj.keys():
        raise ValueError(f"expected fields {sorted(required)}")
    extra = obj.keys() - required - set(optional)
    if extra:
        raise NotImplementedError(f"unsupported Fast fields {sorted(extra)}")


def _time(n):
    if type(n) is not int or n < 0:
        raise ValueError("expected nonnegative integer nanoseconds")
    if n >= _LIMIT:
        raise NotImplementedError("time outside common clock domain")
    return n


def _price(clock):
    _fields(clock, {"kind"}, {"step_ns", *_PRICES})
    if clock["kind"] == "step":
        _fields(clock, {"kind", "step_ns"})
        terms = (_time(clock["step_ns"]), 0, 0, 0)
    elif clock["kind"] == "linear":
        _fields(clock, {"kind", "base_ns"}, _PRICES[1:])
        terms = tuple(_time(clock.get(k, 0)) for k in _PRICES)
    else:
        raise NotImplementedError("Fast expects step or linear")
    if not terms[0]:
        raise ValueError("step_ns or base_ns must be positive")
    return terms


def _encode(case, audit, target):
    _fields(case, {"config", "clock", "requests"}, {"name", "model", "links"})
    if case.get("model", "llama-8192") != "llama-8192":
        raise NotImplementedError("Fast expects the llama-8192 profile")
    cfg = case["config"]
    sizes = ("page_size", "pages", "max_seqs", "budget")
    _fields(cfg, {*sizes, "apc", "full_isl"}, {"policy", "long_prefill_token_threshold", "prefill_schedule_interval"})
    if any(type(cfg[k]) is not int or cfg[k] < 1 for k in sizes):
        raise ValueError("Fast configuration sizes must be positive integers")
    if any(type(v) is not bool for v in (audit, cfg["apc"], cfg["full_isl"])):
        raise ValueError("audit, apc and full_isl must be booleans")
    page, cap, width, budget = (cfg[k] for k in sizes)
    if page not in (32, 64) or cap > 2**26 or width > min(budget, 2048) or budget > 65536:
        raise NotImplementedError("Fast requires P32/P64, pages<=2^26, max_seqs<=min(2048,budget), budget<=65536")
    links = case.get("links", {"edges": []})
    _fields(links, {"edges"})
    rows, edges = case["requests"], links["edges"]
    if not isinstance(rows, list) or not rows or not isinstance(edges, list):
        raise ValueError("expected nonempty requests and an edge list")
    prices = _price(case["clock"])
    context = min(cap*page, 65536)
    policy = cfg.get("policy", "fcfs")
    threshold = cfg.get("long_prefill_token_threshold", 0)
    if policy not in ("fcfs", "priority"):
        raise ValueError("policy must be fcfs or priority")
    if type(threshold) is not int or not 0 <= threshold <= context:
        raise ValueError("long_prefill_token_threshold must be an integer in [0, max_model_len]")
    if target not in TARGETS:
        raise ValueError(f"Fast target must be one of {TARGETS}")
    interval = cfg.get("prefill_schedule_interval", 1)
    if type(interval) is not int or interval < 1:
        raise ValueError("prefill_schedule_interval must be a positive integer")
    if interval >= 2**63:
        raise NotImplementedError("Fast prefill_schedule_interval must fit int64")
    base, pre, dec, kv = prices
    _time(base + pre*budget + width*(dec + kv*context))
    linear = case["clock"]["kind"] == "linear"
    payload = bytearray(pack("<I12i5q", 0x30020000+page, len(rows), len(edges), cap, width, budget,
                             cfg["apc"], cfg["full_isl"], policy == "priority", threshold,
                             TARGETS.index(target), audit, linear, interval, *prices))
    ids = {}
    for j, r in enumerate(rows):
        _fields(r, {"id", "arrival_ns", "prompt_ids", "output_ids"}, {"priority"})
        priority = r.get("priority", 0)
        if type(priority) is not int or not -(2**31) <= priority < 2**31:
            raise ValueError("priority must be a signed 32-bit integer")
        if priority and policy != "priority":
            raise ValueError("nonzero request priority requires policy=priority")
        key = r["id"]
        if type(key) not in (str, int) or key in ids:
            raise ValueError("expected distinct string or integer ids")
        ids[key] = j
        p, d = r["prompt_ids"], r["output_ids"]
        for seq in (p, d):
            if not isinstance(seq, list) or not seq or any(type(x) is not int or not 0<=x<8192 for x in seq):
                raise ValueError(f"request {key!r} needs nonempty token lists in [0,8191]")
        if len(p)+len(d) > context:
            raise NotImplementedError(f"request {key!r} exceeds context or usable pool")
        payload.extend(pack("<qiii", _time(r["arrival_ns"]), len(p), len(d), priority))
        payload.extend(pack(f"<{len(p)}H", *p))
        payload.extend(pack(f"<{len(d)}H", *d))
    graph = {}
    for edge in edges:
        _fields(edge, {"parent", "child", "lag_ns"})
        if any(type(edge[k]) not in (str, int) or edge[k] not in ids for k in ("parent", "child")):
            raise ValueError("invalid edge endpoint")
        i, j = ids[edge["parent"]], ids[edge["child"]]
        parents = graph.setdefault(j, set())
        if i in parents or rows[j]["arrival_ns"]:
            raise ValueError("duplicate edge or nonzero dependent arrival")
        parents.add(i)
        payload.extend(pack("<iiq", i, j, _time(edge["lag_ns"])))
    if graph:
        TopologicalSorter(graph).prepare()
    return payload, list(ids), prices


def run(case, audit=False, *, target="a772dcc2"):
    """Run a cold pool with the target's single-instance cadence and chunk limits."""
    data, ids, prices = _encode(case, audit, target)
    runtime = info(case['config']['page_size'])
    if not runtime["available"]:
        raise NotImplementedError(f"Fast binary unavailable. Run bash {quote(str(Path(__file__).with_name('build.sh')))}")
    child = subprocess.run([runtime["executable"]], input=data, capture_output=True)
    if child.returncode == 65 and child.stderr == f"SF29_TIME_LIMIT {runtime['source_sha256']}\n".encode():
        raise NotImplementedError("Fast virtual timestamp reaches or exceeds 2^21 seconds")
    if child.returncode:
        raise RuntimeError(f"Fast exit {child.returncode}: {child.stderr.decode(errors='replace')[-1500:]}")
    result = json.loads(child.stdout)
    if result['source_sha256'] != runtime['source_sha256']:
        raise RuntimeError(f"Fast binary differs from installed source. Run bash {quote(str(Path(__file__).with_name('build.sh')))}")
    for key in result["queue_keys"]:
        key[0] = ids[key[0]]
    for row in result["rows"]:
        row["id"] = ids[row["id"]]
        _time(row["finish_ns"])
    for span in result["spans"]:
        span["members"] = [ids[j] for j in span["members"]]
    if audit:
        for item in result["withdrawals"]:
            item["id"] = ids[item["id"]]
        for step in result["steps"]:
            for grant in step["grants"]:
                grant[0] = ids[grant[0]]
            step["victims"] = [ids[j] for j in step["victims"]]
    profile = case["clock"].copy()
    if profile["kind"] == "linear":
        profile.update(zip(_PRICES, prices))
    result.update(backend="fast", version=VERSION, profile=profile, clock_rule='virtual-'+profile['kind'],
                  effective_config=result['fast_runtime']['config'],
                  binary_sha256=runtime["binary_sha256"], config=case["config"].copy())
    return result
