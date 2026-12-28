"""Compare labeled CSV conversion and detailed replay with a hand-written KVT1."""
import csv
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'python'))
from workload import digest, pack_csv

EXAMPLE = ROOT/'examples/shared17'
CORE = ROOT/'bin/servefold'


def manual(path, apc=1):
    # In label order the runs are [0 1], [2 3], [4 3], [4294967295 1 2 3].
    # The final 17 and 19 are private. Rows 2 and 3 arrive in reverse pool order.
    widths = (2, 2, 2, 4) if apc else ()
    rows = [(0, 81, 3, (0, 1)), (0, 65, 2, (3,)), (1, 64, 1, (3,)),
            (1, 81, 2, (0, 1)), (49, 65, 2, (0, 2)), (69, 65, 1, (0, 2)),
            (89, 49, 1, (0,)), (109, 32, 1, ())]
    with path.open('wb') as out:
        out.write(struct.pack('<4siii', b'KVT1', apc, sum(widths), len(widths)))
        out.write(struct.pack(f'<{len(widths)+1}i', *widths, len(rows)))
        for ms, p, d, runs in rows:
            if not apc:
                runs = ()
            out.write(struct.pack(f'<qiiiii{len(runs)}i', ms*1000000, p, d, -1, 0, len(runs), *runs))


def rows(path):
    with path.open() as f:
        return sorted(csv.DictReader(f), key=lambda r: int(r['id']))


def invoke(folder, action, source, engine, *args):
    cmd = [sys.executable, ROOT/'servefold', action, source, '--engine', engine,
           '--out', folder, '--requests', *args]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    return json.loads((folder/'run.json').read_text())


def check(tmp):
    source = EXAMPLE/'requests.csv'
    known, cold = tmp/'manual.kvt', tmp/'cold.kvt'
    manual(known)
    manual(cold, 0)
    grid = ['--grid', EXAMPLE/'grid.json']
    cell = ['--pages', '32', '--batch', '4', '--budget', '256']
    pool = ['--config', EXAMPLE/'pool.json', '--route']
    invoke(tmp/'detail', 'search', known, 'reference', *grid)
    invoke(tmp/'surface', 'search', source, 'adaptive', *grid)
    run = invoke(tmp/'one', 'run', source, 'stream', *cell)
    for name in ('requests_0.csv', 'requests_1.csv'):
        assert rows(tmp/'detail'/name) == rows(tmp/'surface'/name)
    single = rows(tmp/'one/requests_0.csv')
    assert single == rows(tmp/'detail/requests_0.csv')
    hits = [int(r['hit']) for r in single]
    assert hits == [0, 0, 48, 64, 32, 64, 32, 0], hits
    off = invoke(tmp/'off', 'run', source, 'stream', *cell, '--apc', 'off')
    assert (tmp/'off/input.kvt').read_bytes() == cold.read_bytes()
    assert off['result']['hit'] == 0

    invoke(tmp/'assigned', 'cluster', known, 'reference', *pool, 'kv')
    kv = invoke(tmp/'kv', 'cluster', source, 'prefix', *pool, 'kv')
    least = invoke(tmp/'least', 'cluster', source, 'prefix', *pool, 'least')
    routed = rows(tmp/'kv/requests.csv')
    assert routed == rows(tmp/'assigned/requests.csv')
    owners = [int(r['instance']) for r in routed]
    plain = [int(r['instance']) for r in rows(tmp/'least/requests.csv')]
    assert owners[:4] == [0, 1, 1, 0] and plain[:4] == [0, 1, 0, 1]
    for directory in ('one', 'surface', 'kv', 'least'):
        assert (tmp/directory/'input.kvt').read_bytes() == known.read_bytes()

    # Filter before collecting shared identities. An excluded duplicate of row
    # zero would make its private fifth page appear shared.
    csv_path, out = tmp/'extra.csv', tmp/'extra.kvt'
    head, body = source.read_text().split('\n', 1)
    csv_path.write_text(head+'\n0,81,0,,0 1 2 3 17\n'+body)
    assert pack_csv(csv_path, out, 1, CORE) == dict(skipped=1, origin_ns=1000000)
    assert out.read_bytes() == known.read_bytes()
    csv_path.write_text('timestamp,input_length,output_length\n1.000001,16,1\n')
    assert pack_csv(csv_path, out, 1, CORE)['origin_ns'] == 1000001
    assert out.read_bytes() == struct.pack('<4siiiiqiiiii', b'KVT1', 1, 0, 0, 1, 0, 16, 1, -1, 0, 0)
    for label, apc in [('-1', 1), ('4294967296', 1), ('1 2', 1), ('bad', 0)]:
        csv_path.write_text(f'{head}\n0,31,2,,{label}\n')
        try:
            pack_csv(csv_path, out, apc, CORE)
        except ValueError as error:
            assert 'prefix' in str(error)
        else:
            raise AssertionError(label)

    return dict(manual_sha256=digest(known), input=run['input'], search_cells=2,
                run_hits=hits, apc_off_hits=off['result']['hit'],
                kv_instances=owners, least_instances=plain,
                kv_hits=kv['rows'][0]['hit_tokens'], least_hits=least['rows'][0]['hit_tokens'])


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(check(Path(directory)), indent=2))
