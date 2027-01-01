"""Run a completion-driven workflow with shared transfer and decoding resources."""
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path

import live24 as engine
from version20 import VERSION

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


@lru_cache(maxsize=8)
def _member(path, signature):
    if path.name == "bundle.json":
        return json.loads(path.read_bytes())["source"]
    return digest(path)


def _installed(path):
    # Only build members are reused across calls. Never cache request or result data.
    s = path.stat()
    return _member(path,(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns))


def _target(out, implementation):
    if out.exists() or out.is_symlink():
        raise FileExistsError(f"{out} exists. Choose a new --out directory.")
    return native(implementation)


def native(implementation):
    if implementation not in ("plain","fast"):
        raise ValueError("implementation must be plain or fast")
    binary = engine.BINARY if implementation == "plain" else engine.BINARY.with_name("live24-fast"+engine.BINARY.suffix)
    if not binary.is_file():
        raise RuntimeError(f"bin/{binary.name} is missing. Run make bin/{binary.name} in the source root or reinstall.")
    return binary


def _identity(binary, implementation):
    bundle = ROOT / "bundle.json"
    return dict(schema="ServeFold.receipt24/1", version=VERSION,
                source=_installed(bundle) if bundle.is_file() else None,
                implementation=implementation, native=_installed(binary),
                frontend=_installed(Path(engine.__file__)))


def _tables(out, known):
    files = {}
    for parent, dirs, names in os.walk(out):
        folder = Path(parent)
        for name in names:
            if name.endswith((".csv",".json")):
                path = folder / name
                key = path.relative_to(out).as_posix()
                files[key] = known[key] if key in known else digest(path)
    return dict(sorted(files.items()))


def _write(folder, identity, files):
    payload = (json.dumps(dict(identity,files=files),indent=2,ensure_ascii=False)+"\n").encode()
    with (folder/"receipt24.json").open("xb") as f:
        f.write(payload)
    return sha256(payload).hexdigest()


def run(config, out, *, implementation="plain"):
    """Run a live24 file or JSON dictionary and bind its delivered result tables."""
    out = Path(out)
    binary = _target(out, implementation)
    summary = engine.run(config, out, binary=binary)
    known = {"config.json":summary["config_sha256"]}
    for name, arm in summary.get("arms",{}).items():
        known[name+"/config.json"] = arm["config_sha256"]
    _write(out, _identity(binary, implementation), _tables(out,known))
    return summary


def batch(config, out, *, implementation="plain"):
    """Run one batch24 plan and seal successful arms plus the entire batch."""
    import batch24
    out = Path(out)
    binary = _target(out, implementation)
    summary = batch24.run_batch(config,out,binary=binary)
    identity = _identity(binary, implementation)
    complete = {name:r["summary"] for name,r in summary["arms"].items() if r["status"]=="complete"}
    known = {"config.json":summary["config_sha256"]}
    known.update({f"arms/{name}/config.json":arm["config_sha256"] for name,arm in complete.items()})
    files = _tables(out,known)
    groups = {name:{} for name in complete}
    for key, value in files.items():
        if key.startswith("arms/"):
            _, name, local = key.split("/",2)
            if name in groups:
                groups[name][local]=value
    for name, tables in groups.items():
        files[f"arms/{name}/receipt24.json"] = _write(out/"arms"/name,identity,tables)
    status = {k:v["status"] for k,v in summary["arms"].items()}
    _write(out,dict(identity, batch_frontend=_installed(Path(batch24.__file__)),
                    status=summary["status"], arms=status),dict(sorted(files.items())))
    return summary
