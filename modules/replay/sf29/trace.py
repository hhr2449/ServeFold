"""Encode one ordered public Qwen-style window without recovering any original text."""
from decimal import Decimal
from itertools import islice
from hashlib import sha256
import json


def qwen(source, start, count, config, clock):
    """Map each completed 16-token prefix to a unique synthetic page fragment."""
    if start < 0 or not 1 <= count <= 8192:
        raise ValueError("start must be nonnegative, count must be between 1 and 8192")
    digest = sha256()
    requests, nodes = [], {}
    last = 0
    with source.open("rb") as f:
        for i, line in enumerate(islice(f, start, start+count)):
            digest.update(line)
            row = json.loads(line, parse_float=Decimal)
            stamp = row["timestamp"]
            if i == 0:
                origin = stamp
            ns = (stamp-origin) * 1_000_000_000
            if ns < last or int(ns) != ns:
                raise ValueError(f"row {i+start}: expected chronological timestamps in seconds to ns precision")
            last = int(ns)
            n, m = row["input_length"], row["output_length"]
            if min(n,m) < 1 or n + m > min(65536, config["page_size"]*config["pages"]):
                raise ValueError(f"row {i+start}: invalid length or request too large for configured pool")
            if len(row["hash_ids"]) < n//16:
                raise ValueError(f"row {i+start}: incomplete prefix keys")
            prefix, words = -1, []
            for token in row["hash_ids"][:n//16]:
                prefix = nodes.setdefault((prefix,token),len(nodes))
                # Namespace marker distinguishes complete blocks from unknown tails and outputs.
                words.extend([0,prefix//8192,prefix%8192]+[3]*13)
            if n%16:
                words.extend(([1,i]+[4]*14)[:n%16])
            # End the first 16-position fragment containing a generated token
            # with a unique requester id; different requests never share such a page.
            produced = [2]*m
            if m >= 16 - n%16:
                produced[15-n%16] = i
            requests.append(dict(id=f"r{i}", arrival_ns=last, prompt_ids=words, output_ids=produced))
    if len(requests) != count:
        raise ValueError(f"window requested {count} rows, got {len(requests)}")
    return dict(name=f"qwen-{start}-{count}-{digest.hexdigest()[:12]}",model="llama-8192",
                config=config,clock=clock,requests=requests)
