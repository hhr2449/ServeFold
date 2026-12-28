"""Rebuild tool service with explicit queues and events, then evaluate the DAG."""
from collections import defaultdict, deque
import csv
from heapq import heapify, heappop, heappush
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys


def service(graph, rows, events):
    # Recover submission order from actual grants, including ties between
    # multiple completions in one batch. The last grant reaches p+d-1.
    wanted = {i for i,t in enumerate(graph) if 'tool' in t and not t.get('failed')
              and int(rows[i]['finish']) >= 0}
    ends = {int(rows[i]['finish']) for i in wanted}
    agenda = []
    with events.open() as f:
        for line in f:
            at = int(line.rsplit(' ',1)[1])
            if at not in ends:
                continue
            for grant in line.split()[4:-3]:
                if grant.startswith('-'):
                    continue
                i, _, pos, _ = map(int,grant.split(','))
                if i not in wanted:
                    continue
                t = graph[i]
                d = min(t['output_length'],t.get('stop_after',t['output_length']))
                if pos == t['input_length']+d-1:
                    assert at == int(rows[i]['finish'])
                    agenda.append((at,'submit',len(agenda),i))
    assert len(agenda) == len(wanted)
    assert {i for *_,i in agenda} == wanted
    heapify(agenda)
    queues, running, started, result = defaultdict(deque), {}, {}, {}
    while agenda:
        at = agenda[0][0]
        # Complete before expiring. Exhaust all ties, including a zero
        # deadline on a fresh submit, before granting access to a server.
        while agenda and agenda[0][0] == at:
            _,kind,_,i = heappop(agenda)
            t = graph[i]['tool']
            name = t['name']
            if kind == 'submit':
                queues[name].append(i)
                if 'timeout_ns' in t:
                    heappush(agenda,(at+t['timeout_ns'],'timeout',i,i))
            elif i not in result:
                if i in started:
                    assert running.pop(name) == i
                else:
                    queues[name].remove(i)
                result[i] = (started.get(i,-1),at,kind)
        for name,q in queues.items():
            if q and name not in running:
                i = q.popleft()
                running[name], started[i] = i, at
                heappush(agenda,(at+graph[i]['tool']['duration_ns'],'ok',i,i))
    return result


def verify(graph, rows, events, actual, stats):
    calls = service(graph,rows,events)
    assert calls == actual, (calls.keys() ^ actual.keys(),
                             next(((i,r,actual.get(i)) for i,r in calls.items() if actual.get(i)!=r),None))
    assert stats['tool_servers'] == len({t['tool']['name'] for t in graph if 'tool' in t})
    assert stats['tool_calls'] == len(calls)
    assert stats['tool_timeouts'] == sum(r=='timeout' for _,_,r in calls.values())
    assert stats['tool_queue_timeouts'] == sum(a<0 for a,_,_ in calls.values())
    assert stats['tool_max_wait_ns'] == max(((a if a>=0 else b)-int(rows[i]['finish'])
                                            for i,(a,b,_) in calls.items()),default=0)
    assert stats['workflow_end_ns'] == max([stats['virtual_ns'],*(b for _,b,_ in calls.values())])
    resolved = []
    for i,(task,r) in enumerate(zip(graph,rows,strict=True)):
        floor = task.get('release_ns',0)
        match = []
        barrier = 0
        for edge in task.get('after',[]):
            j = edge['id']
            signal = edge.get('when','done')
            at,signals = resolved[j]
            if signal.startswith('tool_') and j in calls:
                _,at,kind = calls[j]
                signals = {'tool_'+kind}
            barrier = max(barrier,at)
            match.append(signal in signals)
            if match[-1]:
                floor = max(floor,at+edge.get('delay_ns',0))
        active = not match or (any if task.get('join')=='any' else all)(match)
        if active:
            t = max(floor,barrier)
            end = int(r['finish'])
            assert int(r['send']) == t and end >= t, (i,t,r)
            resolved.append((end,{'done','fail' if task.get('failed') else 'ok',
                                  'late' if end-t>task.get('slo_ns',2**63-1) else 'on_time'}))
        else:
            assert int(r['send']) == int(r['finish']) == -1, (i,r)
            resolved.append((barrier,set()))


def tool_rows(rows):
    return {int(r['id']):(int(r['tool_start_ns']),int(r['tool_end_ns']),r['tool_status'])
            for r in rows if r['tool_status']}


