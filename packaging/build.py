"""Build the offline Linux x86_64 bundle from a clean exported source tree."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FLAGS = "-O3 -march=x86-64 -mtune=generic -Wall -Wextra"


def extensions(previous, compiler, *, reuse_only=False):
    """Build independent add-ons only when their inputs or toolchain changed."""
    targets = {"cluster22": ("modules/d22/cluster.cpp", ["-std=c++20"])}
    keys = {}
    for name, (source, args) in targets.items():
        exe = ROOT/"bin"/name
        command = ["g++", *FLAGS.split(), *args, source, "-ldl", "-o", "bin/"+name]
        folder = (ROOT/source).parent
        files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in sorted(folder.iterdir()) if p.is_file()}
        key = hashlib.sha256(json.dumps([files, command, compiler, platform.libc_ver()]).encode()).hexdigest()
        keys[name] = key
        if previous:
            with zipfile.ZipFile(previous[1]) as z:
                info = json.loads(z.read("bundle.json"))
                if info.get("extensions",{}).get(name) == key:
                    data = z.read("payload/bin/"+name)
                    if hashlib.sha256(data).hexdigest() != info["files"]["bin/"+name]:
                        raise ValueError(f"changed extension binary: {name}")
                    exe.write_bytes(data)
                    exe.chmod(0o755)
                    print("reuse", name, key)
                    continue
        if reuse_only:
            raise ValueError("changed native extension "+name)
        print("compile", command, key, flush=True)
        subprocess.run(command, cwd=ROOT, check=True)
    return keys


def add(z, name, data):
    entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    entry.compress_type = zipfile.ZIP_DEFLATED
    z.writestr(entry, data)


def native_input(name):
    return (name == "Makefile" or name.startswith(("src/","baselines/")) or
            name.startswith("examples/v21/") and name.endswith((".c",".cpp",".h",".hpp")))


def native_inputs(root):
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if native_input(p.relative_to(root).as_posix()) and p.is_file()}


def reuse_native(root, source, installer, binaries, compiler):
    """Reuse only matching executable targets from a trusted earlier local build."""
    with tarfile.open(source) as t:
        commit = t.pax_headers.get("comment")
        previous = {m.name:hashlib.sha256(t.extractfile(m).read()).hexdigest() for m in t
                    if m.isfile() and native_input(m.name)}
    with zipfile.ZipFile(installer) as z:
        info = json.loads(z.read("bundle.json"))
        if not commit or commit != info["source"]:
            raise ValueError("the earlier source archive and installer have different revisions")
        if previous != native_inputs(root):
            return {"reused":[], "reason":"native sources or Makefile changed"}
        if (info["flags"] != FLAGS or info["compiler"] != compiler or
                info["libc"] != list(platform.libc_ver())):
            return {"reused":[], "reason":"build environment changed"}
        (root/"bin").mkdir(exist_ok=True)
        reused = []
        for name in binaries:
            path = "bin/"+name
            if path not in info["files"]:
                continue
            for f in (path,path+".build.txt"):
                if f not in info["files"]:
                    continue
                data = z.read("payload/"+f)
                if hashlib.sha256(data).hexdigest() != info["files"][f]:
                    raise ValueError(f"changed earlier binary or build record: {f}")
                (root/f).write_bytes(data)
            (root/path).chmod(0o755)
            reused.append(name)
    return {"reused":reused, "source":commit}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--source", required=True, help="exported commit hash")
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--pages", action="store_true", help="also include head and 8/32/64 variants")
    p.add_argument("--reuse-only", action="store_true", help="fail instead of recompiling a changed native target")
    p.add_argument("--reuse", nargs=2, type=Path, metavar=("SOURCE_TAR","INSTALLER"),
                   help="trusted earlier git archive and installer built on this machine")
    a = p.parse_args()
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        p.error("build on Linux x86_64")
    if a.archive.exists():
        p.error("choose a new archive path")
    if any((ROOT/"bin").glob("servefold*")):
        p.error("use a clean source export without previous compiler output in bin/")
    files = ["servefold", "NOTICE", "README.md", "CHANGELOG.md", "profiles/rtx4090-qwen3-8b.bin",
             "src/policy20.h", "src/router20.h", "src/pd_evict20.h",
             "examples/api18/cluster.json", "examples/shared17/requests.csv",
             "examples/online20/study.json", "examples/extensions20/rotate.c",
             "examples/LICENSE-Apache-2.0.txt", "examples/ouro.json"]
    files.extend("experiments/device20/"+p for p in ("import20.py", "estimate20.py", "cases20.py",
                                                     "links_eval20.py"))
    files.extend("experiments/application22/"+p for p in (
        "study.py","credit.py","closed.py","prepare_agent.py","causal.py","frozen.py","FREEZE.md"))
    files.append("experiments/external/weka.py")
    files.extend("experiments/workflow22/"+p for p in ("workflow.py","inputs.py","README.md"))
    files.extend("experiments/online22/"+p for p in (
        "offer.py","policy.py","campaign.py","score.py","twins.py","pair_guard.py","boundary.py","FREEZE.md",
        "real.py","REAL.md"))
    missing = [name for name in files if not (ROOT/name).is_file()]
    if missing:
        p.error("export the integrated source, missing " + ", ".join(missing))
    binaries = ["servefold", "servefold-cluster", "servefold-tier", "servefold-pd", "servefold-policy"]
    binaries += ["servefold-pick", "servefold-v21", "assigned.dll", "residual.dll"]
    binaries += ["libsfgrid22.so","sarathi22"]
    files.extend(["C22.json", "C22.sum", "src/pd17.cpp"])
    files.extend(p.relative_to(ROOT).as_posix() for p in (ROOT/"src/v21").rglob("*")
                 if p.suffix in {".cpp", ".hpp", ".h", ".mk"})
    if a.pages:
        binaries += ["servefold-H"]
        binaries += [f"servefold{head}-p{n}" for head in ("", "-H") for n in (8, 32, 64)]
    target = "pages" if a.pages else "all"
    compiler = subprocess.check_output(["g++","--version"], text=True).splitlines()[0]
    reused = []
    if a.reuse:
        status = reuse_native(ROOT,*a.reuse,binaries,compiler)
        print(json.dumps(status), flush=True)
        reused = status["reused"]
    if a.reuse_only:
        if set(reused) != set(binaries):
            p.error("reuse-only requires --reuse with identical native sources, compiler and every native target")
        subprocess.run([sys.executable,"-I","-B","examples/v21/seal22.py"],cwd=ROOT,check=True)
        (ROOT/"servefold").chmod(0o755)
    else:
        subprocess.run(["make", "-j", str(a.jobs), "CXX=g++", "CXXFLAGS=" + FLAGS,
                        "PYTHON=python3", target, "bin/servefold-pick", "intervene22",
                        "bin/libsfgrid22.so", "bin/sarathi22"],
                       cwd=ROOT, check=True)
    if FLAGS not in (ROOT / "bin/servefold.build.txt").read_text():
        p.error("build from a fresh source export with generic CPU flags")
    modules = extensions(a.reuse, compiler, reuse_only=a.reuse_only)
    files.extend("bin/" + name for name in [*binaries, *modules])
    for name in binaries:
        if not (ROOT/"bin"/name).is_file():
            p.error(f"required program bin/{name} was not built")
    for pattern in ("python/*.py", "bin/servefold*.build.txt", "examples/**/*", "docs/*.md",
                    "python/explorer/*"):
        for path in ROOT.glob(pattern):
            relative = path.relative_to(ROOT)
            if not path.is_file() or "fees18" in relative.parts or relative.as_posix()=="examples/api18/pd.json":
                continue
            if path.is_symlink() or path.suffix not in {
                ".py", ".txt", ".ipynb", ".md", ".html", ".js", ".css",
                ".cpp", ".c", ".json", ".cfg", ".csv", ".kvt", ".flow",
                ".steps", ".windows", ".paths", ".memory", ".pd", ".routes"
            }:
                p.error(f"review unexpected bundle input {relative} or use a clean export")
            files.append(relative.as_posix())
    checksums = {}
    with zipfile.ZipFile(a.archive, "x") as z:
        add(z, "__main__.py", (ROOT / "packaging/install.py").read_bytes())
        for name in sorted(set(files)):
            data = (ROOT / name).read_bytes()
            add(z, "payload/" + name, data)
            checksums[name] = hashlib.sha256(data).hexdigest()
        version = subprocess.check_output([sys.executable, "-I", "-B", ROOT/"servefold", "--version"],
                                          text=True).strip()
        manifest = dict(source=a.source, version=version, flags=FLAGS, target=target, files=checksums,
                        compiler=compiler, extensions=modules,
                        libc=platform.libc_ver())
        add(z, "bundle.json", (json.dumps(manifest, indent=2) + "\n").encode())
    print(hashlib.sha256(a.archive.read_bytes()).hexdigest(), a.archive)


if __name__ == "__main__":
    main()
