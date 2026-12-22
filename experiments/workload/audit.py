"""Compare the development window to the scale prefix and audit Azure counts."""
import argparse
import hashlib
import json
from pathlib import Path
import struct


def read(path):
    with path.open("rb") as f:
        magic, apc, pages, n = struct.unpack("<4siii", f.read(16))
        widths = struct.unpack(f"<{n}i", f.read(4*n))
        count, = struct.unpack("<i", f.read(4))
        if magic != b"KVT1" or pages != sum(widths):
            raise ValueError(path)
        for _ in range(count):
            stamp, p, d, tree, edges, runs = struct.unpack("<qiiiii", f.read(28))
            if tree != -1 or edges:
                raise ValueError("expected external arrivals")
            keys = struct.unpack(f"<{runs}i", f.read(4*runs))
            yield apc, stamp, p, d, [(k, widths[k]) for k in keys]
        if f.read(1):
            raise ValueError(path)


def canonical(path):
    # Number edges in order of first occurrence across all request paths.
    h = hashlib.sha256()
    mapping = {}
    for apc, stamp, p, d, runs in read(path):
        h.update(struct.pack("<iqiii", apc, stamp, p, d, len(runs)))
        for key, width in runs:
            h.update(struct.pack("<ii", mapping.setdefault(key, len(mapping)), width))
    return h.hexdigest(), list(mapping)


def main(inputs):
    scale, a = canonical(inputs / "scale/qwen_10000.kvt")
    dev, b = canonical(inputs / "development/qwen_10000.kvt")
    if scale != dev:
        raise ValueError("development input identity differs")
    sum_prefix = total = arrivals = longest = 0
    for n, (apc, ts, p, _, runs) in enumerate(read(inputs / "scale/azure_1000000.kvt"), 1):
        if apc or runs:
            raise ValueError("Azure APC")
        sum_prefix += total
        total += p
        arrivals += ts
        longest = max(p, longest)
    minimum = 40000 * (sum_prefix - 63*n*longest) - arrivals
    print(json.dumps(dict(scale_canonical_sha256=scale, dev_canonical_sha256=dev, edges=len(a),
                          changed_ids=sum(x != y for x, y in zip(a, b, strict=True)),
                          azure=dict(n=n, prompt=total, max_prompt=longest, sum_prefix=sum_prefix,
                                     sum_arrival_ns=arrivals, sum_ttft_lower_bound_ns=minimum)), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    main(**vars(parser.parse_args()))
