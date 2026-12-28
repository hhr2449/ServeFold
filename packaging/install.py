"""Install an internal ServeFold bundle into a new isolated Python environment."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import zipfile


def inspect_install(env, manifest):
    root = env/"libexec"/"servefold"
    issues = []
    loader = shutil.which("ldd")
    inspected = 0
    for name, expected in manifest["files"].items():
        path = root/name
        if not path.is_file():
            issues.append(f"missing {name}")
        elif sha256(path.read_bytes()).hexdigest()!=expected:
            issues.append(f"changed {name}")
        elif name.startswith("bin/") and not name.endswith(".txt"):
            if not os.access(path,os.X_OK):
                issues.append(f"missing execute bit on {name}")
            if loader:
                check = subprocess.run([loader,path],capture_output=True,text=True,
                                       env=dict(os.environ,LC_ALL="C"))
                inspected += 1
                errors = [line.strip() for line in check.stdout.splitlines() if "not found" in line]
                if check.returncode or errors or check.stderr.strip():
                    issues.append(f"{name}: " + (check.stderr.strip() or ", ".join(errors) or "ldd failed"))
    if not (root/"bundle.json").is_file() or json.loads((root/"bundle.json").read_bytes())!=manifest:
        issues.append("installed manifest differs from the archive")
    python, cli = env/"bin/python", env/"bin/servefold"
    for entry in (python,cli):
        if not entry.is_file() or not os.access(entry,os.X_OK):
            issues.append(f"missing executable {entry}")
    if not issues:
        result = subprocess.run([python,"-I","-B","-c",
            "import servefold; print(servefold.__file__); print('ServeFold',servefold.__version__)"],
            capture_output=True,text=True)
        if result.returncode:
            issues.append(result.stderr.strip())
        elif result.stdout.splitlines()!=[str(root/"python/servefold.py"),manifest["version"]]:
            issues.append("wrong SDK location or version")
        check = subprocess.run([cli,"--version"],capture_output=True,text=True)
        if check.returncode or check.stdout.strip()!=manifest["version"]:
            issues.append(check.stderr.strip() or "wrong CLI version")
    return dict(issues=issues, checked_files=len(manifest["files"]),
                loader_checks=inspected if loader else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, nargs="?", help="new directory on Linux / WSL")
    parser.add_argument("--check", action="store_true", help="inspect the archive or verify an installed directory")
    opt = parser.parse_args()
    if sys.platform != "linux" or platform.machine() != "x86_64" or sys.version_info < (3, 10):
        parser.error("requires Linux x86_64 and Python >= 3.10 with venv")
    try:
        import sqlite3
        import venv
    except ImportError as exc:
        parser.error(f"{exc}. Install Python with venv and SQLite support")
    if sqlite3.sqlite_version_info < (3,15):
        parser.error("SQLite 3.15 or later is needed for ordered Explorer cursors")
    if not opt.check and opt.destination is None:
        parser.error("choose a new installation directory or use --check")
    with zipfile.ZipFile(sys.argv[0]) as bundle:
        manifest = json.loads(bundle.read("bundle.json"))
        if opt.check:
            for name, expected in manifest["files"].items():
                if sha256(bundle.read("payload/" + name)).hexdigest() != expected:
                    parser.error(f"invalid archive digest for {name}")
            report = dict(source=manifest["source"], version=manifest["version"],
                          target=manifest["target"], archive_files=len(manifest["files"]),
                          compiler=manifest["compiler"], build_libc=manifest["libc"],
                          host_libc=platform.libc_ver(), machine=platform.machine(),
                          python=platform.python_version(), sqlite=sqlite3.sqlite_version)
            if opt.destination is not None:
                report.update(inspect_install(opt.destination.resolve(), manifest))
            print(json.dumps(report, indent=2))
            if report.get("issues"):
                raise SystemExit(1)
            return
        env = opt.destination.absolute()
        if env.exists() or env.is_symlink():
            parser.error(f"{env} exists; choose a new directory")
        env.mkdir(parents=True)
        venv.EnvBuilder(symlinks=True, with_pip=False).create(env)
        root = env / "libexec" / "servefold"
        for name, expected in manifest["files"].items():
            dst = root / name
            data = bundle.read("payload/" + name)
            if sha256(data).hexdigest() != expected:
                parser.error(f"invalid digest for {name}")
            dst.parent.mkdir(exist_ok=True, parents=True)
            dst.write_bytes(data)
            if name.startswith("bin/") and not name.endswith(".txt"):
                dst.chmod(0o755)
        (root / "bundle.json").write_bytes(bundle.read("bundle.json"))
    python = env / "bin/python"
    site = subprocess.check_output(
        [python, "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True)
    (Path(site.strip()) / "servefold.pth").write_text(str(root / "python") + "\n")
    cli = env / "bin/servefold"
    cli.write_text('#!/bin/sh\nBIN=$(dirname -- "$(readlink -f -- "$0")")\n'
                   'exec "$BIN/python" -I "$BIN/../libexec/servefold/servefold" "$@"\n')
    cli.chmod(0o755)
    print(json.dumps({"source": manifest["source"], "version": manifest["version"], "command": str(cli),
                      "python": str(python), "examples": str(root / "examples"),
                      "native": str(root / "bin"), "include": str(root / "src")}))


if __name__ == "__main__":
    main()
