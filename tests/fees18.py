"""Offline checks using the shipped AISim coordinates. No SDK or network."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FEE = ROOT / 'examples/fees18'
SHARED = ROOT / 'examples/shared17'


def simulate(out, kind, trace, config, engine, *args, ok=True):
    cmd = [sys.executable, '-B', ROOT/'servefold', kind, trace, '--config', config,
           '--engine', engine, '--fees', FEE/(kind+'.tsv'), '--fees-mode', 'offline',
           '--requests', '--out', out, *args]
    r = subprocess.run(cmd, text=True, capture_output=True)
    if not ok:
        assert r.returncode and 'uncovered SF18_FPM1 shape' in r.stderr, r.stderr
        return
    assert not r.returncode, r.stderr
    run = json.loads((out/'run.json').read_text())
    stats = run['native'] if kind == 'pd' else run['rows'][0]
    assert stats['fees18']['native_calls'] == 0
    return stats


with tempfile.TemporaryDirectory() as tmp:
    w = Path(tmp)
    src = SHARED/'requests.csv'
    c = simulate(w/'a', 'cluster', src, SHARED/'pool.json', 'step', '--route', 'kv',
                 '--period-ns', '10000000', '--delay-ns', '2000000')
    assert (c['done'], c['finish_ns'], c['initial_hits']) == (8, 119679538, 128)
    for method in ('page', 'span'):
        d = simulate(w/method, 'pd', src, FEE/'pd.json', method, '--events')
        assert (d['gpus'], d['done'], d['link']['pages'], d['reuse_pages']) == (8, 8, 16, 6)
    for filename in ('events.txt', 'requests.csv'):
        assert (w/'page'/filename).read_bytes() == (w/'span'/filename).read_bytes()
    # Two P chunks, five transferred pages, one D token. The P worker
    # delivers the first token. No extra position or tensor-parallel fees.
    one = w/'one.csv'
    one.write_text('arrival_ns,input_length,output_length\n0,65,2\n')
    simulate(w/'b', 'pd', one, FEE/'pd.json', 'span')
    with (w/'b/requests.csv').open() as f:
        row = next(csv.DictReader(f))
    first = 10561757 + 8592906
    assert int(row['first']) == first
    assert int(row['finish']) == first + 10000 + 5*65536 + 7569725
    one.write_text('arrival_ns,input_length,output_length\n0,65,3\n')
    simulate(w/'missing', 'pd', one, FEE/'pd.json', 'span', ok=False)
    print('fees18 offline checks passed')
