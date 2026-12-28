"""Closed-loop WEKA and Ouro uses only the installed ServeFold SDK and stdlib."""
import argparse
import csv
from pathlib import Path
import runpy
import servefold as sf

lib=runpy.run_path(str(Path(__file__).with_name('study.py')))
load,save,digest,rows,write_rows=[lib[k] for k in ('load','save','digest','rows','write_rows')]

def agent_score(folder,src):
    ids=rows(src/'ids.csv')
    graph=load(src/'graph.json')['after']
    requests={int(x['id']):x for x in rows(folder/'requests.csv')}
    decisions={int(x['id']):x for x in rows(folder/'decisions.csv')}
    if set(requests)!=set(range(len(ids))) or decisions.keys()!=requests.keys():
        raise ValueError('agent identity mismatch')
    releases=[int(x['root_ns']) for x in ids]
    for parent,child,gap in graph:
        releases[child]=max(releases[child],int(requests[parent]['finish'])+gap)
    play={}
    for i,rec in enumerate(ids):
        r=requests[i]
        a=decisions[i]
        t=releases[i]
        if int(r['send'])!=t or int(a['send_ns'])!=t or r['instance']!=a['actual_instance']:
            raise ValueError(f'edge violated: {i}, expected {t}, got {r["send"]}')
        item=play.setdefault(rec['play'],dict(jobs=0,completion_ns=0,service_sum_ns=0))
        item['jobs']+=1
        item['completion_ns']=max(item['completion_ns'],int(r['finish']))
        item['service_sum_ns']+=int(r['finish'])-t
    stats=load(folder/'metrics.json')
    if max(v['completion_ns'] for v in play.values())!=stats['flow_end_ns']:
        raise ValueError('workflow end differs from last completion')
    return dict(plays=play,**{k:stats[k] for k in ('slo_good','preempt','flow_end_ns','p90_e2e_ns','computed') if k in stats},
                hit=sum(int(x['hit']) for x in requests.values()),work=sum(int(x['computed']) for x in requests.values()))

def agent(src,out):
    meta=load(src/'agent.json')
    if any(digest(src/f)!=h for f,h in meta['input'].items()):
        raise ValueError('agent input changed')
    run=lib['run_study'](src/'trace.csv',out,2,graph=src/'graph.json',control=True)
    report={p['name']:agent_score(out/'cells'/p['name'],src) for p in lib['POLICIES']}
    report['control']=lib['audit_control'](out,src/'ids.csv')
    if run['intervention']['status']=='complete':
        for arm in ('same','alternate'):
            report[arm]=agent_score(out/'control'/arm,src)
    save(out/'closure.json',report)
    print({k:(r.get('flow_end_ns'),r.get('work'),r.get('slo_good')) for k,r in report.items()})

def rl(out):
    root=lib['SDK']/'examples'
    groups=runpy.run_path(str(root/'online20/groups.py'))
    groups['main'](out,modes=('lane','rank'))
    table=[]
    for rec in rows(out/'results.csv'):
        case=f"{rec['mode']}-{rec['route']}"
        by_group={}
        for x in rows(out/case/'groups.csv'):
            g,slot=int(x['group_index']),int(x['generation'])
            by_group.setdefault(g,{})[slot]=int(x['finish_ns'])
        if set(by_group)!=set(range(256)) or any(set(v)!=set(range(8)) for v in by_group.values()):
            raise ValueError('incomplete group')
        finishes=[max(by_group[g].values()) for g in range(256)]
        if max(finishes)!=int(rec['drain_ns']):
            raise ValueError('group end mismatch')
        table.append(dict(case=case,groups=len(finishes),p90_group_end_ns=sorted(finishes)[230],
                          last_group=finishes.index(max(finishes)),drain_ns=max(finishes),
                          blocking_ns=int(rec['blocking_sample_ns']),request_p90_ns=int(rec['p90_e2e_ns'])))
    write_rows(out/'closure.csv',table)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('kind',choices=['agent','rl'])
    p.add_argument('out',type=Path)
    p.add_argument('--input',type=Path)
    a=p.parse_args()
    if a.kind=='rl':
        rl(a.out.resolve())
    elif a.input:
        agent(a.input.resolve(),a.out.resolve())
    else:
        p.error('agent requires --input')
