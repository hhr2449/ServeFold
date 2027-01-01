"""Build the ServeFold source release and offline Linux x86-64 installer."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.7.0"
FLAGS = "-O3 -march=x86-64 -mtune=generic -Wall -Wextra"
FAST = "modules/replay/sf29/fast/"
PAGES = ["bin/servefold" + policy + page for policy in ("", "-H")
         for page in ("", "-p8", "-p32", "-p64")]
NATIVE = PAGES + ["bin/" + name for name in (
    "servefold-cluster", "servefold-tier", "servefold-pd", "servefold-policy", "servefold-pick",
    "servefold-v21", "assigned.dll", "residual.dll", "libsfgrid22.so", "sarathi22", "cluster22",
    "j1_23", "j2_23", "explain23", "transfer_grid23", "align23", "select23", "live24", "live24-fast"
)] + [FAST + "fast29", FAST + "fast29-p64"]
RECORDS = [p + ".build.txt" for p in PAGES]
SEALS = ["C22.json", "C22.sum"]
INDEX = "SOURCE31.json"
ENV = dict(os.environ, LC_ALL="C", PYTHONDONTWRITEBYTECODE="1", CXX="g++")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()


def check(ok, message):
    if not ok:
        raise SystemExit(message)


def command(*cmd):
    return subprocess.check_output(cmd, cwd=ROOT, env=ENV, text=True).strip()


def inventory(root, paths):
    result = {}
    for name in sorted(paths):
        path = root / name
        check(path.is_file() and not path.is_symlink(), f"missing or non-regular file: {name}")
        result[name] = digest(path.read_bytes())
    return result


def exported_files():
    # A plain Git export has no index. Never sweep a user's entire checkout.
    for root in ROOT.iterdir():
        if root.name in {".git", "bin", "out", "__pycache__", INDEX, *SEALS}:
            continue
        check(not root.is_symlink(), f"unexpected link: {root.name}")
        if root.is_dir():
            check(root.name in {".github", "baselines", "docs", "examples", "experiments",
                                "modules", "packaging", "profiles", "python", "src", "tests"},
                  f"unexpected directory in source export: {root.name}")
        else:
            check(root.name in {"servefold", "Makefile", "NOTICE", "LICENSE", ".gitignore",
                                ".gitattributes", "CITATION.cff", ".editorconfig"} or root.suffix == ".md",
                  f"unexpected file in source export: {root.name}")
        for p in (root.rglob("*") if root.is_dir() else [root]):
            name = p.relative_to(ROOT).as_posix()
            if "__pycache__" in p.relative_to(ROOT).parts or name in NATIVE:
                continue
            check(not p.is_symlink(), f"unexpected link: {name}")
            if p.is_file():
                yield name


def sources(revision):
    if (ROOT / INDEX).exists():
        saved = json.loads((ROOT / INDEX).read_bytes())
        check(not revision or revision == saved["revision"], "source revision differs from archive")
        revision = saved["revision"]
        files = inventory(ROOT, exported_files())
        check(files == saved["files"], "source archive differs from SOURCE31.json")
    elif (ROOT / ".git").exists():
        check(not command("git", "status", "--porcelain", "--untracked-files=no"),
              "tracked edits present, build a clean Git snapshot")
        head = command("git", "rev-parse", "HEAD")
        check(not revision or revision == head, "revision differs from HEAD")
        revision = head
        files = inventory(ROOT, command("git", "ls-files", "-z").rstrip("\0").split("\0"))
    else:
        check(revision, "plain Git exports need --revision FULL_GIT_ID")
        files = inventory(ROOT, exported_files())
    check(re.fullmatch(r"[a-f0-9]{40}", revision), "expected 40 lowercase hex Git ID")
    for name in files:
        path = Path(name)
        check(not set(path.parts).intersection({".git", "venv", ".venv", "env", ".env",
                  "__pycache__", ".cache", "out", "dist", "tmp", "node_modules", "wheelhouse"})
              and not path.name.startswith(".env.") and path.suffix not in {".pyc", ".whl", ".pyz", ".log"}
              and path.name not in {"pyvenv.cfg", "receipt24.json"} and name not in NATIVE,
              f"unexpected local artifact in sources: {name}")
    for path in ("servefold", "LICENSE", "NOTICE", "Makefile", "python/servefold.py", "src/live24.cpp",
                 "python/portal31.py", "python/entry24.py", "python/version20.py",
                 "modules/replay/servefold", "modules/replay/examples/demo.json", FAST+"build.sh",
                 "modules/replay/sf29/bridge.py", "modules/replay/sf29/upgrade.py",
                 "modules/replay/sf29/history/fixed.py", "examples/live24/parents.json",
                 "packaging/v31/install.py", "docs/install31.md"):
        check(path in files, f"incomplete release sources: {path}")
    return dict(version=VERSION, revision=revision, source_sha256=digest(encode(files)), files=files)


def mode(name):
    return 0o755 if name in NATIVE or name in ("servefold", "modules/replay/servefold") or name.endswith(".sh") else 0o644


def copy_source(root, source):
    for name, expected in source["files"].items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = (ROOT / name).read_bytes()
        check(digest(data) == expected, f"source changed during export: {name}")
        path.write_bytes(data)
        path.chmod(mode(name))
    (root / INDEX).write_bytes(encode(source))


def archive_source(root, out, source):
    with out.open("xb") as dest, gzip.GzipFile(filename="", mode="wb", fileobj=dest, mtime=0) as gz:
        with tarfile.open(mode="w", fileobj=gz) as tar:
            for name in sorted([*source["files"], INDEX]):
                data = (root / name).read_bytes()
                info = tarfile.TarInfo(f"servefold-{VERSION}/{name}")
                info.mode = mode(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))


def native_inputs(root):
    paths = ["Makefile", FAST + "build.sh"]
    for base in ("src", "baselines", "modules/d22", "examples/v21", FAST + "src"):
        for path in (root / base).rglob("*"):
            if path.suffix in {".cpp", ".c", ".h", ".hpp", ".inc", ".mk"}:
                paths.append(path.relative_to(root).as_posix())
    return inventory(root, paths)


def build_native(root, jobs, reuse):
    inputs = native_inputs(root)
    if reuse:
        check(inputs == native_inputs(reuse), "cannot reuse: native sources or build rules differ")
        # Only reuse an explicitly supplied, trusted local build. Reseal the SDK
        # with the current Python and study files, including non-native edits.
        inventory(reuse, NATIVE + RECORDS)
        (root / "bin").mkdir()
        for name in NATIVE + RECORDS:
            shutil.copyfile(reuse / name, root / name)
            (root / name).chmod(mode(name))
        subprocess.run([sys.executable, "-I", "-B", "examples/v21/seal22.py"],
                       cwd=root, env=ENV, check=True)
    else:
        subprocess.run(["make", f"-j{jobs}", "CXX=g++", "CXXFLAGS="+FLAGS, "PYTHON=python3",
                        "research24"], cwd=root, env=ENV, check=True)
        subprocess.run(["bash", FAST+"build.sh"], cwd=root, env=ENV, check=True)
    compiler = command("g++", "--version").splitlines()[0]
    for name in RECORDS:
        lines = (root / name).read_text().splitlines()
        check(lines[0] == compiler and FLAGS in lines[1] and "-march=native" not in lines[1],
              f"compiler or target mismatch in {name}")
        for line in lines[2:]:
            sha, path = line.split("  ", 1)
            check(digest((root / path).read_bytes()) == sha, f"{name} stale input {path}")
    fast_id = digest("".join(f"{inputs[p.relative_to(root).as_posix()]}  {p.name}\n"
                             for pattern in ("*.cpp", "*.hpp")
                             for p in sorted((root / FAST / "src").glob(pattern))).encode())
    for name in NATIVE:
        data = (root / name).read_bytes()
        check(data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\x3e\x00",
              f"expected a Linux x86-64 ELF: {name}")
        if name.startswith(FAST):
            check(fast_id.encode() in data, f"Fast source digest mismatch: {name}")
    return dict(compiler=compiler, flags=FLAGS, libc=platform.libc_ver(),
                native_input_sha256=digest(encode(inputs)), fast_source_sha256=fast_id)


def installer(root, out, source, toolchain):
    files = inventory(root, [*source["files"], INDEX, *NATIVE, *RECORDS, *SEALS])
    check(all(files[p] == sha for p, sha in source["files"].items()), "build modified sources")
    # entry24 receipts use the content identity; retain the Git revision separately.
    manifest = dict(version=VERSION, revision=source["revision"], source=source["source_sha256"],
                    source_sha256=source["source_sha256"],
                    platform="linux-x86_64", native=NATIVE, build=toolchain, files=files,
                    executables=[p for p in files if mode(p) == 0o755])
    with zipfile.ZipFile(out / "ServeFold.pyz", "x") as z:
        def add(name, data):
            item = zipfile.ZipInfo(name)
            item.create_system = 3
            z.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)
        add("__main__.py", (root / "packaging/v31/install.py").read_bytes())
        add("bundle.json", encode(manifest))
        for name in files:
            add("payload/"+name, (root / name).read_bytes())
    (out / "BUNDLE.json").write_bytes(encode(manifest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory outside the source tree")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--revision", "--source", help="Git commit for a clean git archive export")
    parser.add_argument("--reuse", type=Path, help="trusted matching prebuilt Linux source tree")
    parser.add_argument("--source-only", action="store_true")
    opt = parser.parse_args()
    out = opt.output.resolve()
    check(opt.jobs > 0, "--jobs must be positive")
    check(not opt.output.is_symlink() and not out.exists() and not out.is_relative_to(ROOT),
          "choose a new output outside the source tree")
    check(sys.version_info >= (3, 12), "Python 3.12 or newer required")
    if not opt.source_only:
        check(sys.platform == "linux" and platform.machine() == "x86_64", "build on Linux x86-64")
    source = sources(opt.revision)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".servefold-") as tmp:
        work = Path(tmp)
        stage = work / "source"
        dest = work / "artifacts"
        dest.mkdir()
        copy_source(stage, source)
        archive_source(stage, dest / "source.tar.gz", source)
        if not opt.source_only:
            installer(stage, dest, source, build_native(stage, opt.jobs, opt.reuse))
        checks = "".join(f"{digest(p.read_bytes())}  {p.name}\n" for p in sorted(dest.iterdir()))
        (dest / "SHA256SUMS").write_text(checks)
        dest.rename(out)
    print(json.dumps(dict(output=str(out), revision=source["revision"],
                          source_sha256=source["source_sha256"], source_only=opt.source_only)))


if __name__ == "__main__":
    main()
