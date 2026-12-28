"""C28 stable CSV input, offline lookup and logical intervention binding.

This module never runs inside a policy. Put it beside workload.py and study.py.
"""
import argparse
import csv
import json
from itertools import groupby
from pathlib import Path


def canonical_rows(records, path, start, count):
    """Read one row either side to reject cuts through a simultaneous arrival."""
    if path.suffix.lower() == ".kvt":
        raise ValueError("stable input needs CSV with persistent source IDs")
    left = int(start > 0)
    size = None if count is None else left + count + 1
    block = list(records(path, start-left, size))
    end = len(block) if count is None else left + count
    if len(block) < end or end <= left:
        raise ValueError("incomplete stable input interval")

    def time(item):
        return int(item[1]["arrival_ns"])

    if any(time(a) > time(b) for a, b in zip(block, block[1:])):
        raise ValueError("stable input requires nondecreasing arrival_ns")
    if ((left and time(block[0]) == time(block[1])) or
            (end < len(block) and time(block[end-1]) == time(block[end]))):
        raise ValueError("slice splits a simultaneous arrival group")
    result = []
    for _, group in groupby(block[left:end], time):
        result.extend(sorted(group, key=lambda item: item[1]["id"].encode("utf-8")))
    return result


def layout(jobs, flow, data):
    """Call before adding imported roots. Adjust chained follow parents in-place."""
    seeds = len(jobs)-1
    roots = seeds + len(data)
    turns = []
    next_ordinal = {}
    for index, line in enumerate(flow):
        words = line.split()
        if words[:1] != ["follow"]:
            continue
        parent = int(words[1])
        if not 0 <= parent < seeds + len(turns):
            raise ValueError("seed follow parent must already be declared")
        # Seed layout before import is exactly the public key space.
        ordinal = next_ordinal.get(parent, 0)
        next_ordinal[parent] = ordinal + 1
        turns.append((roots+len(turns), seeds+len(turns), "follow", "", "", parent, ordinal))
        if parent >= seeds:
            words[1] = str(parent+len(data))
            flow[index] = " ".join(words)

    rows = []
    for logical, line in enumerate(jobs[1:]):
        actual, parent = map(int, line.split()[:2])
        if actual != logical:
            raise ValueError("seed jobs must be in logical ID order")
        rows.append((logical, logical, "seed", "", "", "" if parent < 0 else parent, ""))
    for offset, (source_row, row, _) in enumerate(data):
        rows.append((seeds+offset, seeds+len(turns)+offset, "external",
                     row["id"], source_row, "", ""))
    flow.append(f"stable-input {seeds}")
    return rows + turns


def save_identity(out, mapping, provenance, meta):
    with (out/"identity.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow("id key kind source_id source_row parent_key ordinal".split())
        writer.writerows(mapping)
    provenance["identity"] = "identity.csv"
    meta["identity"] = dict(version=1, order="arrival_ns, UTF-8 source_id",
                            keys="seed, declared follow, canonical external",
                            source_row="original zero-based row before tie sort")


class InputIds:
    """Open an imported study or a frozen results folder. Read only offline."""
    def __init__(self, folder):
        root = Path(folder)
        spec = json.loads((root/"study.json").read_text(encoding="utf-8"))
        name = spec.get("provenance", {}).get("identity")
        if not name:
            raise ValueError("stable input identity map is absent")
        self.by_key = {}
        self.sources = {}
        self.children = {}
        self.by_logical = {}
        with (root/name).open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                key, logical = int(row["key"]), int(row["id"])
                if key in self.by_key or logical in self.by_logical:
                    raise ValueError("duplicate identity key or logical ID")
                self.by_key[key] = row
                self.by_logical[logical] = key
                if row["kind"] == "external":
                    source = row["source_id"]
                    if not source.strip() or source in self.sources:
                        raise ValueError("duplicate or empty source ID")
                    self.sources[source] = key
                elif row["kind"] == "follow":
                    edge = int(row["parent_key"]), int(row["ordinal"])
                    if edge in self.children or not 0 <= edge[0] < key or edge[1] < 0:
                        raise ValueError("invalid follow identity")
                    self.children[edge] = key
                elif row["kind"] != "seed":
                    raise ValueError("unknown identity kind")
        dense = set(range(len(self.by_key)))
        if self.by_key.keys() != dense or self.by_logical.keys() != dense:
            raise ValueError("identity map must be a dense permutation")
        seeds = len(dense) - len(self.sources) - len(self.children)
        roots = seeds + len(self.sources)
        for logical, key in self.by_logical.items():
            expected = (logical if logical < seeds else
                        logical + len(self.children) if logical < roots else seeds + logical - roots)
            kind = "seed" if logical < seeds else "external" if logical < roots else "follow"
            if key != expected or self.by_key[key]["kind"] != kind:
                raise ValueError("identity map disagrees with native layout")

    def key(self, source_id):
        if source_id not in self.sources:
            raise ValueError(f"unknown external source ID {source_id!r}")
        return self.sources[source_id]

    def follow(self, parent_key, ordinal=0):
        if (parent_key, ordinal) not in self.children:
            raise ValueError("unknown declared follow")
        return self.children[parent_key, ordinal]

    def logical(self, key):
        if type(key) is not int or key not in self.by_key:
            raise ValueError(f"unknown stable key {key!r}")
        return int(self.by_key[key]["id"])

    def override(self, key, worker, *, attempt=0, branch="fork"):
        if branch not in ("fork", "replay"):
            raise ValueError("expected fork or replay")
        if any(type(x) is not int or x < 0 for x in (attempt, worker)):
            raise ValueError("expected nonnegative attempt and worker")
        return dict(target=[self.logical(key), worker], attempt=attempt, branch=branch)

    def cancel(self, key, at_ns):
        # Native --cancel binds once, on the first dispatch of this logical ID.
        if type(at_ns) is not int or not 0 <= at_ns < 1 << 63:
            raise ValueError("invalid cancellation time")
        return [self.logical(key), at_ns]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    selector = ap.add_mutually_exclusive_group(required=True)
    selector.add_argument("--source-id")
    selector.add_argument("--key", type=int)
    ap.add_argument("--follow", action="append", type=int, default=[])
    ap.add_argument("--worker", type=int)
    ap.add_argument("--attempt", type=int, default=0)
    ap.add_argument("--branch", choices=["fork", "replay"], default="fork")
    args = ap.parse_args()
    ids = InputIds(args.folder)
    key = args.key if args.source_id is None else ids.key(args.source_id)
    for index in args.follow:
        key = ids.follow(key, index)
    result = dict(logical_id=ids.logical(key), identity=ids.by_key[key])
    if args.worker is not None:
        result["run"] = ids.override(key, args.worker, attempt=args.attempt, branch=args.branch)
    elif args.attempt:
        ap.error("--attempt requires --worker")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
