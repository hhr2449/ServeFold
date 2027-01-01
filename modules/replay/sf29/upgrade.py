"""Compare two version targets on the same script, optionally checking real controls."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from .api import Runner, encoded, fingerprint
from .fast import TARGETS
from .native.contract import MANIFESTS, identify_source
from .upgrade_report import comparison, describe_event, impact, render


PR = {rev[:8]: rev for rev in MANIFESTS}
SIDES = ("from", "to")


def milliseconds(text):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,6})?", text):
        raise argparse.ArgumentTypeError("use nonnegative milliseconds with up to six decimal places")
    whole, _, fraction = text.partition(".")
    return int(whole) * 1_000_000 + int(fraction.ljust(6, "0"))


def arguments(argv):
    p = argparse.ArgumentParser(prog="servefold audit upgrade", allow_abbrev=False,
        description="Compare two Fast targets. Only explicitly selected sides run a reference.",
        epilog="0 completed, 1 requested check failed or new SLO miss with --fail-on-regression, 2 usage or execution error.")
    p.add_argument("case", type=Path, help="one scripted replay JSON file")
    for side in SIDES:
        p.add_argument("--" + side, choices=TARGETS, required=True)
    p.add_argument("--out", required=True, type=Path, help="new directory for the offline report and receipts")
    p.add_argument("--ttft-ms", type=milliseconds, metavar="MS", help="inclusive first-token limit from release")
    p.add_argument("--e2e-ms", type=milliseconds, metavar="MS", help="inclusive completion limit from release")
    p.add_argument("--fail-on-regression", action="store_true", help="return 1 for any newly missed limit")
    p.add_argument("--verify", choices=(*SIDES, "both"), help="run matched reference controls in separate processes")
    for side in SIDES:
        p.add_argument(f"--{side}-python", metavar="EXE", help=f"reference interpreter for the {side} target")
        p.add_argument(f"--{side}-src", type=Path, metavar="DIR", help=f"pinned PR source root for the {side} target")
    args = vars(p.parse_args(argv))
    if args["from"] == args["to"]:
        p.error("select two different targets")
    if args["fail_on_regression"] and args["ttft_ms"] is None and args["e2e_ms"] is None:
        p.error("--fail-on-regression requires --ttft-ms or --e2e-ms")
    for side in SIDES:
        if args[side + "_src"] and args[side] not in PR:
            p.error(f"--{side}-src only applies to a PR target")
        if (args[side + "_python"] or args[side + "_src"]) and args["verify"] not in (side, "both"):
            p.error(f"use --verify {side} or --verify both to select the {side} reference")
    return args


def save(path, obj):
    with path.open("xb") as f:
        f.write(encoded(obj) + b"\n")


def reference(side, args, case, fast):
    """Use the existing full-audit CLI in a fresh import environment per revision."""
    target, folder = args[side], args["out"]
    backend = "native" if target in PR else "release"
    expected = PR.get(target, target + "+cpu")
    check = dict(status="unavailable", expected=expected, backend=backend)
    if args["verify"] not in (side, "both"):
        check["status"] = "not_requested"
        return check, None
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    python = args[side + "_python"]
    path = folder / (side + ".reference.json")
    log = folder / (side + ".log")
    try:
        if backend == "native":
            src = args[side + "_src"] or env.get("SF29_VLLM_SRC")
            if not src:
                raise ValueError(f"set --{side}-src to the source root containing vllm/ for {target}")
            root = Path(src).resolve()
            revision, _ = identify_source(root)
            if revision != expected:
                raise ValueError(f"--{side}-src is {revision}, expected {expected}")
            env["PYTHONPATH"] += os.pathsep + str(root)
        else:
            python = python or env.get("SF29_RELEASE_PYTHON")
            env["SF29_RELEASE_VERSION"] = expected
            env.pop("SF29_RELEASE_PYTHON", None)  # use the selected child's interpreter
        cmd = [python or sys.executable, "-BsP", "-m", "sf29", "run", str(folder / "case.json"),
               "--backend", backend, "--audit", "--out", str(path)]
        with log.open("xb") as stream:
            check["log"] = log.name
            proc = subprocess.run(cmd, env=env, stdout=stream, stderr=subprocess.STDOUT)
        if proc.returncode:
            check.update(exit_code=proc.returncode, error=f"check --{side}-python for {expected} and see {log.name}")
            return check, None
        receipt = json.loads(path.read_bytes())
    except (OSError, ValueError, NotImplementedError) as exc:
        check["error"] = str(exc)
        return check, None
    runtime = receipt[backend + "_runtime"]
    loaded = runtime["commit"] if backend == "native" else runtime["versions"]["vllm"]
    check.update(receipt=path.name, loaded=loaded, source_files=len(runtime["source_checks"]))
    if (loaded != expected or receipt["version"] != expected or receipt.get("fallback")
            or receipt["backend"] != ("pr:native" if backend == "native" else "release")
            or receipt["local_prefill_interval"] != fast["local_prefill_interval"]):
        check.update(status="mismatch", error="reference identity, execution path or local interval differs")
        return check, None
    result = comparison(receipt, fast, case)
    check.update(status="verified" if result["status"] == "equal" else result["status"], comparison=result)
    return check, receipt


def execute(args):
    folder = args["out"]
    case = json.loads(args["case"].read_bytes())
    if not isinstance(case, dict):
        raise ValueError("expected a single replay case object")
    digest = fingerprint(case)
    limits = {m: args[m + "_ms"] for m in ("ttft", "e2e") if args[m + "_ms"] is not None}
    if folder.exists() or folder.is_symlink():
        raise FileExistsError(f"output exists: {folder}")
    targets, fast = {}, {}
    for side in SIDES:
        with Runner(fast_target=args[side]) as runner:
            receipt = runner.run(case, "fast", audit=True)
        fast[side] = receipt
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "case.json", case)
    for side, receipt in fast.items():
        path = folder / (side + ".fast.json")
        save(path, receipt)
        runtime = receipt["fast_runtime"]
        targets[side] = dict(target=runtime["target"], engine=receipt["version"],
            single_prefill_exempt=runtime["single_prefill_exempt"], queue=runtime["queue"],
            source_sha256=receipt["source_sha256"], binary_sha256=receipt["binary_sha256"],
            effective_config=receipt["effective_config"], local_prefill_interval=receipt["local_prefill_interval"],
            receipt=path.name, summary=receipt["summary"])
    left, right = fast["from"], fast["to"]
    delta = comparison(left, right, case)
    report = dict(format="servefold/upgrade-v1", servefold_version=left["servefold_version"],
                  case_sha256=digest, case_name=case.get("name"),
                  targets=targets, clock=case["clock"], comparison=delta,
                  limits_ns=limits, impact=impact(case, left, right, limits))
    refs = {}
    for side in SIDES:
        targets[side]["verification"], refs[side] = reference(side, args, case, fast[side])
    if all(refs.values()):
        report["reference_comparison"] = comparison(refs["from"], refs["to"], case)
    status = {k: v["verification"]["status"] for k, v in targets.items()}
    failed = any(s not in ("not_requested", "verified") for s in status.values())
    report["verified"] = all(s == "verified" for s in status.values())
    report["exit_code"] = int(failed or delta["status"] not in ("equal", "different")
                              or (args["fail_on_regression"] and report["impact"]["new_misses"] > 0))
    save(folder / "report.json", report)
    (folder / "report.html").write_text(render(report), encoding="utf-8")
    return report


def main(argv=None):
    args = arguments(argv)
    try:
        report = execute(args)
    except (OSError, ValueError, ImportError, KeyError, RuntimeError) as exc:
        print(f"upgrade: {exc}", file=sys.stderr)
        return 2
    delta = report["comparison"]
    event = delta["first_request_change"] or delta["first"]
    print(json.dumps(dict(report=str(args["out"] / "report.html"), targets=[args[s] for s in SIDES],
                          status=delta["status"], first=delta["first"],
                          headline=describe_event(event) if event else delta["status"],
                          new_misses=report["impact"]["new_misses"], verified=report["verified"],
                          verification={k: v["verification"]["status"] for k, v in report["targets"].items()}),
                     ensure_ascii=False))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
