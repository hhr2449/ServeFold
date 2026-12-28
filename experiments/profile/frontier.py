"""Build the ServeFold integer profile from Frontier's H200 Llama2-7B CSVs."""
import argparse
from bisect import bisect_right
import csv
import hashlib
import json
from math import fsum
from pathlib import Path
from statistics import median
import struct

REVISION = "6bf5e3412b0af26a3df3b78947fc60a70b3db8b2"
# SHA-256 after CRLF to LF conversion, so either checkout convention works.
SOURCE = {
    "attention.csv": "699ff177305ec283490cc0e71b98d876485e6dc657523ff037b1d6b2b2f4b70c",
    "linear_op.csv": "ef0bebdd7e5d0c229c0498c2e0b0ede1022d5c5f15538864a0dc66bb45dde01a",
}
LAYERS = 32


def operator_ns(row, name):
    return float(row[f"time_stats.{name}.median"]) * (1_000_000 * LAYERS)


def tables(directory):
    """Read pure shapes only. The profile is specific to this public example."""
    for name, digest in SOURCE.items():
        contents = (directory / name).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(contents).hexdigest() != digest:
            raise ValueError(f"expected {name} from Frontier {REVISION}")
    linear = {}
    with (directory / "linear_op.csv").open(newline="", encoding="utf-8") as f:
        rows = csv.DictReader(f)
        names = [k.split(".")[1] for k in rows.fieldnames if k.endswith(".median") and ".emb." not in k]
        for row in rows:
            cost = sum(operator_ns(row, name) for name in names)
            linear[int(row["num_tokens"])] = cost + operator_ns(row, "emb") / LAYERS
    prefill, save = {}, {}
    decode = [{} for _ in range(64)]
    with (directory / "attention.csv").open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["mode"] != "even":
                continue
            if row["is_prefill"] == "True":
                n = int(row["total_tokens"])
                prefill[n] = operator_ns(row, "attn_prefill")
                save[n] = operator_ns(row, "attn_kv_cache_save")
            else:
                b, c = int(row["batch_size"]), int(row["kv_cache_size"])
                decode[b - 1][c] = operator_ns(row, "attn_decode")
    return linear, prefill, save, decode


def interpolate(points):
    xs = sorted(points)

    def lookup(x):
        if x <= xs[0]:
            return points[xs[0]]
        if x >= xs[-1]:
            return points[xs[-1]]
        j = bisect_right(xs, x)
        a, b = xs[j - 1], xs[j]
        return points[a] + (points[b] - points[a]) / (b - a) * (x - a)
    return lookup


def prefill_coefficients(points):
    """Regress on n and causal pairs. The solution is interior on this table."""
    ns = list(points)
    pairs = [n * (n + 1) // 2 for n in ns]
    values = list(points.values())
    means = [fsum(v) / len(v) for v in (ns, pairs, values)]
    x, y, z = ([p - m for p in col] for col, m in zip((ns, pairs, values), means))

    def dot(a, b):
        return fsum(i * j for i, j in zip(a, b))

    xx, yy, xy, xz, yz = dot(x, x), dot(y, y), dot(x, y), dot(x, z), dot(y, z)
    det = xx * yy - xy * xy
    token = (yy * xz - xy * yz) / det
    pair = (xx * yz - xy * xz) / det
    start = means[2] - token * means[0] - pair * means[1]
    if min(start, token, pair) < 0:
        raise ValueError("prefill fit outside the nonnegative domain")
    return round(start), round(token), round(1024 * pair)


def build(directory):
    linear, prefill, save, decode = tables(directory)
    lin, kv = interpolate(linear), interpolate(save)
    fixed = [round(lin(n) + kv(n)) for n in range(4097)]
    grid = [list(map(interpolate(points), range(4096))) for points in decode]
    slope = median((row[4095] - row[2048]) / 2047 / b for b, row in enumerate(grid, 1))
    coefficients = (*prefill_coefficients(prefill), round(slope))
    payload = struct.pack("<4q4097q", *coefficients, *fixed)
    payload += b"".join(struct.pack("<4096q", *map(round, row)) for row in grid)
    return coefficients, payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Frontier llama2_7b_dense_example directory")
    parser.add_argument("output", type=Path, help="binary file for --profile")
    args = parser.parse_args()
    coef, blob = build(args.source)
    args.output.write_bytes(blob)
    print(json.dumps({"revision": REVISION, "coefficients": coef, "bytes": len(blob),
                      "sha256": hashlib.sha256(blob).hexdigest()}))


if __name__ == "__main__":
    main()
