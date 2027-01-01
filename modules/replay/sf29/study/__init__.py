"""Capacity decisions from completed requests, with optional native verification."""
from importlib.metadata import PackageNotFoundError
from time import perf_counter_ns

from ..api import fingerprint
from ..fast import TARGETS
from ..release import ReleaseUnavailable
from .workloads import pressure

__all__ = ["scan", "pressure"]


def _native_missing(exc):
    # The engine reports missing source before it imports the CPU packages.
    # Broken binaries and missing internal submodules must still fail.
    if isinstance(exc, ReleaseUnavailable):
        return True
    if isinstance(exc, (ModuleNotFoundError, PackageNotFoundError)):
        return exc.name in ("vllm", "torch", "triton")
    if isinstance(exc, NotImplementedError):
        return str(exc).startswith(("install vllm ", "expected vllm ", "expected PR 61506 at ",
                                    "expected CPU dependencies ", "release requires CPU-only ",
                                    "PR adapter requires CPU-only "))
    return str(exc) == "put the pinned vLLM PR source on PYTHONPATH before the CPU wheel"


def _choices(spec):
    required = {"case", "choices", "slo"}
    optional = {"backend", "verify", "audit", "frozen_from"}
    if not isinstance(spec, dict) or not required <= spec.keys() <= required | optional:
        raise ValueError("expected case, choices, slo and optional backend, verify, audit, frozen_from")
    if spec.get("backend", "fast") not in ("fast", "native", "page", "depth", "carry", "hybrid"):
        raise ValueError("unknown screening backend")
    if spec.get("verify", "all") not in ("all", "winner", "none"):
        raise ValueError("verify must be all, winner or none")
    if type(spec.get("audit", True)) is not bool:
        raise ValueError("audit must be boolean")
    slo = spec["slo"]
    if (not isinstance(slo, dict) or not slo or slo.keys() - {"ttft_ns", "e2e_ns", "workflow_ns"}
            or any(type(v) is not int or v < 0 for v in slo.values())):
        raise ValueError("slo needs at least one nonnegative integer ttft_ns, e2e_ns or workflow_ns")
    if not isinstance(spec["choices"], list) or not spec["choices"]:
        raise ValueError("expected a nonempty choices array")
    if not isinstance(spec["case"], dict) or not isinstance(spec["case"].get("config"), dict):
        raise ValueError("case must include a config object")
    choices = {}
    for item in spec["choices"]:
        if not isinstance(item, dict) or item.keys() != {"name", "config"}:
            raise ValueError("each choice needs name and config")
        key, patch = item["name"], item["config"]
        if not isinstance(key, str) or not key or key in choices:
            raise ValueError("expected distinct nonempty choice names")
        if not isinstance(patch, dict) or patch.keys() - {
                "pages", "budget", "max_seqs", "apc", "full_isl", "long_prefill_token_threshold",
                "policy", "prefill_schedule_interval"}:
            raise ValueError("unsupported capacity or scheduler setting")
        choices[key] = dict(spec["case"]["config"], **patch)
    if "frozen_from" in spec and (not isinstance(spec["frozen_from"], str)
                                 or spec["frozen_from"] not in choices):
        raise ValueError("frozen_from must name a choice")
    return choices


def _target(result):
    """Fast's version names the simulator. Native versions identify the scheduler."""
    if result["backend"] == "fast":
        return result["fast_runtime"]["target"]
    version = result["version"]
    if result["backend"] == "release":
        if "release_runtime" in result and result["release_runtime"]["versions"]["vllm"] != version:
            raise RuntimeError("release wheel and receipt version differ")
        return version.removesuffix("+cpu")
    if "native_runtime" in result and result["native_runtime"]["commit"] != version:
        raise RuntimeError("PR source and receipt version differ")
    from ..native.contract import MANIFESTS
    return version[:8] if version in MANIFESTS else version


