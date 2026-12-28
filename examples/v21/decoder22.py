"""Choose only between two measured unforced decoders with the same realized work."""
from collections import defaultdict
from deployment import charge
from objective_audit import audit_tools, index
from research_api import receipt
import study
import w09audit22


def prompts(path):
    return {(int(r["id"]),int(r["attempt"])):
            [int(r[k]) for k in ("tenant","model","history_tokens","prompt")]+[r["tokens"]]
            for r in study.rows(path,"prompts")}


def workflow(root,cfg,path):
    rules = defaultdict(list)
    for line in (root/cfg["rules"]).read_text(encoding="utf-8").splitlines()[1:]:
        words = line.split()
        if words:
            rules[words[0]].append(words[1:])
    nodes = index(study.rows(path,"nodes"),"id")
    last = {}
    for row in study.rows(path,"models"):
        i = int(row["id"])
        if i not in last or int(last[i]["attempt"])<int(row["attempt"]):
            last[i] = row
    audit_tools(path,rules,root/cfg["steps"],last,nodes,cfg.get("jitter"))
    keys = ("id","attempt","tool_attempt")
    calls = index(study.rows(path,"tools"),*keys)
    replies = index(study.rows(path,"responses"),*keys)
    return dict(nodes={i:(r["result"],r["winner"]) for i,r in nodes.items()},
                tools={k:(r["server"],r["requested_ns"],r["timeout"]) for k,r in calls.items()},
                responses={k:r["tokens"].split() for k,r in replies.items()})


def workflow_difference(left,right):
    for table,a in left.items():
        b = right[table]
        for key in sorted(a.keys()|b.keys()):
            if a.get(key)==b.get(key):
                continue
            diff = dict(table=table,identity=key)
            if table=="responses" and key in a and key in b:
                x,y = a[key],b[key]
                diff["position"] = next((i for i,(s,t) in enumerate(zip(x,y),1) if s!=t),min(len(x),len(y))+1)
            return diff


def decision(results,direct,wide):
    if direct==wide or not results.complete:
        raise ValueError("need two different completed runs")
    root = results.directory
    spec = study.read_json(root/"study.json")
    meta = study.read_json(root/"manifest.json")
    origin = receipt(results)
    names = (direct,wide)
    cfgs = [spec["runs"][n] for n in names]
    if any(any(k in c for k in ("branch","target","attempt")) or not c.get("memory")
           for c in cfgs) or not spec["rates"]:
        raise ValueError("choose unforced arms with memory and prices")
    if ({k:v for k,v in cfgs[0].items() if k!="steps"}!={k:v for k,v in cfgs[1].items() if k!="steps"}
            or spec["rates"][direct]!=spec["rates"][wide]):
        raise ValueError("only the decoding program may differ")
    report = dict(**origin,scope="declared_pair_only",selected=None,status="refused",
                  order=["cost_nano","drained_ns"],budget=spec["budget"],arms={})
    audits = []
    workflows = []
    prompt_sets = []
    eligible = {}
    summaries = {r["run"]:r for r in study.rows(root,"summary")}
    for name,cfg in zip(names,cfgs):
        path = root/"results"/name
        summary = summaries[name]
        if int(summary["intervention"]):
            raise ValueError("forced assignment cannot be deployed")
        bill = charge(path,name,spec["rates"][name],summary)
        evidence = w09audit22.audit(path)
        if evidence["snapshot_sha256"]!=origin["snapshot_sha256"]:
            raise ValueError("decoder snapshot changed")
        audits.append(evidence)
        workflows.append(workflow(root,cfg,path))
        prompt = prompts(path)
        if len(prompt)!=len(evidence["attempts"]):
            raise ValueError("decoder comparison requires explicit prompts")
        prompt_sets.append(prompt)
        totals = evidence["totals"]
        if any(int(summary[k])!=totals[k] for k in ("drained_ns","verified","drafted","draft_ns","returned")):
            raise ValueError(f"{name}: inconsistent generation summary")
        slo = list(study.rows(path,"slo"))
        failures = [dict(root=int(r["root"]),terminal=int(r["terminal"]),end_ns=int(r["end_ns"]),
                         model_ns=int(r["model_finish_ns"])-int(r["start_ns"]),
                         model_limit_ns=int(r["model_limit_ns"]),end_limit_ns=int(r["end_limit_ns"]))
                    for r in slo if not int(r["joint_ok"])]
        reasons = [k for k,v in spec["budget"].items() if bill[k]>v]
        if not slo or failures:
            reasons.append("slo" if slo else "no_objectives")
        if int(summary["unsuccessful"]):
            reasons.append("unsuccessful")
        report["arms"][name] = dict(steps=cfg["steps"],clock=evidence["clock"],
            pricing=evidence["price_check"],bill=bill,work=totals,failures=failures,
            objectives=len(slo),excluded=reasons)
        if not reasons:
            eligible[name] = (bill["cost_nano"],totals["drained_ns"])
    a,b = audits
    delta = w09audit22.first_difference(a,b)
    effect = workflow_difference(*workflows)
    changed = [list(k) for k in sorted(set(prompt_sets[0])|set(prompt_sets[1]))
               if prompt_sets[0].get(k)!=prompt_sets[1].get(k)]
    report.update(first_committed_difference=delta,first_workflow_difference=effect,changed_prompts=changed,
                  direct=direct,speculative=wide,draft_token_ns=a["draft_token_ns"])
    if delta or changed or effect:
        report.update(reason="different_work")
    elif a["totals"]["drafted"] or not b["totals"]["drafted"]:
        report.update(reason="need_direct_and_speculative")
    elif not eligible:
        report.update(reason="no_qualified_arm")
    else:
        best = min(eligible.values())
        winners = [name for name,pair in eligible.items() if pair==best]
        if len(winners)==1:
            report.update(status="selected",selected=winners[0])
        else:
            report.update(reason="tie",tied=winners)
    if study.read_json(root/"manifest.json")!=meta or not results.complete:
        raise ValueError("study changed during selection")
    return report
