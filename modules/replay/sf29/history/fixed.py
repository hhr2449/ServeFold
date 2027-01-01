"""The fixed V25 offline model contract and integer series from sf25.f.clock."""
from math import isqrt

from ..api import effective_config
from ..native import contract
from ..native.pricing import CLOCK, LIMIT_NS, PARAMS, STEP

CONFIG = contract.CONFIG
PAGE = CONFIG["page_size"]
BUDGET = CONFIG["budget"]
CAP = CONFIG["pages"]


def require_fixed(case):
    if effective_config(case["config"]) != effective_config(CONFIG):
        raise NotImplementedError(
            "V25 requires FCFS, P32, 2048 pages, budget 2048, 16 slots, APC, full_isl, "
            "threshold 0 and prefill interval 1")


def validate(case):
    graph = contract.validate(case)
    require_fixed(case)
    profile(case["clock"])
    return graph


def profile(spec):
    spec = contract.profile(spec)
    if spec["kind"] == "step" and spec != CLOCK:
        raise NotImplementedError("V25 fixed models require step 5000000 or linear pricing")
    contract.check_price(spec, CONFIG)
    return spec


def _rates(spec):
    if spec["kind"] == "step":
        return spec["step_ns"], 0, 0, 0
    return tuple(spec[k] for k in PARAMS)


def _ceil(n, d):
    return (n + d - 1) // d


def series(first, delta, n):
    return n * first + delta * n * (n - 1) // 2


def crossing(first, delta, gap):
    """First positive count whose sum reaches a positive gap."""
    if not delta:
        return _ceil(gap, first)
    a = 2 * first - delta
    n = (isqrt(a*a + 8*delta*gap) - a) // (2*delta)
    return n + (series(first, delta, n) < gap)
