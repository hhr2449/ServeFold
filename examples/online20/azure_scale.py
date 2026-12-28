"""Rebuild the ServeFold Azure Conversation scale inputs from the 2024 public CSV."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import struct
import time

EXPECTED = {
    1_000_000: "dde21ed3f98e4eac14c39f08a873b9ccc9f7cfa1f2a0413236d602c006268026",
    10_000_000: "4870ebf1bd5d6ccc0dade714295166ac219719c63006c88026e0865d63d2e829",
}


def records(source, count):
    # 128 independent groups, each containing two complete 16-token pages.
    yield struct.pack("<4siii128ii", b"KVT1", 1, 256, 128, *([2]*128), count)
    with source.open("rb") as f:
        if f.readline().strip() != b"TIMESTAMP,ContextTokens,GeneratedTokens":
            raise ValueError("expected AzureLLMInferenceTrace_conv_1week.csv from 2024")
        for i in range(count):
            line = f.readline()
            if not line:
                raise ValueError(f"expected {count} rows, got {i}")
            stamp, prompt, output = line.split(b",")
            arrival = datetime.fromisoformat(stamp.decode("ascii"))
            if i == 0:
                start = arrival
            delta = arrival - start
            ns = ((delta.days*86400 + delta.seconds)*1_000_000 + delta.microseconds)*1000
            p, d = int(prompt), int(output)
            if p >= 32:
                yield struct.pack("<qiiiiii", ns, p, d, -1, 0, 1, (i//4) % 128)
            else:
                yield struct.pack("<qiiiii", ns, p, d, -1, 0, 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path, help="new .kvt file")
    parser.add_argument("--count", type=int, choices=EXPECTED, required=True)
    args = parser.parse_args()
    start = time.monotonic()
    h = hashlib.sha256()
    with args.target.open("xb") as f:
        for data in records(args.source, args.count):
            f.write(data)
            h.update(data)
    if h.hexdigest() != EXPECTED[args.count]:
        parser.error(f"{args.target}: unexpected input checksum {h.hexdigest()}, do not use this file")
    print(json.dumps(dict(requests=args.count, sha256=h.hexdigest(), bytes=args.target.stat().st_size,
                          prepare_s=time.monotonic()-start, artificial_prefix=True)))


if __name__ == "__main__":
    main()
