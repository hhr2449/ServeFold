"""Wang et al. (ATC'25), Figures 4 and 22, on public Qwen B complete prompt blocks.

An uncompressed trie counts prior prefix occurrences directly in the JSONL.
Each miss gets a fresh node. Repeated uses extend a block's lifetime to the
latest reader. The paper and this subset have different windows and units.
"""
import argparse
from array import array
import csv
import hashlib
from itertools import accumulate
import json
from pathlib import Path
import resource
import time


def ideal(source, out):
    start = time.perf_counter()
    out.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256()
    tree = {}
    # Node zero is the empty prefix. Keep the last request index of every
    # prefix. On a repeat at i the extra live interval is [last[node], i).
    last = array("i", [-1])
    delta = array("i")
    full = repeated = eligible = token_count = output_count = bound = 0
    ties = simultaneous = partial = all_labels = 0
    times = []
    records = []
    with source.open("rb") as f:
        for i, raw in enumerate(f):
            sha.update(raw)
            r = json.loads(raw)
            p, d, ids = r["input_length"], r["output_length"], r["hash_ids"]
            ts = round(r["timestamp"] * 1e9)
            if i and ts < times[-1]:
                raise ValueError(f"not in arrival order at {i}")
            if len(ids) != (p + 15) // 16:
                raise ValueError(f"unexpected block count at {i}")
            ties += bool(i and ts == times[-1])
            times.append(ts)
            delta.append(0)
            node = hits = 0
            for block in ids[:p // 16]:
                # Exact pair of integer node number and published block ID.
                key = (node << 32) | block
                node = tree.setdefault(key, len(last))
                if node == len(last):
                    last.append(i)
                else:
                    hits += 1
                    simultaneous += ts == times[last[node]]
                    delta[last[node]] += 1
                    delta[i] -= 1
                    last[node] = i
            # First-token generation needs the last input position.
            usable = min(hits, (p - 1) // 16)
            eligible += usable
            repeated += hits
            full += p // 16
            all_labels += len(ids)
            partial += p % 16 != 0
            token_count += p
            output_count += d
            bound += (p + d - 1 + 15) // 16
            records.append((i, ts, p // 16, hits, usable))
    if sha.hexdigest() != "68e3f98e2d601d60d0abf4b89bc8a3654372abab7b1cde6373a13d0054379d59":
        raise ValueError(source)
    live = list(accumulate(delta))
    if live[-1] or min(live) < 0 or full - len(tree) != repeated:
        raise ValueError("prefix accounting mismatch")
    peak = live.index(max(live))
    with (out / "prefix.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "ts_ns", "full", "repeat", "eligible", "live_after"])
        for record, pages in zip(records, live):
            w.writerow((*record, pages))
    result = dict(
        source_sha256=sha.hexdigest(), n=len(records), span_ns=times[-1] - times[0],
        prompt_tokens=token_count, output_tokens=output_count,
        labels=all_labels, partial_tails=partial, full_prompt_blocks=full, distinct=len(tree),
        repeat=repeated, repeat_fraction=repeated/full, eligible=eligible,
        last_position_loss=repeated-eligible, tied_rows=ties, repeated_at_same_ns=simultaneous,
        peak_live_pages=live[peak], first_peak_index=peak, first_peak_ns=times[peak],
        conservative_pool_pages=bound, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        wall_s=time.perf_counter()-start, peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    (out / "ideal.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    ideal(**vars(parser.parse_args()))
