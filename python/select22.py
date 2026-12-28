"""Ordered search under two separate p90 limits, using E's native decision engine."""
import argparse
import json
from pathlib import Path
import subprocess

EXE = Path(__file__).resolve().parents[1] / "bin/servefold-pick"


def choose(trace, grid, *, ttft_ns, e2e_ns, period_ns=0, delay_ns=0, clock="position",
           method="stop", query="first"):
    """Use caller order, zero-based row numbers and exact integer nanoseconds."""
    numbers = (period_ns, delay_ns, ttft_ns, e2e_ns)
    if any(type(x) is not int or not 0 <= x < 2**63 for x in numbers):
        raise ValueError("limits, period and delay must be nonnegative signed 64-bit integers")
    with Path(grid).open("rb") as rows:
        result = subprocess.run([EXE, trace, clock, method, *map(str, numbers), query],
                                stdin=rows, capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode().strip())
    return json.loads(result.stdout)


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold choose", description=__doc__)
    p.add_argument("--trace", required=True)
    p.add_argument("--grid", required=True)
    for name in ("ttft", "e2e", "period", "delay"):
        p.add_argument("--"+name+"-ns", type=int, default=0, required=name in ("ttft","e2e"))
    p.add_argument("--clock", default="position", help="position, stages, profile, @offline:TABLE or @replay-offline:TABLE")
    p.add_argument("--method", default="stop")
    p.add_argument("--query", choices=("first","all"), default="first")
    try:
        print(json.dumps(choose(**vars(p.parse_args(argv)))))
    except (ValueError, OSError) as e:
        p.error(str(e))
