"""Falsify fixed-send replay using the factual dispatch sequence of a closed WEKA run."""
import csv
import hashlib
import json
from pathlib import Path
import sys
import servefold as sf


def read(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def requests(path, order):
    result={}
    for r in read(path/'requests.csv'):
        i=order[int(r.pop('id'))]
        if i in result:
            raise ValueError('duplicate identity')
        result[i]={k:int(v) for k,v in r.items()}
    if set(result)!=set(order):
        raise ValueError('missing identity')
    return result


def score(req, graph, ids):
    release=[int(r['root_ns']) for r in ids]
    witness=[None]*len(ids)
    broken=0
    for a,b,dt in graph:
        ready=req[a]['finish']+dt
        if ready>release[b]:
            release[b]=ready
            witness[b]=ids[a]['external_id']
        broken+=ready>req[b]['send']
    shifts=[]
    good=0
    for i,t in enumerate(release):
        r=req[i]
        if t!=r['send']:
            shifts.append(dict(id=i,external=ids[i]['external_id'],parent=witness[i],
                               send_ns=r['send'],ready_ns=t,late_ns=r['send']-t))
        good+=r['first']-r['send']<=250_000_000 and r['finish']-r['send']<=5_000_000_000
    shifts.sort(key=lambda x:(x['send_ns'],x['id']))
    return dict(early=sum(x['late_ns']<0 for x in shifts),late=sum(x['late_ns']>0 for x in shifts),
                violations=broken,good=good,end_ns=max(r['finish'] for r in req.values()),
                computed=sum(r['computed'] for r in req.values()),displaced=shifts)


def main(src,root,out):
    meta=json.loads((src/'agent.json').read_bytes())
    if any(digest(src/k)!=v for k,v in meta['input'].items()):
        raise ValueError('changed input')
    base=root/'cells/kv'
    closed=root/'control/alternate'
    for folder in (base,closed):
        if json.loads((folder/'run.json').read_bytes())['trace_sha256']!=digest(src/'trace.csv'):
            raise ValueError('changed recorded trace')
    actions=read(base/'decisions.csv')
    order=[int(x['id']) for x in actions]
    raw=read(src/'trace.csv')
    ids=read(src/'ids.csv')
    original=list(range(len(ids)))
    if sorted(order)!=original or [int(x['dispatch_id']) for x in actions]!=original:
        raise ValueError('not a dispatch permutation')
    override,=[x for x in read(closed/'decisions.csv') if x['action']=='override']
    cut=int(override['id'])
    target=int(override['actual_instance'])
    graph=json.loads((src/'graph.json').read_bytes())['after']
    out.mkdir(parents=True,exist_ok=True)
    src2=out/'frozen.csv'
    with src2.open('w',newline='') as f, (out/'order.csv').open('w',newline='') as m:
        w=csv.DictWriter(f,fieldnames=raw[0].keys())
        w.writeheader()
        names=csv.writer(m)
        names.writerow(['frozen_id','original_id','external_id'])
        for j,i in enumerate(order):
            w.writerow(dict(raw[i],arrival_ns=actions[j]['send_ns']))
            names.writerow([j,i,ids[i]['external_id']])
    config=json.loads((base/'config.json').read_bytes())
    config.pop('interaction')
    truth=requests(base,original)
    alt=requests(closed,original)
    def replay(name,forced=None):
        folder=out/name
        if not folder.exists():
            sf.online(config,trace=src2,out=folder,override=forced)
        if json.loads((folder/'run.json').read_bytes())['trace_sha256']!=digest(src2):
            raise ValueError('stale replay')
        return requests(folder,order)
    factual=replay('base')
    if factual!=truth:
        i=next(i for i in order if truth[i]!=factual[i])
        raise ValueError((i,'factual diverges',truth[i],factual[i]))
    changed=replay('alt',dict(id=order.index(cut),instance=target))
    result={name:score(data,graph,ids) for name,data in
            [('base',truth),('closed',alt),('frozen',changed)]}
    assert not result['base']['displaced'] and not result['closed']['displaced']
    assert changed[cut]['instance']==target==alt[cut]['instance']
    result.update(id=cut,external_id=ids[cut]['external_id'],replacement=target,frozen_id=order.index(cut),
        differing_from_closed={k:sum(alt[i][k]!=changed[i][k] for i in order) for k in alt[cut]},
        inputs=dict(original=digest(src/'trace.csv'),frozen=digest(src2),graph=digest(src/'graph.json')))
    (out/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
    for name in ('base','closed','frozen'):
        print(name,{k:v for k,v in result[name].items() if k!='displaced'})
    print(result['frozen']['displaced'][:1],result['differing_from_closed'])


if __name__=='__main__':
    main(*[Path(x).resolve() for x in sys.argv[1:]])
