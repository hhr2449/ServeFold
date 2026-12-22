"""ServeFold input conversion and normalized candidate order."""
import csv
import hashlib
import itertools
import json
import mmap
import struct
from decimal import Decimal

AXES = ('pages', 'batch', 'budget', 'chunk', 'policy')
POLICIES = ('fcfs', 'decode_first')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for buf in iter(lambda: f.read(1 << 20), b''):
            h.update(buf)
    return h.hexdigest()


def pack_csv(source, dest, apc):
    count = skipped = origin = 0
    last = -1
    with source.open(encoding='utf-8-sig', newline='') as inp, dest.open('wb') as f:
        reader = csv.DictReader(inp)
        fields = set(reader.fieldnames or [])
        if not {'input_length', 'output_length'} <= fields or not {'arrival_ns', 'timestamp'} & fields:
            raise ValueError('expected input_length, output_length and arrival_ns or timestamp (ms)')
        f.write(struct.pack('<4siiii', b'KVT1', apc, 0, 0, 0))
        for rec in reader:
            p, d = int(rec['input_length']), int(rec['output_length'])
            if p <= 0 or d <= 0:
                skipped += 1
                continue
            t = int(rec['arrival_ns']) if 'arrival_ns' in fields else int(Decimal(rec['timestamp'])*10**6)
            if t < last or t < 0 or p+d > 262144:
                raise ValueError(f'line {reader.line_num}: require nonnegative sorted arrivals and p+d <= 262144')
            if not count:
                origin = t
            last = t
            f.write(struct.pack('<qiiiii', t-origin, p, d, -1, 0, 0))
            count += 1
        f.seek(16)
        f.write(struct.pack('<i', count))
    return dict(skipped=skipped, origin_ns=origin)


def inspect(source):
    """Read trusted KVT1 metadata without expanding shared runs."""
    with source.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        magic, apc, ids, widths = struct.unpack_from('<4siii', b)
        if magic != b'KVT1' or apc not in (0, 1) or min(ids, widths) < 0:
            raise ValueError('expected KVT1')
        at = 16 + widths*4
        n, = struct.unpack_from('<i', b, at)
        at += 4
        first = last = -1
        maximum = prompts = outputs = trees = 0
        for _ in range(n):
            t, p, d, tree, edges = struct.unpack_from('<qiiii', b, at)
            if t < 0 or min(p, d) <= 0 or p+d > 524288 or edges < 0:
                raise ValueError(f'invalid request at byte {at}')
            if tree < 0:
                if edges:
                    raise ValueError('external rows cannot have dependency edges')
                if t < last:
                    raise ValueError('unsorted external arrivals')
                if first < 0:
                    first = t
                last = t
            else:
                trees += 1
            maximum = max(maximum, (p+d+14)//16)
            prompts += p
            outputs += d
            at += 24+12*edges
            runs, = struct.unpack_from('<i', b, at)
            at += 4+4*runs
        if n < 1 or at != len(b):
            raise ValueError('empty or malformed KVT1')
        return dict(requests=n, shared_ids=ids, widths=widths, apc=apc, tree_rows=trees,
                    min_pages=maximum, prompt_tokens=prompts, output_tokens=outputs,
                    first=first, last=last)


def bounds(source, grants):
    # Under private reentry, processing each position once is necessary.
    work = lambda n: 40000*n + n*(n+1)//2
    with source.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        n, = struct.unpack_from('<i', b, 16)
        result = {}
        for g in grants:
            ttft, end = [], 0
            for i in range(n):
                t, p, d = struct.unpack_from('<qii', b, 20+28*i)
                pre = (p+g-1)//g
                ttft.append(5000000*pre+work(p))
                end = max(end, t+5000000*(pre+d-1)+work(p+d-1))
            result[g] = sorted(ttft)[(9*n-1)//10], end
        return result


def candidates(a):
    if a.action == 'run':
        grid = [dict(zip(AXES, (a.pages, a.batch, a.budget, a.chunk, a.policy)))]
    else:
        grid = json.loads(a.grid.read_text(encoding='utf-8-sig'))
    if isinstance(grid, dict):
        axes = grid['master_axes']
        filters = {g['name']: g['filter'] for g in grid.get('grids', [])}
        only = filters[a.subset] if a.subset else {}
        grid = [dict(ordinal=i, **dict(zip(AXES, values)))
                for i, values in enumerate(itertools.product(*(axes[k] for k in AXES)))
                if all(v in only[k] for k, v in zip(AXES, values) if k in only)]
    elif a.action != 'run' and a.subset:
        raise ValueError('--subset requires master_axes and grids')
    used, unique = set(), {}
    for i, row in enumerate(grid):
        if set(row)-set(AXES)-{'ordinal'}:
            raise ValueError(f'unrecognized grid fields in row {i}')
        key = tuple(row[k] for k in AXES)
        j = row.get('ordinal', i)
        if type(j) is not int or j < 0 or j in used:
            raise ValueError(f'invalid or duplicate ordinal {j}')
        used.add(j)
        if any(type(x) is not int for x in key[:4]) or key[-1] not in POLICIES:
            raise ValueError(f'invalid cell {j}')
        if key not in unique or unique[key]['ordinal'] > j:
            unique[key] = dict(row, ordinal=j)
    if not unique:
        raise ValueError('empty grid')
    return len(grid), sorted(unique.values(), key=lambda r: r['ordinal'])
