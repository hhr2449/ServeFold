"""Offline comparison of one independent Fast result with pinned native revisions."""
import gzip
import json

from .api import fingerprint
from .diff import compare
from .native.contract import MANIFESTS


def _read(root, name):
    path = root / name
    if path.suffix == ".gz":
        with gzip.open(path) as src:
            return json.load(src)
    return json.loads(path.read_bytes())


def _validate(receipt, digest, method, revision=None):
    if receipt["case_sha256"] != digest or receipt["requested_backend"] != method:
        raise ValueError(f"{method}: input fingerprint or requested backend differs")
    if receipt.get("receipt_format") != "sf29/v2" or not receipt["audit"]:
        raise ValueError(f"{method}: V30 full audit required")
    if revision is not None:
        if revision not in MANIFESTS or revision != receipt["native_runtime"]["commit"] or revision != receipt["version"]:
            raise ValueError(f"{method}: revision and loaded source do not agree")
        if receipt["backend"] != "pr:" + method and not receipt.get("fallback"):
            raise ValueError(f"{method}: unexpected execution path")
    elif receipt["backend"] != method:
        raise ValueError(f"{method}: unexpected execution path")


def _pair(reference, trial, case):
    result = compare(reference, trial, case=case, require_identity=True)
    folded = trial["counters"].get("covered_steps")
    return dict(status=result["status"], first=result["first"], missing=result["missing"],
                local_intervals=result["identity"]["local_prefill_interval"],
                fast_target=trial.get("fast_runtime", {}).get("target"),
                problems=result["problems"], coverage=result["coverage"],
                effective=trial["backend"], fallback=trial.get("fallback"),
                covered_steps=folded, steps=trial["counters"]["logical_steps"])


def audit(manifest):
    """Paths are relative to the manifest. Only one pair of receipts is needed in memory."""
    root = manifest.parent
    spec = json.loads(manifest.read_bytes())
    case = _read(root, spec["case"])
    digest = fingerprint(case)
    revisions = spec["revisions"]
    if not revisions:
        raise ValueError("no native revision specified")
    output = dict(case_sha256=digest, revisions={}, transfers={}, agreement=True,
                  per_revision_agreement=True, native_transfer_agreement=True)
    base = next(iter(revisions))
    for revision, files in revisions.items():
        native = _read(root, files["native"])
        _validate(native, digest, "native", revision)
        if revision != base:
            transfer = _pair(_read(root, revisions[base]["native"]), native, case)
            output["transfers"][base + ".." + revision] = transfer
            output["native_transfer_agreement"] &= transfer["status"] == "equal"
        comparisons = {}
        for method, name in files.items():
            if method == "native":
                continue
            if method not in ("page", "depth", "carry", "hybrid"):
                raise ValueError(f"unexpected native method {method}")
            trial = _read(root, name)
            _validate(trial, digest, method, revision)
            comparisons[method] = _pair(native, trial, case)
            del trial
        for method in ("fast", "release"):
            if method == "release" and method not in spec:
                continue
            trial = _read(root, spec[method])
            _validate(trial, digest, method)
            comparisons[method] = _pair(native, trial, case)
            del trial
        if revision in spec.get("targeted", {}):
            trial = _read(root, spec["targeted"][revision])
            _validate(trial, digest, "fast")
            if trial["fast_runtime"]["target"] != revision[:8]:
                raise ValueError("targeted Fast receipt names a different revision")
            comparisons["targeted"] = _pair(native, trial, case)
            del trial
        output["revisions"][revision] = comparisons
        output["agreement"] &= all(x["status"] == "equal" for x in comparisons.values())
        skip = {"release"}
        if "targeted" in comparisons:
            skip.add("fast")
        output["per_revision_agreement"] &= all(
            x["status"] == "equal" and x["local_intervals"][0] == x["local_intervals"][1]
            for name, x in comparisons.items() if name not in skip)
        del native
    output["agreement"] &= output["native_transfer_agreement"]
    return output
