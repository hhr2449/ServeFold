"""Explain J1 transfer effects by replaying two observed assignment histories offline."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from j1_23 import parameters, number
from workload import digest, inspect
from j1_23 import normalize_csv
from api18 import load_config

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / 'bin/explain23'
CELLS = ('off', 'posthoc_off_routes_on_link', 'posthoc_on_routes_off_link', 'on')
PAIRS = dict(direct_old=(0,1), feedback_on=(1,3), feedback_off=(0,2),
             direct_new=(2,3), total=(0,3))


def _save(path, obj):
    path.write_text(json.dumps(obj, indent=2)+'\n')


def _effects(values):
    delta = {k: values[b]-values[a] for k,(a,b) in PAIRS.items()}
    delta['interaction'] = delta['direct_new']-delta['direct_old']
    return delta


def _relabel(path):
    # J1's callback is an implementation detail. Never describe it as a policy here.
    with path.open() as f:
        rows = csv.DictReader(f)
        header, data = rows.fieldnames, list(rows)
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, header)
        w.writeheader()
        for row in data:
            row.update(proposed_instance='', action='posthoc_fixed')
            w.writerow(row)


def _cell(root, name, n, slo):
    path = root/name
    recorded = name.startswith('posthoc_')
    if recorded:
        _relabel(path/'decisions.csv')
    raw = json.loads((path/'summary.json').read_bytes())
    with (path/'requests.csv').open() as f:
        rows = []
        for i,r in enumerate(csv.DictReader(f)):
            if int(r['id'])!=i or int(r['attempt'])!=0:
                raise ValueError('expected unique physical J1 request order')
            t = int(r['arrival_ns'])
            first, end = int(r['first_ns'])-t, int(r['finish_ns'])-t
            ok = r['status']=='ok'
            hit = ok and first<=slo['ttft_ns'] and end<=slo['e2e_ns']
            rows.append(dict(arrival=t, instance=int(r['instance']), status=r['status'],
                             ttft_ns=first if ok else None, e2e_ns=end if ok else None, good=int(hit)))
    if len(rows)!=n or raw['requests']!=n:
        raise ValueError('request denominator changed')
    good = sum(r['good'] for r in rows)
    complete = raw['completed']==n
    m = {k:raw[k] for k in ('drained_ns','computed','hit_tokens','preemptions','transfers','paid_bytes')}
    m['good'] = good
    if complete:
        for k in ('ttft_ns','e2e_ns'):
            m['sum_'+k] = sum(r[k] for r in rows)
    summary = dict(role='posthoc_fixed' if recorded else 'observed_policy', deployment_candidate=False,
                   route_source='off' if name in CELLS[:2] else 'on',
                   link=name in (CELLS[1], CELLS[3]), completed=raw['completed'],
                   complete=complete, meets_slo=complete and 100*good>=slo['required_percent']*n,
                   metrics=m, requests_sha256=digest(path/'requests.csv'),
                   decisions_sha256=digest(path/'decisions.csv'))
    _save(path/'summary.json',dict(raw, explanation_only=True, assignment=summary['role'],
                                    deployment_candidate=False))
    return rows, summary


def _report(out, n, slo, external):
    cells = {}
    groups = []
    for name in CELLS:
        rows, cells[name] = _cell(out,name,n,slo)
        groups.append(rows)
    valid = all(x['complete'] for x in cells.values())
    flips = {k:dict(recovered=[],new_miss=[]) for k in PAIRS}
    changed = []
    with (out/'people.csv').open('x', encoding='utf-8', newline='') as f:
        for i,rows in enumerate(zip(*groups)):
            a,b,c,d = rows
            if len({r['arrival'] for r in rows})!=1 or a['instance']!=b['instance'] or c['instance']!=d['instance']:
                raise ValueError('fixed replay changed arrival or assignment')
            if a['instance']!=d['instance']:
                changed.append(i)
            row = dict(id=i,request_id=external[i] if external else '',arrival_ns=a['arrival'],
                       off_instance=a['instance'],on_instance=d['instance'])
            for tag,item in zip(('off','fixed_off_on','fixed_on_off','on'),rows):
                for key in ('status','ttft_ns','e2e_ns','good'):
                    row[tag+'_'+key] = item[key]
            if valid:
                hits = _effects([r['good'] for r in rows])
                for k,x in hits.items():
                    row['delta_good_'+k] = x
                    if k in flips and x:
                        flips[k]['recovered' if x>0 else 'new_miss'].append(i)
            if not i:
                writer = csv.DictWriter(f, list(row))
                writer.writeheader()
            writer.writerow(row)
    delta = None
    if valid:
        delta = {m:_effects([cells[x]['metrics'][m] for x in CELLS]) for m in cells['off']['metrics']}
    return dict(schema='ServeFold.explain23/1', use='posthoc_explanation_only',
                deployment_candidates=[], status='complete' if valid else 'incomplete_no_decomposition',
                requests=n, slo=slo, required=(slo['required_percent']*n+99)//100,
                cells=cells, rerouted=changed, first_rerouted=changed[0] if changed else None,
                effects=delta, flips=flips if valid else None, people_sha256=digest(out/'people.csv'))


def run(config, out):
    """Run four diagnostic cells in a fresh directory. No assignment input or deployment output."""
    config, out = Path(config).resolve(), Path(out).resolve()
    cfg = load_config(config)
    slo = cfg.pop('slo')
    if set(slo)!={'ttft_ns','e2e_ns','required_percent'}:
        raise ValueError('slo needs ttft_ns, e2e_ns, required_percent')
    for key in ('ttft_ns','e2e_ns'):
        number(slo[key],0,2**63-1)
    number(slo['required_percent'],1,100)
    if set(cfg)-{'pool','route','model','trace','transfer','cache'}:
        raise ValueError('explain23 accepts only a base J1 policy, no external actions')
    if cfg.get('model','position')!='position':
        raise ValueError('explain23 supports only the position clock')
    if cfg.get('transfer',{}).get('ns_per_page',0)<=0:
        raise ValueError('provide a positive transfer.ns_per_page for the on endpoint')
    src = (config.parent/cfg['trace']).resolve()
    out.parent.mkdir(parents=True,exist_ok=True)
    external = []
    origin = 0
    with TemporaryDirectory(dir=out.parent) as tmp:
        trace = src
        if src.suffix=='.csv':
            trace, ids, origin = normalize_csv(src,tmp)
            with ids.open(encoding="utf-8",newline="") as f:
                external = [r['external_id'] for r in csv.DictReader(f)]
        elif src.suffix!='.kvt':
            raise ValueError('expected .csv or .kvt')
        meta = inspect(trace)
        if not meta['apc'] or meta['tree_rows']:
            raise ValueError('expected external J1 APC requests')
        n = meta['requests']
        payload = parameters(cfg,n)
        identity = dict(config=digest(config),source=digest(src),trace=digest(trace),binary=digest(BINARY),
                        scorer=digest(Path(__file__)),origin_ns=origin)
        p = subprocess.run([BINARY,trace,out],input=payload,text=True,capture_output=True)
        if p.returncode:
            raise ValueError(p.stderr.strip())
        if src.suffix=='.csv':
            identity.update(ids=digest(ids))
            ids.rename(out/'ids.csv')
    result = _report(out,n,slo,external)
    result['identity'] = identity
    _save(out/'explanation.json',result)
    return result


def cli(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('config',type=Path)
    p.add_argument('out',type=Path)
    args = p.parse_args(argv)
    print(json.dumps(run(args.config,args.out)))


if __name__=='__main__':
    cli(sys.argv[1:])
