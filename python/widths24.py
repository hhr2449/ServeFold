"""Compare native pages and step reception on two simultaneous private prompts."""
import argparse
from bisect import bisect_right
import csv
import json
from pathlib import Path
from shutil import copyfile
import sys

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
import entry24
from device24 import fit, quote
from ledger24 import explain
from recommend24 import blend


def variation(samples, p_offer, d_offer, ttft, e2e):
    """Hold P fixed and interpolate only paired remote endpoint records."""
    lo,hi = d_offer["bounds"]
    groups = {}
    for r in samples["samples"]:
        if r["role"] != "remote" or r["tokens"] not in (lo,hi):
            continue
        key = (r["archive"],r["id"].rsplit("/",1)[0] if lo!=hi else r["id"])
        group = groups.setdefault(key,{})
        if r["tokens"] in group:
            return dict(status="unsupported",reason="ambiguous_endpoint_pair")
        group[r["tokens"]] = r["ns"]
    if len(groups)<2 or any(row.keys()!={lo,hi} for row in groups.values()):
        return dict(status="unsupported",reason="need_replicated_or_paired_endpoints")
    a = p_offer["ns"]
    p = a["prefill"]
    rows = []
    for g in groups.values():
        v = g[lo] if lo==hi else blend(g[lo],g[hi],d_offer["tokens"]-lo,hi-lo)["ns"]
        q = a["tail"] + a["pack"] + v["transfer"]
        f = sum(v[k] for k in ("verify","publish","register","first")) + v["decode"]%3
        rows.append((q,f,f+3*(v["decode"]//3)))
    # X and Y use identical P prices and private prompts. If Y arrives at D
    # before X starts, step admits it on receipt of X. Otherwise it waits for
    # X's last token. The following checks keep the two-case bound exact.
    slow = max(q for q,_,_ in rows)
    if any(slow>d or p+slow>q+d for q,_,d in rows):
        return dict(status="unsupported",reason="Y_may_outlast_X_in_pages_mode")
    result = dict(status="conditional",records=len(rows),fixed_P=True,
                  step_early=sum(p<=q for q,_,_ in rows),all_pairs_pass=[])
    # Cache the two possible Y offsets. Count all pairings without building
    # a Cartesian product or repeating the native run for each pair.
    offsets = {}
    for late in (False,True):
        firsts = [f + (q if late else 0) for q,f,d in rows]
        lasts = [d + (q if late else 0) for q,f,d in rows]
        critical = [max(f-ttft,d-e2e) for f,d in zip(firsts,lasts)]
        offsets[late] = ((min(firsts),max(firsts)),(min(lasts),max(lasts)),critical,sorted(critical))
    for policy in ("pages","step"):
        firsts, lasts, same, valid = [], [], 0, 0
        for i,(q,xf,xd) in enumerate(rows):
            x_end = p+q+xd
            x_ok = p+q+xf<=ttft and x_end<=e2e
            first,last,critical,ordered = offsets[policy=="step" and p>q]
            firsts.extend(x_end+t for t in first)
            lasts.extend(x_end+t for t in last)
            if x_ok:
                valid += bisect_right(ordered,-x_end)
                same += critical[i]<=-x_end
        result[policy] = dict(same_record_pass=same,pass_pairs=valid,pairs=len(rows)**2,
                              Y_first_ns=[min(firsts),max(firsts)],Y_last_ns=[min(lasts),max(lasts)])
        if valid==len(rows)**2:
            result["all_pairs_pass"].append(policy)
    return result


def scan(prices, out, widths, ttft, e2e, *, support=False):
    root, dest = Path(prices), Path(out)
    model = json.loads((root/"profile.json").read_bytes())
    target = json.loads((root/"target.json").read_bytes())
    samples = json.loads((root/"samples.json").read_bytes())
    if fit(samples) != model:
        raise ValueError("calibration does not reproduce this price table")
    if len(set(widths)) != len(widths) or min(ttft,e2e) < 0:
        raise ValueError("use distinct KV widths and nonnegative deadlines")
    dest.mkdir()
    for name in ("samples.json","profile.json","target.json"):
        copyfile(root/name,dest/name)
    template = json.loads((Path(__file__).resolve().parents[1]/"examples/f24/priced.json").read_bytes())
    results = []
    for n in widths:
        row = dict(kv=n,qualified=[],clocks={},scope="component_estimate",measured_online=False)
        results.append(row)
        offers = [quote(model,target,dict(role=r,tokens=n,wire="external")) for r in ("P","remote")]
        if not all(z["status"] == "priced" for z in offers):
            row.update(status="refused",offers=offers)
            continue
        row["origin"] = {z["role"]:z["origin"] for z in offers}
        if support:
            row["variation"] = variation(samples,*offers,ttft,e2e)
        for policy in ("pages","step"):
            stem = f"kv{n}-{policy}"
            config = dest/(stem+".json")
            folder = dest/stem
            jobs = [dict(id=user,p=n+target["suffix"],d=target["outputs"]) for user in ("X","Y")]
            c = template | dict(slo=dict(ttft_ns=ttft,e2e_ns=e2e), requests=jobs,observability="requests",
                                d_reservation=policy,p_release="step")
            config.write_text(json.dumps(c,indent=2),encoding="utf8")
            result = entry24.run(config,folder,implementation="fast")
            bill = explain(config,folder)
            with (folder/"logical.csv").open(encoding="utf8",newline="") as f:
                users = list(csv.DictReader(f))
            if result["passed"] == len(jobs):
                row["qualified"].append(policy)
            row["clocks"][policy] = dict(receipt=stem+"/receipt24.json",version=bill["version"],
                first_ns=[int(u["first_ns"]) for u in users],last_ns=[int(u["end_ns"]) for u in users],
                tightest_ns=min(min(ttft-int(u["ttft_ns"]), e2e-int(u["e2e_ns"])) for u in users))
        row["status"] = "conditional" if row["qualified"] else "none_pass"
    answer = dict(schema="ServeFold.widths24/1",profile=model["content"],ttft_ns=ttft,e2e_ns=e2e,results=results)
    (dest/"selection.json").write_text(json.dumps(answer,indent=2),encoding="utf8")
    return answer


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("prices")
    p.add_argument("new_directory")
    p.add_argument("--kv",type=int,nargs="+",default=[368,448,464,544,560])
    p.add_argument("--ttft-ns",type=int,default=900000000)
    p.add_argument("--e2e-ns",type=int,default=1100000000)
    p.add_argument("--support",action="store_true",help="also bound decisions over paired historical D clocks")
    a = p.parse_args()
    try:
        print(json.dumps(scan(a.prices,a.new_directory,a.kv,a.ttft_ns,a.e2e_ns,support=a.support),indent=2))
    except (ValueError,FileExistsError) as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
