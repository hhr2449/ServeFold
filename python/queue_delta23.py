"""Read a completed diagnose23 directory and explain earlier changes in the observed queues."""
import argparse
import csv
import hashlib
import json
from pathlib import Path


def _bound(path, expected):
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=expected:
        raise ValueError(f'evidence changed: {path.name}')
    return data


def _table(path, expected):
    import io
    return list(csv.DictReader(io.StringIO(_bound(path,expected).decode('utf-8'))))


def _arm(path, hashes, people):
    def read(name):
        return _table(path/name,hashes[name])
    requests=read('requests.csv')
    dispatch=read('decisions.csv')
    views=read('views.csv')
    flows={int(r['id']):r for r in read('transfers.csv')}
    if not len(requests)==len(dispatch)==len(people) or len(views)%len(people):
        raise ValueError('incomplete request, dispatch or view data')
    observations={}
    for i,r in enumerate(dispatch):
        if int(r['dispatch_id'])!=i or int(r['id'])!=i or int(requests[i]['id'])!=i:
            raise ValueError('expected exogenous physical dispatch order')
        if r['sample_ns']!=r['send_ns'] or r['actual_instance']!=requests[i]['instance']:
            raise ValueError('expected current dispatch state and actual assignment')
    for v in views:
        observations.setdefault(int(v['dispatch_id']),[]).append(v)
    return requests, dispatch, observations, flows


def _visible(arm, i):
    requests,dispatch,observations,flows=arm
    d=dispatch[i]
    t=int(d['send_ns'])
    group=observations[i]
    state=[[] for _ in group]
    for j,r in enumerate(requests[:i]):
        if int(r['finish_ns'])>t:
            state[int(r['instance'])].append(j)
    workers=[]
    for k,(v,ids) in enumerate(zip(group,state)):
        if int(v['instance'])!=k or int(v['id'])!=i or int(v['time_ns'])!=t or int(v['unfinished'])!=len(ids):
            raise ValueError(f'queue and run disagree at request {i}, replica {k}')
        workers.append(dict(instance=k,unfinished=ids,visible_prefix_pages=int(v['visible_prefix_pages']),
                            free_pages=int(v['free_pages'])))
    route=int(group[0]['route'])
    if route==0:
        dest=i%len(workers)
    elif route in (2,5):
        dest=min(range(len(workers)),key=lambda k:(
            -workers[k]['visible_prefix_pages'] if route==5 else 0,len(state[k]),k))
    else:
        raise ValueError('unsupported policy in recorded study')
    if dest!=int(d['actual_instance']) or d['action']!='policy':
        raise ValueError('recorded policy does not select its observed assignment')
    return dict(send_ns=t,chosen=dest,workers=workers,route={0:'rr',2:'least',5:'kv'}[route])


def explain(path, report=None):
    """No replay. Pass report from diagnose23 before writing it, or an existing output path."""
    path=Path(path)
    if report is None:
        report=json.loads((path/'diagnosis.json').read_bytes())
    people=_table(path/'indexed.csv',report['indexed_sha256'])
    target=int(report['source']['id'])
    if any(people[target][k]!=v for k,v in report['source'].items()):
        raise ValueError('diagnosed identity is inconsistent')
    arms={key:_arm(path/key,report['matched'][report[key]],people) for key in ('off','on')}
    def person(i):
        p=people[i]
        return dict(id=i,external_id=p['external_id'],source_row=int(p['source_row']))
    first=next((i for i,p in enumerate(people[:target+1]) if p['off_instance']!=p['on_instance']),None)
    def witness(i):
        snapshots={key:_visible(arm,i) for key,arm in arms.items()}
        def placement(label):
            return {j:w['instance'] for w in snapshots[label]['workers'] for j in w['unfinished']}
        left,right=placement('off'),placement('on')
        changed=[]
        for j in sorted(left.keys()|right.keys()):
            if left.get(j)==right.get(j):
                continue
            item=person(j)
            for label,slots in [('off',left),('on',right)]:
                requests,_,_,flows=arms[label]
                row=requests[j]
                item[label]=dict(unfinished_at=slots.get(j),instance=int(row['instance']),
                                 finish_ns=int(row['finish_ns']),direct_transfer=flows.get(j))
            changed.append(item)
        return dict(request=person(i),**snapshots,changed_predecessors=changed)
    return dict(schema='ServeFold.queue_delta23/1',use='observed_history_only',deployment_candidates=[],
                first_reroute_through_target=witness(first) if first is not None else None,
                target=witness(target))


def cli(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('diagnosis',type=Path)
    args=parser.parse_args(argv)
    print(json.dumps(explain(args.diagnosis),ensure_ascii=False,indent=2))


if __name__=='__main__':
    import sys
    cli(sys.argv[1:])
