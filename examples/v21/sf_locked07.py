"""Input-only necessary conditions for C06 locked, under the C28 P clock.

Use certify(plan) on cut06.prepare's Study or its frozen input Study.
No callbacks, result records, generation outcomes or plugin loads.
"""
from hashlib import sha256
from pathlib import Path


# Slot order is the native root insertion order, not CSV row order.
_ROOTS = ((0, 3), (0, 1), (2, 3), (2, 1), (2, 1), (3, 1))
_SLO = {2: (6, 6), 4: (2, 2)}  # root == terminal, relative model/end ns
_P = "16384 1 0 0 16 16"  # capacity, width, launch, token, budget, chunk
_FILES = dict(jobs="jobs.pd", templates="templates.txt", rules="rules.flow",
              cluster="cluster.cfg", steps="retire.steps")


def _inputs():
    jobs = ["1 1 0 1"]
    templates = []
    rules = ["0", "stable-input 6"]
    for i, (at, prompt) in enumerate(_ROOTS):
        jobs.append(f"{i} -1 {at} {prompt} 5")
        templates.append(f"-1 0 {prompt} 5 0 0")
        rules.append(f"task {i} {i} 0 0")
    for i, (model, end) in _SLO.items():
        rules.append(f"slo {i} {i} {model} {end}")
    cluster = ["2 2 10 20 1 1 least", _P, _P, "16384 2 0 0", "16384 2 0 0", "1"]
    return dict(jobs=jobs, templates=templates, rules=rules, cluster=cluster)


def _bindings(plan):
    # Accept the two representations emitted by cut06.prepare and study.freeze.
    spec = plan.spec
    if "matrix" in spec or set(spec["runs"]) != {"p0", "p1"}:
        return None
    frozen = "common" not in spec
    common = spec.get("common", {})
    first = {**common, **spec["runs"]["p0"]}
    method = first.get("branch")
    online = first.get("online")
    if (method not in ("fork", "replay") or not online or online[1:] != [0, 2]
            or not online[0].startswith("so21:")):
        return None
    cfg = dict(host_pages=4, draft_ns=1, audit=True, execution="step",
               attempt=0, branch=method, online=online, audit_g05=True)
    if method == "fork":
        cfg["share_prefix"] = True
    if frozen:
        if not first.get("steps"):
            return None
        cfg.update(page_bytes=1048576, topology="shared", selector="scan",
                   steps=first["steps"])
    else:
        cfg.update(_FILES)

    hashes = {}
    for key, lines in _inputs().items():
        expected = ("\n".join(lines) + "\n").encode("ascii")
        hashes[key] = sha256(expected).hexdigest()
        if frozen:
            cfg[key] = "inputs/" + hashes[key] + Path(_FILES[key]).suffix
        if first.get(key) != cfg[key] or (plan.directory / cfg[key]).read_bytes() != expected:
            return None
    for worker in (0, 1):
        arm = {**common, **spec["runs"][f"p{worker}"]}
        if arm != dict(cfg, target=[2, worker]):
            return None
    return hashes


def _prefill(i):
    n = _ROOTS[i][1]
    return n * (n + 1) // 2  # no cached positions, launch/token zero


def _all_prefills(cases):
    """Necessary triples (C, X, drain) if all six prompts must retire.

    Exact in the two-FIFO P relaxation only. See EVIDENCE_07 for witnesses.
    """
    same, other = cases
    at = _ROOTS[2][0]
    # By t=2 at most 2 ns of A and 1 ns of B can be served.
    left = sum(_prefill(i) - min(_prefill(i), max(0, at - t))
               for i, (t, _) in enumerate(_ROOTS))
    work_floor = at + (left + 1) // 2
    c, x = same["elapsed_lb_ns"]
    end = same["finish_lb_ns"][0]
    r = _prefill(3)
    # C behind A: R either follows C or blocks the only early slot for X.
    # C opposite A: put R after C, then X and Y after A.
    return [[c, x, max(work_floor, end + r)],
            [c, x + r, max(work_floor, end)],
            [*other["elapsed_lb_ns"], work_floor]]


def certify(plan):
    """Return a refusal only when both placements fail even with other work removed."""
    result = dict(scope="locked_input_bound", selected=None, eligible_for_deployment=False,
                  cost_nano=None)
    hashes = _bindings(plan)
    if hashes is None:
        return dict(result, status="unsupported", reason="outside_locked06_contract")

    a_end = _ROOTS[0][0] + _prefill(0)
    c_at, x_at = _ROOTS[2][0], _ROOTS[4][0]
    limits = [min(_SLO[i]) for i in (2, 4)]
    cases = []
    for same in (True, False):
        # P0 denotes A's worker up to relabeling. C precedes X in either FIFO.
        free = [a_end, 0]
        p = 0 if same else 1
        free[p] = max(c_at, free[p]) + _prefill(2)
        finish = [free[p], max(x_at, min(free)) + _prefill(4)]
        elapsed = [finish[0] - c_at, finish[1] - x_at]
        excess = [max(0, d - limit) for d, limit in zip(elapsed, limits)]
        cases.append(dict(c_on_a_worker=same, finish_lb_ns=finish, elapsed_lb_ns=elapsed,
                          required_relaxation_ns=excess))
    gap = min(max(c["required_relaxation_ns"]) for c in cases)
    return dict(result, clock="position", objectives=["C", "X"],
                inputs_sha256=hashes, limits_ns=limits, cases=cases,
                uniform_relaxation_lb_ns=gap,
                all_prefills_frontier=dict(columns=["C_elapsed_ns", "X_elapsed_ns", "drained_ns"],
                                           lower_bounds=_all_prefills(cases)),
                status="refused" if gap else "undetermined",
                reason="joint_deadline_impossible" if gap else "prefill_bound_only")
