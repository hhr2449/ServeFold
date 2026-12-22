"""Build KVT1 windows from pinned public workloads. Derived from KVSim's scale adapter."""
import argparse
from array import array
from collections import Counter
from datetime import datetime
import hashlib
from pathlib import Path
from time import perf_counter
import io
import json
import re
import resource
import struct
import sys

PREFIXES = [1000, 10000, 100000]
HEADER = struct.Struct("<4siii")
ROW = struct.Struct("<qiiiii")
QWEN = "https://media.githubusercontent.com/media/alibaba-edu/qwen-bailian-usagetraces-anon/5f7439c51ec248a0c585f7d90a41a6f57773b912/qwen_traceB_blksz_16.jsonl"
AZURE = "https://github.com/Azure/AzurePublicDataset/releases/download/dataset-llm-2024/AzureLLMInferenceTrace_code_1week.csv"
FREE = ("https://huggingface.co/datasets/harvardMadsys/freeinference_agentic_trace/"
        "resolve/f65ece8f88f53e3d4e86766b565b8bc3f79344b1/release/2026-08-23_2026-08-29/")
SHARDS = [
    "fb4887c6ee6a7eff3fdb225c2e7d6b0872468ac5138a1fa5c022657e4b551a8a",
    "7d2a9802dc0c7838588e6edec8967a9cbe990ad4b003d74f827b5c1d15d10923",
    "f48952f2a694d5f72ad5f30136b5107262ef29da8b5cb75c4b50c796f4f1aa75",
    "77d427eced1c7b8a02f5fa42dc6a0545d611fd8475869f532fafe6a8688a5b62",
    "221a1f9cff16ee9389eaea089458a032439bf867e47d83802fe0663d11762195",
    "de9055426b8e0487cc64ffb7ae8943116cca291d8b1280b321dea8bf21098ba4",
    "36bcc29cd9c54e730e0c0313e053c2acaaa07be02c9d5405f09be2bb314e46c0",
]


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


class Edge:
    __slots__ = "parent", "label", "children", "depth", "visits", "key", "jump"

    def __init__(self, parent, label):
        self.parent = parent
        self.label = label
        self.children = {}
        self.depth = (parent.depth if parent else 0) + len(label) // 4

    def insert(self, path):
        # Labels hold exact strings of uint32 block IDs. Only one copy per
        # distinct prefix survives, even for sessions with long append chains.
        pos = 0
        node = self
        while pos < len(path):
            head = path[pos:pos+4]
            child = node.children.get(head)
            if child is None:
                child = node.children[head] = Edge(node, path[pos:])
                return child
            label = child.label
            if not path.startswith(label, pos):
                lo, hi = 1, min(len(path)-pos, len(label)) // 4 + 1
                while lo + 1 < hi:
                    mid = (lo + hi) // 2
                    if path.startswith(label[:4*mid], pos):
                        lo = mid
                    else:
                        hi = mid
                split = node.children[head] = Edge(node, label[:4*lo])
                child.parent = split
                child.label = label[4*lo:]
                split.children[child.label[:4]] = child
                child = split
            pos += len(child.label)
            node = child
        return node


