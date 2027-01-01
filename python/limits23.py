"""Policy-independent joint deadline ceilings for cold J1 position studies."""
from pathlib import Path
import argparse
import csv
import json
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from ingest20 import MAX_TOKENS, PAGE
from experiment23 import verify23
from outcome23 import rows, scored
from api18 import load

def trace_bounds(path,budget):
    # The ingest and pack steps accept up to 16384 uint32 page labels.
    old = csv.field_size_limit()
    try:
        csv.field_size_limit(max(old,11*(MAX_TOKENS//PAGE)))
        return list(lower_bounds(rows(path),budget))
    finally:
        csv.field_size_limit(old)


def suffix(p,start,budget):
    # At least this many positions, attention pairs and causally ordered steps.
    n = p-start
    return 5000000*((n+budget-1)//budget)+40000*n+n*(p+start+1)//2


def lower_bounds(trace,budget):
    """For each cut, even a free resident prefix cannot hide later mandatory work."""
    trie = {}
    for row in trace:
        at,p,d = (int(row[k]) for k in ("arrival_ns","input_length","output_length"))
        labels = row["prefix"].split()
        if len(labels)*PAGE>p:
            raise ValueError("limits23 requires prompt-only labels")
        parent = 0
        first = 0
        depth = 0
        origin = at
        limit = min(len(labels),(p-1)//PAGE)
        for j,k in enumerate(labels):
            node = parent,int(k)
            if node not in trie:
                trie[node] = len(trie)+1,at
            parent,t = trie[node]
            if j<limit:
                time = t-at+suffix(p,j*PAGE,budget)
                if time>first:
                    first,depth,origin = time,j,t
        own = suffix(p,limit*PAGE,budget)
        if own>=first:
            first,depth,origin = own,limit,at
        rest = (d-1)*5040000+(d-1)*(2*p+d)//2
        yield dict(prefix_cut=depth,earliest_ns=origin,ttft_floor_ns=first,
                   e2e_floor_ns=first+rest,pages_required=(p+d-2)//PAGE+1)


def assess(folder,ids,bounds,slo,candidate,sink):
    name = candidate["name"]
    cap = candidate["pool"]["pages"]
    good = mandatory = avoidable_unknown = broken = 0
    reasons = dict(capacity=0,first=0,last=0)
    for row,b in zip(scored(folder,ids,slo),bounds,strict=True):
        capacity = b["pages_required"]>cap
        early = b["ttft_floor_ns"]>slo["ttft_ns"]
        late = b["e2e_floor_ns"]>slo["e2e_ns"]
        blocked = capacity or early or late
        if row["status"]=="ok":
            if capacity or row["ttft_ns"]<b["ttft_floor_ns"] or row["e2e_ns"]<b["e2e_floor_ns"]:
                raise ValueError(f"{name} request {row['id']}: trace contradicts the lower bound")
        else:
            broken+=1
        reasons["capacity"]+=capacity
        reasons["first"]+=early
        reasons["last"]+=late
        mandatory+=blocked
        good+=row["joint"]
        avoidable_unknown+=not blocked and not row["joint"]
        sink.writerow([name,row["id"],row["external_id"],row["source_row"],*b.values(),
                       int(capacity),int(early),int(late),row["ttft_ns"],row["e2e_ns"],int(row["joint"])])
    n = len(bounds)
    need = (n*slo["required_percent"]+99)//100
    ceiling = n-mandatory
    status = ("excluded" if reasons["capacity"] or ceiling<need else
              "witnessed" if good>=need and not broken else "unresolved")
    return dict(candidate=name,budget_per_step=candidate["pool"]["budget"],
                pages_per_replica=cap,requests=n,needed=need,good=good,ceiling=ceiling,
                mandatory_misses=mandatory,other_misses=avoidable_unknown,
                overlapping_reasons=reasons,status=status)


def run(study,out):
    study,out = Path(study),Path(out)
    if out.exists():
        raise FileExistsError(out)
    record = verify23(study)
    plan = load(study/"inputs.json")["plan"]
    if any(c["model"]!="position" or c.get("arrivals","external")!="external" for c in plan["candidates"]):
        raise ValueError("limits23 requires external arrivals and position prices")
    out.parent.mkdir(parents=True,exist_ok=True)
    windows = []
    with TemporaryDirectory(dir=out.parent) as tmp:
        dest = Path(tmp)/"result"
        dest.mkdir()
        for i in range(len(plan["windows"])):
            window = study/f"w{i}"
            inputs = window/"input"
            limits = {}
            cells = []
            with (dest/f"w{i}.csv").open("w",encoding="utf-8",newline="") as f:
                sink = csv.writer(f)
                sink.writerow(["candidate","id","external_id","source_row","prefix_cut","earliest_ns",
                               "ttft_floor_ns","e2e_floor_ns","pages_required","capacity_failure",
                               "first_impossible","last_impossible","ttft_ns","e2e_ns","joint"])
                for candidate in plan["candidates"]:
                    budget = candidate["pool"]["budget"]
                    if budget not in limits:
                        limits[budget] = trace_bounds(inputs/"trace.csv",budget)
                    cells.append(assess(window/"cells"/candidate["name"],inputs/"ids.csv",
                                        limits[budget],plan["slo"],candidate,sink))
            windows.append(dict(window=i,cells=cells))
        report = dict(study=record["fingerprint"],slo=plan["slo"],windows=windows,
                      domain="cold, external arrivals, position clock, fixed per-replica step budget and page capacity")
        (dest/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
        dest.rename(out)
    return report


def cli(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study",type=Path)
    p.add_argument("out",type=Path)
    a = p.parse_args(argv)
    print(json.dumps(run(a.study,a.out),indent=2))


if __name__=="__main__":
    cli(sys.argv[1:])
