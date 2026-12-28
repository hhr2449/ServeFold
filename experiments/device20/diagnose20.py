"""Report the predeclared model-based boundary probes separately."""
from estimate20 import store,stamp,digest
import collections,json,sys,statistics
from pathlib import Path

def summarize(src,path):
    report=json.loads(src.read_text())
    windows=collections.defaultdict(list)
    for r in report['results']:
        name,pages=r['case'].rsplit('-',1)
        windows[name].append((int(pages),r))
    rows=[]
    for window,cases in sorted(windows.items()):
        for ref,z in sorted(cases):
            for ratio in (95,100,105):
                limit={k:z['forecast'][k]*ratio//100 for k in ['ttft90','e2e90']}
                def test(arm):
                    return sorted(c for c,x in cases if all(x[arm][k]<=v for k,v in limit.items()))
                a,p=test('measured'),test('forecast')
                rows.append(dict(window=window,reference=ref,margin_pct=ratio-100,limits=limit,actual=a,forecast=p,
                    false_accept=sorted(set(p)-set(a)),false_reject=sorted(set(a)-set(p)),
                    extra_pages=p[0]-a[0] if p and a else None))
    summary=dict(primary_slo=len(report['decisions'])//5,probe_count=len(rows),
                 false_accept=sum(len(r['false_accept']) for r in rows),
                 false_reject=sum(len(r['false_reject']) for r in rows),
                 both_feasible_different_choice=sum(r['extra_pages'] not in (0,None) for r in rows),
                 available_only_one_side=sum(bool(r['actual'])!=bool(r['forecast']) for r in rows))
    for k in ('ttft90','e2e90','tpot90','tok_s'):
        err=[abs(x['error_pct'][k]) for x in report['results']]
        summary[k]=[statistics.median(err),max(err)]
    summary['matched_steps']=sum(r['control']['steps'] for r in report['results'] if not r['control']['first_diff'])
    summary['matched_requests']=sum(r['control']['matching_records'] for r in report['results'])
    summary['forecast_divergences']=sum(r['first_planned_diff'] is not None for r in report['results'])
    print(summary)
    store(path,dict(origin=digest(src),time=stamp(),summary=summary,rows=rows))
if __name__=='__main__':summarize(*map(Path,sys.argv[1:]))
