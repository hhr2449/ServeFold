"""Expose PD page queues alongside study.request_data's simultaneous contenders."""
from bisect import bisect_right
from collections import defaultdict
import argparse,json
from pathlib import Path


def page_waits(arm, hops, rows, topology):
    """Resolve ready→setup→queue→service for one logical request from audit files."""
    costs=topology.read_text().split()
    setup=[int(costs[1+2*i]) for i in range(int(costs[0]))]
    dispatch={r['dispatch_id']:int(r['id']) for r in rows(arm,'dispatches')}
    owner={r['serial']:dispatch[r['id']] for r in rows(arm,'commands') if r['kind']=='pd'}
    by_link=defaultdict(list)
    for h in rows(arm,'hops'):
        if h['serial'] in owner:
            by_link[h['link']].append(h)
    waits=[]
    for h in hops:
        if h['serial'] not in owner: continue
        link=h['link']
        start=int(h['start_ns'])
        eligible=int(h['ready_ns'])+setup[int(link)]
        queue=by_link[link]
        first=bisect_right(queue,eligible,key=lambda x:int(x['end_ns']))
        blockers=[]
        cursor=eligible
        for q in queue[first:]:
            if cursor>=start: break
            lo=max(int(q['start_ns']),eligible)
            hi=min(int(q['end_ns']),start)
            if lo!=cursor or hi<=lo: raise ValueError('missing PD page service during wait')
            blockers.append(dict(logical=owner[q['serial']],serial=int(q['serial']),
                                 part=int(q['part']),start_ns=lo,end_ns=hi))
            cursor=hi
        if cursor!=start: raise ValueError('unaccounted PD queue interval')
        waits.append(dict(serial=int(h['serial']),part=int(h['part']),ordinal=int(h['ordinal']),
                          link=int(link),ready_ns=int(h['ready_ns']),setup_ns=setup[int(link)],
                          queue_ns=start-eligible,start_ns=start,end_ns=int(h['end_ns']),
                          blockers=blockers))
    return waits


def main():
    import study
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    parser.add_argument('run')
    parser.add_argument('logical_id',type=int)
    parser.add_argument('--branch',choices=['base','changed'])
    args=parser.parse_args()
    run=json.loads((args.root/'study.json').read_text())['runs'][args.run]
    if 'pd_pages' not in run: raise ValueError('expected a page arbitration study')
    arm=args.root/'results'/args.run
    if args.branch: arm/=args.branch
    data=study.request_data(arm,args.logical_id)
    topology=args.root/run['topology'].removeprefix('paths:')
    waits=page_waits(arm,data['hops'],study.rows,topology)
    print(json.dumps(dict(logical_id=args.logical_id,policy=run['pd_pages'],
                          joint=data['slo'],simultaneous_slices=len(data['competing']),
                          pd_pages=waits),indent=2))


if __name__=='__main__': main()
