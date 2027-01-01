"""Replica routing with completion-visible APC and optional shared KV migration."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from workload import digest, inspect, pack_csv
from api18 import load_config
from ingest20 import ingest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "bin/j1_23"
ROUTES = {"rr": 0, "least": 2, "kv": 5}
TP1 = ROOT / "examples/f23/tp1.txt"
DOMAIN = ROOT / "examples/f23/tp1-domain.json"


def number(x, minimum=0, maximum=2**31-1):
    if type(x) is not int or not minimum <= x <= maximum:
        raise ValueError(f"expected integer in [{minimum},{maximum}], got {x!r}")
    return x


def parameters(cfg, count):
    extra = set(cfg) - {"trace","pool","route","model","override","cancel_ns","transfer","cache","advance23","feedback_ns","batch_alias"}
    model = cfg.get("model","position")
    if extra or model not in ("position","tp1-4090"):
        raise ValueError(f"expected position or tp1-4090 clock, unknown options {sorted(extra)}")
    pool = cfg["pool"]
    if set(pool) != {"instances","pages","batch","budget"}:
        raise ValueError("pool needs instances, pages, batch, budget")
    n = number(pool["instances"],2,4)
    args = [n,number(pool["pages"],1),number(pool["batch"],1,2048),
            number(pool["budget"],1),ROUTES[cfg.get("route","least")]]
    if "override" in cfg:
        point = cfg["override"]
        if set(point) != {"id","instance"}:
            raise ValueError("override needs id and instance")
        args.extend((number(point["id"],0,count-1),number(point["instance"],0,n-1)))
    else:
        args.extend((-1,-1))
    t = dict(page_bytes=4096,ns_per_page=0,setup_ns=0,shared=True,min_pages=1,policy="always")
    if "transfer" in cfg:
        transfer = cfg["transfer"]
        if set(transfer)-t.keys() or "ns_per_page" not in transfer:
            raise ValueError("invalid transfer or missing ns_per_page")
        t.update(transfer)
    if type(t["shared"]) is not bool:
        raise ValueError("transfer.shared expects bool")
    if "advance23" in cfg:
        if cfg["advance23"] not in ("span","buffer","combined"):
            raise ValueError("J1 advance23 must be span, buffer or combined")
        if model == "tp1-4090" and cfg["advance23"] != "buffer":
            raise ValueError("J1 spans require the position clock. Use buffer or omit advance23")
    cache = cfg.get("cache","native")
    policies = ("always","estimate","batch")
    if cache not in ("native","recycle") or t["policy"] not in policies:
        raise ValueError("cache must be native or recycle, transfer.policy must be always, estimate or batch")
    if model=="tp1-4090" and (n!=2 or pool["pages"] not in (144,288) or
            pool["batch"]!=12 or pool["budget"]!=384 or t["policy"]!="always"):
        raise ValueError("tp1-4090 needs two replicas, B12 Q384, 144 or 288 pages and transfer.policy=always")
    args.extend((number(t["page_bytes"],1),number(t["ns_per_page"],0,2**63-1),
                 number(t["setup_ns"],0,2**63-1),int(t["shared"]),number(t["min_pages"],1),
                 policies.index(t["policy"]),int(cache=="recycle")))
    if cfg.get("advance23") in ("span","combined") and ("feedback_ns" in cfg or cfg.get("batch_alias")):
        raise ValueError("feedback_ns and batch_alias require buffer or explicit stepping")
    cancel = cfg.get("cancel_ns",{})
    alias = cfg.get("batch_alias",False)
    if type(alias) is not bool or (alias and (cancel or t["ns_per_page"])):
        raise ValueError("batch_alias expects a bool, requires no transfer or cancellation when enabled")
    if "feedback_ns" in cfg:
        number(cfg["feedback_ns"],0,2**63-1)
        if cancel or t["ns_per_page"]:
            raise ValueError("feedback_ns requires no transfer or cancellation")
    args.append(len(cancel))
    for key,time in cancel.items():
        if str(int(key)) != key:
            raise ValueError("cancel_ns keys must be canonical decimal ids")
        args.extend((number(int(key),0,count-1),number(time,0,2**63-1)))
    return " ".join(map(str,args))+"\n"


def coverage(out, domain, link):
    """Count by the two historical TP1 clocks and price buckets."""
    counts = [{phase:dict(observed=0,interpolated=0,endpoint=0)
               for phase in ("pure","dec","mixed")} for _ in range(2)]
    with (out/"batches.csv").open() as f:
        for row in csv.DictReader(f):
            k,n,d = (int(row[i]) for i in ("instance","tokens","decode"))
            phase = "dec" if n==d else "mixed" if d else "pure"
            widths = domain["domain"][k][phase]["support"]
            how = ("observed" if n in widths else
                   "interpolated" if widths[0]<n<widths[-1] else "endpoint")
            counts[k][phase][how] += 1
    report = dict(stack=domain["stack"],profile=domain["profile"],
                  simulated_link=link,price_buckets=counts)
    (out/"clock.json").write_text(json.dumps(report,indent=2)+"\n")


def normalize_csv(src, directory):
    """Preserve original IDs and reject invalid rows before any J1 engine runs."""
    directory = Path(directory)
    csv_input, trace = directory/"csv", directory/"trace.kvt"
    meta = ingest(src,csv_input)
    pack_csv(csv_input/"trace.csv",trace,True,ROOT/"bin/servefold")
    return trace, csv_input/"ids.csv", meta["origin_ns"]


def pack_tree(source, trace):
    """The native packer consumes a token stream. Preserve one request per line."""
    trees, last_external = 0, -1
    with source.open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            row = raw.split()
            if not row:
                continue
            if (len(row)<6 or not (row[0]==b"-1" or row[0].isdigit())
                    or not all(x.isdigit() for x in row[1:])):
                raise ValueError(f"tree line {line}: expected tree, floor, lengths, parents and page labels")
            tree, floor, p, d, parents = map(int, row[:5])
            at = 5 + 2*parents
            if at>=len(row) or int(row[at])!=len(row)-at-1:
                raise ValueError(f"tree line {line}: parent or page label count does not match the line")
            if int(row[at])>(p+d-1)//16:
                raise ValueError(f"tree line {line}: too many page labels")
            if tree==-1:
                if parents or floor<last_external:
                    raise ValueError(f"tree line {line}: external rows must be ordered and have no parents")
                last_external = floor
            elif tree>trees:
                raise ValueError(f"tree line {line}: next new tree must be {trees}")
            elif tree==trees:
                trees += 1
    packed = subprocess.run([ROOT/"bin/servefold","--pack",source,trace,"1"],capture_output=True,text=True)
    if packed.returncode:
        raise ValueError(packed.stderr.strip() or "invalid tree input")


def tree_tables(folder):
    """Bind exactly the native records used to audit releases and recover a ranking."""
    return {name: digest(folder/name) for name in ("requests.csv","decisions.csv","summary.json","events.csv")}


def tree_control(base, identity, n):
    source = json.loads((base/"identity.json").read_bytes())
    path = base/"arrivals.csv"
    if (source.get("arrivals")!="parents" or source.get("tree_contract")!=identity["tree_contract"]
            or source["trace"]!=identity["trace"] or source["binary"]!=identity["binary"]
            or digest(path)!=source["arrivals_sha256"]):
        raise ValueError("frozen_from requires the same live tree, settings, binary and intact arrivals")
    with path.open() as f:
        rows = list(csv.DictReader(f))
    if len(rows)!=n or any(int(r["id"])!=i or r["status"]!="ok" for i,r in enumerate(rows)):
        raise ValueError("frozen_from requires a fully completed baseline")
    identity["frozen_from"] = digest(base/"identity.json")
    return " ".join(r["arrival_ns"] for r in rows)+"\n"


def run(config, out):
    """Read one study. Trace paths belong to the config. Output must be new."""
    config,out = Path(config),Path(out)
    cfg = load_config(config)
    if "compare_arrivals" in cfg:
        from parents23 import run as compare_arrivals
        return compare_arrivals(config,out)
    mode = cfg.pop("arrivals","external")
    if mode not in ("external","parents","frozen") or ("frozen_from" in cfg)!=(mode=="frozen"):
        raise ValueError("arrivals must be external, parents or frozen with frozen_from")
    frozen = cfg.pop("frozen_from",None)
    if mode!="external" and (cfg.get("model","position")!="position" or cfg.get("cache","native")!="native"
            or cfg.get("advance23","buffer")!="buffer"
            or "feedback_ns" in cfg or "quote" in cfg or (mode=="frozen" and cfg.get("cancel_ns"))):
        raise ValueError("tree mode needs position, native cache, no delayed feedback, quote or span; frozen forbids cancellation")
    src = (config.parent / cfg["trace"]).resolve()
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        trace = src
        if src.suffix==".txt" and mode!="external":
            trace = Path(tmp)/"tree.kvt"
            pack_tree(src,trace)
        elif src.suffix == ".csv":
            trace, ids, _ = normalize_csv(src,tmp)
        elif src.suffix != ".kvt":
            raise ValueError("expected a .kvt or .csv trace")
        meta = inspect(trace)
        if not meta["apc"] or bool(meta["tree_rows"])!=(mode!="external"):
            raise ValueError("J1 requires APC and a tree exactly when arrivals=parents or frozen")
        pricing = []
        if "quote" in cfg:
            q = cfg.pop("quote")
            if set(q) not in ({"ns_per_page"},{"ns_per_page","id","time_ns"}):
                raise ValueError("quote requires ns_per_page and optionally id with time_ns")
            t = cfg.get("transfer",{})
            if not t.get("ns_per_page") or t.get("policy") not in ("estimate","batch"):
                raise ValueError("quote requires an active link with estimate or batch")
            number(q["ns_per_page"],1,2**63-1)
            if "id" in q:
                number(q["id"],0,meta["requests"]-1)
                number(q["time_ns"],0,2**63-1)
            pricing = ["--quote",str(q["ns_per_page"]),str(q.get("id",-1)),str(q.get("time_ns",-1))]
        payload = parameters(cfg,meta["requests"])
        identity = dict(config=digest(config),source=digest(src),trace=digest(trace),binary=digest(BINARY))
        cmd = [BINARY,trace,out]
        if cfg.get("model")=="tp1-4090":
            domain = json.loads(DOMAIN.read_bytes())
            identity.update(profile=digest(TP1),domain=digest(DOMAIN))
            if identity["profile"]!=domain["profile"]:
                raise ValueError("tp1-4090 profile does not match domain")
            cmd.append(TP1)
        if "feedback_ns" in cfg:
            if len(cmd)==3:
                cmd.append("-")
            cmd.append(str(cfg["feedback_ns"]))
        if "advance23" in cfg:
            identity["advance23"] = cfg["advance23"]
            cmd.append(cfg["advance23"])
        if cfg.get("batch_alias"):
            cmd.append("--batch-alias")
        if mode!="external":
            contract = {k:v for k,v in cfg.items() if k not in ("trace","override")}
            identity["tree_contract"] = sha256(json.dumps(contract,sort_keys=True).encode()).hexdigest()
            identity["arrivals"] = mode
            cmd.append("--"+mode)
            if mode=="frozen":
                payload += tree_control(config.parent/frozen,identity,meta["requests"])
        result = subprocess.run(cmd+pricing,input=payload,text=True,capture_output=True)
        if result.returncode:
            raise ValueError(result.stderr.strip() or f"J1 exited with status {result.returncode}")
        if cfg.get("advance23") in ("span","combined"):
            identity["decode"] = json.loads(result.stderr)
        if src.suffix == ".csv":
            ids.rename(out/"ids.csv")
    if cfg.get("model")=="tp1-4090":
        coverage(out,domain,cfg.get("transfer",{}).get("ns_per_page",0)>0)
    if mode!="external":
        identity["arrivals_sha256"] = digest(out/"arrivals.csv")
        identity["tree_tables"] = tree_tables(out)
    (out/"identity.json").write_text(json.dumps(identity,indent=2)+"\n")
    return json.loads((out/"summary.json").read_bytes())


def cli(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config",type=Path)
    ap.add_argument("out",type=Path)
    a = ap.parse_args(argv)
    print(json.dumps(run(a.config,a.out)))


if __name__ == "__main__":
    cli(sys.argv[1:])
