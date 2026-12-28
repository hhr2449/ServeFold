"""Package-bound policy studies, counterfactuals and committed evidence."""
from argparse import ArgumentParser
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import cut06
import cut_group
import paired22
import runstate
import study
from research_api import receipt


def new_study(spec, out, limit):
    if out.resolve().is_relative_to(study.ROOT):
        raise ValueError("keep results outside the installed package")
    return spec.run(out,limit=limit)


def summarize(result):
    root = result.directory
    origin = receipt(result)
    meta = study.read_json(root/"manifest.json")
    if not result.complete:
        return dict(origin,status="paused",done=[k for k,j in meta["jobs"].items() if j["state"]=="done"])
    version = study.read_json(study.ROOT/"C22.json")
    spec = study.read_json(root/"study.json")
    if study.read_json(root/"original.json")==study.read_json(study.ROOT/version["example_path"]):
        return result.policy_budget()
    pairs = {}
    first = study.read_json(root/"interventions.json") if "interventions.json" in meta["reports"] else {}
    for label,cfg in spec["runs"].items():
        if "branch" in cfg:
            path = root/"results"/label
            point = runstate.verify_cut(study,path,cfg)
            pairs[label] = dict(cut=point,target_p=cfg["target"][1],eligible_for_deployment=False,
                                intervention=paired22.effect(path,point),
                                **study.differences(path/"base",path/"changed",records=first.get(label+".changed")))
    if origin!=receipt(result):
        raise ValueError("study changed during query")
    answer = dict(origin,status="complete",summary=list(study.rows(root,"summary")),pairs=pairs)
    if "cut_group" in meta:
        group = meta["cut_group"]
        answer["shared_invocation"] = dict(base_calls=1,declared=group["declared"],order=group["order"],
                                          targets=group["worker"],method=spec["runs"][group["primary"]]["branch"])
    return answer


def intervene(args):
    plan = study.Study.load(args.config)
    spec = plan.spec
    cfg = {**spec.get("common",{}),**study.expand(spec)[args.cell]}
    if any(key in cfg for key in ("target","attempt","branch","share_prefix")):
        raise ValueError("choose an unforced cell")
    if "agent" in spec.get("provenance",{}):
        raise ValueError("register Agent interventions in the original declaration")
    cfg.update(branch=args.method,target=[args.id,args.worker],attempt=args.attempt)
    if args.method=="fork":
        cfg["share_prefix"] = True
    if spec.get("rates"):
        spec["rates"] = {args.cell:spec["rates"][args.cell]}
    spec.pop("matrix",None)
    spec.pop("common",None)
    spec["runs"] = {args.cell:cfg}
    return plan


