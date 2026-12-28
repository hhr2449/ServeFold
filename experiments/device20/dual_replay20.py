"""Replay each actual TP1 worker by observed admission round and locate the first feedback gap."""
import argparse
import csv
import json
from pathlib import Path
from estimate20 import control, digest, stamp, store, unpack


def localize(worker, name):
    ids=sorted(map(int,worker['records']))
    inverse={i:j for j,i in enumerate(ids)}
    frames=[]
    for step in worker['frames']:
        frame=dict(step)
        frame['batch']=[[inverse[i],*rest] for i,*rest in step['batch']]
        frame['preempt']=sorted(inverse[i] for i in step['preempt'])
        frames.append(frame)
    small=dict(worker, name=name, rows=[worker['rows'][i] for i in ids],
               records={str(j):worker['records'][str(i)] for j,i in enumerate(ids)}, frames=frames)
    return small,ids


def first_gap(case,workers,forecast,proposals):
    delivered={}
    for received,j,generated,keys,done in case['reports']:
        for i in done:
            assert i not in delivered
            delivered[i]=received
    assert len(delivered)==len(case['decisions'])
    for i,d in enumerate(case['decisions']):
        if d['actual']==forecast['owners'][i]:
            continue
        assert d['id']==i
        real=[[],[]]
        sim=[[],[]]
        delta=[]
        for k in range(i):
            j=forecast['owners'][k]
            assert case['decisions'][k]['actual']==j
            report=delivered[k]-case['base']
            actual=workers[j]['records'][str(k)]['response'][-1]-case['base']
            predicted=forecast['records'][str(k)][3]
            if delivered[k]>d['sent']:
                real[j].append(k)
            if predicted>d['planned']-case['base']:
                sim[j].append(k)
            if (k in real[j])!=(k in sim[j]):
                delta.append(dict(id=k,instance=j,measured_finish=actual,visible=report,
                                  predicted_finish=predicted))
        proposal=proposals[i]
        assert int(proposal['id'])==i and int(proposal['actual_instance'])==forecast['owners'][i]
        predicted_load=list(map(len,sim))
        assert d['active']==list(map(len,real))
        assert int(proposal['unfinished_before'])==predicted_load[forecast['owners'][i]]
        return dict(id=i,planned=d['planned']-case['base'],sent=d['sent']-case['base'],
                    actual=d['actual'],predicted=forecast['owners'][i],actual_load=d['active'],
                    predicted_load=predicted_load,actual_prefix=d['visible'],
                    predicted_target_prefix=int(proposal['visible_prefix_pages']),delta=delta)


def replay(exe,step_seal,route_seal,archive,out):
    steps=json.loads((step_seal/'seal.json').read_text())
    routes=json.loads((route_seal/'seal.json').read_text())
    assert digest(exe)==steps['binary']
    assert digest(step_seal/'unit.bin')==steps['files']['unit.bin']
    assert routes['table']==steps['files']['step.bin']==digest(step_seal/'step.bin')
    assert digest(route_seal/'forecast.json')==routes['plan']
    plan=json.loads((route_seal/'forecast.json').read_text())
    data=unpack(archive)
    aliases=data['done']['aliases']
    assert len(set(aliases))==2
    out.mkdir()
    records={}
    count=rounds=matched=0
    for key,case in sorted(data.items()):
        if 'decisions' not in case:
            continue
        name=key+('-'+str(case['override']) if case['override'] is not None else '')
        rel=name+'/decisions.csv'
        assert digest(route_seal/rel)==routes['files'][rel]
        with (route_seal/rel).open() as f:
            proposals=list(csv.DictReader(f))
        workers=[data[key+'-'+a] for a in aliases]
        checks=[]
        for j,w in enumerate(workers):
            small,ids=localize(w,f'{key}-w{j}')
            assert all(case['decisions'][i]['actual']==j for i in ids)
            assert all(w['records'][str(i)]['enqueue_start']>=case['decisions'][i]['sent'] for i in ids)
            diag=control(exe,out,small,step_seal/'unit.bin')
            checks.append(dict(local_to_global=ids,**diag))
            count+=len(ids)
            rounds+=diag['steps']
            matched+=diag['matching_records']
        gap=first_gap(case,workers,plan[name],proposals)
        records[key]=dict(workers=checks,first_route_gap=gap)
        print(key,[c['first_diff'] is None for c in checks],gap)
    store(out/'report.json',dict(generated=stamp(),archive=digest(archive),exe=digest(exe),
           step_seal=digest(step_seal/'seal.json'),route_seal=digest(route_seal/'seal.json'),
           rounds=rounds,requests=count,matched=matched,results=records))
    print('worker steps',rounds,'matching records',matched,'of',count)
    assert count==matched and all(not c['first_diff'] for x in records.values() for c in x['workers'])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for arg in ('exe','step_seal','route_seal','archive','out'):
        parser.add_argument(arg,type=Path)
    replay(**vars(parser.parse_args()))
