"""Empirical component and service ranges. Support evidence, not confidence intervals."""
import argparse,json,sys
from pathlib import Path
if __name__=="__main__":sys.path.insert(0,str(Path(__file__).resolve().parent))
from device24 import fit,quote

def cumulative(role,ns):
    if role=="P":return ns|dict(to_first=ns["prefill"],to_packet=sum(ns.values()))
    service=sum(ns.values());last=service-ns["release"]
    return ns|dict(to_first=last-ns["decode"],to_last=last,to_release=service)

def support(samples,target,query):
    profile=fit(samples)
    point=quote(profile,target,query)
    if point["status"]!="priced":return point
    role=point["role"];n=point["tokens"];lo,hi=point["bounds"]
    all_widths=point["origin"]=="pooled"
    buckets={None:[]} if all_widths else {lo:[],hi:[]}
    for row in samples["samples"]:
        key=None if all_widths else row["tokens"]
        if row["role"]!=role or key not in buckets:continue
        buckets[key].append(cumulative(role,{k:row["ns"][k] for k in point["ns"]}))
    nominal=cumulative(role,point["ns"])
    result=dict(status="empirical",quote=point,point_ns=nominal,
                samples=[dict(tokens=k,count=len(v)) for k,v in buckets.items()])
    anchors=profile["anchors"][role]
    if any(a["count"]<2 for a in anchors if all_widths or a["tokens"] in buckets):
        return result|dict(status="insufficient",reason="unreplicated_endpoint")
    endpoints=list(buckets.values())
    def bound(metric,side):
        extrema=[side(r[metric] for r in group) for group in endpoints]
        if len(extrema)==1:return extrema[0]
        v=(hi-n)*extrema[0]+(n-lo)*extrema[1]
        return (v+(hi-lo-1 if side is max else 0))//(hi-lo)
    result["range_ns"]={k:[bound(k,min),bound(k,max)] for k in nominal}
    return result

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    load=lambda x:json.loads(Path(x).read_bytes())
    for k in ("samples","target","query"):p.add_argument(k,type=load)
    print(json.dumps(support(**vars(p.parse_args(argv)))))
    return 0
if __name__=="__main__":raise SystemExit(cli(sys.argv[1:]))
