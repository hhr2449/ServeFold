"""Recompute the paired and WEKA tables from the local experiment tree."""
from pathlib import Path
import csv
import json
import sys

from native_tables import export, read, summarize
from measure import digest, stats
from workflow import collect
from aisim_task import signatures


def matched(root):
    summary=[]
    traces=[]
    def add(folder,case,tool_a,tool_b,algorithm=False):
        data=[json.loads(s) for s in (folder/'raw.jsonl').read_text().splitlines()]
        ts=read(folder/'stats.json')
        for r in data:
            path=folder/r['dest']
            assert read(path/'process.json')['exit']==0
            if algorithm:
                r.update(read(path/'process.stdout'))
                assert digest(path/'out.csv')==read(folder.parent/'single/validation.json')['csv_sha256']
            elif tool_a=='AISim':
                assert signatures(path)==read(folder.parent/'control/comparison.json')['reference']
            else:
                assert collect(path)==read(folder/'comparison.json')['reference']
        for k in ts:
            assert stats(data,k['field'])==k
        measured=[x for x in data if x['order']!='AA']
        a=max(x['maxrss_kib'] for x in measured if x['method']=='A')
        b=max(x['maxrss_kib'] for x in measured if x['method']=='B')
        for t in ts:
            label=dict(window=case,A=tool_a,B=tool_b,field=t['field'])
            summary.append(dict(**label,A_ns=t['a_median'],B_ns=t['b_median'],delta_ns=t['delta'],
                                ratio=t['ratio'],noise_ns=t['noise'],AB_ns=t['order_delta']['AB'],
                                BA_ns=t['order_delta']['BA'],B_wins_AB=t['wins_B']['AB'],
                                B_wins_BA=t['wins_B']['BA'],stable=t['stable'],A_rss_kib=a,B_rss_kib=b))
            traces.extend(dict(**label,**q) for q in t['pairs'])
    for i in (0,512):
        add(root/f'az{i}-study/pairs',f'Azure {i+1}-{i+512}','AISim','F0')
    for name,variant in [('polaris0001_0','FH'),('polaris1000_0','F'),('private1','F'),('private185','F')]:
        folder=root/f'{name}-pairs'
        expected=collect(root/f'{name}-ref'/('RH' if variant=='FH' else 'R'))
        assert read(folder/'comparison.json')['reference']==expected
        add(folder,name,'BLIS-core',variant)
    for step in (1,185):
        for pair in ('C-P','P-F','P-S'):
            a,b=pair.split('-')
            add(root/f'decode-{step}'/pair,f'Math B {step}',a,b,True)
    export(root/'pairs.csv',summary)
    export(root/'pair_details.csv',traces)


def weka(root):
    dest=root/'weka'
    raw=read(dest/'comparison.json')
    assert raw['R']==raw['F']
    assert raw['RH']==raw['FH']==raw['blis-batch']
    methods=['R','F','RH','FH','blis-batch']
    if 'blis-fast' in raw:
        assert raw['blis-fast']==raw['blis-batch']
        methods.append('blis-fast')
    measures=[]
    rows=[]
    for name in methods:
        obs=collect(dest/name)
        assert obs==raw[name]
        times=read(dest/name/'process.json')
        measures.append(dict(method=name,wall_ns=times['wall_ns'],cpu_ns=times['cpu_ns'],rss_kib=times['maxrss_kib'],
                             steps=sum(c['steps'] for c in obs['cells']),preempt=sum(c['preempt'] for c in obs['cells']),
                             feasible=sum(c['pass'] for c in obs['cells']),best='/'.join(map(str,obs['best']))))
        for c in obs['cells']:
            tag='q{budget}.{lanes}.{pages}.'.format(**c)
            path=next((dest/name).glob(tag+'*.csv'))
            with path.open() as f:
                hits=sum(int(r['first'])-int(r['send'])<=2_500_000_000 for r in csv.DictReader(f))
            rows.append(dict(method=name,ok_2500ms=hits,**c))
    export(root/'weka_cost.csv',measures)
    export(root/'weka_cells.csv',rows)
    diffs=[]
    for c in raw['F']['cells']:
        tag='q{budget}.{lanes}.{pages}.'.format(**c)
        def records(folder):
            with next((dest/folder).glob(tag+'*.csv')).open() as f:
                return [{k:int(v) for k,v in r.items()} for r in csv.DictReader(f)]
        t,h=records('F'),records('FH')
        errors=[(x,y) for x,y in zip(t,h) if x!=y]
        # Earliest differing observed event across common fields, including first-admission time.
        stamps=[(min(a[k],b[k]),a['id'],k,a[k],b[k]) for a,b in errors
                for k in ('send','admit','first','finish') if a[k]!=b[k]]
        first,idx,what,left,right=min(stamps)
        diffs.append(dict(pages=c['pages'],lanes=c['lanes'],budget=c['budget'],rows=len(errors),
                          time=first,id=idx,field=what,T_ns=left,H_ns=right,
                          T_hit=t[idx]['hit'],H_hit=h[idx]['hit']))
    export(root/'weka_diff.csv',diffs)


if __name__=='__main__':
    base=Path(sys.argv[1])
    summarize(base)
    matched(base)
    weka(base)
