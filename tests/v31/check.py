"""Drive the public commands from a checkout or an unpacked ServeFold tree."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scenarios import check_receipt, expect, run_suite

ROOT = Path(__file__).resolve().parents[2]
TARGETS = {
    "a772dcc2": "a772dcc2fc59a838d5ec3f3f56b9588aa0929d98",
    "e14cdc39": "e14cdc393bf9ad6c9862d67b729945a012132954",
    "0.31.0": "0.31.0+cpu",
    "0.30.0": "0.30.0+cpu",
}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="source tree or installed prefix")
    parser.add_argument("--out", type=Path, help="new directory for receipts and any local build")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--build", action="store_true", help="build Fast in the output directory")
    source.add_argument("--fast", type=Path, help="use an explicit fast29 (fast29-p64 must be adjacent for the suite)")
    parser.add_argument("--against", choices=TARGETS, help="require a matching native PR or release CPU runtime")
    return parser.parse_args()


def main():
    args = arguments()
    root = args.root.resolve()
    if args.out:
        out = args.out.resolve()
        out.mkdir(parents=True)
    else:
        out = Path(tempfile.mkdtemp(prefix="servefold-check-"))
    print(f"Receipts in {out}", flush=True)
    tree = root if (root / "servefold").is_file() else root / "libexec/servefold"
    launcher = root / "servefold" if tree == root else root / "bin/servefold"
    kit = tree / "modules/replay"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", SF29_THREADS="1")
    env.pop("SF29_FAST", None)
    env.pop("PYTHONPATH", None)
    if args.against not in ("a772dcc2", "e14cdc39"):
        env.pop("SF29_VLLM_SRC", None)
        env.pop("SF29_PYTHON", None)
    if args.build:
        subprocess.run(["bash", kit/"sf29/fast/build.sh", out/"bin"], env=env, check=True)
        env["SF29_FAST"] = str(out/"bin/fast29")
    elif args.fast:
        env["SF29_FAST"] = str(args.fast.resolve())

    target = args.against or "a772dcc2"
    demo = kit / "examples/demo.json"
    receipt = out / "demo.json"
    cmd = [launcher, "audit"]
    if args.against:
        backend = "release" if target.startswith("0.") else "native"
        if backend == "release":
            env["SF29_RELEASE_VERSION"] = TARGETS[target]
        cmd.extend(["compare", demo, "--backends", backend, "fast"])
    else:
        cmd.extend(["run", demo, "--backend", "fast", "--audit"])
    cmd.extend(["--fast-target", target, "--out", receipt])
    subprocess.run(cmd, env=env, cwd=out, check=True)
    result = json.loads(receipt.read_bytes())
    if args.against:
        reference = result["results"][backend]
        if reference["version"] != TARGETS[target] or reference.get("fallback"):
            raise ValueError(f"Expected {TARGETS[target]} without fallback, got {reference['version']}")
        expect("reference status", result["checks"]["fast"]["status"], "equal")
        result = result["results"]["fast"]
    check_receipt("demo", json.loads(demo.read_bytes()), result, target)
    print(f"Fast target {result['fast_runtime']['target']}, binary {result['binary_sha256']}")
    if args.against:
        print(f"Reference {TARGETS[target]} matched the Fast audit")
    else:
        run_suite(launcher, env, out)
        print("Fast regression checks passed. Native comparison not requested.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
    except (OSError, ValueError) as error:
        sys.exit(f"Validation failed: {error}")
