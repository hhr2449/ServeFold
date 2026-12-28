"""ServeFold input conversion and normalized candidate order."""
import csv
import hashlib
import itertools
import json
import mmap
import struct
import subprocess
import tempfile
from contextlib import ExitStack
from decimal import Decimal

AXES = ('pages', 'batch', 'budget', 'chunk', 'policy')
POLICIES = ('fcfs', 'decode_first')


def integer_ns(value, places):
    # Shift the decimal point exactly before truncating. Decimal arithmetic
    # on the default context may otherwise round up across an SLO boundary.
    d = Decimal(value)
    if not d.is_finite():
        raise ValueError('time must be finite')
    sign, digits, exponent = d.as_tuple()
    ns = Decimal((sign, digits, exponent + places))
    if not 0 <= ns < 2**63:
        raise ValueError('time must fit nonnegative int64 nanoseconds')
    return int(ns)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for buf in iter(lambda: f.read(1 << 20), b''):
            h.update(buf)
    return h.hexdigest()


def pack_csv(source, dest, apc, packer=None, page_size=16, *, first_send_ns=0):
    """Use the selected engine's path interner for labeled prompts. Tier omits the packer."""
    count = skipped = origin = 0
    last = -1
    with source.open(encoding='utf-8-sig', newline='') as inp, ExitStack() as files:
        reader = csv.DictReader(inp)
        fields = set(reader.fieldnames or [])
        if not {'input_length', 'output_length'} <= fields or not {'arrival_ns', 'timestamp'} & fields:
            raise ValueError('expected input_length, output_length and arrival_ns or timestamp (ms)')
        labeled = packer is not None and 'prefix' in fields
        if labeled:
            # A full path of ten-digit labels can exceed csv's default field limit.
            limit = csv.field_size_limit()
            files.callback(csv.field_size_limit, limit)
            csv.field_size_limit(max(limit, 11 * (262144 // page_size)))
        if labeled and apc:
            f = files.enter_context(tempfile.NamedTemporaryFile('w', dir=dest.parent, suffix='.txt'))
        else:
            f = files.enter_context(dest.open('wb'))
            f.write(struct.pack('<4siiii', b'KVT1', apc, 0, 0, 0))
        for rec in reader:
            p, d = int(rec['input_length']), int(rec['output_length'])
            if p <= 0 or d <= 0:
                skipped += 1
                continue
            if rec.get('stop_after'):
                stop = int(rec['stop_after'])
                if stop < 1:
                    raise ValueError('stop_after must be positive')
                d = min(d, stop)
            t = int(rec['arrival_ns']) if 'arrival_ns' in fields else integer_ns(rec['timestamp'],6)
            if t < last or t < 0 or p+d > 262144:
                raise ValueError(f'line {reader.line_num}: require nonnegative sorted arrivals and p+d <= 262144')
            if not count:
                origin = t
            last = t
            send = t - origin + first_send_ns
            if send >= 2**63:
                raise ValueError(f'line {reader.line_num}: arrival exceeds int64 after first_send_ns')
            if labeled:
                try:
                    keys = list(map(int, (rec['prefix'] or '').split()))
                except ValueError as err:
                    raise ValueError(f'line {reader.line_num}: expected integer prefix labels') from err
                if page_size * len(keys) > p or any(not 0 <= k < 2**32 for k in keys):
                    raise ValueError(f'line {reader.line_num}: expected uint32 prefix labels for complete prompt pages')
            if labeled and apc:
                print(-1, send, p, d, 0, len(keys), *keys, file=f)
            else:
                f.write(struct.pack('<qiiiii', send, p, d, -1, 0, 0))
            count += 1
        if labeled and apc:
            f.flush()
            result = subprocess.run([packer, '--pack', f.name, dest, '1'], capture_output=True, text=True)
            if result.returncode:
                raise ValueError(result.stderr.strip() or f'packer exited with {result.returncode}')
        else:
            f.seek(16)
            f.write(struct.pack('<i', count))
    return dict(skipped=skipped, origin_ns=origin)


def inspect(source, page_size=16, *, output_lengths=None):
    """Read trusted KVT1 metadata without expanding shared runs."""
    with source.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        magic, apc, ids, widths = struct.unpack_from('<4siii', b)
        expected = b'KVT1' if page_size == 16 else f'KV{page_size:02d}'.encode()
        if magic != expected and not (magic == b'KVT1' and ids == widths == 0):
            raise ValueError('page identity mismatch, use a trace built at this page size')
        if apc not in (0, 1) or min(ids, widths) < 0:
            raise ValueError('expected KVT1')
        at = 16 + widths*4
        n, = struct.unpack_from('<i', b, at)
        at += 4
        first = last = -1
        maximum = prompts = outputs = trees = longest = 0
        drop = 0
        for index in range(n):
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
            longest = max(longest, p+d-1)
            maximum = max(maximum, (p+d+page_size-2)//page_size)
            prompts += p
            outputs += d
            if output_lengths is not None:
                output_lengths.record(p, d)
            at += 24+12*edges
            runs, = struct.unpack_from('<i', b, at)
            if runs < 0 or at+4+4*runs > len(b):
                raise ValueError(f'invalid run count at byte {at}')
            at += 4+4*runs
            if index % 65536 == 65535 and hasattr(mmap, 'MADV_DONTNEED'):
                aligned = at // mmap.PAGESIZE * mmap.PAGESIZE
                b.madvise(mmap.MADV_DONTNEED, drop, aligned-drop)
                drop = aligned
        if n < 1 or at != len(b):
            raise ValueError('empty or malformed KVT1')
        return dict(requests=n, shared_ids=ids, widths=widths, apc=apc, tree_rows=trees,
                    page_size=page_size, longest=longest, min_pages=maximum, prompt_tokens=prompts, output_tokens=outputs,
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
    if a.action in ('run','judge'):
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
    elif a.action not in ('run','judge') and a.subset:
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
