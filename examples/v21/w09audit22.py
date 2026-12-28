"""Offline verification and committed-token audit for a detailed PD result arm."""
from collections import Counter, defaultdict
from pathlib import Path

import runstate
import study


def _need(ok, where):
    if not ok:
        raise ValueError(f"W09: {where}")


def _ints(row, fields):
    return tuple(int(row[k]) for k in fields.split())


def _index(rows, fields):
    out = {}
    for r in rows:
        key = _ints(r, fields)
        _need(key not in out, f"duplicate {fields} {key}")
        out[key] = r
    return out


def _draw(seed, logical, attempt, position, stream):
    """Reconstruct synthetic reply labels and stopping draws from the input."""
    def mix(x):
        mask = (1 << 64) - 1
        x = (x + 0x9e3779b97f4a7c15) & mask
        x = ((x ^ (x >> 30)) * 0xbf58476d1ce4e5b9) & mask
        x = ((x ^ (x >> 27)) * 0x94d049bb133111eb) & mask
        return x ^ (x >> 31)
    return mix(mix(seed ^ (logical << 32) ^ attempt) ^ (stream << 32) ^ position) >> 32


def _program(lines):
    plans = defaultdict(lambda: dict(plan=(1,1,0,0,None), replies=[], cases=defaultdict(list), edges={}))
    for line in lines:
        kind, *args = line.split()
        if kind in ("tokens","response"):
            continue
        if kind=="ngram":
            i,attempt,eos,rule,mem,*targets=args
            plans[int(i),int(attempt)].update(lookup_eos=int(eos),rule=rule,hold=mem=="hold",
                                               targets=list(map(int,targets)))
            continue
        i, attempt, *values = map(int,args)
        p = plans[i,attempt]
        if kind=="plan":
            p["plan"] = values
        elif kind=="lookup":
            p["lookup_eos"],*p["targets"] = values
        elif kind=="context":
            p["context"], = values
        elif kind=="next":
            prev, draft, target, eos = values
            p["edges"][prev] = (draft,target,eos)
        elif kind=="reply":
            p["replies"].append(values)
        elif kind=="verify":
            p["index"], context, *record = values
            p["cases"][context].append(record)
        else:
            raise ValueError(f"W09: unsupported directive {kind}")
    return plans


def _reply(plan, prompt, draw, tail, before, index, grant):
    width, accept, ppm, _, _ = plan["plan"]
    if plan["edges"] or plan["cases"]:
        if plan["cases"]:
            eos, *data = plan["cases"][prompt[plan["index"]]][index]
            _need(len(data)==2*grant, f"verify width at step {index}")
        outputs = []
        accepted = 0
        for n in range(grant):
            if plan["edges"]:
                draft, target, eos = plan["edges"][tail]
                matches = width==1 or draft==target
            else:
                draft, target = data[n], data[grant+n]
                matches = draft==target
            outputs.append(target)
            accepted += matches
            if not matches or target==eos:
                break
            tail = target
        return accepted,outputs,target==eos

    if plan["replies"]:
        accept, stop, *targets = plan["replies"][index]
    else:
        accept, stop, targets = min(accept,grant), 0, []
        for j in range(1,accept+(accept<grant)+1):
            if draw(before+j,0)*1000000 < ppm << 32:
                stop = j
                break
    n = stop or accept+(accept<grant)
    _need(0<=accept<=grant and n<=accept+(accept<grant), f"reply at step {index}")
    tokens = targets[:n] if targets else [draw(before+j+1,2) for j in range(n)]
    _need(len(tokens)==n,f"reply token count at step {index}")
    return min(accept,n),tokens,bool(stop)


def _lookup(visible,grant):
    # Find the most recent earlier end for each suffix, independently of the native scan.
    match = {}
    for end in range(1,len(visible)):
        for n in range(1,min(4,end)+1):
            if visible[end-n:end]==visible[-n:]:
                match[n] = end
    start = match[max(match)] if match else len(visible)
    return (visible[start:start+grant]+[0]*grant)[:grant]


