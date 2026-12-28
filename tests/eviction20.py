"""One controlled deficit, three policies. Requires Linux/WSL and cc."""
import csv
import json
from pathlib import Path
import struct
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
cases = root / 'examples/host20'
pd = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else root / 'bin/servefold-pd'
out = Path(sys.argv[1]).resolve()
out.mkdir()

# Declare all three application prefixes, including the two seen only
# once. The ordinary text loader drops unique suffixes before execution.
labels = [(10, 11, 12), (20,), (30, 31)]
trace = out / 'unequal.kvt'
lines = (cases / 'unequal.txt').read_text().splitlines()
with trace.open('wb') as f:
    widths = list(map(len, labels))
    f.write(struct.pack('<4s7i', b'KVT1', 1, sum(widths), len(labels), *widths, len(lines)))
    for line in lines:
        tree, ts, prompt, output, incoming, size, *path = map(int, line.split())
        assert incoming == 0 and tree == -1 and size == len(path)
        f.write(struct.pack('<q5i', ts, prompt, output, tree, incoming, int(bool(size))))
        if size:
            f.write(struct.pack('<i', labels.index(tuple(path))))

for name, pages, first, last in [('oldest', 3, 5453, 6153),
                                 ('newest', 2, 5253, 6153),
                                 ('bestfit', 1, 5053, 6353)]:
    cfg = f'3 4096 shared {name}.ev.csv\n'
    if name != 'oldest':
        plugin = out / (name+'.so')
        subprocess.run(['cc', '-shared', '-fPIC', '-I', root/'src',
                        cases/(name+'.c'), '-o', plugin], check=True)
        cfg += f'{plugin}\n'
    (out / (name+'.cfg')).write_text(cfg)
    run = subprocess.run([pd, trace, cases/'unequal.cfg', 'step',
                          name+'.csv', name+'.log', '@host:'+name+'.cfg'],
                         cwd=out, check=True, stdout=subprocess.PIPE)
    (out / (name+'.json')).write_bytes(run.stdout)
    h = json.loads(run.stdout)['host']
    with (out / (name+'.csv')).open() as handle:
        rows = {int(r['id']): r for r in csv.DictReader(handle)}
    with (out / (name+'.ev.csv')).open() as handle:
        events = list(csv.DictReader(handle))
    spills = [e for e in events if e['kind'] == 'spill_lock']
    choices = [e for e in events if e['kind'] == 'eligible']
    print(name, len(rows), h['write']['pages'], h['read']['pages'],
          rows[3]['finish'], rows[4]['finish'], h['drained_at_ns'])
    if name != 'oldest':
        assert [int(e['amount']) for e in choices] == [3, 1, 2]
        assert h['plugin_calls'] == 1
        assert spills[0]['key'] == next(e['key'] for e in choices if int(e['amount']) == pages)
    assert [(e['id'], int(e['time_ns']), int(e['amount'])) for e in spills] == [('3', 4636, pages)]
    assert h['write']['pages'] == pages and h['read']['pages'] == int(pages == 1)
    assert h['pd']['pages'] == 7 and int(rows[4]['hit_pages']) == int(pages != 1)
    assert int(rows[3]['reserve']) == 4636 + 200*pages
    assert int(rows[3]['finish']) == first and int(rows[4]['finish']) == h['drained_at_ns'] == last
print('PASS: best local fit delays the next lookup')
