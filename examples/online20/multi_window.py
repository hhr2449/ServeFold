"""Build four synthetic studies and rescore their original completion records."""
import json
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
if not sys.flags.isolated:
    sys.path.insert(0,str(here.parents[1]/"python"))
import servefold


def main(out):
    out.mkdir(parents=True)
    plan = json.loads((here/"study.json").read_text())
    plan.pop("intervention")
    plan.pop("trace")
    plan["events"] = False
    plan["common"]["apc"] = "on"
    plan["cases"][-1]["policy"] = str(here/"capped.py")
    trials, traces = [], {}
    for label, source in (("simultaneous","small.csv"),("staggered","scale.csv")):
        traces[label] = str(here/source)
        for m in (2,4):
            plan["window"] = label
            plan["common"]["pool"]["instances"] = m
            study = f"{label}-{m}"
            servefold.study(plan,out/study,trace=here/source)
            trials.append(dict(window=label,study=study))
    config = dict(studies=trials, gpu_hour_prices=[0.5,1,2], bands=[
        dict(name="strict",ttft_ms=1,e2e_ms=5,required_percent=95),
        dict(name="middle",ttft_ms=10,e2e_ms=20,required_percent=80),
        dict(name="relaxed",ttft_ms=100,e2e_ms=100,required_percent=95)])
    inputs = out/"studies.json"
    inputs.write_text(json.dumps(config,indent=2)+"\n")
    (out/"traces.json").write_text(json.dumps(traces,indent=2)+"\n")
    report = servefold.windows(inputs,out/"ranking")
    for key,r in report["decisions"].items():
        print(key,r["decision"],r["selected"],"ties",r["ties"])


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
