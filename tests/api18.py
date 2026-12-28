"""Public CLI, SDK and independent arithmetic checks for service metrics."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/'python'))
import servefold

examples = root/'examples/api18'
with tempfile.TemporaryDirectory() as work:
    w = Path(work)
    trace = w/'input.csv'
    trace.write_text('arrival_ns,input_length,output_length\n0,2,3\n20,2,1\n')
    worker = dict(pages=2, batch=1, launch_ns=1, token_ns=0)
    config = dict(kind='pd', pool=dict(prefill=[dict(worker, budget=2, chunk=2)], decode=[worker],
                  setup_ns=0, page_ns=2, release='page', route='rr', reuse=False),
                  slo=dict(tpot_ms=0.00000549, min_rate=0.5))
    # First output after 1 + (1 + 2) ns. Two ns on the link and 4 + 5 ns
    # for the remaining tokens. The singleton starts after both workers drain.
    metrics = servefold.simulate(config, trace, w/'one')['metrics']
    assert metrics['slo_good'] == 1 and metrics['feasible']
    assert metrics['p50_e2e_ns'] == 4 and metrics['p99_e2e_ns'] == 15
    assert metrics['tpot_samples'] == 1 and metrics['p90_tpot_ns'] == 5.5
    assert metrics['gpu_ns'] == 48 and metrics['utilization'] == 17/48
    config['slo']['p90_tpot_ms'] = 0.00000549
    assert servefold.search(config, trace, w/'none')['decision'] == 'infeasible'
    result = servefold.search(examples/'pd-search.json', out=w/'split')
    assert result['cells'] == 4 and result['best']['gpus'] == 2
    assert json.loads((w/'split/000003/metrics.json').read_text())['status'] == 'gpu_limit'
    pd = servefold.simulate(examples/'pd.json', out=w/'pd')['metrics']
    assert pd['tp'] == 2 and pd['gpus'] == 8 and pd['network_bytes'] == 16*4194304
    cmd = [sys.executable, '-B', root/'servefold', 'search', '--config', examples/'search.json',
           '--out', w/'search']
    r = json.loads(subprocess.check_output(cmd))
    assert r['cells'] == 12 and r['best']['gpus'] == 4 and r['best']['pages'] == 48
    live = servefold.simulate(examples/'live.json', out=w/'live')['metrics']
    assert live['tool_timeouts'] == 1 and live['network_pages'] == 4
    print('configuration API checks passed')

with tempfile.TemporaryDirectory() as work:
    w = Path(work)
    config = json.loads((examples/'frontier.json').read_text())
    trace = examples.parent/'live18/requests.csv'
    compact = servefold.search(config,trace,w/'compact')
    full = servefold.search(config|dict(engine='kv-limit-step'),trace,w/'full')
    assert compact['pareto']==full['pareto']
    hits = 0
    for i in range(compact['cells']):
        a,b = [json.loads((w/k/f'{i:06d}'/'metrics.json').read_text()) for k in ['compact','full']]
        if a.pop('reuse_of')>=0:
            hits += 1
            base = w/'compact'/f'{i:06d}'
            assert (base/json.loads((base/'reuse.json').read_text())['records']).is_file()
        a.pop('actors_used')
        assert a|dict(engine='kv-limit-step')==b
    assert hits
    print('verified representative pricing and utilization', hits)