def layout(roots, rows):
    # Use terminal multiplicities in THIS window. Later-only branch points
    # must disappear: compress every chain with an identical set of readers.
    nodes = list(roots.values())
    for e in nodes:
        e.visits = 0
        nodes.extend(e.children.values())
    for _, _, _, end in rows:
        end.visits += 1
    for e in reversed(nodes):
        if e.parent:
            e.parent.visits += e.visits
    widths = []
    for e in nodes:
        p = e.parent
        if p is None:
            e.key = -1
        elif e.visits >= 2:
            if p.key >= 0 and p.visits == e.visits:
                e.key, e.jump = p.key, p.jump
                widths[e.key] += len(e.label) // 4
            else:
                e.key, e.jump = len(widths), p
                widths.append(len(e.label) // 4)
    return widths


def summarize(path, n, total, width, shared, runs):
    return dict(file=path.name, n=n, **total, ids=sum(width), edges=len(width),
                shared_page_uses=shared, edge_uses=runs, bytes=path.stat().st_size,
                sha256=digest(path))


def stats():
    return dict(prompt=0, output=0, prompt_pages=0, max_seq=0, min_cap=0, span_ns=0)


def accumulate(s, ts, p, d):
    if ts < s["span_ns"] or p <= 0 or d <= 0 or p + d > 262144:
        raise ValueError((ts, p, d))
    s["span_ns"] = ts
    s["prompt"] += p
    s["output"] += d
    s["prompt_pages"] += p // 16
    s["max_seq"] = max(s["max_seq"], p+d)
    s["min_cap"] = (s["max_seq"] + 15) // 16


def pack(out, name, roots, rows):
    n = len(rows)
    path = out / f"{name}_{n}.kvt"
    start = perf_counter()
    width = layout(roots, rows)
    total = stats()
    shared = runs = 0
    t0 = rows[0][0]
    with path.open("wb", buffering=4 << 20) as f:
        f.write(HEADER.pack(b"KVT1", 1, sum(width), len(width)))
        f.write(array("I", width))
        f.write(struct.pack("<i", n))
        for ts, p, d, edge in rows:
            accumulate(total, ts-t0, p, d)
            while edge.parent and edge.visits == 1:
                edge = edge.parent
            shared += edge.depth
            keys = []
            while edge.key >= 0:
                keys.append(edge.key)
                edge = edge.jump
            runs += len(keys)
            f.write(ROW.pack(ts-t0, p, d, -1, 0, len(keys)))
            f.write(array("I", reversed(keys)))
    elapsed = perf_counter() - start
    result = summarize(path, n, total, width, shared, runs)
    result.update(apc=1, origin_ns=t0)
    result["layout_write_s"] = elapsed
    print(result, flush=True)
    return result


def qwen(path, info, roots, rows):
    info.update(source=QWEN, sha256=digest(path), bytes=path.stat().st_size)
    if info["sha256"] != "68e3f98e2d601d60d0abf4b89bc8a3654372abab7b1cde6373a13d0054379d59":
        raise ValueError(path)
    # All rows of this pinned file are valid and sorted. Keep source order for ties.
    lo, hi = {"development": (0, 10000), "transfer": (10000, 20000),
              "qwen": (0, 172800)}[info["name"]]
    info.update(start=lo, stop=hi)
    root = roots["qwen"] = Edge(None, b"")
    with path.open("rb") as f:
        for i, line in enumerate(f):
            if i < lo:
                continue
            if i == hi:
                break
            r = json.loads(line)
            p, d = r["input_length"], r["output_length"]
            labels = r["hash_ids"][:p//16]
            if len(labels) != p // 16:
                raise ValueError((len(rows), p, len(labels)))
            end = root.insert(array("I", labels).tobytes())
            rows.append((round(r["timestamp"] * 1e9), p, d, end))
    if len(rows) != hi-lo:
        raise ValueError("short Qwen input")


def flatten(session, nested=False):
    for r in session["requests"]:
        yield r, nested
        for call in r["tool_calls"]:
            if call["subagent"]:
                yield from flatten(call["subagent"], True)


def free(source, info, roots, rows):
    import numpy as np
    import zstandard
    m = json.loads((source / "manifest.json").read_text())
    if (m["format_version"], m["block_tokens"], m["tokenizer"]) != (1, 16, "o200k_base"):
        raise ValueError("unexpected schema")
    info.update(base=FREE, files=[], numpy=np.__version__, zstandard=zstandard.__version__)
    patterns = re.compile(rb'"block_ids":\s*\[([^\]]*)\]')
    models = Counter()

    def replace(match):
        # Parse the huge integer arrays without creating billions of Python ints.
        buf = match[1]
        blocks.append(np.fromstring(buf, dtype="<u4", sep=",").tobytes())
        return b'"block_ids":%d' % (len(blocks)-1)

    for day, sha in enumerate(SHARDS, 23):
        path = source / f"2026-08-{day}.jsonl.zst"
        if digest(path) != sha:
            raise ValueError(path)
        tally = Counter()
        with io.BufferedReader(zstandard.open(path, "rb"), 1 << 20) as f:
            for line in f:
                tally["sessions"] += 1
                blocks = []
                session = json.loads(patterns.sub(replace, line))
                del line
                for r, nested in flatten(session):
                    tally["raw"] += 1
                    model = r["model"]
                    ids = blocks[r["block_ids"]]
                    p = 16 * (len(ids)//4)
                    d = r["provider_tokens"]["completion"]
                    if not d or d < 0:
                        tally["missing_or_nonpositive_output"] += 1
                    elif not p:
                        tally["no_full_block"] += 1
                    elif p + d > 262144:
                        tally["too_long"] += 1
                    else:
                        if model not in roots:
                            roots[model] = Edge(None, b"")
                        end = roots[model].insert(ids)
                        rows.append((r["start_ms"]*1000000, p, d, end))
                        models[model] += 1
                        tally["kept"] += 1
                        tally["kept_nested"] += int(nested)
                del blocks, session
        if tally["sessions"] != m["files"]["traces/" + path.stem]["lines"]:
            raise ValueError(path)
        info["files"].append(dict(source="traces/" + path.name, sha256=sha, **tally))
        print(path, tally, flush=True)
    rows.sort(key=lambda x: x[0])
    info["models"] = models


def azure(path, info, output):
    skip = 200000
    info.update(source=AZURE, skip=skip, sha256=digest(path), bytes=path.stat().st_size)
    if info["sha256"] != "71de5c55cbc35f8f1ed0b6b7806b4cd1e9764b0058469725a6aac98023a1448f":
        raise ValueError(path)
    total = stats()
    windows = {}
    size = 1000000
    dest = output / f"azure_{size}.kvt"
    start = perf_counter()
    with path.open("rb") as f, dest.open("wb", buffering=4 << 20) as out:
        if next(f).strip() != b"TIMESTAMP,ContextTokens,GeneratedTokens":
            raise ValueError(path)
        for _ in range(skip):
            next(f)
        out.write(HEADER.pack(b"KVT1", 0, 0, 0) + struct.pack("<i", size))
        for n in range(1, size+1):
            stamp, x, y = next(f).split(b",")
            t = datetime.fromisoformat(stamp.decode())
            if n == 1:
                t0 = t
                info["origin"] = t0.isoformat()
            delta = t - t0
            ts = ((delta.days*86400 + delta.seconds)*1000000 + delta.microseconds)*1000
            p, d = int(x), int(y)
            accumulate(total, ts, p, d)
            out.write(ROW.pack(ts, p, d, -1, 0, 0))
            if n in PREFIXES or n == size:
                windows[n] = total.copy()
    info["read_write_s"] = perf_counter() - start
    for n, s in windows.items():
        path = output / f"azure_{n}.kvt"
        if n != size:
            with dest.open("rb") as f, path.open("wb") as out:
                out.write(f.read(16) + struct.pack("<i", n))
                f.seek(20)
                out.write(f.read(ROW.size*n))
        info["windows"].append(dict(summarize(path, n, s, [], 0, 0), apc=0))


def main(name, source, out):
    started = perf_counter()
    out.mkdir(parents=True, exist_ok=True)
    record = out / (name + ".json")
    if record.exists() or (name in ("development", "transfer", "qwen") and (out / "qwen_10000.kvt").exists()):
        raise FileExistsError("Use a separate output directory for each conversion")
    info = dict(name=name, python=sys.version.split()[0], windows=[],
                script_sha256=digest(Path(__file__)), block_tokens=16)
    if sys.byteorder != "little" or array("I").itemsize != 4:
        raise RuntimeError("KVT1 requires little endian uint32")
    if name == "azure":
        azure(source, info, out)
    else:
        roots, rows = {}, []
        (free if name == "free" else qwen)(source, info, roots, rows)
        info["read_trie_s"] = perf_counter() - started
        sizes = [len(rows)] if name in ("development", "transfer") else PREFIXES + [len(rows)]
        for n in sizes:
            info["windows"].append(pack(out, "free" if name == "free" else "qwen", roots, rows[:n]))
    info["wall_s"] = perf_counter() - started
    usage = resource.getrusage(resource.RUSAGE_SELF)
    info.update(user_s=usage.ru_utime, sys_s=usage.ru_stime, peak_kib=usage.ru_maxrss)
    record.write_text(json.dumps(info, indent=2) + "\n")
    print(name, info["wall_s"], info["peak_kib"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=["qwen", "development", "transfer", "azure", "free"])
    parser.add_argument("source", type=Path, help="Qwen JSONL, Azure CSV or FreeInference shard directory")
    parser.add_argument("--out", type=Path, required=True)
    main(**vars(parser.parse_args()))
