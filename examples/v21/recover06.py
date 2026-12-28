"""C06 projection recovery. Only consume a sealed, successful native invocation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

import cut_group
import runstate
import study


def inventory(api,root):
    files = [root/n for n in ("same-cut-launch.json","native.stdout","native.stderr")]
    files.extend(p for p in (root/"native").rglob("*") if p.is_file())
    return {p.relative_to(root).as_posix():api.digest(p) for p in files}


def check(api,root,m,*,projected):
    runs = api.read_json(root/"study.json")
    launch = cut_group._plan(api,runs)
    raw = inventory(api,root)
    if (m["native_success"]!=dict(**launch,exit=0,files=raw)
            or api.read_json(root/"same-cut-launch.json")!=launch):
        raise ValueError("native receipt, launch or original output changed")
    if not projected:
        return
    # E checks prefix, replay, stdout and stderr. Bind the remaining files
    # to the actual native base, worker-specific suffix and copy costs.
    for label,cfg in runs["runs"].items():
        prefix = "results/"+label+"/"
        source = "native/" if label==launch["primary"] else f"native/p{cfg['target'][1]}/"
        fork = cfg["branch"]=="fork"
        if (source+"copy.csv" in raw)!=fork:
            raise ValueError(f"{label}: wrong native copy inventory")
        expected = {prefix+"copy.csv":raw[source+"copy.csv"]} if fork else {}
        for side,folder in (("base/","native/"),("changed/",source)):
            expected.update({prefix+k[len(folder):]:v for k,v in raw.items() if k.startswith(folder+side)})
        actual = {k:v for k,v in m["jobs"][label]["outputs"].items()
                  if k.startswith(prefix) and k not in (prefix+"prefix.csv",prefix+"replay.csv")}
        if expected!=actual:
            raise ValueError(f"{label}: projection is not the original native output")
        runstate.check_cell(api,root,m,label,cfg)


def finish(directory,binary=study.BINARY):
    dest = Path(directory).resolve()
    if dest.exists():
        raise FileExistsError(dest)
    root = dest.with_name(dest.name+".building")
    m = study.read_json(root/"manifest.json")
    if "cut_group" in m:
        return cut_group.publish(dest,binary)
    if "native_success" not in m:
        rc = m.get("native_failure",{}).get("exit","unknown")
        raise ValueError(f"uncommitted native exit ({rc}), keep this attempt isolated")
    runstate.check_manifest(study,root,m,projecting=True)
    if study.digest(Path(binary))!=m["binary_sha256"]:
        raise ValueError("different program from native launch")
    runs = study.read_json(root/"study.json")["runs"]
    launch = study.read_json(root/"same-cut-launch.json")
    # The E projector consumes its input. Give it a disposable private copy
    # for this six-slot fixture, never the recorded raw invocation.
    with TemporaryDirectory(dir=root) as scratch:
        stage = Path(scratch)
        (stage/"results").mkdir()
        shutil.copytree(root/"native",stage/"native",copy_function=shutil.copyfile)
        for name in ("native.stdout","native.stderr"):
            shutil.copyfile(root/name,stage/name)
        cut_group._project(stage,runs,launch)
        for label in runs:
            runstate.preserve_attempt(study,root,label,None)
            for name in ("results/"+label,label+".stdout",label+".stderr"):
                (stage/name).rename(root/name)
    jobs = {}
    for label,cfg in runs.items():
        runstate.verify_return(study,root,label,cfg)
        jobs[label] = dict(study_id=m["study_id"],state="done",exit=0,argv_role="projection",
                           argv=runstate.argv_for(study,label,cfg),outputs=runstate.outputs(study,root,label))
    m.update(jobs=jobs,cut_group=dict(**launch,exit=0,files=cut_group._receipts(study,root)))
    cut_group.check_group(study,root,m)
    check(study,root,m,projected=True)
    runstate.commit(study,root,m)
    return cut_group.publish(dest,binary)
