"""Behavior checks for the standalone tier16 executable, Python >= 3.10."""
import csv
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()

def replay(directory,workload,cfg):
    trace = directory/'series.txt'
    rows = directory/'rows.csv'
    events = directory/'actions.txt'
    trace.write_text(''.join(f'-1 {t} {p} {d} 0 0\n' for t,p,d in workload))
    reference = detail = None
    for implementation,jump in product(('page','span','reverse'),(0,1)):
        command = [exe,trace,*cfg,implementation,jump,rows]
        if not jump:
            command.append(events)
        run = subprocess.run(list(map(str,command)),capture_output=True,check=True)
        result = json.loads(run.stdout)
        current = [list(map(int,r)) for r in list(csv.reader(rows.read_text().splitlines()))[1:]]
        summary = [{k:v for k,v in r.items() if k not in {'skipped','jumps','peak_records','updates','scanned'}}
                   for r in result['actors']]
        if reference is None:
            reference = current,summary
        assert reference==(current,summary)
        if not jump:
            if detail is None:
                detail = events.read_text().splitlines()
            assert events.read_text().splitlines()==detail
    return reference[0],detail

with tempfile.TemporaryDirectory() as temp:
    work = Path(temp)
    series = [(0,32,2),(0,32,2),(15000000,16,1)]
    for policy,expected in [('sync',26103758),('async',29150633)]:
        result,_ = replay(work,series,(4,2,2,64,32,1,policy,'one'))
        assert max(x[5] for x in result)==expected
    interleaved = [(0,1760,2)]*2 + [(0,2048,2)]*2 + [(0,1008,2)]*2
    _,events = replay(work,interleaved,(191,512,3,768,256,1,'async','rr'))
    assert 'S 0 253153712 81 264896886' in events
    arrivals = [(0,96,12)]*6+[(12000000,65,14),(56000000,48,2)]
    for route in ['least','separate']:
        result,_ = replay(work,arrivals,(12,7,4,192,48,1,'prefix',route))
        assert all(x[5]>=x[4]>=x[3]>=x[2] for x in result)
print('5 tier scenarios matched with all 6 execution variants')