def audit(path):
    """Input is one committed results/RUN[/base|changed] directory. All times are ns."""
    path = Path(path).resolve(strict=True)
    cell = path.parent if path.name in ("base","changed") and path.parent.parent.name=="results" else path
    root = cell.parent.parent
    m = study.read_json(root/"manifest.json")
    _need(m["snapshot_sha256"]==runstate.seal({k:v for k,v in m.items() if k!="snapshot_sha256"})
          and study.digest(root/"study.json")==m["study_sha256"], "study snapshot")
    cfg = study.read_json(root/"study.json")["runs"][cell.name]
    _need(cell.parent.name=="results" and bool(cfg.get("branch"))==(cell!=path)
          and (cell==path or path.name in ("base","changed")), "expected a concrete arm")
    runstate.check_cell(study,root,m,cell.name,cfg)
    _need("steps" in cfg and not cfg.get("select_output"), "requires detailed --pd-steps output")

    def source(name):
        f = root/cfg[name]
        _need(study.digest(f)==m["inputs"][f.name],f"changed {name}")
        return f.read_text(encoding="utf-8").splitlines()

    def table(name):
        _need(study.part_file(path,name).is_file(),f"missing {name}.csv")
        return study.rows(path,name)

    report=_verify(cfg,source,table)
    _need(m["snapshot_sha256"]==study.read_json(root/"manifest.json")["snapshot_sha256"],"changed study")
    return dict(report,study_id=m["study_id"],package_id=m["package_id"],binary_sha256=m["binary_sha256"],
                study_sha256=m["study_sha256"],snapshot_sha256=m["snapshot_sha256"],
                arm=path.relative_to(root/"results").as_posix())


def sweep_audit(run,arm):
    record=run.record
    cfg=run.spec["runs"][run.cell]
    def source(name):
        f=run.out/cfg[name]
        _need(study.digest(f)==record["task"]["inputs"][f.name],f"changed {name}")
        return f.read_text(encoding="utf-8").splitlines()
    cut=None if arm=="base" else run.cuts[int(arm)-1]
    if cut and cut.get("rule"):
        run.impact(arm)
    data=_verify(cfg,source,lambda name:run.rows(arm,name),cut)
    return dict(data,arm=arm,snapshot_sha256=record["snapshot_sha256"],release=record["release"])


def _ngram(plan,row,visible,held,hits,trials,step,w,limit,cancel,where):
    from spec_pool22 import ngram
    rule=plan["rule"]
    _need(row["rule"]==rule and _ints(row,"retain prior_hits prior_trials")==(
          int(plan["hold"]),hits,trials),where+" observable feedback")
    allowance=min(plan["plan"][0],524289-len(visible))-1
    draft=ngram(visible,allowance)
    _need(len(draft)==int(row["candidate"]),where+" suffix")
    if rule=="scalar" or (rule=="once" and step):
        draft=[]
    elif rule=="fixed":
        draft.extend([0]*(allowance-len(draft)))
    elif rule=="adaptive":
        if 2*hits<trials:
            draft=draft[:1]
        if int(row["others"]) and int(row["free"])<=1:
            draft=draft[:max(0,16*held-len(visible))]
    _need(len(draft)==int(row["drafted"])==w-1,where+" width")
    raw=[]
    if not cancel:
        for off in range(w):
            value=plan["targets"][limit[0]-1+off]
            raw.append(value)
            if off==w-1 or value!=draft[off]:
                break
    good=max(0,len(raw)-1)
    _need(_ints(row,"raw_hits raw")== (good,len(raw)),where+" raw feedback")
    out=raw[:limit[1]-limit[0]]
    stop=cancel or plan["lookup_eos"] in out
    if stop and out:
        out=out[:out.index(plan["lookup_eos"])+1]
    bonus=int(w>1 and len(out)==w)
    ordinary=int(w==1 and bool(out))
    _need(_ints(row,"bonus ordinary")== (bonus,ordinary),where+" target slot")
    return draft,good,min(good,len(out)),out,stop,bonus,ordinary


