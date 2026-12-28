"""Reconstruct the 256 Ouro sample groups and impose explicit release rules."""
import csv
import json
from pathlib import Path
import struct
import sys

if not sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"python"))
import servefold
from workload import digest

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT/"ouro.kvt"
TRACE = "08109cc988b8b384d51636a6ad00e86451943ff1d8c5e7e13f8d480275b0bed9"
POOL = dict(instances=4, pages=2048, batch=16, budget=256)


def write(path, data):
    with path.open("x") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")


def waves():
    # IDs are rank-major. Within a rank contiguous groups each contain eight generations.
    return [[[rank*256 + t*8 + slot for slot in range(8)] for rank in range(8)]
            for t in range(32)]


def native_ids(mode):
    if mode != "wave":
        return list(range(2048))
    return [64*((i % 256)//8) + 8*(i//256) + i%8 for i in range(2048)]


def wave_input(out):
    # Edges in the live protocol must point forward. Keep the header and every
    # row intact, sorting the all-zero release times by round, then source ID.
    raw = TABLE.read_bytes()
    offset = 16 + 4*struct.unpack_from("<i", raw, 12)[0]
    if struct.unpack_from("<i", raw, offset)[0] != 2048:
        raise ValueError("expected 2048 external inputs")
    offset += 4
    rows = [None]*2048
    path = out/"wave.kvt"
    with path.open("xb") as f, (out/"wave-ids.csv").open("x", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id","native_id"])
        f.write(raw[:offset])
        for i,j in enumerate(native_ids("wave")):
            at,_,_,tree,parents,count = struct.unpack_from("<qiiiii", raw, offset)
            if at!=0 or tree>=0 or parents or count<0:
                raise ValueError(f"unexpected input row {i}")
            end = offset + 28 + 4*count
            rows[j] = raw[offset:end]
            writer.writerow([i,j])
            offset = end
        if offset!=len(raw):
            raise ValueError("unexpected input size")
        f.writelines(rows)
    return path


def dependencies(mode):
    result = []
    rounds = waves()
    for prev, nxt in zip(rounds, rounds[1:]):
        if mode == "wave":
            result.extend([i,j,0] for before in prev for i in before for after in nxt for j in after)
        elif mode == "rank":
            result.extend([i,j,0] for before,after in zip(prev,nxt) for i in before for j in after)
        elif mode == "lane":
            result.extend([i,j,0] for before,after in zip(prev,nxt) for i,j in zip(before,after))
        else:
            raise ValueError(mode)
    ids = native_ids(mode)
    return [[ids[i],ids[j],lag] for i,j,lag in result]


def read_ids(file):
    by_id = [None]*2048
    with file.open(newline="") as src:
        for r in csv.DictReader(src):
            i = int(r["id"])
            if i < 0 or i >= 2048 or by_id[i] is not None:
                raise ValueError(f"bad or duplicate ID {i} in {file}")
            by_id[i] = r
    if None in by_id:
        raise ValueError(f"missing ID in {file}")
    return by_id


def analyze(folder, mode, groups):
    ids = native_ids(mode)
    requests = read_ids(folder/"requests.csv")
    actions = read_ids(folder/"decisions.csv")
    rows = [requests[i] for i in ids]
    routes = [actions[i] for i in ids]
    f = [int(r["finish"]) for r in rows]
    group_end = [max(f[i:i+8]) for i in range(0,2048,8)]
    wave_end = [max(group_end[t::32]) for t in range(32)]
    waits, delays, service = [], [], []
    with (folder/"groups.csv").open("x", newline="") as dst:
        w = csv.writer(dst)
        w.writerow(["id","rank","group_index","generation","round","send_ns","instance",
                    "finish_ns","group_end_ns","wave_end_ns","wait_rank_ns","wait_wave_ns",
                    "blocking_ns","native_id"])
        for i,(r,d) in enumerate(zip(rows,routes)):
            block, slot = divmod(i,8)
            rank, t = divmod(block,32)
            release = 0
            if t:
                release = {"lane":f[i-8],"rank":group_end[block-1],"wave":wave_end[t-1]}[mode]
            sent = int(r["send"])
            if sent != release or sent != int(d["send_ns"]) or d["actual_instance"] != r["instance"]:
                raise ValueError(f"id={i}, expected send={release}, actual send={sent}, dispatch={d['send_ns']}")
            local = group_end[block] - f[i]
            global_wait = wave_end[t] - f[i]
            delay = 0 if t==31 else {"lane":0,"rank":local,"wave":global_wait}[mode]
            waits.append(local)
            delays.append(delay)
            service.append(f[i]-sent)
            w.writerow([i,rank,groups[block],slot,t,sent,r["instance"],f[i],group_end[block],
                        wave_end[t],local,global_wait,delay,ids[i]])
    metrics = json.loads((folder/"metrics.json").read_bytes())
    if max(f) != metrics["flow_end_ns"] or max(f) != metrics["inference_finish_ns"]:
        raise ValueError("graph and inference end must both equal final delivery")
    # The 64 individual chains partition each span into service and waiting.
    for rank in range(8):
        for slot in range(8):
            ids = range(256*rank+slot, 256*(rank+1), 8)
            if sum(service[i]+delays[i] for i in ids) != f[ids[-1]]:
                raise ValueError("chain time does not close")
    return dict(drain_ns=max(f), last_id=f.index(max(f)), group_wait_sample_ns=sum(waits),
                blocking_sample_ns=sum(delays), service_sample_ns=sum(service),
                **{k:metrics[k] for k in ("p90_ttft_ns","p90_e2e_ns","hit_tokens","preempt","outputs")})


def main(out, modes=("lane","rank","wave")):
    meta = json.loads((ROOT/"ouro.json").read_bytes())
    if meta["kvt_sha256"]!=TRACE or digest(TABLE)!=TRACE:
        raise ValueError("requires the bundled Ouro step 1 KVT and metadata")
    groups = meta["group_indices"]
    if groups != [rank+8*t for rank in range(8) for t in range(32)]:
        raise ValueError("unexpected group order")
    out.mkdir(parents=True)
    write(out/"protocol.json", dict(trace=TRACE, metadata=digest(ROOT/"ouro.json"), n=2048,
          pool=POOL, admission="grant", clock="position", provenance="observed lengths, simulated dependencies"))
    stats=[]
    for mode in modes:
        trace = wave_input(out) if mode=="wave" else TABLE
        graph = out/(mode+".json")
        edges = dependencies(mode)
        write(graph, {"after":edges})
        for policy in ("least","kv"):
            cell = out/f"{mode}-{policy}"
            spec = dict(pool=POOL, model="position", admission="grant", route=policy,
                        interaction=str(graph), apc="on")
            servefold.online(spec, trace=trace, out=cell)
            row = dict(mode=mode, route=policy, edges=len(edges), **analyze(cell, mode, groups))
            stats.append(row)
            print(json.dumps(row), flush=True)
        pair = servefold.compare(out/f"{mode}-least",out/f"{mode}-kv",out/f"{mode}-diff",
                                 e2e_ms=15000, note="Ouro sample groups under a simulated "+mode+
                                 " release rule. E2E starts at actual dispatch. Check groups.csv for synchronization waits.")
        left,right = (read_ids(out/f"{mode}-{r}"/"requests.csv") for r in ("least","kv"))
        first = pair["first_dispatch_change"]
        write(out/f"{mode}-changes.json", dict(
            first_source_id=native_ids(mode).index(first["id"]) if first else None,
            trace_sha256=digest(trace),
            different_workers=sum(a["instance"]!=b["instance"] for a,b in zip(left,right)),
            different_releases=sum(a["send"]!=b["send"] for a,b in zip(left,right)),
            first_worker_change=pair["first_dispatch_change"]))
    with (out/"results.csv").open("x", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=stats[0].keys())
        w.writeheader()
        w.writerows(stats)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
