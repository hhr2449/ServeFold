"""Generate a live24 sensitivity study. Never prices an actual online deployment."""
import argparse,json,sys
from pathlib import Path
if __name__=="__main__":sys.path.insert(0,str(Path(__file__).resolve().parent))
from device24 import quote

def project(profile,target,tokens=400,method="staged",first_token="P",d_reservation="pages",y_at_ns=0):
    """Vary resource ownership at equal isolated times for four requests."""
    if first_token not in ("P","D"):raise ValueError("expected first_token P or D")
    if d_reservation not in ("pages","slots","step"):raise ValueError("expected pages, slots or step")
    if type(y_at_ns) is not int or not 0<=y_at_ns<800_000_000:
        raise ValueError("Y must arrive before W at 800000000 ns")
    p=quote(profile,target,dict(role="P",tokens=tokens,method=method))
    if p["status"]!="priced":return p
    d=quote(profile,target,dict(role="remote",tokens=tokens,method=method))
    if d["status"]!="priced":return d
    a=p["ns"];b=d["ns"]
    prompt=tokens+target["suffix"]
    pages=(prompt+target["page"]-1)//target["page"]
    suffix_rounds=target["outputs"]-1
    rounds=suffix_rounds+int(first_token=="D")
    # A single-width experiment. Native occupancy includes the suffix page.
    total=p["service_ns"]+d["service_ns"]-b["release"]
    work=sum(b[x] for x in ("verify","publish","register","first"))
    cases={};charges={}
    for owner in ("outlet","decoder","serial"):
        rate,left=divmod(b["transfer"],pages)
        if owner=="decoder":
            each,residue=divmod(b["decode"]+work,rounds)
            extra=0
        else:
            each,residue=divmod(b["decode"],suffix_rounds)
            extra=work-(rounds-suffix_rounds)*each
            if extra<0:return dict(status="refused",reason="negative_connector_residual")
        setup=a["tail"]+a["pack"]+left+residue+extra
        # FIFO only serializes the per-page service. Setup can overlap.
        if owner=="serial":rate,setup=divmod(setup+rate*pages,pages)
        if min(a["prefill"],each,rate)<1 or max(a["prefill"],each,rate,setup)>10**9:
            return dict(status="refused",reason="unsupported_live24_clock")
        assert a["prefill"]+setup+rate*pages+each*rounds==total
        first=a["prefill"] if first_token=="P" else total-suffix_rounds*each
        charges[owner]=dict(first_ns=first,p_ns=a["prefill"],outlet_ns=setup+rate*pages,decoder_ns=each*rounds,
                            remainder_ns=residue,setup_ns=setup,serialized_ns=rate*pages,isolated_last_ns=total)
        if first_token=="D":charges[owner]["first_error_ns"]=first-(total-b["decode"])
        cap=target["usable_pages"];q=target["budget"]
        jobs=[dict(id=i,p=prompt,d=target["outputs"]) for i in ("X","Y","Z","W")]
        jobs[1]["tools"]=[dict(server=0,duration_ns=5_000_000)]
        if y_at_ns:jobs[1]["floor_ns"]=y_at_ns
        jobs[2]["parents"]=[dict(id="Y")]
        jobs[3]["floor_ns"]=800_000_000
        cases[owner]=dict(schema="ServeFold.live24/1",source=f"synthetic component sensitivity only, {method}, {owner}, {p['source']}",
            p=[[cap,1,a["prefill"],0,q,q]],d=[[cap,1,each,0]],
            wire=dict(page_bytes=target["page_bytes"],ns_per_page=rate,setup_ns=setup,policy="fifo"),
            slo=dict(ttft_ns=600_000_000,e2e_ns=800_000_000),requests=jobs)
        if first_token=="D":cases[owner]["first_token"]="D"
        if d_reservation!="pages":cases[owner]["d_reservation"]=d_reservation
    return dict(status="synthetic",method=method,source=p["source"],tokens=tokens,measured_online=False,
                P=p,remote=d,connector_ns=work,post_last_excluded_ns=b["release"],
                packet_bytes=d["bytes"],native_bytes=pages*target["page_bytes"],charges=charges,cases=cases)

def cli(argv):
    ap=argparse.ArgumentParser(description=__doc__)
    load=lambda x:json.loads(Path(x).read_bytes())
    ap.add_argument("profile",type=load);ap.add_argument("target",type=load)
    ap.add_argument("new_dir",type=Path);ap.add_argument("--tokens",type=int,default=400)
    ap.add_argument("--method",choices=["staged","pooled"],default="staged")
    ap.add_argument("--first-token",choices=("P","D"),default="P")
    ap.add_argument("--d-reservation",choices=("pages","slots","step"),default="pages")
    ap.add_argument("--y-at-ns",type=int,default=0)
    args=ap.parse_args(argv)
    result=project(args.profile,args.target,args.tokens,args.method,args.first_token,args.d_reservation,args.y_at_ns)
    if result["status"]!="synthetic":
        print(json.dumps(result));return 0
    args.new_dir.mkdir()
    cases=result.pop("cases")
    for name,doc in (cases|dict(prices=result)).items():
        with (args.new_dir/(name+".json")).open("x",encoding="utf8") as f:json.dump(doc,f,indent=2)
    print(json.dumps(result))
    return 0
if __name__=="__main__":raise SystemExit(cli(sys.argv[1:]))
