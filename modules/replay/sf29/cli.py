"""The CLI keeps large receipts on disk. Diagnostic comparisons can be run offline."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import sys
from time import perf_counter_ns

from . import Runner, __version__
from .api import BACKENDS


def arguments():
    parser = ArgumentParser(prog=os.environ.get("SERVEFOLD_AUDIT_PROG", "servefold"),
                            description="Scripted CPU replay and cross-engine audit.")
    parser.add_argument("--version", action="version", version=__version__)
    subs = parser.add_subparsers(dest="cmd", required=True)
    subs.add_parser("doctor", help="inspect native source pins and Fast runtime without starting an engine")
    subs.add_parser("history", help="reprice trusted full audits and locate a changed submission")
    subs.add_parser("upgrade", help="compare two scheduler targets and identify the first changed request")
    subs.add_parser("bridge", help="convert a compatible workload between replay and dynamic service formats")
    for command, helptext in (
        ("run", "one backend and one input"),
        ("qwen", "convert a local Qwen JSONL window to a scripted case"),
        ("compare", "run shared input once per backend and compare against the first"),
        ("scan", "rank configurations and verify candidates"),
        ("explain", "write an offline HTML summary of run, compare, diff or scan"),
        ("batch", "replay JSON Lines cases with one reusable serial session"),
        ("corpus", "check multiple backends on JSON Lines, saving non-equal cases"),
        ("diff", "compare two stored receipts without running an engine"),
        ("port", "audit a manifest of native revisions and a shared Fast receipt offline"),
        ("intervals", "bound changes in local prefill cadence from a pinned interval-1 native audit"),
        ("reduce", "replay a discrepancy with a bounded request/token reduction"),
    ):
        p = subs.add_parser(command, help=helptext)
        if command == "diff":
            p.add_argument("left", type=Path)
            p.add_argument("right", type=Path)
        else:
            p.add_argument("input", type=Path)
        p.add_argument("--out", type=Path, required=True, help="new result file (.jsonl for batch)")
        if command == "intervals":
            p.add_argument("--reference", type=Path, required=True)
            p.add_argument("--values", type=int, nargs="+")
        if command == "qwen":
            p.add_argument("--start", type=int, default=0)
            p.add_argument("--count", type=int, required=True)
            p.add_argument("--settings", type=Path, help="copy config and clock from an existing case")
        if command in ("run", "batch", "compare", "corpus", "reduce", "scan"):
            p.add_argument("--fast-target", choices=("a772dcc2", "e14cdc39", "0.31.0", "0.30.0"),
                           default="a772dcc2", help="single-instance scheduler semantics for Fast")
        if command in ("run","batch"):
            p.add_argument("--backend", choices=BACKENDS, default="native")
            p.add_argument("--audit", action="store_true")
        if command in ("compare","diff","reduce","corpus"):
            p.add_argument("--light", action="store_true", help="compare only the lightweight delivery contract")
        if command == "corpus":
            p.add_argument("--keep-all", action="store_true", help="save full receipts even for matches")
        if command in ("compare", "corpus"):
            p.add_argument("--backends", nargs="+", choices=BACKENDS, default=["native","hybrid","fast"])
        if command == "scan":
            p.add_argument("--verify", choices=("none", "winner", "all"),
                           help="override the plan's reference policy; none requires no vLLM for Fast")
            p.add_argument("--receipts", action="store_true", help="archive each run next to the decision")
        if command == "reduce":
            p.add_argument("--baseline", type=Path, help="reuse the original pair from a compare report")
            p.add_argument("--backends", nargs=2, choices=BACKENDS, required=True)
            p.add_argument("--max-trials", type=int, default=16)
    return parser.parse_args()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def brief(receipt):
    from .diff.report import scheduler_target
    return dict(target=scheduler_target(receipt), version=receipt["version"],
                **{k:receipt[k] for k in ("requested_backend","backend","summary","counters","invocation")})


def write_line(file, obj):
    file.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    file.write("\n")


def execute(args):
    level = "light" if getattr(args,"light",False) else "audit"
    if args.cmd == "qwen":
        from .trace import qwen
        settings = read(args.settings) if args.settings else dict(
            config=dict(page_size=32, pages=2048, budget=2048, max_seqs=16, apc=True, full_isl=True),
            clock=dict(kind="step", step_ns=5000000))
        result = qwen(args.input, args.start, args.count, settings["config"], settings["clock"])
        return result, dict(name=result["name"],requests=args.count), True
    if args.cmd == "intervals":
        from .intervals import analyze, predict
        from .portability import _read
        report = analyze(_read(Path.cwd(), args.input), _read(Path.cwd(), args.reference))
        if args.values:
            report["predictions"] = [dict(I=i, **predict(report, i)) for i in args.values]
        return report, dict(eligible=report["eligible"], ranges=len(report["intervals"])), report["eligible"]
    if args.cmd == "port":
        from .portability import audit
        report = audit(args.input)
        return report, dict(agreement=report["agreement"], revisions=list(report["revisions"])), report["agreement"]
    if args.cmd == "explain":
        from .render import render
        page = render(read(args.input))
        with args.out.open("x",encoding="utf-8") as f:
            f.write(page)
        return None, {"rendered":"html"}, True
    if args.cmd == "diff":
        from .diff import compare
        left, right = read(args.left), read(args.right)
        if not all(isinstance(r, dict) and r.get("case_sha256") for r in (left, right)):
            raise ValueError("offline diff requires two run receipts with case_sha256")
        out = compare(left, right, level=level)
        return out, dict(status=out["status"], first=out["first"]), out["status"]=="equal"
    with Runner(fast_target=args.fast_target) as engine:
        if args.cmd == "corpus":
            from .corpus import check_corpus
            return check_corpus(engine, args.input, args.out, args.backends, not args.light, args.keep_all)
        if args.cmd == "batch":
            count = 0
            with args.input.open(encoding="utf-8-sig") as inputs, args.out.open("x",encoding="utf-8") as f:
                for line in inputs:
                    if not line.strip():
                        continue
                    result = engine.run(json.loads(line), args.backend, args.audit)
                    write_line(f, result)
                    count += 1
                if not count:
                    raise ValueError("empty batch")
            return None, dict(jobs=count,backend=args.backend), True
        data = read(args.input)
        if args.cmd == "run":
            result = engine.run(data, args.backend, args.audit)
            return result, brief(result), True
        if args.cmd == "compare":
            out = engine.compare(data, args.backends, not args.light)
            checks = {k:dict(status=x["status"],first=x["first"], problems=x["problems"],
                             missing=x["missing"][:8]) for k,x in out["checks"].items()}
            summary = dict(reference=out["reference"], checks=checks,
                           triage=out.get("triage",{}).get("pattern"),
                           runs={k:brief(x) for k,x in out["results"].items()})
            return out, summary, all(x["status"]=="equal" for x in checks.values())
        if args.cmd == "reduce":
            from .diff import reduce_case
            a,b = args.backends
            def pair(case):
                return engine.run(case,a,not args.light), engine.run(case,b,not args.light)
            baseline = None
            if args.baseline:
                from .api import fingerprint
                saved = read(args.baseline)["results"]
                baseline = saved[a], saved[b]
                digest = fingerprint(data)
                for name, receipt in zip((a,b), baseline):
                    if receipt.get("requested_backend") != name or receipt.get("case_sha256") != digest:
                        raise ValueError("baseline path or input mismatch")
                    if name == "fast" and receipt.get("fast_runtime", {}).get("target") != args.fast_target:
                        raise ValueError("baseline Fast target does not match --fast-target")
            out = reduce_case(data, pair, max_trials=args.max_trials, level=level, baseline=baseline)
            return out, dict(backends=[a,b],trials=out["trials"]), True
        if args.verify:
            data = dict(data, verify=args.verify)
        if args.receipts:
            from .api import encoded
            # The runner selects the matching reference before invoking the recorder.
            folder = args.out.with_name(args.out.name + ".runs")
            folder.mkdir()
            index = []
            def record(job, method, receipt):
                stem = folder / str(len(index)+1)
                stem.with_suffix(".input.json").write_bytes(encoded(job))
                path = stem.with_suffix(".json")
                path.write_bytes(encoded(receipt))
                index.append(dict(path=path.relative_to(args.out.parent).as_posix(), method=method,
                                  case_sha256=receipt["case_sha256"]))
            result = engine.scan(data, on_receipt=record)
            result["receipts"] = index
        else:
            result = engine.scan(data)
        summary = {k:result[k] for k in ("status", "nomination", "recommendation", "target",
                   "verification_backend", "native_unavailable", "screen_complete", "native_complete")}
        if not result["screen_complete"]:
            summary["screen_error"] = next(c["screen"].get("unsupported", c["screen"].get("unavailable"))
                                           for c in result["candidates"].values() if "eligible" not in c["screen"])
        return result, summary, any("eligible" in c["screen"] for c in result["candidates"].values())


def main():
    if sys.argv[1:2] == ["history"]:
        from . import history
        return history.main(sys.argv[2:])
    if sys.argv[1:2] == ["upgrade"]:
        from . import upgrade
        return upgrade.main(sys.argv[2:])
    if sys.argv[1:2] == ["bridge"]:
        from . import bridge
        return bridge.main(sys.argv[2:])
    args = arguments()
    if args.cmd == "doctor":
        from .doctor import inspect_environment
        print(json.dumps(inspect_environment(), ensure_ascii=False, indent=2))
        return 0
    start = perf_counter_ns()
    try:
        if args.out.exists():
            raise FileExistsError(f"output exists: {args.out}")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        result, info, ok = execute(args)
        if result is not None:
            with args.out.open("x",encoding="utf-8") as f:
                write_line(f,result)
    except (OSError, ValueError, ImportError, KeyError, RuntimeError) as exc:
        print(f"{type(exc).__name__}: {exc}",file=sys.stderr)
        return 2
    print(json.dumps(dict(path=str(args.out),job_wall_ns=perf_counter_ns()-start, **info),
                     ensure_ascii=False,allow_nan=False))
    return 0 if ok else 1
