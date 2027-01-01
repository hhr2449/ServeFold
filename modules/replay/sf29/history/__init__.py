"""Offline V25 pricing and cache models for ServeFold audit."""
from argparse import ArgumentParser
import json
from pathlib import Path
import sys

from .. import __version__
from ..api import effective_config, fingerprint
from ..native.contract import COMMIT
from ..native.pricing import CLOCK
from ..portability import _read


def _arguments(argv):
    parser = ArgumentParser(prog="servefold audit history",
                            description="Offline pricing and cache analysis. No engines are started.")
    commands = parser.add_subparsers(dest="operation", required=True)
    for command, helptext in (
        ("reprice", "reuse a trusted full Fast or a772dcc2 native audit until submission diverges"),
        ("fork", "prove cold serial service across prices and dependency orders"),
        ("resident", "bound cold concurrent prefix hits with independent releases"),
        ("gaps", "track free-page order for independent releases at 5 ms per step"),
    ):
        p = commands.add_parser(command, help=helptext, description=helptext)
        p.add_argument("case", type=Path, help="scripted request graph")
        if command == "reprice":
            p.add_argument("--reference", type=Path, required=True,
                           help="trusted sf29/v2 receipt produced by audit run --audit")
            p.add_argument("--serial", action="store_true",
                           help="also try the V25 fixed-profile serial exclusion proof")
        if command != "gaps":
            p.add_argument("--prices", type=Path, required=True, help="nonempty JSON array of clock objects")
        if command in ("resident", "gaps"):
            p.add_argument("--audit", action="store_true", help="include expandable grant spans")
        if command == "resident":
            p.add_argument("--frontier", action="store_true", help="refine uncertain prefix residency by key")
        p.add_argument("--out", type=Path, required=True, help="new JSON report")
    return parser.parse_args(argv)


def _reprice(case, reference, prices, serial):
    if serial:
        from .serial import prepare_both
        plan, extra = prepare_both(case, reference)
    else:
        from .reprice import prepare
        plan = prepare(case, reference)
    quotes = [plan.quote(c) for c in prices]
    identity = dict(sha256=fingerprint(reference), backend=reference["backend"],
                    version=reference["version"], target=plan.target, clock=reference["clock"],
                    logical_steps=reference["counters"]["logical_steps"], segments=len(plan.segments))
    if reference["backend"] == "fast":
        identity.update(source_sha256=reference["source_sha256"], binary_sha256=reference["binary_sha256"])
    else:
        identity["source_checks_sha256"] = fingerprint(reference["native_runtime"]["source_checks"])
    report = dict(reference=identity, target=plan.target, quotes=quotes)
    if serial:
        other = [extra.quote(c) for c in prices]
        for i, (a, b) in enumerate(zip(quotes, other), 1):
            if a["certified"] and b["certified"] and a["rows"] != b["rows"]:
                raise ValueError(f"strict and serial certificates disagree at price {i}")
        report["serial_quotes"] = other
    return report


def _run(args):
    root = Path.cwd()
    case = _read(root, args.case)
    prices = [CLOCK] if args.operation == "gaps" else _read(root, args.prices)
    if not isinstance(prices, list) or not prices:
        raise ValueError("expected a nonempty JSON array of prices")
    if args.operation == "reprice":
        reference = _read(root, args.reference)
        report = _reprice(case, reference, prices, args.serial)
    else:
        if args.operation == "fork":
            from .fork import Model
            quotes, stats = Model(case).run(prices)
        elif args.operation == "resident":
            from .resident import Model
            quotes, stats = Model(case).run(prices, audit=args.audit, frontier=args.frontier)
        else:
            from .gaps import Model
            quotes, stats = Model(case).run(audit=args.audit)
        report = dict(target=COMMIT[:8], contract_commit=COMMIT, quotes=quotes, stats=stats)

    rerun = [i+1 for i, q in enumerate(report["quotes"])
             if not q["certified"] and not ("serial_quotes" in report and report["serial_quotes"][i]["certified"])]
    report.update(format="servefold/history-v1", servefold_version=__version__, operation=args.operation,
                  engine_executed=False, case_sha256=fingerprint(case), prices_sha256=fingerprint(prices),
                  effective_config=effective_config(case["config"]), rerun_prices=rerun)
    return report


def main(argv=None):
    args = _arguments(argv)
    try:
        if args.out.exists():
            raise FileExistsError(f"output exists: {args.out}")
        report = _run(args)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
    except (OSError, ValueError, KeyError, IndexError, TypeError, NotImplementedError) as exc:
        print(f"history: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    count = len(report["quotes"])
    rerun = report["rerun_prices"]
    print(json.dumps(dict(path=str(args.out), operation=args.operation, target=report["target"],
                          prices=count, certified=count-len(rerun), rerun_prices=rerun), ensure_ascii=False))
    return 1 if rerun else 0
