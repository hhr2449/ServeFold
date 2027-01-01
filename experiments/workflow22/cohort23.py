"""Recheck POLARIS cold-window decisions from workflow22's standard output tables."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

REQUESTS = 'id instance send admit first finish hit preempt computed'
DISPATCH = 'id send_ns sample_ns proposed_instance actual_instance visible_prefix_pages unfinished_before'


def require(test, detail):
    if not test:
        raise ValueError(detail)


def load(path):
    return json.loads(path.read_bytes())


def _sha256(stream):
    h=hashlib.sha256()
    for block in iter(lambda:stream.read(1<<20),b''):
        h.update(block)
    return h.hexdigest()


def table(path, digest, header):
    with path.open('rb') as stream:
        require(_sha256(stream)==digest, f'{path}: digest mismatch')
    with path.open(encoding='utf8',newline='') as stream:
        reader=csv.reader(stream)
        require(next(reader,None)==header.split(), f'{path}: wrong schema')
        yield from reader


def quantile90(values):
    return sorted(values)[(9*len(values)-1)//10]


def choice(cells,field):
    eligible=[i for i,x in enumerate(cells) if x[field]]
    return min(eligible, key=lambda i:(cells[i]['fee_machine_ns'],cells[i]['end90'],i), default=None)


def window(path):
    timing=load(path/'timing.json')
    raw=(path/'decision.json').read_bytes()
    require(hashlib.sha256(raw).hexdigest()==timing['answer'], f'{path}: changed decision')
    decision=json.loads(raw)
    src=decision['source']
    lanes=src['lanes']
    require(src['kind']=='polaris' and src['detail']['width']==16 and lanes>0
            and src['speed']==1 and len(src['source'])==1, f'{path}: expected one POLARIS file')
    name,sha=next(iter(src['source'].items()))
    n=src['n']
    start=src['start']
    stride=lanes*16
    require(start>=0 and n==src['count']*16>0 and src['edges']==max(0,n-stride)*16,
            f'{path}: incorrect group size or parent count')
    identities=list(table(path/'ids.csv',src['ids'],'id external group root_ns prompt output parents'))
    require(len(identities)==n, f'{path}: missing IDs')
    groups=set()
    for i,(row,key,uid,release,p,d,parents) in enumerate(identities):
        if i%16==0:
            require(uid not in groups, f'{path}: repeated group {uid}')
            groups.add(uid)
            current=uid
        require(int(row)==i and uid==current and key==f'{uid}/{i%16}' and int(release)==0
                and min(int(p),int(d))>=1 and int(parents)==(16 if i>=stride else 0),
                f'{path}: invalid identity {i}')
    slo=decision['slo_ms']
    percent=decision['percent']
    require(1<=percent<=100 and len(slo)==2 and min(slo)>0, f'{path}: invalid SLO')
    ttft,e2e=(v*1000000 for v in slo)
    needed=(percent*n+99)//100
    capacity=n-needed
    grid=[x['cell'] for x in decision['cells']]
    require(grid and len({tuple(c) for c in grid})==len(grid), f'{path}: empty or repeated candidates')
    cells=[]
    durations=[]
    for k,c in enumerate(decision['cells']):
        d=path/f'c{k}'
        replicas=c['cell'][0]
        rows=[tuple(map(int,r)) for r in table(d/'requests.common.csv',c['requests'],REQUESTS)]
        require(len(rows)==n, f'{d}: request count')
        miss=0
        witness=None
        times=[]
        ends=[]
        for i,(row,worker,send,admit,first,end,hit,preempt,computed) in enumerate(rows):
            if i%16==0:
                release=max(ends[i-stride:i-stride+16]) if i>=stride else 0
            person=identities[i]
            require(row==i and 0<=worker<replicas and release==send<=admit<=first<=end
                    and min(hit,preempt,computed)>=0 and hit+computed>=int(person[4])+int(person[5])-1,
                    f'{d}: inconsistent parent, clock or work for ID {i}')
            times.append(end-send)
            ends.append(end)
            if first-send>ttft or end-send>e2e:
                miss+=1
                if miss==capacity+1:
                    witness=dict(id=i,external=person[1],source_row=16*start+i,ttft_ns=first-send,e2e_ns=end-send)
        seen=set()
        for r in table(d/'decisions.common.csv',c['decisions'],DISPATCH):
            i,t,s,proposed,actual,visible,load_before=map(int,r)
            require(0<=i<n and i not in seen and proposed==actual==rows[i][1]
                    and t==s==rows[i][2] and min(visible,load_before)>=0, f'{d}: inconsistent dispatch {i}')
            seen.add(i)
        require(len(seen)==n, f'{d}: missing dispatch')
        data=dict(good=n-miss,eligible=n-miss>=needed,drain=max(ends),end90=quantile90(times),
                  fee_machine_ns=replicas*max(ends))
        require(all(c[field]==v for field,v in data.items()), f'{d}: decision disagrees with delivered rows')
        cells.append(dict(**data,witness=witness,margin=n-miss-needed))
        durations.append(times)
    best=choice(cells,'eligible')
    require(best==decision['selected'], f'{path}: selection disagrees')
    setting=dict(engine=timing['engine'],binary=timing['binary'],reader=timing['reader'],cli=timing['cli'],
                 method=timing.get('method','default'),labels23=timing.get('labels23',False),
                 slo_ms=slo,percent=percent,lanes=lanes,private=src['private'],grid=grid)
    return setting,dict(source=name,sha=sha,start=start,stop=start+src['count'],answer=timing['answer'],
                        ids=src['ids'],requests=n,needed=needed,selected=best,cells=cells),durations


def combine(records,percent):
    n=sum(w['requests'] for w,_ in records)
    needed=(percent*n+99)//100
    cells=[]
    for k in range(len(records[0][0]['cells'])):
        entries=[w['cells'][k] for w,_ in records]
        good=sum(x['good'] for x in entries)
        end90=quantile90([t for _,durations in records for t in durations[k]])
        failures=[dict(source=w['source'],start=w['start'],margin=w['cells'][k]['margin'],witness=w['cells'][k]['witness'])
                  for w,_ in records if not w['cells'][k]['eligible']]
        cells.append(dict(good=good,margin=good-needed,eligible=good>=needed,every_window=not failures,
                          fee_machine_ns=sum(x['fee_machine_ns'] for x in entries),end90=end90,failures=failures))
    return dict(requests=n,needed=needed,cells=cells,pooled=choice(cells,'eligible'),each=choice(cells,'every_window'))


def run(paths,*,lock=None):
    require(len(paths)>=2,'provide at least two cold windows')
    if lock is not None:
        require(0<lock<len(paths),'lock must leave both development and evaluation windows')
    records=[]
    output={}
    for path in paths:
        settings,w,times=window(Path(path))
        if not records:output['settings']=settings
        require(settings==output['settings'],f'{path}: engine, settings or ordered grid changed')
        for old,_ in records:
            if old['sha']==w['sha']:
                require(old['stop']<=w['start'] or w['stop']<=old['start'],f'{path}: overlapping source groups')
        records.append((w,times))
        if len(records)==lock:
            output['locked']=combine(records,settings['percent'])
    output['windows']=[w for w,_ in records]
    output['all']=combine(records,settings['percent'])
    if lock is not None:
        output['lock']=lock
        rest=combine(records[lock:],settings['percent'])
        output['evaluation']=rest
        actual={}
        for key,field in [('pooled','eligible'),('each','every_window')]:
            chosen=output['locked'][key]
            oracle=rest[key]
            if chosen is None:state='both_infeasible' if oracle is None else 'miss'
            else:state='pass' if rest['cells'][chosen][field] else 'unsafe'
            actual[key]=dict(selected=chosen,state=state,oracle=oracle,
                             outcome=None if chosen is None else rest['cells'][chosen])
        output['transfer']=actual
    return output


def cli(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('windows',nargs='+',type=Path)
    p.add_argument('--out',required=True,type=Path)
    p.add_argument('--lock',type=int,help='select on this many initial windows before scoring the rest')
    a=p.parse_args(argv)
    result=run(a.windows,lock=a.lock)
    with a.out.open('x',encoding='utf8') as f:json.dump(result,f,indent=2,ensure_ascii=False)
    summary={k:result['all'][k] for k in ('requests','pooled','each')}
    if a.lock is not None:
        summary=dict(lock=a.lock,
                     locked={k:result['locked'][k] for k in ('requests','pooled','each')},
                     transfer={k:v['state'] for k,v in result['transfer'].items()},
                     hindsight=summary)
    print(json.dumps(summary))


if __name__=='__main__':
    cli()
