"""Run after make bin/servefold-tier. Python 3.10+."""
import csv
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]


def replay(work, data, config):
    work.mkdir()
    trace, path = work/'trace.csv', work/'config.json'
    with trace.open('w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['arrival_ns', 'input_length', 'output_length'])
        w.writerows(data)
    path.write_text(json.dumps(config))
    example = None
    audit = None
    for mode,step in product(['page','span'],[True,False]):
        out = work/f'{mode}{step}'
        cmd = [sys.executable, '-B', root/'servefold', 'tier', trace, '--out', out,
               '--config', path, '--requests', '--engine', mode]
        if step:
            cmd.append('--events')
        proc = subprocess.run(cmd, capture_output=True, text=True)
        assert not proc.returncode, proc.stderr
        s = json.loads(proc.stdout)['native']
        with (out/'requests.csv').open() as f:
            rows = sorted(list(map(int,row)) for row in list(csv.reader(f))[1:])
        stats = [{k:v for k,v in r.items() if k not in ('updates','jumps','peak_records','skipped')}
                 for r in s['instances']]
        if example is None:
            example = rows,stats,s['links']
        assert example == (rows,stats,s['links'])
        if step:
            current = (out/'events.txt').read_text(), (out/'rounds.txt').read_text()
            if audit is None:
                audit = current
            assert audit == current
    return example, audit


def main():
    instance = dict(pages=4,host_pages=2,batch=2,budget=64,chunk=32,
                    admission='grant',link=0,offload='async')
    link = dict(setup_ns=5000,rates=[[0,1]])
    def config(*actors):
        return dict(page_kib=2048,route='rr',instances=actors,links=[link])

    with tempfile.TemporaryDirectory() as tmp:
        for idx,(name,finish) in enumerate([('sync',26103758),('async',29150633)]):
            cfg = config(dict(instance,offload=name))
            (rows,_,_),_ = replay(Path(tmp)/str(idx), [(0,32,2),(0,32,2),(15000000,16,1)], cfg)
            assert max(v[5] for v in rows) == finish

        shared = dict(instance,pages=191,host_pages=512,batch=3,budget=768,chunk=256)
        data = [(0,1760,2)]*2 + [(0,2048,2)]*2 + [(0,1008,2)]*2
        _,(events,_) = replay(Path(tmp)/'shared',data,config(shared,shared))
        assert 'S 0 253153712 81 264896886\n' in events

        folder = root/'examples'/'tier17'
        cfg = json.loads((folder/'config.json').read_text())
        with (folder/'trace.csv').open() as f:
            data = list(csv.reader(f))[1:]
        (_,stats,_),(events,_) = replay(Path(tmp)/'variable',data,cfg)
        assert 'W 0 7561056 3 2 7561056 9243078\n' in events
        assert 'S 0 7561056 1 8754796\n' in events
        assert stats[1]['overlap_ns'] == 493282
        assert stats[1]['pending_compute_ns'] == 2175304

        # Each page spans 40,690 complete cycles plus two more ns.
        link.update(rates=[[0,3],[1,45]], repeat_ns=2)
        _,(events,_) = replay(Path(tmp)/'repeat',[(0,32,2)]*2,config(instance))
        assert 'W 0 7561056 1 2 7561056 7728820\n' in events
        assert 'S 0 7561056 1 7647438\n' in events
    print('tier matched 5 workloads across page/span and step/jump')


if __name__ == '__main__':
    main()
