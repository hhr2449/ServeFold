"""Account for concurrent host-side transfer and decoder service in the sealed J2 holdout."""
import argparse
import csv
import json
from pathlib import Path
from review23 import digest, read_events
from queue23 import RULES, select
from workload import digest as file_hash


def account(events):
    # Bit 0 is transfer, bit 1 is decoder service. Credit a time span only once per resource.
    boundaries = {}
    for i, event in enumerate(events):
        for key,offset in (("start",1),("released",-1)):
            boundaries.setdefault(event[key], [0,0])[1] += offset
        if i<2:
            for key,offset in (("sent",1),("received",-1)):
                boundaries.setdefault(event[key], [0,0])[0] += offset
    active = [0,0]
    spans = [0]*4
    previous = 0
    for now, delta in sorted(boundaries.items()):
        mask = int(active[0]>0) + 2*int(active[1]>0)
        spans[mask] += now-previous
        active[0] += delta[0]
        active[1] += delta[1]
        if active[0]<0 or active[1] not in (0,1):
            raise ValueError("inconsistent service intervals")
        previous = now
    return dict(transfer_ns=spans[1]+spans[3],decoder_ns=spans[2]+spans[3],overlap_ns=spans[3],
                active_ns=sum(spans[1:]),idle_ns=spans[0],end_ns=previous)


def run(root):
    """Report the duration of each resource's interval union and their intersection."""
    root = Path(root)
    fixture = json.loads((root/"holdout.json").read_bytes())
    model = json.loads((root/"current.json").read_bytes())
    cases = fixture["windows"]
    predicted = {k:{m:select(model,c,m) for m in ("staged","flat","barrier")} for k,c in cases.items()}
    if digest(predicted)!=fixture["predictions"]:
        raise ValueError("prediction differs from the frozen model")
    with (root/"observed.csv").open(encoding="utf-8",newline="") as source:
        rows = list(csv.DictReader(source))
    if digest(rows)!=fixture["observations"]:
        raise ValueError("observations differ from the frozen inputs")
    table = {f"{k}-{rule}":{} for k in cases for rule in RULES}
    for row in rows:
        k = row.pop("window")+"-"+row.pop("rule")
        i = int(row.pop("id"))
        row.pop("tokens_sha256")
        if i in table[k]:
            raise ValueError(f"{k}: repeated request {i}")
        table[k][i] = {key:int(value) for key,value in row.items() if value}
    arms = {}
    for k,c in cases.items():
        for rule in RULES:
            key = k+"-"+rule
            records = table[key]
            read_events(records,c)
            obs = account([records[i] for i in range(3)])
            pred = account(predicted[k]["staged"]["paths"][rule]["events"])
            delta = pred["overlap_ns"]-obs["overlap_ns"]
            arms[key] = dict(observed=obs, predicted=pred, error_ns=delta,
                             agrees=bool(obs["overlap_ns"])==bool(pred["overlap_ns"]))
    return dict(scope="host service, two prepared KV payloads and one serial decoder",
                measured_arms=len(arms),agree=sum(x["agrees"] for x in arms.values()),
                observed_positive=sum(x["observed"]["overlap_ns"]>0 for x in arms.values()),
                observed_ns=sum(x["observed"]["overlap_ns"] for x in arms.values()),
                absolute_error_ns=sum(abs(x["error_ns"]) for x in arms.values()),
                inputs={f:file_hash(root/f) for f in ("holdout.json","current.json","observed.csv")},arms=arms)


def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    print(json.dumps(run(p.parse_args(argv).root),indent=2))
