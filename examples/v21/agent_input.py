"""Normalize small Agent CSV extracts. No simulator or SDK is needed to observe."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

SCHEMA = "ServeFold.agent/1"
MAX_NS = (1 << 63) - 1


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def integer(value, name, minimum=0, maximum=MAX_NS):
    require(type(value) is int and minimum <= value <= maximum, f"invalid {name}: {value!r}")
    return value


def names(items, label):
    require(isinstance(items, list) and all(isinstance(x, str) and x.strip() for x in items)
            and len(items) == len(set(items)), f"invalid or repeated {label}")
    return items


def unique(obj):
    data = {}
    for k,v in obj:
        require(k not in data, f"duplicate field {k}")
        data[k] = v
    return data


def check_fields(obj, allowed, label):
    require(isinstance(obj, dict), f"{label} must be an object")
    extra = set(obj) - set(allowed.split())
    require(not extra, f"{label}: unknown fields {sorted(extra)}")


def observe(declaration, source):
    declared = Path(declaration).read_bytes()
    spec = json.loads(declared.decode("utf-8-sig"), object_pairs_hook=unique)
    check_fields(spec, "schema namespace scope keys unit columns slots generation objectives arms row_roots", "declaration")
    require(spec["schema"] == SCHEMA, "expected ServeFold.agent/1")
    require(isinstance(spec["namespace"], str) and spec["namespace"].strip(), "need a namespace")
    scope = spec["scope"]
    require(scope in ("persistent","snapshot","unknown"), "invalid identity scope")
    keys = names(spec["keys"], "source columns")
    require(keys or scope != "persistent", "persistent identity needs source columns")
    require(spec["unit"] in ("single","attempt"), "unit must be single or attempt")
    fields = spec["columns"]
    check_fields(fields, "attempt arrival_ns prompt output finish_ns status parents shared_pages", "columns")
    names([*keys, *fields.values()], "column aliases")
    require((spec["unit"] == "attempt") == ("attempt" in fields), "declare attempt column for attempt rows only")
    slots = spec["slots"]
    require(isinstance(slots, list), "slots must be an array")
    local_rows = spec.get("row_roots", False)
    require(type(local_rows) is bool, "row_roots must be boolean")
    if local_rows:
        require(scope == "snapshot" and not keys and spec["unit"] == "single"
                and not slots and "parents" not in fields and not spec.get("arms"),
                "row_roots is for an unkeyed, single-attempt snapshot without identity-based treatments")
    names([n["key"] for n in slots], "slot names")
    bindings = {}
    for slot in slots:
        check_fields(slot, "key match parents when delay_ns at_ns prompt tenant model retry tools", "slot")
        if "match" not in slot:
            continue  # Explicitly injected task, not an unmatched trace record.
        ref = slot["match"]
        require(isinstance(ref, list) and len(ref) == len(keys) and ref
                and all(isinstance(x,str) and x.strip() for x in ref), "bad match tuple")
        require(tuple(ref) not in bindings, f"ambiguous match {ref}")
        bindings[tuple(ref)] = slot["key"]

    # One bounded extract. Hash and parse the same bytes, without a second open.
    payload = Path(source).read_bytes()
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""), strict=True)
    header = names(reader.fieldnames, "CSV headings")
    require(set(keys + list(fields.values())) <= set(header), "declared column not in CSV")
    records = []
    groups = {}
    for pos, row in enumerate(reader):
        require(None not in row and None not in row.values(), f"ragged CSV record {pos}")
        raw = [row[name] for name in keys]
        key = bindings.get(tuple(raw)) if scope != "unknown" and all(x.strip() for x in raw) else None
        if local_rows:
            key = f"row_{pos}"
            slots.append(dict(key=key, parents=[]))
        item = dict(row=pos, reference=raw, key=key, attempt=0 if spec["unit"]=="single" else None,
                    arrival_ns=None, prompt=None, output=None, finish_ns=None, status=None,
                    parents=None, shared_pages=None, ambiguity=[])
        for field,col in fields.items():
            value = row[col]
            if not value.strip():
                continue
            if field == "status":
                item[field] = value
            elif field == "parents":
                # Ordered stable names: first primary, others additional prerequisites.
                item[field] = names(json.loads(value), f"parents on row {pos}")
            else:
                require(value.isascii() and value.isdecimal(), f"expected unsigned {field} on row {pos}")
                item[field] = integer(int(value), field)
        if item["finish_ns"] is not None and item["arrival_ns"] is not None:
            require(item["finish_ns"] >= item["arrival_ns"], f"finish precedes arrival on row {pos}")
        if key is None:
            item["ambiguity"].append("unbound_identity")
        if item["attempt"] is None:
            item["ambiguity"].append("unknown_attempt")
        if not item["ambiguity"]:
            groups.setdefault((key, item["attempt"]), []).append(item)
        records.append(item)
    for peers in groups.values():
        if len(peers) > 1:
            for item in peers:
                item["ambiguity"].append("duplicate_attempt")
    unresolved = [r["row"] for r in records if r["ambiguity"]]
    return dict(declaration=spec, declaration_sha256=hashlib.sha256(declared).hexdigest(),
                source=Path(source).name,
                sha256=hashlib.sha256(payload).hexdigest(), rows=records, unresolved=unresolved)


def source_index(observation):
    """Only exact associations are admitted to a native plan."""
    spec = observation["declaration"]
    require(spec["scope"] != "unknown", "unknown identity: observation only")
    require(not observation["unresolved"], f"unresolved source rows {observation['unresolved']}")
    if spec.get("row_roots"):
        times = [r["arrival_ns"] for r in observation["rows"]]
        require(None not in times and all(a <= b for a,b in zip(times, times[1:])),
                "row roots need chronological observations; ties retain file order")
    by_node = {slot["key"]:{} for slot in spec["slots"]}
    for r in observation["rows"]:
        by_node[r["key"]][r["attempt"]] = r
    for node in spec["slots"]:
        attempts = by_node[node["key"]]
        if "match" in node:
            require(0 in attempts, f"{node['key']}: missing attempt zero")
        require(sorted(attempts) == list(range(len(attempts))), f"{node['key']}: gap in observed attempts")
        previous = None
        for a in range(len(attempts)):
            r = attempts[a]
            if previous is not None and r["arrival_ns"] is not None:
                require(previous <= r["arrival_ns"], f"{node['key']}: overlapping serial attempts")
            known = [v for v in (previous, r["arrival_ns"], r["finish_ns"]) if v is not None]
            previous = max(known) if known else None
    return by_node


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("declaration")
    cli.add_argument("csv")
    args = cli.parse_args()
    print(json.dumps(observe(args.declaration, args.csv), ensure_ascii=False, indent=2))
