"""Seal just the intervention SDK after native22. No path depends on the build host."""
import hashlib
import json
import os
from pathlib import Path

SDK = Path(__file__).resolve().parent
ROOT = SDK.parents[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def encode(record):
    return (json.dumps(record,sort_keys=True,ensure_ascii=False,indent=2)+"\n").encode()


def main():
    version = json.loads((SDK/"profile22.json").read_bytes())
    exe = "bin/servefold-v21"+(".exe" if os.name=="nt" else "")
    paths = [ROOT/"python/intervene22.py", SDK/"pool.c", SDK/"profile22.json", *SDK.glob("*.py")]
    paths += [p for p in (SDK/"studies").rglob("*") if p.is_file()]
    paths += [p for p in (ROOT/"src/v21").rglob("*") if p.suffix in (".cpp",".hpp",".h",".mk")]
    paths += [ROOT/f"src/{name}" for name in ("pd17.cpp","router20.h","pd_evict20.h")]
    inventory = {p.relative_to(ROOT).as_posix():digest(p) for p in paths}
    version.update(core="V22-intervene",additions=inventory.copy(),
                   artifacts={key:digest(ROOT/key) for key in (exe,"bin/assigned.dll","bin/residual.dll")})
    version["package_id"] = hashlib.sha256(encode(version)).hexdigest()
    release = ROOT/"C22.json"
    release.write_bytes(encode(version))
    inventory["C22.json"] = digest(release)
    (ROOT/"C22.sum").write_bytes("".join(f"{value} *{key}\n" for key,value in sorted(inventory.items())).encode())
    print(json.dumps(dict(package_id=version["package_id"],artifacts=version["artifacts"])))


if __name__=="__main__":
    main()
