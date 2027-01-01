"""Offline prerequisites only. No loading Torch, starting workers or contacting the network."""
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import sys

from . import __version__


def inspect_environment():
    root = Path(__file__).resolve().parent
    expected = {"vllm":"0.31.0+cpu","torch":"2.13.0+cpu","triton":"3.8.0+cpu"}
    packages = {}
    for name in expected:
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    location = find_spec("vllm")
    source = Path(location.origin).resolve().parents[1] if location and location.origin else None
    pins = json.loads((root / "native/pins.json").read_bytes())
    mismatch = []
    if source is not None:
        for name, digest in pins.items():
            file = source/name
            if not file.is_file() or sha256(file.read_bytes()).hexdigest() != digest:
                mismatch.append(name)
    extensions = bool(source and any((source/"vllm").glob("_C*.so")))
    from .fast import info
    return dict(servefold=__version__, python=sys.version, system=platform.system(),
                arch=platform.machine(), prerequisites_only=True,
                native=dict(source=str(source) if source else None,
                            expected=expected, found=packages, compiled_extension=extensions,
                            checked_files=len(pins) if source else 0, mismatches=mismatch,
                            pins_and_packages_match=bool(source and not mismatch and packages==expected)),
                release=dict(python=os.environ.get("SF29_RELEASE_PYTHON",sys.executable),
                             isolated=True, checked=False),
                fast=info(), fast_p64=info(64))