def _verify(cfg,source,table,cut=None):
    plans = _program(source("steps"))
    slots=any("rule" in p for p in plans.values())
    dynamics=_index(table("drafts"),"dispatch_id step") if slots else {}
    switches=_index(table("switches"),"dispatch_id") if slots else {}
    if cut and cut.get("rule"):
        event=switches.pop((int(cut["dispatch_id"]),))
        selected=plans[_ints(cut,"id attempt")]
        _need(event["previous"]==selected["rule"] and event["chosen"]==cut["rule"],"mistargeted policy")
        selected["rule"]=cut["rule"]
    _need(not switches,"undeclared switch")
    limits = {int(r[0]):int(r[4]) for r in map(str.split,source("jobs")[1:])}
    roots = len(limits)
    seeds = None
    for words in map(str.split,source("rules")):
        if words[:1]==["follow"]:
            limits[len(limits)] = int(words[4])
        elif words[:1]==["stable-input"]:
            seeds = int(words[1])
    cluster = " ".join(source("cluster")).split()
    first_d = 7+6*int(cluster[0])
    clock = cfg.get("clock","position")
    execution, = table("execution")
    rate = int(execution["draft_token_ns"])
    _need(rate==cfg.get("draft_ns",0) and rate>=0,"draft rate")
    models = _index(table("models"),"dispatch_id")
    requests = _index(table("requests"),"id")
    cancelled = _index(table("cancelled"),"id")
    _need(requests.keys().isdisjoint(cancelled) and (requests.keys() | cancelled.keys())==models.keys(),
          "physical outcomes")
    ledger = _index(table("generation"),"dispatch_id")
    dispatched = _index(table("dispatches"),"dispatch_id")
    summary, = table("flow_summary")
    _need(models.keys()==ledger.keys()==dispatched.keys()=={(i,) for i in range(int(summary["dispatches"]))},
          "attempt coverage")
    prompts = {}
    if int(execution["explicit_content"]):
        prompts = _index(table("prompts"),"dispatch_id")
        _need(prompts.keys()==models.keys(),"missing prompt content")
    staged = _index(table("staged"),"dispatch_id step")
    steps = _index(table("steps"),"dispatch_id step")
    labels = _index(table("step_tokens"),"dispatch_id step offset")
    lookup = any("targets" in p for p in plans.values())
    proposals = _index(table("lookup"),"dispatch_id step offset") if lookup else {}
    proposal_count = len(proposals)
    _need(staged.keys()==steps.keys(),"unretired or unstaged step")
    starts = {}
    for (j,k),s in steps.items():
        key = (j,*_ints(s,"d start_ns"))
        _need(key not in starts,f"ambiguous physical grant {key}")
        starts[key] = k

    grants = defaultdict(list)
    for g in table("grants"):
        grants[int(g["round"])].append(_ints(g,"id tokens past outputs"))
    bills = _index(table("verification"),"round")
    rounds = _index(table("rounds"),"round")
    _need(grants.keys()=={key[0] for key in rounds},"grants without a round")
    paid, prefill = Counter(), Counter()
    shared_p = set()
    by_step, batches, shared = {}, [], set()
    for (r,),row in sorted(rounds.items()):
        d,start,ns = _ints(row,"worker start_ns ns")
        _need(ns>0 and row["stage"] in ("P","D"), f"round {r}")
        if row["stage"]=="P":
            if clock=="position":
                off = 7+6*d
                launch,token = map(int,cluster[off+2:off+4])
                expected = launch + sum(w*token+w*(2*past+w+1)//2 for _,w,past,_ in grants[r])
                _need(row["scope"]=="position" and ns==expected,f"prefill price at round {r}")
            if len(grants[r])==1:
                prefill[grants[r][0][0]] += ns
            else:
                shared_p.update(j for j,_,_,_ in grants[r])
            paid["p_ns"] += ns
            continue
        bill = bills.pop((r,))
        verified,drafted,draft_ns,target_ns = _ints(bill,"verified drafted draft_ns target_ns")
        _need(_ints(bill,"d start_ns end_ns")== (d,start,start+ns)
              and ns==draft_ns+target_ns and draft_ns==rate*drafted and target_ns>0,
              f"verification clock at round {r}")
        positions = count = drafts = 0
        members = []
        for j,w,past,outputs in grants[r]:
            k = starts.pop((j,d,start))
            s = steps[j,k]
            i,a = _ints(models[j,],"id attempt")
            _need(_ints(s,"time_ns granted past")== (start+ns,w,past)
                  and past==int(dispatched[j,]["prompt"])+outputs-1,f"grant {r}/{j}")
            positions += w*(2*past+w+1)//2
            count += w
            drafts += w-int("rule" in plans[i,a]) if plans[i,a]["plan"][0]>1 else 0
            members.append(j)
            by_step[j,k] = (r,outputs)
        _need((verified,drafted)==(count,drafts),f"billed positions at round {r}")
        _need(_ints(row,"nd dkv")== (len(members),sum(g[2] for g in grants[r])),
              f"decode shape at round {r}")
        if clock=="position":
            off = first_d + 4*d
            launch,token = map(int,cluster[off+2:off+4])
            _need(row["scope"]=="verification" and target_ns==launch+token*count+positions,
                  f"target price at round {r}")
        if len(members)>1:
            shared.update(members)
        batches.append(dict(round=r,d=d,start_ns=start,end_ns=start+ns,dispatch_ids=members,
                            verified=count,drafted=drafts,draft_ns=draft_ns,target_ns=target_ns))
        paid.update(draft_ns=draft_ns,target_ns=target_ns,d_ns=ns)
    _need(not bills and not starts,"unmatched verification or step")

    attempts = []
    counts = "verified drafted accepted corrected rejected returned"
    for (j,),mrow in sorted(models.items()):
        i,a = _ints(mrow,"id attempt")
        drow,lrow = dispatched[j,],ledger[j,]
        tag = f"dispatch {j} ({i}/{a})"
        _need(_ints(drow,"id attempt")==_ints(lrow,"id attempt")== (i,a)
              and lrow["result"]==mrow["result"],f"{tag}: identity")
        arrival,finish,generated = _ints(mrow,"arrival_ns finish_ns generated")
        dropped = (j,) in cancelled
        physical = (cancelled if dropped else requests)[j,]
        terminal_fields = "outputs released_ns" if dropped else "output finish_ns"
        first_ns = int(physical["first_ns"])
        _need(_ints(physical,terminal_fields)==(generated,finish) and
              (mrow["result"]=="cancelled")==dropped,tag+" physical outcome")
        n = int(drow["prompt"])
        plan = plans[i,a]
        width,_,ppm,seed,first = plan["plan"]
        stable = i
        if seeds is not None and i>=seeds:
            stable = i+len(limits)-roots if i<roots else seeds+i-roots
        def draw(pos,stream):
            return _draw(seed,stable,a,pos,stream)
        prompt = list(map(int,prompts[j,]["tokens"].split())) if prompts else []
        if prompts:
            _need(len(prompt)==n and _ints(prompts[j,],"id attempt")== (i,a), tag+" prompt")
        if "context" in plan:
            first = plan["edges"][prompt[plan["context"]]][1]
        if first is None:
            first = draw(1,2)
        label = lrow["first_token"]
        _need(label==(str(first) if first_ns>=0 else ""),tag+" prefill label")
        tokens = [int(label)] if first_ns>=0 else []
        done = (limits[i]==1 or (plan["edges"] and first==next(iter(plan["edges"].values()))[2])
                or first==plan.get("lookup_eos")
                or (not plan["replies"] and draw(1,0)*1000000 < (ppm << 32)))
        work, history, cost = Counter(), [], 0
        held=(n+15)//16
        online="rule" in plan
        hits=trials=0
        while (j,len(history)) in steps:
            k = len(history)
            s,t = steps[j,k],staged[j,k]
            r,before = by_step.pop((j,k))
            d,start,end,w,cancel = _ints(s,"d start_ns time_ns granted cancelled")
            where = f"{tag} step {k}"
            _need(not done and _ints(s,"id attempt")== (i,a) and before==len(tokens)
                  and (online or w==min(width,limits[i]-before)) and w>0 and first_ns<=start<end<=finish,
                  where+" grant")
            _need(bool(cancel)==(dropped and int(physical["requested_ns"])<=end),where+" cancellation")
            bonus=ordinary=0
            if online:
                observed=dynamics.pop((j,k))
                ready=history[-1]["end_ns"] if history else first_ns
                _need(ready<=int(observed["probe_ns"])<=start,where+" probe")
                _need(int(observed["free"])>=0 and 0<=int(observed["others"])<len(models),
                      where+" recorded load")
                draft,good,accepted,out,stop,bonus,ordinary=_ngram(
                    plan,observed,prompt+tokens,held,hits,trials,k,w,(before,limits[i]),cancel,where)
                for slot,value in enumerate(draft):
                    _need(_ints(proposals.pop((j,k,slot)),"time_ns proposal")== (end,value),where+" proposal")
                hits+=good
                trials+=len(draft)
            elif cancel:
                accepted,out,stop = 0,[],True
            elif "targets" in plan:
                draft = _lookup(prompt+tokens,w)
                for slot,value in enumerate(draft):
                    item = proposals.pop((j,k,slot))
                    _need(_ints(item,"time_ns proposal")== (end,value),where+" online draft")
                out = []
                accepted = 0
                for slot,value in enumerate(draft):
                    token = plan["targets"][before-1+slot]
                    out.append(token)
                    accepted += token==value
                    stop = token==plan["lookup_eos"]
                    if stop or token!=value:
                        break
            else:
                accepted,out,stop = _reply(plan,prompt,draw,tokens[-1],before,k,w)
            emit = len(out)
            done = stop or before+emit==limits[i]
            corrected=emit-accepted-bonus-ordinary
            rejected=w-int(online)-accepted
            expected = (accepted,corrected,emit,rejected,w-emit)
            _need(_ints(s,"accepted corrected emitted rejected returned")==expected
                  and int(s["terminal"])==int(done),where+" settlement")
            past = n+before-1
            pages = tuple((past+x+15)//16 for x in (0,w,emit))
            peak=max(held,pages[1])
            _need(_ints(s,"pages_before pages_staged pages_after")==pages and
                  _ints(t,"time_ns d granted pages_before pages_staged")== (start,d,w,held,peak),
                  where+" KV rollback")
            after=0 if done else peak if plan.get("hold") else pages[2]
            if online:
                _need(_ints(observed,"held_before held_peak held_after")== (held,peak,after),where+" held pages")
                work.update(bonus=bonus,ordinary=ordinary,raw_hits=good,trimmed=int(observed["raw"])-emit,
                            rollback_unpinned=0 if done else peak-after,
                            terminal_unpinned=peak if done else 0,
                            retained_extra=0 if done else after-pages[2])
            held=after
            for offset,token in enumerate(out):
                pair = _ints(labels.pop((j,k,offset)),"kv_input output")
                _need(pair==(tokens[-1],token), f"{where} offset {offset}: token chain")
                tokens.append(token)
            work.update(verified=w,returned=w-emit,released_pages=pages[1]-pages[2])
            if width>1:
                work.update(drafted=w-int(online),accepted=accepted,corrected=corrected,rejected=rejected)
            cost += end-start
            history.append(dict(round=r,step=k,start_ns=start,end_ns=end,granted=w,accepted=accepted,
                                corrected=corrected,emitted=emit,rejected=rejected,returned=w-emit,
                                pages=list(pages),cancelled=bool(cancel)))
            if online:
                history[-1].update(bonus=bonus,ordinary=ordinary,held=held,issued=peak,
                                   rollback_unpinned=0 if done else peak-after,
                                   terminal_unpinned=peak if done else 0)
        _need((done or mrow["result"]!="success") and len(tokens)==generated==int(lrow["generated"]) and
              _ints(lrow,counts)==tuple(work[x] for x in counts.split()),tag+" generation ledger")
        attempts.append(dict(dispatch_id=j,id=i,attempt=a,arrival_ns=arrival,finish_ns=finish,
                             first_ns=first_ns,result=mrow["result"],generated=generated,tokens=tokens,
                             first_token_observed=first_ns>=0,steps=history,
                             p_ns=None if j in shared_p else prefill[j],draft_ns=rate*work["drafted"],
                             target_ns=None if j in shared else cost-rate*work["drafted"],
                             d_ns=None if j in shared else cost,released_pages=work["released_pages"],
                             **{x:work[x] for x in counts.split()}))
        if online:
            # Waiting cancellation and capacity termination bypass step retirement.
            attempts[-1].update(rule=plan["rule"],load_check="recorded_probe",
                                waiting_unpinned=held if history and not done else 0,
                                **{x:work[x] for x in ("bonus","ordinary","raw_hits","trimmed",
                                   "retained_extra","rollback_unpinned","terminal_unpinned")})
    _need(not labels and not by_step and not proposals and not dynamics,"unmatched tokens, proposals or retirements")
    return dict(status="audited",scope="committed_steps",
                draft_token_ns=rate,lookup_positions=proposal_count,rollback_scope="staged_sequence_extent_pages",
                clock=clock,price_check="recomputed" if clock=="position" else "recorded_duration_only",
                batches=batches,attempts=attempts,shared_d=sorted(shared),shared_p=sorted(shared_p),
                cost_allocation="refused_shared_batch" if shared or shared_p else "exclusive",
                totals=dict(**{x:sum(a[x] for a in attempts) for x in ("generated",*counts.split(),"released_pages")},
                            **{x:paid[x] for x in ("p_ns","draft_ns","target_ns","d_ns")},
                            drained_ns=int(summary["drained_ns"])))


def first_difference(left,right):
    """Compare committed token labels by logical attempt, ignoring verification grouping."""
    def index(audit):
        rows = audit["attempts"]
        by_key = {(r["id"],r["attempt"]):r for r in rows}
        _need(len(by_key)==len(rows),"duplicate logical attempt")
        return by_key

    a,b = index(left),index(right)
    for key in sorted(a.keys() | b.keys()):
        owner = dict(id=key[0],attempt=key[1])
        if key not in a or key not in b:
            return dict(owner,field="present",left=key in a,right=key in b)
        x,y = a[key]["tokens"],b[key]["tokens"]
        for i in range(max(len(x),len(y))):
            p = x[i] if i<len(x) else None
            q = y[i] if i<len(y) else None
            if p!=q:
                return dict(owner,field="token",position=i+1,left=p,right=q)
        if a[key]["result"]!=b[key]["result"]:
            return dict(owner,field="result",left=a[key]["result"],right=b[key]["result"])
    return None
