"""Validate a CSV or pinned Qwen Bailian B window for a 16-token cluster."""
import argparse
from contextlib import closing
import csv
from hashlib import sha256
from decimal import Decimal
from itertools import islice
import json
from pathlib import Path
import re
import sqlite3
import struct
import tempfile

from workload import digest, integer_ns


QWEN_URL = ("https://media.githubusercontent.com/media/alibaba-edu/qwen-bailian-usagetraces-anon/"
            "5f7439c51ec248a0c585f7d90a41a6f57773b912/qwen_traceB_blksz_16.jsonl")
QWEN_SHA = "68e3f98e2d601d60d0abf4b89bc8a3654372abab7b1cde6373a13d0054379d59"
PAGE = 16
MAX_TOKENS = 262144


def _uint(text, name):
    if not (text.isascii() and text.isdecimal()):
        raise ValueError(f"{name}: expected unsigned decimal integer")
    return int(text)


def _csv_header(rows):
    names = next(rows, [])
    fields = set(names)
    if not names or "" in fields or len(fields) != len(names):
        raise ValueError("line 1: expected a nonempty CSV header with distinct column names")
    required = {"input_length", "output_length"}
    if not required <= fields:
        raise ValueError("line 1: missing " + ", ".join(sorted(required - fields)))
    time = fields & {"arrival_ns", "timestamp"}
    if len(time) != 1:
        raise ValueError("line 1: provide exactly one of arrival_ns and timestamp (ms)")
    ids = fields & {"id", "request_id"}
    if len(ids) > 1:
        raise ValueError("line 1: use id or request_id, not both")
    unknown = fields - required - time - ids - {"page_size", "prefix", "stop_after"}
    if unknown:
        raise ValueError(f"line 1: unsupported columns {sorted(unknown)}; use external arrivals only")
    return names, time.pop(), next(iter(ids), None)


def _csv_row(row, time, key, index):
    external = row[key] if key else str(index)
    if not external or external != external.strip() or any(c in external for c in "\r\n\0"):
        raise ValueError(f"{key}: expected a nonempty single-line ID without surrounding spaces")
    if "page_size" in row and _uint(row["page_size"], "page_size") != PAGE:
        raise ValueError("page_size: cluster requires 16-token labels; regenerate the source pages")
    if time == "arrival_ns":
        ts = raw = _uint(row[time], time)
        if ts >= 2**63:
            raise ValueError("arrival_ns: exceeds signed 64-bit range")
    else:
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", row[time]):
            raise ValueError("timestamp: expected nonnegative decimal milliseconds")
        raw = Decimal(row[time])
        if raw >= Decimal("9223372036854.775808"):
            raise ValueError("timestamp: exceeds signed 64-bit nanoseconds")
        ts = integer_ns(raw, 6)
    p = _uint(row["input_length"], "input_length")
    d = _uint(row["output_length"], "output_length")
    if row.get("stop_after"):
        d = min(d, _uint(row["stop_after"], "stop_after"))
    labels = [_uint(label, "prefix") for label in row.get("prefix", "").split()]
    return external, raw, ts, p, d, labels


