"""Three-way native control comparison and independent signal evaluator."""
import csv
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True)
rng = random.Random(1607)


def verify(graph, result):
    # A node resolves at its end, or at the last parent resolution if absent.
    resolved = []
    for i, (task,r) in enumerate(zip(graph,result,strict=True)):
        signals = []
        at = task.get('release_ns',0)
        barrier = 0
        for edge in task.get('after',[]):
            p = edge['id']
            barrier = max(barrier,resolved[p])
            prior = result[p]
            match = prior['status'] != 'skipped' and edge.get('when','done') in (
                'done', 'fail' if prior['status']=='failed' else 'ok', 'late' if prior['late']=='1' else 'on_time')
            signals.append(match)
            if match:
                at = max(at,resolved[p]+edge.get('delay_ns',0))
        active = not signals or (any if task.get('join')=='any' else all)(signals)
        assert active == (r['status']!='skipped'), (i,r)
        if active:
            assert int(r['send']) == max(at,barrier), (i,r,at,barrier)
        resolved.append(int(r['finish']) if active else barrier)


def compare(case, graph, flags):
    path = out/f'{case}.json'
    path.write_text(json.dumps(graph))
    ref = None
    for engine in ['reference','physical','exact']:
        job = out/f'{case}-{engine}'
        cmd = [root/'servefold','flow',path,'--out',job,'--engine',engine,'--events',*flags]
        proc = subprocess.run(list(map(str,cmd)),capture_output=True,timeout=40)
        if proc.returncode:
            raise ValueError((cmd,proc.stderr[-1400:]))
        stat = json.loads(proc.stdout)['native']
        with (job/'tasks.csv').open() as f:
            verify(graph,list(csv.DictReader(f)))
        sig = [hashlib.sha256((job/k).read_bytes()).hexdigest() for k in ('tasks.csv','events.txt')]
        vals = {k:stat[k] for k in 'done steps activated skipped_tasks generated computed hit initial_hits task_late task_failures preempt p90_ttft p90_e2e min_free peak_live virtual_ns'.split()}
        if ref is None:
            ref = sig,vals
        assert ref == (sig,vals),(case,engine,ref,sig,vals)
    print(json.dumps(dict(case=case,rows=len(graph),flags=flags,hist=sig,iterations=stat['iterations'],**vals)),flush=True)


for b in (1,2):
    compare(f'sample{b}',json.loads((root/'examples/tasks.json').read_text()),['--pages',7,'--budget',40,'--chunk',16,'--batch',b,'--priority'])
for case in range(int(sys.argv[2]) if len(sys.argv)>2 else 12):
    graph = []
    for i in range(48):
        p = rng.randrange(1,108)
        deps = [dict(id=j,when=rng.choice(['done','ok','fail','late','on_time']),delay_ns=rng.randrange(16)*1000000)
                for j in rng.sample(range(i),0 if i<13 else rng.randrange(1,4))]
        graph.append(dict(tenant=str(i%3),priority=rng.randrange(4),age_ns=rng.randrange(100)*1000000,
                          boost=rng.randrange(4),failed=i%4==2,slo_ns=200000000,release_ns=i%7*5000000,
                          after=deps,input_length=p,output_length=rng.randrange(1,32),
                          prefix=[rng.randrange(2) for _ in range(p//16)],join='any' if i%3 else 'all'))
    flags = ['--batch',7,'--budget',48,'--pages',9+case%35]
    if case%5:flags+=['--priority']
    if case%2:flags+=['--reclaim','head']
    if case%4>1:flags+=['--decode-first']
    if case%3==0:flags+=['--fair-chunk',3]
    if case%3==1:flags+=['--chunk',15,'--surge','7,73,64']
    if case%7<2:flags+=['--clock','stages']
    compare(case,graph,flags)