def _score(case, result, slo):
    rows = {r["id"]: r for r in result["rows"]}
    if len(rows) != len(result["rows"]) or rows.keys() != {r["id"] for r in case["requests"]}:
        raise RuntimeError("incomplete or duplicate request results")
    expected = {r["id"]: r["arrival_ns"] for r in case["requests"]}
    for edge in case.get("links", {}).get("edges", []):
        child = edge["child"]
        expected[child] = max(expected[child], rows[edge["parent"]]["finish_ns"] + edge["lag_ns"])
    if any(r["arrival_ns"] != expected[k] for k, r in rows.items()):
        raise RuntimeError("engine did not honor release times")
    metrics = []
    for k in expected:
        r = rows[k]
        t = r["arrival_ns"]
        observed = {field: r[field] for field in ("submitted_ns", "admit_ns", "hit_tokens",
                    "admission_hits", "cumulative_hit_tokens", "computed_tokens", "preemptions") if field in r}
        metrics.append(dict(id=k, arrival_ns=t, ttft_ns=r["first_ns"]-t,
                            e2e_ns=r["finish_ns"]-t, finish_ns=r["finish_ns"], **observed))
    misses = [m["id"] for m in metrics if any(m[k] > slo[k] for k in ("ttft_ns", "e2e_ns") if k in slo)]
    workflow = max(m["finish_ns"] for m in metrics) - min(expected.values())
    late = "workflow_ns" in slo and workflow > slo["workflow_ns"]
    evidence = {k: result[k] for k in ("case_sha256", "backend", "version", "requested_backend",
                                      "invocation", "audit", "counters", "fallback", "acceleration",
                                      "summary", "effective_config", "local_prefill_interval") if k in result}
    return dict(**evidence, target=_target(result), eligible=not misses and not late, missed_requests=misses,
                workflow_ns=workflow, missed_workflow=late, rows=metrics)


def _rank(c, field):
    cfg = c["config"]
    return cfg["pages"], cfg["budget"], cfg["max_seqs"], c[field]["workflow_ns"]


def _pick(candidates, field):
    valid = (k for k, c in candidates.items() if c.get(field, {}).get("eligible"))
    return min(valid, key=lambda k: _rank(candidates[k], field), default=None)


def _ranges(candidates):
    """Exact decision boundaries at fixed per-request constraints, without replay."""
    fields = [f for f in ("screen", "native", "frozen")
              if all("eligible" in c.get(f, {}) for c in candidates.values())]
    if not fields:
        return []
    events = {0: []}
    for i, (name, c) in enumerate(candidates.items()):
        for f in fields:
            if not c[f]["missed_requests"]:
                t = c[f]["workflow_ns"]
                events.setdefault(t, []).append((f, (_rank(c, f), i, name)))
    winners = {}
    ranges = []
    for t in sorted(events):
        for field, rank in events[t]:
            if field not in winners or rank < winners[field]:
                winners[field] = rank
        names = {f: winners[f][-1] if f in winners else None for f in fields}
        if ranges and ranges[-1]["picks"] == names:
            continue
        if ranges:
            ranges[-1]["until_ns"] = t
        ranges.append(dict(from_ns=t, until_ns=None, picks=names))
    return ranges


def _freeze(case, arrivals):
    requests = [dict(r, arrival_ns=arrivals[r["id"]]) for r in case["requests"]]
    return dict(case, links={"edges": []}, requests=requests)


def _offsets(case, frozen):
    rows = {r["id"]: r for r in frozen["rows"]}
    bounds = {}
    for e in case.get("links", {}).get("edges", []):
        child = e["child"]
        bound = rows[e["parent"]]["finish_ns"] + e["lag_ns"]
        bounds[child] = max(bounds.get(child, 0), bound)
    offsets = [dict(id=k, delta_ns=rows[k]["arrival_ns"]-t) for k, t in bounds.items()]
    values = [r["delta_ns"] for r in offsets]
    return dict(early=sum(d < 0 for d in values), late=sum(d > 0 for d in values),
                on_time=values.count(0), offsets=offsets)


