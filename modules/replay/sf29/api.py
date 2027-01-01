"""One serial simulation workspace. Native and accelerated modes share a cold-reset session."""
from copy import deepcopy
from hashlib import sha256
import json
from time import perf_counter_ns, process_time_ns

from . import __version__

BACKENDS = ("native", "hybrid", "fast", "page", "depth", "carry", "release", "release-depth", "release-step")


def encoded(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def fingerprint(case):
    return sha256(encoded(case)).hexdigest()


def effective_config(config):
    return {"policy": "fcfs", "long_prefill_token_threshold": 0, "prefill_schedule_interval": 1, **config}


def check_queue(case, result):
    """Check enqueue order at the actual, possibly dependency-driven, releases."""
    arrivals = {r["id"]: r["arrival_ns"] for r in result["rows"]}
    inputs = {r["id"]: (i, r.get("priority", 0)) for i, r in enumerate(case["requests"])}
    keys = result.get("queue_keys", [])
    if len(keys) != len(inputs) or arrivals.keys() != inputs.keys():
        return False
    previous = (-1, -1)
    for rank, (rid, priority, key) in enumerate(keys, 1):
        if rid not in inputs:
            return False
        index, expected = inputs[rid]
        current = (arrivals[rid], index)
        if priority != expected or key != rank or current <= previous:
            return False
        previous = current
    return True


def describe(result):
    """Metrics from release (including tool dependencies), in integer virtual ns."""
    rows = result["rows"]
    firsts = sorted(r["first_ns"] - r["arrival_ns"] for r in rows)
    lasts = sorted(r["finish_ns"] - r["arrival_ns"] for r in rows)
    def p90(xs):
        return xs[(9 * len(xs) - 1) // 10]
    fields = ("preemptions", "computed_tokens", "hit_tokens")
    return dict(requests=len(rows), outputs=sum(len(r["output_ids"]) for r in rows),
                ttft_p90_ns=p90(firsts), e2e_p90_ns=p90(lasts),
                drain_ns=max(r["finish_ns"] for r in rows),
                **{k: sum(r[k] for r in rows) for k in fields if all(k in r for r in rows)})


class Runner:
    """Context-managed, sequential. Jobs never inherit request or cache contents."""
    def __init__(self, *, fast_target="a772dcc2"):
        self.fast_target = fast_target
        self._session = None
        self._release = None
        self._key = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            self._close_native()
        finally:
            self._close_release()

    def _close_release(self):
        if self._release is not None:
            release, self._release = self._release, None
            release.close()

    def _close_native(self):
        if self._session is not None:
            session, self._session = self._session, None
            self._key = None
            session.close()

    def _native(self, case):
        from .native.engine import Session
        key = encoded([case.get("model","llama-8192"), case["clock"], effective_config(case["config"])])
        if self._session is not None and (self._key != key or self._session.closed):
            self._close_native()
        if self._session is None:
            from .native.contract import validate
            validate(case)  # Reject invalid or unsupported workloads before initializing vLLM.
            self._session = Session(clock=case["clock"], config=case["config"])
            self._key = key
            return True
        return False

    def run(self, case, backend="native", audit=False):
        """Return a complete JSON receipt. No backend substitution in this dispatcher."""
        return self._run(case, backend, audit)

    def _run(self, case, backend, audit, *, release_version=None):
        if backend not in BACKENDS:
            raise ValueError(f"unknown backend {backend!r}")
        tick, cpu = perf_counter_ns(), process_time_ns()
        case_sha = fingerprint(case)
        opened = False
        if backend in ("release", "release-depth", "release-step"):
            from .release import Session
            if self._release is not None and self._release.version != release_version:
                self._close_release()
            if self._release is None:
                self._release = Session(version=release_version)
                opened = True
            result = self._release.run(case, audit, fold=backend != "release", per_step=backend == "release-step")
        elif backend == "fast":
            from .fast import run as execute
            result = execute(case, audit, target=self.fast_target)
            if result["fast_runtime"]["target"] != self.fast_target:
                raise RuntimeError("Fast executed a different target than requested")
        else:
            opened = self._native(case)
            if backend == "native":
                result = self._session.run(case, "native", audit)
            else:
                from .accel import run as accelerate
                result = accelerate(self._session, case, backend, audit)
            result["native_runtime"] = deepcopy(self._session.runtime)
            if result.get("acceleration", {}).get("fallback"):
                result["fallback"] = result["acceleration"]["fallback"]
        if audit and result.get("steps") and "victims" in result["steps"][0]:
            result.setdefault("semantics", {})["victims"] = "ordered"
        # Keep the authored case byte-stable for cross-version replay. Compare
        # runtime readback with resolved defaults before recording this contract.
        expected = effective_config(case["config"])
        if result["effective_config"] != expected:
            raise RuntimeError(f"{backend}: scheduler did not apply the requested configuration")
        revision = self.fast_target if backend == "fast" else result["version"][:8]
        interval = expected["prefill_schedule_interval"] if revision == "a772dcc2" else 1
        if result["local_prefill_interval"] != interval:
            raise RuntimeError(f"{backend}: local prefill cadence differs from the selected revision")
        if not check_queue(case, result):
            raise RuntimeError(f"{backend}: queue keys do not match release order and priorities")
        for record in (result, result.get("native_runtime", {}), result.get("release_runtime", {}),
                       result.get("fast_runtime", {})):
            if "config" in record and effective_config(record["config"]) != expected:
                raise RuntimeError(f"{backend}: effective configuration differs from the input")
        result.update(case_sha256=case_sha, requested_backend=backend,
                      config=case["config"].copy(), clock=case["clock"].copy(),
                      servefold_version=__version__, receipt_format="sf29/v2")
        result["summary"] = describe(result)
        result["invocation"] = dict(opened_session=opened, wall_ns=perf_counter_ns()-tick,
                                    python_process_ns=process_time_ns()-cpu)
        return result

    def compare(self, case, backends=("native", "hybrid", "fast"), audit=True):
        """Execute each mode exactly once. Compare every candidate to the first."""
        from .diff import compare as difference
        names = tuple(backends)
        if len(names) < 2 or len(set(names)) != len(names):
            raise ValueError("select at least two distinct backends")
        reference = names[0]
        level = "audit" if audit else "light"
        results, unavailable, checks = {}, {}, {}
        # Run an explicitly requested native reference before accelerators. The
        # user's first mode remains the comparison anchor regardless of run order.
        order = sorted(names, key=lambda k: k!="native")
        for name in order:
            if "native" in results and name in ("page", "depth", "carry", "hybrid"):
                from .accel import fallback_reason
                reason = fallback_reason(self._session)
                if reason:
                    # Reuse only this invocation's actual native receipt; this is not an acceleration trial.
                    results[name] = dict(results["native"], requested_backend=name, fallback=reason,
                                         acceleration=dict(requested=name, effective="native", fallback=reason),
                                         invocation=dict(reused_from="native", wall_ns=None, opened_session=False))
                    continue
            try:
                results[name] = self.run(case, name, audit)
            except (NotImplementedError, ImportError) as exc:
                unavailable[name] = f"{type(exc).__name__}: {exc}"
        for name in names[1:]:
            missing = [k for k in (reference, name) if k in unavailable]
            if missing:
                checks[name] = dict(status="incomparable", first=None, changed=[],
                                    missing=missing, problems=[unavailable[k] for k in missing], metrics={},
                                    coverage=dict(level=level, request_pairs=0, step_pairs=0))
            else:
                checks[name] = difference(results[reference], results[name], level=level, case=case)
        report = dict(reference=reference, case_sha256=fingerprint(case), unavailable=unavailable,
                      checks=checks, results=results)
        if {"native","fast","release"} <= results.keys():
            from .diff import triage
            report["triage"] = triage(results["native"],results["fast"],results["release"],
                                      case=case, level=level)
        return report

    def scan(self, spec, *, on_receipt=None):
        """Screen choices and optionally archive each successful (case, backend, receipt)."""
        from .study import scan as optimize

        def execute(case, method, audit):
            # Only the scan's reference is bound to Fast. Independent run/compare
            # calls still select their wheel through SF29_RELEASE_VERSION.
            if method == "release":
                return self._run(case, method, audit, release_version=self.fast_target + "+cpu")
            return self.run(case, method, audit)

        return optimize(spec, execute, fast_target=self.fast_target, on_receipt=on_receipt)


def run(case, backend="native", audit=False, *, fast_target="a772dcc2"):
    with Runner(fast_target=fast_target) as runner:
        return runner.run(case, backend, audit)


def compare(case, backends=("native", "hybrid", "fast"), audit=True, *, fast_target="a772dcc2"):
    with Runner(fast_target=fast_target) as runner:
        return runner.compare(case, backends, audit)


def scan(spec, *, fast_target="a772dcc2"):
    with Runner(fast_target=fast_target) as runner:
        return runner.scan(spec)
