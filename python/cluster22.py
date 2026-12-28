"""Compile causal cluster plans, run the native scheduler and bind physical events to request identities."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "bin" / ("cluster22.exe" if os.name == "nt" else "cluster22")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def records(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class Graph:
    def __init__(self, plan, layout):
        self.plan, self.layout = plan, layout
        self.routes = {**plan["routes"], **layout.get("routes", {})}
        self.cards = plan["cards"]
        self.pools = list(self.cards)
        self.caps = []
        for name, spec in self.cards.items():
            lender, maximum = spec.get("borrow", [None, 0])
            self.caps.append((spec["pages"], self.pools.index(lender) if lender is not None else -1, maximum))
        for host, pages in plan.get("hosts", {}).items():
            self.pool(host, pages)
        self.links = list(plan["links"])
        self.groups = {}
        self.tasks = []
        self.jobs = []
        self.credits = {}
        self.placements = layout["placement"]
        self.reserved=set()
        for binding, place in self.placements.items():
            model = place.get("model",binding)
            stages = place["pipeline"]
            require(stages, "empty pipeline")
            via = [c for c in place.get("via", []) if c not in plan.get("hosts", {})]
            for card in [*stages, place["decode"], *place.get("experts", {}).values(), *via]:
                require(card in self.cards and model in self.cards[card]["models"], f"{model} cannot run on {card}")
                require(self.cards[card]["kind"] in plan["prices"][model], f"no price for {model}/{card}")
                self.reserved.add(card)
                lender,maximum=self.cards[card].get("borrow",[None,0])
                if maximum:
                    self.reserved.add(lender)
            for i, width in enumerate(place.get("windows", [])):
                require(len(place["windows"])==len(stages)-1 and width>0, "invalid pipeline credits")
                self.credits[binding,i] = self.pool(f"pp/{binding}/{i}", width)
        identities = set()
        for j, request in enumerate(plan["requests"]):
            identity = (request["id"], request["attempt"])
            require(identity not in identities and request["dispatch_id"] == j, "duplicate request or wrong dispatch order")
            identities.add(identity)
            self.job = j
            self.model = request["model"]
            self.jobs.append((request["arrival_ns"], request.get("cancel_ns", -1)))
            self.binding = request.get("replica",self.model)
            place = self.placements[self.binding]
            require(place.get("model",self.binding)==self.model,"replica bound to different model")
            self.lower(request, place)

    def pool(self, name, cap):
        require(name not in self.pools, f"duplicate pool {name}")
        self.pools.append(name)
        self.caps.append((cap,-1,0))
        return len(self.pools)-1

    def node(self, op, name, deps, device=-1, units=1, group=0, setup=0, slope=0, limit=None,
             route=(), source="", target=""):
        serial = len(self.tasks)
        self.tasks.append(dict(serial=serial, job=self.job, op=op, name=name, device=device,
                               units=units, group=group, setup=setup, slope=slope,
                               limit=units if limit is None else limit,
                               deps=list(deps), route=list(route), source=source, target=target))
        return serial

    def compute(self, card, name, units, deps):
        spec = self.cards[card]
        require(self.model in spec["models"], f"illegal placement on {card}")
        cost = self.plan["prices"][self.model][spec["kind"]][name]
        if isinstance(cost,dict):
            # Exact single-request shapes. Missing shapes must not be interpolated.
            setup, slope, limit = cost["single_ns"][str(units)], 0, units
        else:
            setup, slope, limit = cost
        require(0 < units <= limit, f"{name} work exceeds batch limit")
        group = self.groups.setdefault((self.model, name), len(self.groups))
        return self.node("C", name, deps, self.pools.index(card), units, group, setup, slope, limit,
                         target=card)

    def transfer(self, source, target, name, size, deps):
        require(size > 0, "empty payload")
        if source == target:
            return self.node("M", name+".local", deps, source=source, target=target)
        route = [self.links.index(k) for k in self.routes[source+">"+target]]
        require(route, f"empty route {source}>{target}")
        return self.node("N", name, deps, units=size, route=route, source=source, target=target)

    def release(self, lease, deps):
        return self.node("R", "release", deps, lease, source=self.tasks[lease]["target"])

    def experts(self, place, req, card, dep):
        require(place["top_k"]>0 and place["expert_bytes"]>0, "empty expert fanout")
        if "gates" in req:
            gates = req["gates"]
            require(len(gates)==req["prompt"] and all(len(set(group))==len(group)==place["top_k"]
                    for group in gates), "invalid top-k route")
            loads = {}
            for group in gates:
                for expert in group:
                    loads[expert] = loads.get(expert,0)+1
        else:
            loads = req["expert_tokens"]
        require(sum(loads.values()) == req["prompt"]*place["top_k"], "unbalanced expert routing")
        returns = []
        for expert, count in loads.items():
            require(0 < count <= req["prompt"], "invalid expert load")
            dest = place["experts"][expert]
            nbytes = count * place["expert_bytes"]
            sent = self.transfer(card, dest, "dispatch."+expert, nbytes, [dep])
            done = self.compute(dest, "expert."+expert, count, [sent])
            returns.append(self.transfer(dest, card, "combine."+expert, nbytes, [done]))
        return self.node("M", "expert.join", returns)

    def lower(self, r, place):
        pipeline, pages = place["pipeline"], r["pages"]
        steps=r["steps"]
        require(type(steps) is int and steps>=0, "invalid decode steps")
        for key,delta in r.get("growth",{}).items():
            require(key.isdecimal() and 0<=int(key)<steps and str(int(key))==key
                    and type(delta) is int and delta>0, "invalid growth step or size")
        source = pipeline[-1]
        hold = self.node("A","kv.source",[],self.pools.index(source),pages,target=source)
        prior, credit = hold, None
        for i, card in enumerate(pipeline):
            next_credit = None
            if (self.binding,i) in self.credits:
                pool = self.credits[self.binding,i]
                next_credit = self.node("A","credit",[prior],pool,target=self.pools[pool])
            done = self.compute(card, "p"+str(i), r["prompt"], [prior if next_credit is None else next_credit])
            if credit is not None:
                self.release(credit,[done])
            credit = next_credit
            if place.get("expert_stage")==i:
                done = self.experts(place,r,card,done)
            if i+1<len(pipeline):
                done = self.transfer(card,pipeline[i+1],"activation",r["prompt"]*place["activation_bytes"],[done])
            prior = done
        require(("expert_tokens" in r)+("gates" in r) == ("expert_stage" in place) and
                ("expert_stage" not in place or 0<=place["expert_stage"]<len(pipeline)), "missing expert stage")
        if steps==0:
            self.release(hold,[prior])
            return
        hosts = self.plan.get("hosts", {})
        for dest in [*place.get("via", []), place["decode"]]:
            if source == dest:
                continue
            name = "spill" if dest in hosts else "restore" if source in hosts else (
                "pd" if source==pipeline[-1] else "migrate")
            new = self.node("A","kv.reserve",[prior],self.pools.index(dest),pages,target=dest)
            sent = self.transfer(source,dest,name,pages*self.plan["page_bytes"],[new])
            prior = self.node("M","publish",[sent],source=source,target=dest)
            self.release(hold,[prior])
            hold, source = new, dest
        growth = []
        for step in range(r["steps"]):
            extra = r.get("growth",{}).get(str(step),0)
            if extra:
                prior = self.node("A","kv.grow",[prior],self.pools.index(source),extra,target=source)
                growth.append(prior)
            prior = self.compute(source,"decode",1,[prior])
        for lease in [hold,*growth]:
            self.release(lease,[prior])

    def write(self, path):
        with path.open("w", encoding="ascii",newline="\n") as f:
            print(self.plan["page_bytes"],len(self.links),len(self.pools),len(self.jobs),len(self.tasks),file=f)
            for row in [*self.plan["links"].values(),*self.caps,*self.jobs]:
                print(*row,file=f)
            for x in self.tasks:
                print(*(x[k] for k in ("op","job","device","group","units","setup","slope","limit")),
                      len(x["deps"]),len(x["route"]),*x["deps"],*x["route"],file=f)


def wire_times(graph, directory, events):
    """Emit a row per completed store-and-forward hop, including cancelled sends."""
    entry={e["serial"]:e["start_ns"] for e in events if e["op"]=="N" and e["start_ns"]>=0}
    active={}
    names=("dispatch_id","serial","hop","link","bytes","enter_ns","setup_ns","service_ns",
           "end_ns","queue_ns","solo_ns","sharing_delay_ns","shared_ns")
    with (directory/"slices.csv").open(newline="") as src, \
            (directory/"hops.csv").open("w",newline="") as dest:
        log=csv.writer(dest)
        log.writerow(names)
        for r in csv.DictReader(src):
            k,h,m,a,b=(int(r[v]) for v in ("serial","hop","link","start_ns","end_ns"))
            first,shared=active.setdefault(k,(a,0))
            if int(r["total_weight"])>int(r["weight"]):
                shared+=b-a
            if r["remaining_bytes"]!="0":
                active[k]=first,shared
                continue
            link=graph.links[m]
            setup,slope=graph.plan["links"][link]
            page=graph.plan["page_bytes"]
            size=events[k]["units"]
            solo=(size*slope+page-1)//page
            wait=first-entry[k]-setup
            delay=b-first-solo
            require(wait>=0 and delay>=0 and graph.tasks[k]["route"][h]==m,"invalid hop service")
            log.writerow([events[k]["dispatch_id"],k,h,link,size,entry[k],setup,first,b,wait,solo,delay,shared])
            del active[k]
            if h+1==len(graph.tasks[k]["route"]):
                require(events[k]["end_ns"]==b,"unmatched network completion")
                del entry[k]
            else:
                entry[k]=b
    require(not entry and not active,"unterminated network trace")


def billing(graph,drain):
    mode=graph.plan.get("rental","inventory")
    require(mode in ("inventory","placement"),"unknown rental scope")
    cards=[c for c in graph.cards if mode=="inventory" or c in graph.reserved]
    rate=sum(graph.cards[c]["rate"] for c in cards)
    return dict(scope=mode,cards=cards,rate=rate,cost_nano=drain*rate)


def summarize(graph, directory):
    rows = records(directory / "jobs.csv")
    tasks = records(directory / "tasks.csv")
    require(len(rows)==len(graph.jobs) and len(tasks)==len(graph.tasks),"partial native return")
    outcomes = []
    for j,(r,receipt) in enumerate(zip(graph.plan["requests"],rows)):
        require(int(receipt["job"])==j, "wrong dispatch")
        end = int(receipt["end_ns"])
        ok = not int(receipt["cancelled"]) and end-r["arrival_ns"]<=r["deadline_ns"]
        outcomes.append(dict(id=r["id"],attempt=r["attempt"],dispatch_id=j,model=r["model"],
                             end_ns=end,cancelled=bool(int(receipt["cancelled"])),met=ok))
    drain = max(x["end_ns"] for x in outcomes)
    bill=billing(graph,drain)
    rent=bill["cost_nano"]
    events = []
    for task,row in zip(graph.tasks,tasks):
        require((task["serial"],task["job"])==(int(row["serial"]),int(row["job"])),"misbound event")
        r = outcomes[task["job"]]
        e = {k:r[k] for k in ("id","attempt","dispatch_id","model")}
        e.update({k:task[k] for k in ("serial","name","op","source","target","units")})
        e.update({k:int(row[k]) for k in ("ready_ns","start_ns","end_ns","batch")})
        events.append(e)
    with (directory/"events.csv").open("w",encoding="utf-8",newline="") as f:
        w = csv.DictWriter(f,fieldnames=events[0].keys())
        w.writeheader()
        w.writerows(events)
    wire_times(graph,directory,events)
    batches = {name:{} for name in graph.cards}
    for e in events:
        if e["op"]=="C" and e["start_ns"]>=0:
            batches[e["target"]][e["batch"]] = e["end_ns"]-e["start_ns"]
    busy = {name:sum(v.values()) for name,v in batches.items()}
    require(all(t<=drain for t in busy.values()),"overlapping device batches")
    blockers = [{k:e[k] for k in ("dispatch_id","serial","name","target","ready_ns","start_ns")}
                for e in events if e["op"]=="A" and e["start_ns"]>e["ready_ns"]]
    details = dict(busy_ns=busy,idle_ns={c:drain-t for c,t in busy.items()},
                   batches={c:len(v) for c,v in batches.items()},blocked=blockers,
                   pools=graph.pools,links=graph.links)
    save(directory/"resources.json",details)
    return dict(name=graph.layout["name"],drained_ns=drain,cost_nano=rent,billing=bill,
                eligible=all(x["met"] for x in outcomes) and rent<=graph.plan["budget_nano"],
                outcomes=outcomes)


def decide(candidates, budget):
    """Select only an uncontested minimum. Preserve why the other arms failed."""
    rejected={}
    valid=[]
    for arm in candidates:
        cancelled=[r["dispatch_id"] for r in arm["outcomes"] if r["cancelled"]]
        late=[r["dispatch_id"] for r in arm["outcomes"] if not r["met"] and not r["cancelled"]]
        excess=max(0,arm["cost_nano"]-budget)
        if cancelled or late or excess:
            rejected[arm["name"]]=dict(cancelled=cancelled,late=late,excess_nano=excess)
        else:
            valid.append((arm["cost_nano"],arm["drained_ns"],arm["name"]))
    valid.sort()
    best=[name for cost,drain,name in valid if (cost,drain)==valid[0][:2]]
    return dict(status="infeasible" if not best else "winner" if len(best)==1 else "tie",
                selected=best[0] if len(best)==1 else None,best=best,rejected=rejected)


def run(plan, out, binary=BINARY):
    plan, out, binary = Path(plan).resolve(), Path(out).resolve(), Path(binary).resolve(strict=True)
    raw = plan.read_bytes()
    spec = json.loads(raw)
    if spec["schema"]=="cluster22/migrate":
        if __package__:
            from .migrate22 import execute
        else:
            from migrate22 import execute
        return execute(raw,plan,out,binary)
    if spec["schema"]=="cluster22/stages":
        if __package__:
            from .stagepool22 import execute
        else:
            from stagepool22 import execute
        return execute(raw,plan,out,binary)
    if spec["schema"]=="cluster22/pool":
        if __package__:
            from .pool22 import execute
        else:
            from pool22 import execute
        return execute(raw,plan,out,binary)
    if spec["schema"]=="cluster22/live":
        if __package__:
            from .live22 import execute
        else:
            from live22 import execute
        return execute(raw,plan,out,binary)
    require(spec["schema"]=="cluster22/1","unsupported schema")
    layouts = spec["layouts"]
    names = [x["name"] for x in layouts]
    require(names and len(set(names))==len(names) and all(re.fullmatch("[a-z][a-z0-9_]*",n) for n in names),
            "invalid or duplicate layout")
    require(spec["budget_nano"]>=0 and all(x["rate"]>=0 for x in spec["cards"].values()),
            "negative rate or budget")
    require(not out.exists(),"new output required")
    temp = out.with_name(out.name+".building")
    temp.mkdir()
    (temp/"plan.json").write_bytes(raw)
    arms, choices = [], {}
    binary_hash = digest(binary)
    target=spec.get("fork_at")
    if target is not None:
        require(type(target) is int and 0<=target<len(spec["requests"]) and len(layouts)>1,
                "fork needs a dispatch and two layouts")
        require(len({x.get("service","weighted") for x in layouts})==1,"fork requires one service")
    def compile_layout(layout):
        g=Graph(spec,layout)
        g.write(temp/(layout["name"]+".plan"))
        return g
    # Only a physical fork needs all sibling plans before the first launch.
    graphs=map(compile_layout,layouts)
    if target is not None:
        graphs=list(graphs)
    for index,graph in enumerate(graphs):
        layout=graph.layout
        name=layout["name"]
        if target is None or not index:
            argv = [str(binary),name+".plan",name,layout.get("service","weighted")]
            if spec.get("trace_pages"):
                argv.append("--pages")
            if target is not None:
                argv.extend(["--fork",str(target)])
                for child in names[1:]:
                    argv.extend([child+".plan",child])
            process = subprocess.run(argv,cwd=temp,capture_output=True,text=True)
            save(temp/(name+".receipt.json"),dict(argv=argv,exit=process.returncode,stderr=process.stderr))
            process.check_returncode()
        arm = summarize(graph,temp/name)
        arms.append(arm)
        choices.setdefault(layout["case"],[]).append(arm)
    decisions={case:decide(candidates,spec["budget_nano"]) for case,candidates in choices.items()}
    selected={case:d["selected"] for case,d in decisions.items()}
    require(digest(binary)==binary_hash,"binary changed")
    result = dict(schema=spec["schema"],source=spec["source"],units="ns",binary_sha256=binary_hash,
                  sdk_sha256=digest(__file__),input_sha256=digest(temp/"plan.json"),arms=arms,
                  selected=selected,decisions=decisions)
    if target is not None:
        result["fork"]=dict(dispatch_id=target,base=names[0],order=names[1:],
                            at_ns=spec["requests"][target]["arrival_ns"])
    save(temp/"summary.json",result)
    temp.rename(out)
    return result


def cli(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--binary",type=Path,default=BINARY)
    args = p.parse_args(argv)
    print(json.dumps(run(args.plan,args.out,args.binary),ensure_ascii=False))


if __name__=="__main__":
    cli()
