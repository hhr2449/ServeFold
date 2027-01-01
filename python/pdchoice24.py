"""Select the smallest worker count meeting both deadlines for every request."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from entry24 import run
from pdcompare24 import compare, need

MENU = {'p1d1': (1,1), 'p1d2': (1,2), 'p2d1': (2,1)}


def decision(results, first, end):
    good = [n for n, r in results.items() if r['max_ttft_ns'] <= first and r['max_e2e_ns'] <= end]
    least = min((sum(MENU[n]) for n in good), default=None)
    return dict(workers=least, feasible=good, optima=[n for n in good if sum(MENU[n])==least])


def study(folder, dest, first, end, modes):
    need(first > 0 and end > 0, 'positive deadlines required')
    sources=json.loads((folder/'sha256.json').read_bytes())
    for name in ['base',*MENU]:
        path=folder/(name+'.json')
        need(hashlib.sha256(path.read_bytes()).hexdigest()==sources[name], 'changed fixture '+name)
    c=json.loads((folder/'base.json').read_bytes())
    dest.mkdir()
    results={'aisim':{}}
    for mode in modes:
        results[mode]={}
        for name,(np,nd) in MENU.items():
            case=dict(c,p=c['p']*np,d=c['d']*nd,d_reservation=mode,
                      slo=dict(ttft_ns=first,e2e_ns=end))
            config=dest/f'{mode}-{name}.json'
            out=config.with_suffix('')
            config.write_text(json.dumps(case,indent=2)+'\n')
            run(config,out)
            pair=compare(out,folder/(name+'.json'))
            (out.parent/(out.name+'.pair.json')).write_text(json.dumps(pair,indent=2)+'\n')
            need(not pair['aisim']['gate_misses'], 'different releases '+name)
            for key,arm in [('sf',mode),('aisim','aisim')]:
                people=[r[key] for r in pair['requests'].values()]
                result=dict(max_ttft_ns=max(r['ttft'] for r in people),
                            max_e2e_ns=max(r['e2e'] for r in people),passed=pair[key]['passed'],
                            dispatch=[[r['p'],r['d']] for r in people])
                need(results[arm].setdefault(name,result)==result, 'inconsistent external receipt')
            need(results[mode][name]['dispatch']==results['aisim'][name]['dispatch'], 'different routes '+name)
    def pick(bound):
        return {arm:decision(cells,bound,end) for arm,cells in results.items()}
    answer=dict(schema='ServeFold.pdchoice/1', external='captured AISim 0.15.0', live=modes,
                ttft_ns=first,e2e_ns=end,cells=results,choice=pick(first),
                projected={str(t):pick(t) for t in [42000000,43200000] if t!=first})
    (dest/'choice.json').write_text(json.dumps(answer,indent=2)+'\n')
    return answer


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('fixtures',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--ttft-ns',type=int,default=42500000)
    p.add_argument('--e2e-ns',type=int,default=60000000)
    p.add_argument('--step',action='store_true',help='also compare the D step-boundary model')
    a=p.parse_args()
    answer=study(a.fixtures,a.out,a.ttft_ns,a.e2e_ns,['pages','slots']+(['step'] if a.step else []))
    print(json.dumps(answer['choice'],indent=2))
