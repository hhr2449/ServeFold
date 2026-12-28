"""Build and query device-bound vLLM TP1 step costs. Standard library only."""
import argparse
import bisect
from collections import defaultdict
import hashlib
import json
from pathlib import Path
from statistics import median
import struct
import tarfile


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def read_capture(path):
    data = {}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            if not member.isfile() or not member.name.endswith(".json"):
                continue
            key = Path(member.name).stem
            if key in data:
                raise ValueError("duplicate capture: " + key)
            data[key] = json.load(archive.extractfile(member))
    return data


def shape(frame):
    tokens = dec = past = pairs = 0
    for _, k, old, outputs in frame["batch"]:
        if k < 1 or old < 0:
            raise ValueError("invalid grant")
        tokens += k
        if k == 1 and outputs > 0:
            dec += 1
            past += old
        else:
            pairs += k * (2 * old + k + 1) // 2
    return tokens, dec, past, pairs


def training(path):
    data = read_capture(path)
    if "done" not in data or data["done"].get("phase", "cal") != "cal":
        raise ValueError("need a completed calibration capture")
    meta = [row for k, row in data.items() if k == "meta" or k.startswith("meta-")]
    if not meta or not all(m["uuid_match"] and m["device_count"] == 1 for m in meta):
        raise ValueError("missing verified TP1 worker")
    identity = {k: meta[0][k] for k in ("cfg", "torch", "vllm")}
    cfg = identity["cfg"]
    if (cfg["tensor_parallel_size"] != 1 or cfg["async_scheduling"]
            or cfg["max_num_seqs"] > 64 or cfg["max_num_batched_tokens"] > 4096):
        raise ValueError("unsupported engine geometry")
    if any(any(m[k] != v for k, v in identity.items()) for m in meta):
        raise ValueError("workers do not share one engine configuration")
    samples = []
    for name, w in sorted(data.items()):
        if "frames" not in w or "warm" in name:
            continue
        if not (name.startswith(("prefill", "mixed", "batch")) or data["done"].get("phase") == "cal"):
            raise ValueError("unmarked calibration series")
        if "pins" in data.get(w["name"], {}) and data[w["name"]]["pins"]:
            continue  # interventions are for diagnosis, never fit
        last_end = latest_finish = 0
        finished = {int(i): r["response"][-1] for i, r in w["records"].items()}
        for f in w["frames"]:
            ns = f["end"] - f["start"]
            if ns <= 0 or last_end > f["start"]:
                raise ValueError("invalid worker clock")
            gap = f["start"] - last_end if latest_finish > last_end else 0
            latest_finish = max(latest_finish, *(finished[i] for i, *_ in f["batch"]))
            samples.append((*shape(f), ns, gap))
            last_end = f["end"]
    if not samples:
        raise ValueError("no calibration frames")
    return dict(identity, workers=sorted(m["alias"] for m in meta)), samples


def midpoint(values):
    return round(median(values))


def interpolate(points, x):
    keys = sorted(points)
    i = bisect.bisect_left(keys, x)
    if i == 0 or i == len(keys):
        return points[keys[0 if not i else -1]]
    a, b = keys[i-1:i+1]
    return round((points[a]*(b-x) + points[b]*(x-a))/(b-a))


def fit(samples, mode):
    """Return low-rank Profile terms for diagnostic simulation, not measurements."""
    pure, dec, mixed = defaultdict(list), defaultdict(list), defaultdict(list)
    for t, b, past, pairs, ns, gap in samples:
        if mode == "service":
            ns += gap
        if t == b:
            dec[b].append(ns)
        elif not b:
            pure[t].append(ns)
        else:
            mixed[t].append((b, ns))
    if not pure or not dec:
        raise ValueError("need prefill and decode calibration")
    pref = {k: midpoint(v) for k, v in pure.items()}
    dec = {k: midpoint(v) for k, v in dec.items()}
    last = max(dec)
    totals = {k: interpolate(dec, k) for k in range(1, last+1)}
    baseline = {b: min(interpolate(pref, b), totals[b]) for b in totals}
    delta = {b: totals[b] - baseline[b] for b in baseline}
    if mode in ("mixed", "service"):
        # Subtract each simultaneous decode term before fitting the shared token bucket.
        for t, group in mixed.items():
            residual = [ns - delta[min(b, last)] for b, ns in group]
            pref[t] = max(1, midpoint(residual + pure[t]))
    fixed = [interpolate(pref, x) for x in range(4097)]
    for b in totals:
        fixed[b] = min(fixed[b], totals[b])
        delta[b] = totals[b] - fixed[b]
    # Preserve the legacy binary padding above the largest measured decode width.
    return fixed, [0]+[delta[min(b, last)] for b in range(1, 65)]


def export(model, dest):
    with Path(dest).open("xb") as f:
        f.write(struct.pack("<4q", 0, 0, 0, 0))
        f.write(struct.pack("<4097q", *model["fixed_ns"]))
        for value in model["decode_ns"][1:]:
            f.write(struct.pack("<q", value)*4096)


def build(src, out, mode, device):
    identity, samples = training(src)
    fixed, delta = fit(samples, mode)
    observed = defaultdict(list)
    for t, b, old, pairs, ns, gap in samples:
        observed[t, b, old, pairs].append((ns, gap))
    rows = [dict(shape=list(k), n=len(v), step_ns=midpoint([s for s, _ in v]),
                 gap_ns=midpoint([g for _, g in v])) for k, v in sorted(observed.items())]
    model = dict(schema="ServeFold.device22/1", device=device, engine=identity,
                 archive_sha256=digest(src), mode=mode, unit="ns", frames=len(samples),
                 fixed_ns=fixed, decode_ns=delta, observed=rows,
                 profile_scope="interpolated diagnostic only, no native domain guard")
    out = Path(out)
    out.mkdir()
    export(model, out/"step.bin")
    model["profile_sha256"] = digest(out/"step.bin")
    (out/"model.json").write_text(json.dumps(model, separators=(",", ":")), encoding="utf-8")
    return dict(frames=len(samples), shapes=len(rows), model_sha256=digest(out/"model.json"),
                profile_sha256=model["profile_sha256"])


def quote(model, key, device):
    if model["schema"] != "ServeFold.device22/1" or model["unit"] != "ns":
        raise ValueError("unsupported device schema")
    if device != model["device"]:
        return dict(status="refused", reason="different_device", ns=None)
    row = next((x for x in model["observed"] if x["shape"] == list(key)), None)
    if row is None:
        return dict(status="refused", reason="unmeasured_shape", ns=None)
    return dict(status="observed", ns=row["step_ns"], gap_ns=row["gap_ns"], samples=row["n"],
                source=model["archive_sha256"])


def cli(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    make = sub.add_parser("build")
    make.add_argument("capture", type=Path)
    make.add_argument("out", type=Path)
    make.add_argument("--mode", choices=["simple","mixed","service"], default="service")
    get = sub.add_parser("quote")
    get.add_argument("model", type=Path)
    get.add_argument("shape", type=int, nargs=4)
    for p in (make, get):
        p.add_argument("--device", required=True)
    a = parser.parse_args(argv)
    if a.command == "build":
        result = build(a.capture, a.out, a.mode, a.device)
    else:
        result = quote(json.loads(a.model.read_text(encoding="utf-8")), a.shape, a.device)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(cli(sys.argv[1:]))