def scan(spec, execute, *, fast_target="a772dcc2", on_receipt=None):
    """Rank closed-loop choices on one scheduler revision. Frozen arrivals are diagnostics only."""
    start = perf_counter_ns()
    choices = _choices(spec)
    backend = spec.get("backend", "fast")
    target = fast_target if backend == "fast" else None
    if backend == "fast" and target not in TARGETS:
        raise ValueError(f"Fast target must be one of {TARGETS}")
    verifier = "release" if target in ("0.30.0", "0.31.0") else "native"
    audit = spec.get("audit", True)
    verify = spec.get("verify", "all")
    anchor = spec.get("frozen_from")
    case, slo = spec["case"], spec["slo"]
    candidates = {k: dict(config=cfg) for k, cfg in choices.items()}
    order = sorted(enumerate(choices), key=lambda item: item[1] != anchor)
    arrivals = None
    calls = []
    native_unavailable = None

    def measure(name, job, method, field):
        nonlocal native_unavailable, target
        if method != "fast" and native_unavailable:
            candidates[name][field] = dict(unavailable=native_unavailable, skipped=True)
            return None
        tick = perf_counter_ns()
        try:
            result = execute(job, method, audit)
        except (ImportError, NotImplementedError) as exc:
            if method != "fast" and _native_missing(exc):
                native_unavailable = f"{type(exc).__name__}: {exc}"
                candidates[name][field] = dict(unavailable=native_unavailable)
            elif isinstance(exc, NotImplementedError):
                candidates[name][field] = dict(unsupported=str(exc))
            else:
                raise
            result = None
        calls.append(dict(name=name, kind=field, backend=method, wall_ns=perf_counter_ns()-tick))
        if result is not None:
            if on_receipt is not None:
                on_receipt(job, method, result)
            score = candidates[name][field] = _score(job, result, slo)
            if target is None:
                # Native-only scans follow the installed PR, independently of Fast.
                target = score["target"]
            expected = {"fast": "fast", "native": "pr:native", "release": "release"}.get(method)
            if score["target"] != target or (expected and score["backend"] != expected):
                reason = (f"expected {expected or method} at {target}, "
                          f"observed {score['backend']} at {score['target']}")
                if field != "native":
                    raise RuntimeError(reason)
                native_unavailable = reason
                score.update(unavailable=reason, target_mismatch=True, observed_eligible=score.pop("eligible"))
                return None
        return result

    def confirm(name, job, screen):
        from ..diff import compare
        native = measure(name, job, verifier, "native")
        if native is not None and screen is not None:
            c = candidates[name]
            c["comparison"] = compare(native, screen, level="audit" if audit else "light",
                                      decisions=(c["native"]["eligible"], c["screen"]["eligible"]))

    best_key = nominee = winner_receipt = None
    native_fallbacks = []
    for index, name in order:
        job = dict(case, config=choices[name])
        c = candidates[name]
        screen = measure(name, job, backend, "screen")
        if c["screen"].get("eligible"):
            # Execution may start with a later declaration. Move the name and
            # receipt together, using declaration order as the final tie-break.
            key = _rank(c, "screen"), index
            if best_key is None or key < best_key:
                best_key, nominee = key, name
                if verify == "winner":
                    winner_receipt = screen
        if backend == "native":
            c["native"] = c["screen"]
        elif (backend in ("page", "depth", "carry", "hybrid")
              and c["screen"].get("backend") == "pr:native"
              and c["screen"].get("acceleration", {}).get("effective") == "native"):
            # A real native observation, but there is no accelerated peer.
            c["native"] = dict(c["screen"], reused_from="screen")
            c["acceleration_verified"] = False
            native_fallbacks.append(name)
        elif verify == "all":
            confirm(name, job, screen)
        if name == anchor and screen is not None:
            arrivals = {r["id"]: r["arrival_ns"] for r in screen["rows"]}
            c["frozen"] = dict(c["screen"], reused_anchor=True)
        elif arrivals is not None:
            measure(name, _freeze(job, arrivals), backend, "frozen")
        if "eligible" in c.get("frozen", {}):
            c["frozen"]["release"] = _offsets(job, c["frozen"])

    if verify == "winner" and nominee is not None and "native" not in candidates[nominee]:
        confirm(nominee, dict(case, config=choices[nominee]), winner_receipt)
    for c in candidates.values():
        native = c.get("native")
        if native is None:
            c["verification"] = dict(status="not_requested" if verify == "none" else "not_selected",
                                     source=None)
            continue
        state = next((k for k in ("target_mismatch", "unavailable", "unsupported") if k in native), "matched")
        source = None
        if "target" in native:
            source = "screen" if backend == "native" else verifier
            if "reused_from" in native:
                source = "fallback"
        c["verification"] = dict(status=state, source=source)
    chosen = _pick(candidates, "native")
    complete = all("eligible" in c.get("native", {}) for c in candidates.values())
    if complete:
        status = "optimal" if chosen is not None else "infeasible"
    elif chosen is not None:
        status = "feasible"
    elif nominee is not None and candidates[nominee].get("native", {}).get("eligible") is False:
        status = "rejected"
    else:
        status = "unverified"
    screened = all("eligible" in c["screen"] for c in candidates.values())
    spec_sha = fingerprint(spec)
    scan_sha = fingerprint(dict(spec_sha256=spec_sha, target=target, verification_backend=verifier))
    report = dict(status=status, nomination=nominee, recommendation=chosen, native_complete=complete,
                  screen_complete=screened, native_unavailable=native_unavailable,
                  backend=backend, verify=verify, audit=audit, slo=slo,
                  fast_target=fast_target if backend == "fast" else None, target=target,
                  verification_backend=verifier, input_sha256=fingerprint(case),
                  spec_sha256=spec_sha, scan_sha256=scan_sha,
                  choices=list(choices), calls=calls, candidates=candidates, native_fallbacks=native_fallbacks,
                  rank=["pages", "budget", "max_seqs", "workflow_ns", "declaration_order"])
    if anchor is not None:
        full = all("eligible" in c.get("frozen", {}) for c in candidates.values())
        other = _pick(candidates, "frozen")
        report["frozen"] = dict(source=anchor, complete=full, nomination=other,
                                changed=other != nominee if full and screened else None)
    if "workflow_ns" in slo:
        report["workflow_ranges"] = _ranges(candidates)
    report["wall_ns"] = perf_counter_ns()-start
    return report
