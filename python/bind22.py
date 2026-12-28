"""Run the isolated intervention SDK's own input freezer and deployment rules."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"examples/v21"))
import study


def inspect(config, policies):
    plan = study.Study.load(config)
    with TemporaryDirectory() as tmp:
        dest = Path(tmp)
        study.freeze(plan.spec,plan.directory,dest)
        # Compare every referenced input, including files referenced by a fleet.
        if study.read_json(dest/"study.json") != study.read_json(policies/"study.json"):
            raise ValueError("study configuration or input digest changed")
        if {p.name for p in (dest/"inputs").iterdir()} != {p.name for p in (policies/"inputs").iterdir()}:
            raise ValueError("study input inventory changed")


if __name__=="__main__":
    config, policies = map(Path,sys.argv[2:])
    if sys.argv[1]=="inspect":
        inspect(config,policies)
    else:
        results = study.Results(policies)
        first = next(iter(study.read_json(policies/"study.json")["runs"]))
        report = results.deploy(first)
        print(json.dumps(report))