def _qwen_row(line):
    # Only called for the exact public file. Its timestamps are in seconds.
    row = json.loads(line, parse_float=Decimal)
    p = row["input_length"]
    labels = row["hash_ids"][:p // PAGE]
    if len(labels) != p // PAGE:
        raise ValueError("hash_ids: missing complete prompt pages")
    t = row["timestamp"]
    return str(row["chat_id"]), t, integer_ns(t, 9), p, row["output_length"], labels


def _shared_counts(db):
    # In lexicographic order any shared path is adjacent to a matching path.
    # Count each prefix once, at the first path in its contiguous interval.
    paths = iter(db.execute("SELECT path, uses FROM paths ORDER BY path"))
    path, n = next(paths, (b"", 0))
    left = shared_ids = shared_uses = 0
    while n:
        other, m = next(paths, (b"", 0))
        i = 0
        while i < min(len(path), len(other)) and path[i:i+4] == other[i:i+4]:
            i += 4
        right = i // 4
        depth = len(path) // 4 if n > 1 else max(left, right)
        shared_ids += depth - left
        shared_uses += depth * n
        path, n, left = other, m, right
    return shared_ids, shared_uses


def _convert(inp, db, trace, mapping, fmt, start, limit, speed=1, offset=0):
    db.execute("CREATE TABLE ids (external TEXT PRIMARY KEY, source_row INTEGER) WITHOUT ROWID")
    db.execute("CREATE TABLE paths (path BLOB PRIMARY KEY, uses INTEGER) WITHOUT ROWID")
    if fmt == "csv":
        rows = csv.reader(inp, strict=True)
        names, time, key = _csv_header(rows)
        unit = "ns" if time == "arrival_ns" else "ms"
    else:
        rows, time, key, unit = inp, "timestamp", "chat_id", "s"
    writer = csv.writer(trace, lineterminator="\n")
    ids = csv.writer(mapping, lineterminator="\n")
    writer.writerow(["arrival_ns", "input_length", "output_length", "prefix"])
    ids.writerow(["id", "external_id", "source_row", "source_arrival_ns"])
    count = prompts = outputs = pages = labeled = ties = 0
    previous = -1
    stop = None if limit is None else start + limit
    for i, row in enumerate(islice(rows, start-offset, None if stop is None else stop-offset), start):
        line = rows.line_num if fmt == "csv" else i + 1
        try:
            if fmt == "csv":
                if len(row) != len(names):
                    raise ValueError(f"expected {len(names)} columns, found {len(row)}")
                data = _csv_row(dict(zip(names, row)), time, key, i)
            else:
                data = _qwen_row(row)
            ext, raw, ts, p, d, labels = data
            if raw < previous:
                raise ValueError(f"{time}: {raw} precedes {previous}; sort by arrival, preserving ties")
            if p <= 0 or d <= 0 or p + d > MAX_TOKENS:
                raise ValueError("input_length and output_length after stop_after must be positive and total <= 262144")
            if len(labels) > p // PAGE or any(k >= 2**32 for k in labels):
                raise ValueError(f"prefix: expected at most {p // PAGE} uint32 labels for complete prompt pages")
            if key:
                try:
                    db.execute("INSERT INTO ids VALUES (?, ?)", (ext, i))
                except sqlite3.IntegrityError as exc:
                    first, = db.execute("SELECT source_row FROM ids WHERE external=?", (ext,)).fetchone()
                    raise ValueError(f"duplicate {key} {ext!r}, first at source row {first}") from exc
        except ValueError as exc:
            raise ValueError(f"line {line}: {exc}") from exc
        if labels:
            packed = struct.pack(f">{len(labels)}I", *labels)
            db.execute("INSERT INTO paths VALUES (?, 1) ON CONFLICT(path) DO UPDATE SET uses=uses+1",
                       (packed,))
        if count == 0:
            origin = ts
        elif (ts-origin)//speed == (last-origin)//speed:
            ties += 1
        writer.writerow([(ts-origin)//speed, p, d, " ".join(map(str, labels))])
        ids.writerow([count, ext, i, ts])
        previous, last = raw, ts
        count += 1
        prompts += p
        outputs += d
        pages += p // PAGE
        labeled += len(labels)
    if not count or (limit is not None and count < limit):
        raise ValueError(f"window from source row {start}: found {count} rows, expected {limit or 'at least 1'}")
    shared, uses = _shared_counts(db)
    return dict(start=start, stop=start + count, requests=count, external_id=key or "source_row",
                time_column=time, time_unit=unit, origin_ns=origin, span_ns=(last-origin)//speed,
                normalization="floor to integer ns, subtract first selected arrival",
                tie_order="source order", tied_arrivals=ties, prompt_tokens=prompts, output_tokens=outputs,
                page_size=PAGE, prompt_pages=pages, labeled_pages=labeled, shared_ids=shared,
                shared_page_uses=uses, sharing="complete label path from root, single model, selected window")


def ingest(source, out, *, format="csv", start=0, limit=None, page_size=PAGE, speed=1):
    """Write trace.csv, ids.csv and manifest.json into a new directory. Rows start at zero."""
    if type(speed) is not int or speed < 1:
        raise ValueError("speed must be a positive integer arrival multiplier")
    if format not in ("csv", "qwen-b"):
        raise ValueError("format must be csv or qwen-b")
    if type(page_size) is not int or page_size != PAGE:
        raise ValueError("page_size: cluster requires 16-token pages")
    if type(start) is not int or start < 0 or (limit is not None and (type(limit) is not int or limit < 1)):
        raise ValueError("start must be a nonnegative integer and limit a positive integer")
    source, out = Path(source), Path(out)
    if out.exists():
        raise FileExistsError(f"{out} exists; choose a new output directory")
    sha = digest(source)
    if format == "qwen-b" and sha != QWEN_SHA:
        raise ValueError(f"Qwen Bailian B SHA-256 mismatch ({sha}); supply the complete file from {QWEN_URL}")
    return _materialize(source, out, format, start, limit, speed, sha)


def qwen_windows(source, windows, staging):
    """One pass over the pinned source, retaining only selected lines until SHA verification."""
    with tempfile.TemporaryDirectory(dir=staging.parent) as tmp:
        h = sha256()
        selected = []
        with source.open("rb", buffering=1<<20) as stream:
            cursor = 0
            for i,span in enumerate(windows):
                for raw in islice(stream, span["start"]-cursor):
                    h.update(raw)
                part = Path(tmp)/f"{i}.jsonl"
                with part.open("wb") as output:
                    for raw in islice(stream, span["limit"]):
                        h.update(raw)
                        output.write(raw)
                cursor = span["start"]+span["limit"]
                selected.append(part)
            for block in iter(lambda: stream.read(1<<20), b""):
                h.update(block)
        sha = h.hexdigest()
        if sha != QWEN_SHA:
            raise ValueError(f"Qwen Bailian B SHA-256 mismatch ({sha}); supply the complete file from {QWEN_URL}")
        return [_materialize(part, staging/f"w{i}/input", "qwen-b", span["start"], span["limit"],
                             span.get("speed",1), sha, offset=span["start"])
                for i,(part,span) in enumerate(zip(selected,windows,strict=True))]


def _materialize(source, out, format, start, limit, speed, sha, offset=0):
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp) / "result"
        root.mkdir()
        trace, mapping = root / "trace.csv", root / "ids.csv"
        with (closing(sqlite3.connect(Path(tmp) / "scratch.db")) as db,
              source.open(encoding="utf-8-sig", newline="") as inp,
              trace.open("w", encoding="utf-8", newline="") as data,
              mapping.open("w", encoding="utf-8", newline="") as ids):
            old_limit = csv.field_size_limit()
            csv.field_size_limit(max(old_limit, 11 * (MAX_TOKENS // PAGE)))
            try:
                meta = _convert(inp, db, data, ids, format, start, limit, speed, offset)
            except csv.Error as exc:
                raise ValueError(f"invalid CSV: {exc}") from exc
            finally:
                csv.field_size_limit(old_limit)
        if speed != 1:
            meta.update(speed=speed, normalization="floor to ns, subtract first selected arrival, floor divide by speed")
        meta.update(schema_version="1.0", format=format, source=QWEN_URL if format == "qwen-b" else source.name,
                    source_sha256=sha, trace_sha256=digest(trace), ids_sha256=digest(mapping))
        (root / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8", newline="\n")
        root.rename(out)
    return meta


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold ingest", description=__doc__, allow_abbrev=False)
    parser.add_argument("source", help="local CSV or complete Qwen B JSONL file")
    parser.add_argument("--out", required=True, help="new directory for trace.csv, ids.csv and manifest.json")
    parser.add_argument("--format", choices=("csv", "qwen-b"), default="csv")
    parser.add_argument("--start", type=int, default=0, help="zero-based first data row")
    parser.add_argument("--limit", type=int, help="exact number of rows to select")
    parser.add_argument("--speed", type=int, default=1, help="integer arrival speed multiplier after origin reset")
    parser.add_argument("--page-size", type=int, default=PAGE, help="source tokens per label (cluster requires 16)")
    try:
        print(json.dumps(ingest(**vars(parser.parse_args(argv)))))
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