def main(root, out):
    out.mkdir(parents=True)
    def run(label, graph, flags, error=None):
        path = out/f'{label}.json'
        path.write_text(json.dumps(graph))
        first = None
        for engine in ('reference','physical','exact'):
            job = out/f'{label}-{engine}'
            cmd = [root/'servefold','flow',path,'--out',job,'--engine',engine,'--events',*flags]
            proc = subprocess.run(list(map(str,cmd)),capture_output=True,timeout=30)
            if error:
                assert proc.returncode and error in proc.stderr.decode(), (label,proc.stderr)
                return
            if proc.returncode:
                raise ValueError((label,engine,proc.stderr))
            s = json.loads(proc.stdout)['native']
            with (job/'tasks.csv').open() as f:
                rows = list(csv.DictReader(f))
            verify(graph,rows,job/'events.txt',tool_rows(rows),s)
            for i,t in enumerate(graph):
                if rows[i]['tool_status']:
                    assert rows[i]['tool']==t['tool']['name']
            keys = ('done generated computed steps hit preempt initial_hits task_failures task_late '
                    'p90_ttft p90_e2e virtual_ns tool_servers tool_calls tool_timeouts '
                    'tool_queue_timeouts tool_max_wait_ns workflow_end_ns')
            signature = {k:s[k] for k in keys.split()}
            for name in ('tasks.csv','events.txt'):
                signature[name] = hashlib.sha256((job/name).read_bytes()).hexdigest()
            if first is None:
                first = signature
            assert signature==first, (label,engine,signature,first)
        print(json.dumps(dict(case=label,flags=flags,tasks=len(graph),iterations=s['iterations'],**first)))
        return rows

    flags = ['--pages',12,'--budget',64,'--batch',4,'--clock','stages']
    sample = json.loads((root/'examples/flow17/tools.json').read_text())
    r = run('retry',sample,flags)
    assert tool_rows(r) == {0:(5000000,25000000,'ok'), 1:(-1,17000000,'timeout'),
                            2:(25000000,29000000,'timeout'), 3:(24000000,29000000,'ok')}
    assert r[6]['status']=='skipped' and r[4]['send']==r[7]['send']=='29000000'
    def task(**kw):
        return dict(input_length=1,output_length=1,**kw)
    def tool(d,**kw):
        return dict(name='x',duration_ns=d,**kw)
    limit = 2**63-1
    witness = [
        task(tool=tool(35),priority=1),
        task(tool=tool(10),priority=0),
        task(tool=tool(7,timeout_ns=10),priority=2),
        task(tool=tool(13,timeout_ns=0),priority=3),
        task(after=[dict(id=0,when='tool_timeout')],release_ns=limit),
        task(after=[dict(id=4,delay_ns=limit)]),
        task(after=[dict(id=5),dict(id=1)],join='any'),
        task(after=[dict(id=0,when='ok')],failed=True,tool=tool(90)),
        task(after=[dict(id=7,when='tool_timeout'),dict(id=7,when='fail')],join='any'),
        task(after=[dict(id=0,when='tool_ok',delay_ns=limit),dict(id=2,when='tool_ok')])]
    r = run('barrier',witness,[*flags,'--priority'])
    assert r[6]['send']=='5000045' and r[7]['send']=='5000000'
    assert r[2]['tool_start_ns']=='-1' and r[9]['status']=='skipped'
    run('last',[task(tool=tool(limit,timeout_ns=limit-5000000))],flags)
    run('overflow',[task(tool=tool(limit))],flags,'time outside')
    run('negative',[task(tool=tool(1,timeout_ns=-1))],flags,'invalid tool')
    run('bad_edge',[task(),task(after=[dict(id=0,when='tool_ok')])],flags,'invalid signal')

    rng = random.Random(1704)
    for case in range(12):
        graph = []
        for i in range(64):
            d = rng.randrange(1,34)
            p = rng.randrange(1,98)
            t = dict(input_length=p,output_length=d,failed=i%8==7,priority=i%4,
                     prefix=[rng.randrange(3) for _ in range(p//16)],slo_ns=150000000,
                     stop_after=rng.randint(1,d),age_ns=120000000,boost=i%3,
                     join='any' if i%3 else 'all',release_ns=i%5*2000000,after=[])
            for j in rng.sample(range(i),0 if i<16 else rng.randint(1,3)):
                signals = ['done','ok','fail','late','on_time']
                if 'tool' in graph[j]:
                    signals += ['tool_ok','tool_timeout']*3
                t['after'].append(dict(id=j,when=rng.choice(signals),delay_ns=rng.randrange(20000000)))
            if i%5:
                t['tool'] = dict(name=str(i%2),duration_ns=rng.randint(1,200000000))
                if i%4:
                    t['tool']['timeout_ns'] = rng.randrange(300000000)
            graph.append(t)
        flags = ['--pages',9+case,'--batch',7,'--budget',40]
        if case%2: flags.extend(['--reclaim','head','--priority'])
        if case%4>=2: flags.append('--decode-first')
        if case%3==1: flags.extend(['--fair-chunk',5])
        if case%3==2: flags.extend(['--chunk',13,'--surge','10,64,20'])
        if case%5<2: flags.extend(['--clock','stages'])
        if case%4==1: flags.extend(['--admission','known'])
        run(case,graph,flags)


if __name__ == '__main__':
    main(Path(__file__).resolve().parents[1],Path(sys.argv[1]).resolve())
