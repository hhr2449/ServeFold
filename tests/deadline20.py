"""A hand-counted TTFT deadline example. Requires g++ and Linux/WSL."""
import csv
import json
from pathlib import Path
import struct
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
exe = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else root / 'bin/servefold-policy'
out = Path(sys.argv[1]).resolve()
out.mkdir()
trace = out / 'two.kvt'
plugin = out / 'deadline.so'
with trace.open('xb') as f:
    f.write(struct.pack('<4s4i', b'KVT1', 0, 0, 0, 2))
    for length in [72, 32]:
        f.write(struct.pack('<q5i', 0, length, 1, -1, 0, 0))
subprocess.run(['g++', '-std=c++20', '-shared', '-fPIC', '-I', root/'src',
                root/'examples/deadline20.cpp', '-o', plugin], check=True)

for policy, lib, expected, ttft in [
        ('default', '-', [(24,8),(24,8),(24,8),(0,8)], [18842928,24163156]),
        ('deadline', plugin, [(24,8),(8,24),(24,0),(16,0)], [24163156,12561056])]:
    requests = out/(policy+'.csv')
    events = out/(policy+'.events.csv')
    p = subprocess.run([exe, trace, '0', '0', '2', '32', '16', '24',
                        lib, '-', '-', requests, events], check=True, stdout=subprocess.PIPE)
    (out/(policy+'.json')).write_bytes(p.stdout)
    summary = json.loads(p.stdout)
    grants = []
    with events.open() as f:
        for e in csv.DictReader(f):
            if e['kind'] == 'round':
                grants.append([0,0])
            elif e['kind'] == 'grant':
                grants[-1][int(e['id'])] += int(e['amount'])
    with requests.open() as f:
        rows = list(csv.DictReader(f))
    assert [tuple(x) for x in grants] == expected
    assert [int(r['id']) for r in rows] == [0,1]
    assert [int(r['first'])-int(r['send']) for r in rows] == ttft
    assert all(r['first'] == r['finish'] for r in rows)
    assert summary['computed'] == 104 and summary['free_at_drain'] == 16
    for long_ms in [25,20]:
        missed = [i for i,limit in enumerate([long_ms,15]) if ttft[i]>limit*1000000]
        print(policy, 'grants', grants, 'TTFT ns', ttft, 'targets ms', [long_ms,15], 'missed IDs', missed)
        assert missed == ([1] if policy=='default' else ([0] if long_ms==20 else []))
