"""A paired last-dispatch experiment on a discovered counterexample."""
import csv
from dataclasses import asdict
import json
from pathlib import Path
import sys
import runpy

if not sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"python"))
import servefold


def run(source, out, earlier_id):
    # Read only trusted local policies. Input generation is separate from the callback.
    plan = json.loads((source/"witness.json").read_text())
    target = plan["intervention"]["id"]
    with (source/"witness.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    if target!=len(rows)-1 or not 0<=earlier_id<target:
        raise ValueError("this test needs a last-request witness and one earlier request")
    if int(rows[earlier_id]["output_length"])<=1 or plan["common"]["pool"]["batch"]!=1:
        raise ValueError("choose a multi-token predecessor and a serialized-service witness")
    out.mkdir(parents=True)
    results = {}
    for label in ("observed","short"):
        folder = out/label
        folder.mkdir()
        if label=="short":
            rows[earlier_id]["output_length"]="1"
        with (folder/"trace.csv").open("x",newline="") as stream:
            w=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        paired = []
        for worker in (0,1):
            visible = []
            destination = folder/f"worker-{worker}"
            choose = runpy.run_path(str(source/"capped.py"),init_globals={
                "PARAMETERS":plan["cases"][1]["parameters"],"SEED":plan["seed"]})["choose"]

            def capture(view):
                action = choose(view)
                visible.append({"dispatch":asdict(view),"proposed":action})
                return action

            servefold.online(plan["common"],folder/"trace.csv",destination,policy=capture,
                             override=dict(id=target,instance=worker),events=True)
            (destination/"visible.json").write_text(json.dumps(visible,indent=2)+"\n")
            with (destination/"requests.csv").open() as stream:
                by_id = {int(r["id"]):r for r in csv.DictReader(stream)}
            r = by_id.pop(target)
            if int(r["instance"])!=worker:
                raise ValueError("override did not take effect")
            if label=="observed" and worker==0:
                reference = visible
            if visible!=reference:
                raise ValueError("the observable history changed")
            if worker==0:
                previous = by_id
            elif previous!=by_id:
                raise ValueError("earlier requests were affected")
            paired.append(dict(worker=worker,wait_ns=int(r["admit"])-int(r["send"]),
                               hit_tokens=int(r["hit"]),e2e_ns=int(r["finish"])-int(r["send"]),
                               total_e2e_ns=sum(int(x["finish"])-int(x["send"]) for x in [*by_id.values(),r])))
        results[label] = paired
    diff = {name:pair[0]["e2e_ns"]-pair[1]["e2e_ns"] for name,pair in results.items()}
    report = dict(target=target,modified=earlier_id,visible_histories_equal=True,
                  preceding_results_invariant_within_each_pair=True,results=results,
                  worker0_minus_worker1_ns=diff,strict_reversal=diff["observed"]*diff["short"]<0)
    (out/"boundary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report))


if __name__ == "__main__":
    run(Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3]))
