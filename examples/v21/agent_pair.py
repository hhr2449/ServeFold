"""Offline C28 comparison by treatment label or declared business key. No execution."""
import argparse
import json
from pathlib import Path
import study
from runstate import verify_cut
from servefold21 import Results
from pair_select import NotPairable, choose, need, select
from pair_records import context, read
from pair_report import report


def cross_check_effects(effect_reader, study_id, ctx, left, right, answer):
    """Consume E04's optional iterator completely, reusing both node maps."""
    obs = ctx["meta"]["observation"]
    spec = obs["declaration"]
    binding = dict(study_id=study_id, namespace=spec["namespace"], scope=spec["scope"],
                   unit=spec["unit"], key_columns=spec["keys"], row_roots=spec.get("row_roots",False),
                   declaration_sha256=obs["declaration_sha256"], source_sha256=obs["sha256"],
                   registry=[[s["key"],s.get("match")] for s in spec["slots"]])
    stream = effect_reader(dict(binding,nodes=left["nodes"]),dict(binding,nodes=right["nodes"]))
    for (key,_), row in zip(binding["registry"],stream,strict=True):
        node = answer["nodes"][key]
        delta = node["delta"]["success_end_ns"]
        need((key,left["nodes"][key]["slot"],node["control"]["result"],node["treated"]["result"],
              node["control"]["end_ns"],node["treated"]["end_ns"],"" if delta is None else delta) ==
             tuple(row[k] for k in ("key","id","base","case","base_end_ns","case_end_ns","delta_ns")),
             f"independent node effect mismatch at {key}")


def compare(directory, *, effect_reader=None, **criteria):
    """Read two committed arms of ONE frozen study. Never rank controls by outcomes."""
    root = Path(directory).resolve(strict=True)
    manifest = study.read_json(root/"manifest.json")
    pair = select(root, **criteria)
    left, right = pair["control"],pair["treated"]
    results = Results(root)
    left_path = results.arm(left)
    ctx = context(root)
    need(pair == choose(ctx["spec"]["runs"],ctx["registry"],**criteria),
         "selection changed since loading the frozen plan")
    right_path = left_path.parent/"changed" if pair["kind"]=="override" else results.arm(right)
    return _read_pair(root,manifest,ctx,pair,left_path,right_path,effect_reader)


def _read_pair(root,manifest,ctx,pair,left_path,right_path,effect_reader=None):
    left, right = pair["control"],pair["treated"]
    if pair["kind"]=="override":
        # check_cell inventories both halves of the committed cell. Resolve its
        # sibling directly, then check cut, pending identity and both arm logs.
        cell = left_path.parent
        cfg = ctx["spec"]["runs"][right.partition(".")[0]]
        cut = verify_cut(study,cell,cfg)
    else:
        cut = None
    before = read(root,ctx,left_path,left,cut)
    after = read(root,ctx,right_path,right,cut)
    answer = report(pair,cut,before,after)
    if effect_reader is not None:
        cross_check_effects(effect_reader, manifest["study_id"], ctx, before, after, answer)
    end = study.read_json(root/"manifest.json")
    need(end==manifest,"study changed during comparison")
    receipt = {k:manifest[k] for k in ("study_id","snapshot_sha256","binary_sha256","study_sha256",
                                      "package_id","extensions")}
    receipt.update(namespace=ctx["registry"]["namespace"],scope=ctx["registry"]["scope"],
                   node_effects_checked=effect_reader is not None,
                   mode=ctx["meta"]["mode"],source_sha256=ctx["meta"]["observation"]["sha256"],
                   cut=cut, readers={name:study.digest(Path(__file__).with_name(name)) for name in
                         ("agent_pair.py","pair_records.py","pair_report.py","pair_select.py","pair_inputs.py",
                          "pair_brief.py")})
    return dict(status="paired", receipt=receipt, **answer)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory")
    cli.add_argument("--treated")
    cli.add_argument("--control")
    cli.add_argument("--key")
    cli.add_argument("--attempt",type=int,default=0)
    cli.add_argument("--worker",type=int)
    output = cli.add_mutually_exclusive_group()
    output.add_argument("--select-only",action="store_true")
    output.add_argument("--brief",action="store_true",help="Chinese summary of a validated comparison")
    cli.add_argument("--e-effects",action="store_true",help="also check E04 pair_stream.iter_agent_pairs")
    args = vars(cli.parse_args())
    selection = args.pop("select_only")
    summary = args.pop("brief")
    if args.pop("e_effects"):
        if selection:
            cli.error("--e-effects requires actual arm records")
        from capabilities import enabled
        if "stream-report" not in enabled():
            cli.error("--e-effects requires --extension stream-report in this installation")
        from pair_stream import iter_agent_pairs
        args["effect_reader"] = iter_agent_pairs
    try:
        result = select(**args) if selection else compare(**args)
    except NotPairable as error:
        print(json.dumps(dict(status="not_pairable", reason=str(error)),ensure_ascii=False))
        return 2
    except (FileNotFoundError, ValueError, KeyError) as error:
        print(json.dumps(dict(status="incomplete_or_invalid_evidence",reason=str(error)),ensure_ascii=False))
        return 3
    if summary:
        from pair_brief import brief
        print(brief(result))
    else:
        print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