def execute(argv):
    if argv and argv[0]=="sweep":
        from sweep22 import main
        return main(argv[1:])
    if argv and argv[0]=="locked":
        args = argv[1:]
        if "--resume" not in args:
            args += ["--plugin",str(study.ROOT/"bin/residual.dll")]
        return cut06.run_locked(args)
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action",required=True)
    commands.add_parser("sweep",help="one baseline, distinct dispatches, replay or shared-prefix fork")
    importer = commands.add_parser("import-kvt")
    importer.add_argument("input",type=Path)
    importer.add_argument("out",type=Path)
    importer.add_argument("--start",type=int,default=0)
    importer.add_argument("--count",type=int,required=True)
    importer.add_argument("--draft-ns",type=int,default=1000)
    importer.set_defaults(tail=None,guard=None)
    audit = commands.add_parser("audit-kvt")
    audit.add_argument("inputs",type=Path)
    audit.add_argument("out",type=Path)
    for action in ("policies","run","resume","read","compare","impact","equivalent","generation",
                   "paired","paired-resume","paired-read","decoder","multi","multi-resume"):
        sub = commands.add_parser(action)
        if action in ("run","impact","paired","multi"):
            sub.add_argument("config",type=Path)
        sub.add_argument("out",type=Path)
        if action in ("run","resume","policies"):
            sub.add_argument("--limit",type=int)
        if action in ("impact","paired","multi"):
            sub.add_argument("cell")
            sub.add_argument("id",type=int)
            sub.add_argument("attempt",type=int)
            sub.add_argument("worker",type=int)
            if action=="multi":
                sub.add_argument("others",nargs="+",type=int)
                sub.add_argument("--independent",action="store_true")
            if action in ("impact","multi"):
                sub.add_argument("--method",choices=("fork","replay"),default="fork")
            else:
                sub.set_defaults(method="fork")
                sub.add_argument("--first",choices=("fork","replay"),default="fork")
                sub.add_argument("--pause-after-first",action="store_true")
        if action in ("compare","decoder"):
            sub.add_argument("left")
            sub.add_argument("right")
        if action=="equivalent":
            sub.add_argument("replay",type=Path)
        if action=="generation":
            sub.add_argument("arm")
            sub.add_argument("--against")
    args = parser.parse_args(argv)
    if args.action=="import-kvt":
        if args.out.resolve().is_relative_to(study.ROOT):
            raise ValueError("keep imported studies outside this installation")
        study.import_kvt(args)
        return dict(study=str(args.out/"study.json"),source=study.read_json(args.out/"source.json"))
    if args.action=="audit-kvt":
        import kvt_input
        records = kvt_input.compare(args.inputs,[args.out],study.digest)
        return dict(receipt(study.Results(args.out)),status="audited",scope="offline_length",records=records)
    if args.action=="multi":
        out = args.out.resolve()
        workers = [args.worker,*args.others]
        if min(workers)<0 or len(set(workers))!=len(workers):
            raise ValueError("specify distinct nonnegative worker IDs")
        if out.is_relative_to(study.ROOT) or out.exists() or out.with_name(out.name+".building").exists():
            raise ValueError("choose an unused external output")
        plan = intervene(args)
        spec = plan.spec
        cfg = spec["runs"][args.cell]
        spec["runs"] = {f"worker{p}":dict(cfg,target=[args.id,p]) for p in workers}
        if spec.get("rates"):
            spec["rates"] = {name:spec["rates"][args.cell] for name in spec["runs"]}
        return summarize(new_study(plan,out,None) if args.independent else cut_group.run(plan,out))
    if args.action=="multi-resume":
        out = args.out.resolve()
        pending = out.with_name(out.name+".building")
        if out.is_relative_to(study.ROOT) or out.exists()==pending.exists():
            raise ValueError("need exactly one pending or published external study")
        config = study.read_json((out if out.exists() else pending)/"study.json")
        if "locked06" in config.get("provenance",{}):
            raise ValueError("use locked OUT --resume")
        if pending.exists():
            return summarize(cut_group.resume(out))
        if "branch" not in next(iter(config["runs"].values())):
            raise ValueError("expected intervention arms")
        return summarize(study.Results(out).resume())
    if args.action=="paired":
        paired22.initialize(args.out.resolve(),intervene(args),args.first)
        return paired22.finish(args.out.resolve(),summarize,pause=args.pause_after_first)
    if args.action in ("paired-resume","paired-read"):
        return paired22.finish(args.out.resolve(),summarize,read_only=args.action=="paired-read")
    if args.action in ("policies","run","impact"):
        if args.action=="impact":
            plan = intervene(args)
        else:
            plan = study.Study.load(HERE/"studies/device/policies.json" if args.action=="policies" else args.config)
        return summarize(new_study(plan,args.out,getattr(args,"limit",None)))
    result = study.Results(args.out)
    if "locked06" in study.read_json(result.directory/"study.json").get("provenance",{}):
        raise ValueError("use locked OUT --resume [--against OTHER] for a locked group")
    if args.action=="resume":
        result.resume(limit=args.limit)
    if args.action in ("read","resume"):
        return summarize(result)
    if args.action=="equivalent":
        return paired22.equivalent(result,study.Results(args.replay))
    if args.action=="decoder":
        from decoder22 import decision
        return decision(result,args.left,args.right)
    if not result.complete:
        raise ValueError("need a completed study")
    if args.action=="compare":
        return result.compare(args.left,args.right)
    if args.action=="generation":
        from w09audit22 import audit, first_difference
        origin = receipt(result)
        left = audit(result.arm(args.arm))
        out = dict(origin,arm=args.arm,generation=left)
        if args.against:
            right = audit(result.arm(args.against))
            out.update(against=args.against,control=right,first_committed_difference=first_difference(left,right))
        if receipt(result)!=origin:
            raise ValueError("generation study changed during query")
        return out


if __name__=="__main__":
    with redirect_stdout(sys.stderr):
        answer = execute(sys.argv[1:])
    print(json.dumps(answer,indent=2))
