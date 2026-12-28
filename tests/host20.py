"""Small PD/offload check. Pass an unused output directory and optionally a native binary."""
import csv
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
cases = root / 'examples/host20'
exe = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else root / 'bin/servefold-pd'
out = Path(sys.argv[1]).resolve()
out.mkdir()
trace = cases / 'trace.txt'
position = cases / 'position.cfg'


def csvrows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def run(tag, cfg, data=trace, settings=position, expected_error=None):
    if cfg:
        (out / f'{tag}.cfg').write_text(cfg)
    args = [exe, data, settings, 'step', tag+'.csv', tag+'.log']
    if cfg:
        args.append('@host:'+tag+'.cfg')
    p = subprocess.run(args, cwd=out, text=True, capture_output=True)
    if expected_error:
        (out / (tag+'.error')).write_text(p.stderr)
        assert p.returncode == 2 and expected_error in p.stderr, (tag, p)
        print(tag, p.stderr.strip())
        return
    assert p.returncode == 0, (tag, p.stderr)
    (out / (tag+'.json')).write_text(p.stdout)
    summary = json.loads(p.stdout)
    rows = {int(r['id']):r for r in csvrows(out / f'{tag}.csv')}
    assert len(rows) == summary['done']
    print(tag, len(rows), summary['last_finish_ns'], summary.get('host',{}).get('drained_at_ns'))
    return rows, summary


def check_events(tag, summary, cap, source_cap):
    events = csvrows(out / f'{tag}.ev.csv')
    prev = -1
    queued, active = {}, {}
    total = {k:[0, 0, 0] for k in ('pd','read','write')}
    h = summary['host']
    for i,e in enumerate(events):
        t = int(e['time_ns'])
        seq = 0 if t != prev else seq+1
        assert int(e['event_id']) == i and t >= prev and int(e['seq']) == seq
        prev = t
        if e['cause']:
            assert 0 <= int(e['cause']) < i
        assert 0 <= int(e['p_used']) <= source_cap
        assert sum(int(e[k]) for k in ('d_pinned','d_idle','d_write_locked')) <= cap
        assert sum(int(e[k]) for k in ('host_visible','host_read_locked','host_write_locked')) == int(e['host_used']) <= h['capacity_pages']
        assert e['d_write_locked'] == e['host_write_locked']
        if not e['cmd_id']:
            continue
        k, action = e['kind'].split('_')
        lane, cmd = e['resource_id'], e['cmd_id']
        assert lane == ('link0' if h['mode']=='shared' or k=='pd' else 'link1')
        if action == 'queue':
            queued[cmd] = t
        elif action == 'start':
            assert lane not in active
            active[lane] = (cmd, t)
            total[k][2] += t - queued.pop(cmd)
        else:
            assert action == 'done'
            c,start = active.pop(lane)
            assert c == cmd and t-start == int(e['amount'])//4096*200
            total[k][0] += int(e['amount'])
            total[k][1] += t-start
    assert not queued and not active
    assert int(events[-1]['time_ns']) == h['drained_at_ns']
    assert [int(events[-1][k]) for k in ('host_read_locked','host_write_locked','d_pinned','p_used')] == [0]*4
    for kind, stats in total.items():
        assert stats == [h[kind][k] for k in ('bytes','busy_ns','wait_ns')]
    return events


zero = run('zero','0 4096 shared -\n')
base = run('base','')
assert zero[0] == base[0]
assert (out/'base.log').read_bytes() == (out/'zero.log').read_bytes()

# Each tuple gives reserve, first DMA start, registration, decode and finish.
common = [(136,136,336,336,353), (536,536,736,736,753), (936,936,1136,1136,1406)]
manual = {
 'shared': common+[(1336,1336,1536,1536,1553),(1406,1536,1736,1736,1770),
                   (1736,1736,1736,1736,1770),(1736,1736,1736,1770,1787)],
 'separate': common+[(1272,1272,1472,1472,1489),(1406,1406,1606,1606,1640),
                     (1606,1606,1606,1606,1640),(1678,1678,1678,1678,1695)]}
for mode, oracle in manual.items():
    result, summary = run(mode,f'2 4096 {mode} {mode}.ev.csv\n')
    assert len(result) == len(oracle)
    for i,expected in enumerate(oracle):
        actual = tuple(int(result[i][k]) for k in ('reserve','start','ready','decode','finish'))
        assert actual == expected, (mode,i,actual,expected)
    events = check_events(mode,summary,5,2)
    assert any(e['kind']=='key_wait' and e['id']=='5' for e in events)
    assert [(e['time_ns'],e['key']) for e in events if e['kind']=='spill_lock'] == [('1072','0')]
    assert result[4]['host_pages'] == result[5]['hit_pages'] == '1'
    h = summary['host']
    assert [h[k]['pages'] for k in ('pd','write','read')] == [4,1,1]
    assert [h[k]['wait_ns'] for k in ('pd','write','read')] == ([0,64,130] if mode=='shared' else [0,0,0])

for name in ('newest','illegal'):
    plugin = out / (name+'.so')
    subprocess.run(['cc','-shared','-fPIC','-I',root/'src',cases/(name+'.c'),'-o',plugin],check=True)
    cfg = f'2 4096 shared {name}.ev.csv\n{plugin}\n'
    if name == 'illegal':
        run(name,cfg,expected_error='illegal sf_pd_evict20 key -1 for request 3')
    else:
        result, summary = run(name,cfg)
        events = check_events(name,summary,5,2)
        assert [e['key'] for e in events if e['kind']=='eligible'] == ['0','1']
        assert [e['key'] for e in events if e['kind']=='spill_lock'] == ['1']
        assert summary['host']['plugin_calls'] == 1 and summary['last_finish_ns'] == 1895
        assert result[4]['hit_pages'] == result[6]['host_pages'] == '1'

# Both PD and host supply the prompt. Same-tick completions retire by issue
# order. No publication after just the first leg.
(out/'mix.cfg').write_text('1 1 0 200 1 1 least\n2 1 0 0 32 32\n3 1 0 0\n1\n')
(out/'mix.txt').write_text('-1 0 16 2 0 1 10\n-1 500 32 2 0 0\n-1 2000 32 2 0 1 10\n')
for mode,end in [('shared',2961),('separate',2761)]:
    tag = 'mix_'+mode
    result,summary = run(tag,f'1 4096 {mode} {tag}.ev.csv\n',out/'mix.txt',out/'mix.cfg')
    events = check_events(tag,summary,3,2)
    assert int(result[2]['finish']) == end
    assert result[2]['pd_pages'] == result[2]['host_pages'] == '1'
    assert [e['kind'] for e in events if e['id']=='2' and e['kind'] in ('pd_done','read_done','register')] == ['pd_done','read_done','register']

# D can finish before a pending write on another link. Still drain the write.
(out/'tail.position').write_text('1 1 0 200 1 1 least\n4 1 0 0 64 64\n7 1 0 0\n1\n')
(out/'tail.txt').write_text('-1 0 64 2 0 4 1 2 3 4\n-1 3000 64 2 0 4 1 2 3 4\n-1 5200 16 2 0 0\n-1 5200 16 2 0 0\n')
result,summary = run('tail','4 4096 separate tail.ev.csv\n',out/'tail.txt',out/'tail.position')
check_events('tail',summary,7,4)
assert (summary['last_finish_ns'],summary['host']['drained_at_ns']) == (5770,6272)
print('PASS PD host queue, ownership, plugin, fallback and drain')
