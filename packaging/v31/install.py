"""Install or check the offline ServeFold bundle. No pip or network."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import subprocess
import sys
import tempfile
import venv
import zipfile

TREE = Path("libexec/servefold")
ENTRY = b"""#!/bin/sh
set -eu
bin=$(dirname -- "$(readlink -f -- "$0")")
root="$bin/../libexec/servefold"
if [ "${1-}" = audit ]; then
    shift
    if [ "$#" -eq 0 ]; then set -- --help; fi
    export SF29_PYTHON="${SF29_PYTHON:-$bin/python}"
    export SERVEFOLD_AUDIT_PROG="servefold audit"
    exec bash "$root/modules/replay/servefold" "$@"
fi
exec "$bin/python" -I -B "$root/servefold" "$@"
"""


class Runtime(venv.EnvBuilder):
    # Activation scripts embed the creation path. Use the two bin/ entry
    # points directly, and install a relative .pth for both Python APIs.
    def setup_scripts(self, context):
        pass


def verify_archive(z):
    manifest = json.loads(z.read("bundle.json"))
    files = manifest["files"]
    members = {"__main__.py", "bundle.json"} | {"payload/"+name for name in files}
    if len(z.infolist()) != len(members) or set(z.namelist()) != members:
        raise ValueError("missing, extra or duplicate archive member")
    if not set(manifest["native"]) <= set(manifest["executables"]) <= files.keys():
        raise ValueError("invalid executable inventory")
    for name, expected in files.items():
        path = PurePosixPath(name)
        if not path.parts or path.is_absolute() or ".." in path.parts or path.as_posix() != name:
            raise ValueError(f"invalid payload path: {name}")
        if sha256(z.read("payload/"+name)).hexdigest() != expected:
            raise ValueError(f"archive digest mismatch: {name}")
    if z.read("__main__.py") != z.read("payload/packaging/v31/install.py"):
        raise ValueError("installer and supplied source differ")
    return manifest


def site_paths(prefix):
    python = prefix / "bin/python"
    site = Path(subprocess.check_output(
        [python, "-I", "-B", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        text=True).strip())
    if not site.is_relative_to(prefix):
        raise ValueError("interpreter is not using the installation prefix")
    paths = [os.path.relpath(prefix / TREE / subdir, site) for subdir in ("python", "modules/replay")]
    return site / "servefold.pth", "\n".join(paths) + "\n"


def install(z, prefix, manifest):
    if prefix.exists() or prefix.is_symlink():
        raise ValueError(f"{prefix} exists, choose a new installation path")
    prefix.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=prefix.parent, prefix=".servefold-") as tmp:
        stage = Path(tmp) / "install"
        Runtime(symlinks=True, with_pip=False).create(stage)
        root = stage / TREE
        executables = set(manifest["executables"])
        for name in manifest["files"]:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(z.read("payload/"+name))
            path.chmod(0o755 if name in executables else 0o644)
        (root / "bundle.json").write_bytes(z.read("bundle.json"))
        pth, text = site_paths(stage)
        pth.write_text(text, encoding="utf-8")
        cli = stage / "bin/servefold"
        cli.write_bytes(ENTRY)
        cli.chmod(0o755)
        stage.rename(prefix)


def inspect(prefix, manifest):
    root = prefix / TREE
    issues = []
    executables = set(manifest["executables"])
    for name, digest in manifest["files"].items():
        path = root / name
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
            issues.append(f"missing or redirected file: {name}")
        elif sha256(path.read_bytes()).hexdigest() != digest:
            issues.append(f"changed file: {name}")
        elif name in executables and not os.access(path, os.X_OK):
            issues.append(f"not executable: {name}")
    installed = root / "bundle.json"
    if not installed.is_file() or json.loads(installed.read_bytes()) != manifest:
        issues.append("installed manifest differs from archive")
    cli = prefix / "bin/servefold"
    python = prefix / "bin/python"
    if not cli.is_file() or cli.read_bytes() != ENTRY or not os.access(cli, os.X_OK):
        issues.append("missing or changed launcher")
    if not python.is_file() or not os.access(python, os.X_OK):
        issues.append("missing Python interpreter")
    loader = shutil.which("ldd")
    checked = 0
    if loader and not issues:
        for name in manifest["native"]:
            probe = subprocess.run([loader, root / name], env=dict(os.environ, LC_ALL="C"),
                                   capture_output=True, text=True)
            checked += 1
            if probe.returncode or "not found" in probe.stdout + probe.stderr:
                issues.append(f"{name}: {(probe.stderr or probe.stdout).strip()}")
    if not issues:
        pth, expected = site_paths(prefix)
        if not pth.is_file() or pth.read_text(encoding="utf-8") != expected:
            issues.append("changed SDK search paths")
    if not issues:
        code = ("from importlib.util import find_spec\n"
                "for name in ('servefold', 'sf29'): print(find_spec(name).origin)")
        found = subprocess.check_output([python, "-I", "-B", "-c", code], text=True).splitlines()
        if found != [str(root / "python/servefold.py"), str(root / "modules/replay/sf29/__init__.py")]:
            issues.append("Python SDK paths do not resolve inside this installation")
        version = subprocess.check_output([cli, "--version"], text=True).strip()
        if manifest["version"] not in version.split():
            issues.append(f"CLI version differs from manifest: {version}")
    return dict(issues=issues, loader_checks=checked if loader else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix", type=Path, nargs="?", help="new installation directory")
    parser.add_argument("--check", action="store_true", help="verify archive and optionally installed files")
    args = parser.parse_args()
    if not args.prefix and not args.check:
        parser.error("supply a new prefix or use --check")
    try:
        with zipfile.ZipFile(sys.argv[0]) as bundle:
            manifest = verify_archive(bundle)
            result = dict(version=manifest["version"], revision=manifest["revision"],
                          source_sha256=manifest["source_sha256"], build=manifest["build"],
                          archive_files=len(manifest["files"]), native_files=len(manifest["native"]))
            if args.prefix:
                if sys.platform != "linux" or platform.machine() != "x86_64" or sys.version_info < (3, 12):
                    parser.error("use Linux x86-64 with Python 3.12 or later")
                import sqlite3
                if sqlite3.sqlite_version_info < (3, 15):
                    parser.error("SQLite 3.15 or later is required")
                prefix = args.prefix.absolute()
                if not args.check:
                    install(bundle, prefix, manifest)
                prefix = prefix.resolve()
                result.update(command=str(prefix / "bin/servefold"), python=str(prefix / "bin/python"),
                              root=str(prefix / TREE), examples=str(prefix / TREE / "examples"))
                if args.check:
                    result.update(inspect(prefix, manifest))
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    if result.get("issues"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
