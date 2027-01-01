"""Offline prerequisites only. No loading Torch, starting workers or contacting the network."""

from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
import os
from pathlib import Path
import platform
import sys

from . import __version__


def inspect_environment():
    expected = {"vllm":"0.31.0+cpu","torch":"2.13.0+cpu","triton":"3.8.0+cpu"}
    packages = {}
    for name in expected:
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    location = find_spec("vllm")
    source = Path(location.origin).resolve().parents[1] if location and location.origin else None
    from .native.contract import identify_source, MANIFESTS
    revision, pins, mismatch = None, {}, []
    if source is not None:
        try:
            revision, pins = identify_source(source)
        except NotImplementedError as exc:
            mismatch.append(str(exc))
    extensions = bool(source and any((source/"vllm").glob("_C*.so")))
    from .fast import info
    return dict(servefold=__version__, python=sys.version, system=platform.system(),
                arch=platform.machine(), prerequisites_only=True,
                native=dict(source=str(source) if source else None,
                            expected=expected, found=packages, compiled_extension=extensions,
                            revision=revision, supported=list(MANIFESTS),
                            checked_files=len(pins), mismatches=mismatch,
                            pins_and_packages_match=bool(source and not mismatch and packages==expected)),
                release=dict(python=os.environ.get("SF29_RELEASE_PYTHON",sys.executable),
                             target=os.environ.get("SF29_RELEASE_VERSION","0.31.0+cpu"),
                             isolated=True, checked=False),
                fast=info(), fast_p64=info(64))
