"""Independent live24 hand calculations. Uses only the installed CLI and CSV receipts."""
import argparse
import csv
import hashlib
import json
import subprocess
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "audit24" / "pressure.json"


def req(name, p=1, d=1, at=0, **more):
    return dict(id=name, p=p, d=d, floor_ns=at, **more)


def job(*rows, **extra):
    return dict(schema="ServeFold.live24/1", source="audit24 synthetic",
                p=[[8, 1, 2, 0, 64, 64] for _ in range(2)],
                d=[[8, 1, 3, 0] for _ in range(2)],
                wire=dict(page_bytes=4, ns_per_page=4), route="least",
                requests=rows, **extra)


def cases():
    # Each tuple is (input, expected successful physical retirements, expected PD commands).
    # Success columns are template, attempt, P, D, arrival, admit, first, finish.
    # DMA columns are dispatch, start, end, bytes. These are independent constants.
    yield "H01", job(req("Z"), req("Y", at=2), req("A", at=1, parents=[dict(id="Z")])), [
        (0, 0, 0, -1, 0, 0, 2, 2), (1, 0, 0, -1, 2, 2, 4, 4), (2, 0, 1, -1, 2, 2, 4, 4)], []
    yield "H02", job(req("Z"), req("Q", d=2, at=1), req("K", at=6, parents=[
        dict(id="Z", lag_ns=9), dict(id="Q", lag_ns=2)])), [
        (0, 0, 0, -1, 0, 0, 2, 2), (1, 0, 1, 0, 1, 1, 3, 10),
        (2, 0, 0, -1, 12, 12, 14, 14)], [(1, 3, 7, 4)]
    for retry in (False, True):
        tools = [dict(server=0, duration_ns=2, timeout_ns=3)]
        if retry:
            tools.append(dict(**tools[0], backoff_ns=1))
        conf = job(req("X", tools=[dict(server=0, duration_ns=6)]),
                   req("W", at=1, tools=tools), req("V", parents=[dict(id="W", lag_ns=1)]))
        yield "H03" + ("r" if retry else "f"), conf, [
            (0, 0, 0, -1, 0, 0, 2, 2), (1, 0, 1, -1, 1, 1, 3, 3),
            (2, 0, 0, -1, 11, 11, 13, 13)][:3 if retry else 2], []
    for lag, p in ((0, 0), (3, 1)):
        yield f"H04d{lag}", job(req("A"), req("B", at=4), req("C", at=5), feedback_ns=lag), [
            (0, 0, 0, -1, 0, 0, 2, 2), (1, 0, p, -1, 4, 4, 6, 6),
            (2, 0, 1-p, -1, 5, 5, 7, 7)], []
    for stop in (4, 6, 9):
        conf = job(req("L", 16, 2, keys=[73], cancel_ns=stop), req("M", 16, 2, 3, keys=[73]))
        conf["p"] = [[1, 1, 2, 0, 64, 64]]
        conf["d"] = [[2, 1, 3, 0]]
        if stop < 9:
            yield f"H05c{stop}", conf, [(1, 0, 0, 0, 3, 6, 8, 15)], [(0, 2, 6, 4), (1, 8, 12, 4)]
        else:
            yield "H05c9", conf, [
                (0, 0, 0, 0, 0, 0, 2, 9), (1, 0, 0, 0, 3, 6, 8, 12)], [(0, 2, 6, 4)]
    yield "H06", job(req("U", d=2), req("V", 17, 2)), [
        (0, 0, 0, 0, 0, 0, 2, 13), (1, 0, 1, 1, 0, 0, 2, 17)], [(0, 2, 10, 4), (1, 2, 14, 8)]
    yield "H07", json.loads(EXAMPLE.read_text(encoding="utf8")), [
        (0, 0, 0, 0, 0, 0, 2, 12), (1, 0, 0, 0, 0, 6, 8, 19),
        (2, 0, 0, -1, 0, 16, 18, 18)], [(0, 2, 6, 4), (1, 12, 16, 4)]
    yield "H08", job(req("U", 32, 2, keys=[81, 9]), req("V", 32, 2, 20, keys=[82, 9]),
                     req("W", 32, 2, 40, keys=[81, 9])), [
        (0, 0, 0, 0, 0, 0, 2, 13), (1, 0, 0, 0, 20, 20, 22, 33),
        (2, 0, 0, 0, 40, 40, 42, 45)], [(0, 2, 10, 8), (1, 22, 30, 8)]
    for name, parent, t in (("H09", "V", 13), ("H12", "U", 11)):
        for p in (0, 1):
            conf = job(req("U", d=2), req("V", d=2), req("K", parents=[dict(id=parent)]),
                       slo=dict(ttft_ns=4, e2e_ns=12), override=dict(id="V", attempt=0, p=p))
            k = 13 if p else t
            yield f"{name}p{p}", conf, [
                (0, 0, 0, 0, 0, 0, 2, 13 if p else 11), (1, 0, p, 1, 0, 0 if p else 2, 2 if p else 4, 13),
                (2, 0, 0, -1, k, k, k+2, k+2)], [(0, 2, 10 if p else 8, 4), (1, 2 if p else 4, 10, 4)]
    for stop in (1, 2):
        yield f"H10c{stop}", job(req("U", cancel_ns=stop), req("K", parents=[dict(id="U")])), [
            (0, 0, 0, -1, 0, 0, 2, 2), (1, 0, 0, -1, 2, 2, 4, 4)][:0 if stop == 1 else 2], []
    for n in (0, 1):
        conf = job(req("R", model_timeout_ns=1, retries=n, retry_ns=2*n), req("T", at=3),
                   req("S", parents=[dict(id="R")]))
        if n:
            conf["override"] = dict(id="R", attempt=1, p=1)
        yield f"H11r{n}", conf, [
            (0, 0, 0, -1, 0, 0, 2, 2), (1, 0, 0, -1, 3, 3, 5, 5),
            (0, 1, 1, -1, 4, 4, 6, 6)][:2+n], []


CANCEL = {"H05c4": [(0, 4, 6, 1)], "H05c6": [(0, 6, 6, 1)], "H10c1": [(0, 1, 2, 0)]}


def read(folder, stem):
    with (folder / (stem + ".csv")).open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def ints(row, fields):
    return tuple(int(row[key]) for key in fields.split())


def check(label, actual, expected):
    if actual != expected:
        raise ValueError(f"{label}: expected {expected}, received {actual}")


def detail(name, config, order, finished, native):
    events = read(native, "events")
    grants = read(native, "grants")
    resources = read(native, "resources")
    rows = config["requests"]
    terminal = {r[0]: r[-2] for r in finished}
    terminal.update({x[0]: x[2] for x in CANCEL.get(name, [])})
    unlocks = [ints(r, "id time_ns worker") for r in events if r["event"] == "unlock"]
    check("unlock IDs", sorted(u[0] for u in unlocks), list(range(len(order))))
    unlock = {i: t for i, t, _ in unlocks}
    published = [ints(r, "id time_ns worker") for r in events if r["event"] == "publish"]
    req = read(native, "requests")
    check("published", sorted(published), sorted(ints(r, "id ready_ns d") for r in req if int(r["d"]) >= 0))
    # These hand cases have one P grant, no overlapping references to one D page,
    # and either a full D hit or an entirely new transfer.
    pages = []
    d_tokens = {int(r["id"]): int(r["output"])-1 for r in req}
    assigned = read(native, "dispatch")
    check("assignment count", len(assigned), len(order))
    visible = []
    for i, (j, attempt) in enumerate(order):
        dispatch = assigned[i]
        check("dispatch", ints(dispatch, "dispatch_id id attempt"), (i, j, attempt))
        p, t = ints(dispatch, "actual_p arrival_ns")
        loads = [0]*len(config["p"])
        for h in range(i):
            if unlock[h] + config.get("feedback_ns", 0) > t:
                loads[int(assigned[h]["actual_p"])] += 1
        visible.extend((i, worker, n) for worker, n in enumerate(loads))
        candidate = loads.index(min(loads))
        check("least", int(dispatch["proposed_p"]), candidate)
        force = config.get("override")
        changed = force and force["id"] == rows[j]["id"] and force["attempt"] == attempt
        check("action", (dispatch["action"], p), ("override", force["p"]) if changed else ("policy", candidate))
        g = [r for r in grants if int(r["id"]) == i]
        pg = [ints(r, "worker start_ns tokens") for r in g if r["stage"] == "0"]
        check("P work", [(a, c) for a, b, c in pg], [(p, rows[j]["p"])])
        check("D work", sum(int(r["tokens"]) for r in g if r["stage"] == "1"), d_tokens.get(i, 0))
        check("unlock owner", [a for h, t0, a in unlocks if h == i], [p])
        pages.append(("P", p, pg[0][1], unlock[i], (rows[j]["p"]+15)//16))
    check("loads", sorted(ints(r, "dispatch_id p visible_load") for r in read(native, "visible")), visible)
    for r in read(native, "reservations"):
        i, d, t = ints(r, "id d time_ns")
        s = rows[order[i][0]]
        need = (s["p"]+s["d"]+14)//16
        hits = 2 if name == "H08" and i == 2 else int(name == "H05c9" and i == 1)
        check("D reservation", ints(r, "full_pages hit_pages pd_pages"), (need, hits, (s["p"]+15)//16-hits))
        pages.append(("D", d, t, terminal[i], need))
    for r in resources:
        t = int(r["time_ns"])
        held = sum(n for s, w, a, b, n in pages if s == r["stage"] and w == int(r["worker"]) and a <= t < b)
        check(f"{r['stage']}{r['worker']} pages at {t}", int(r["used"]), held)
    tools = []
    if name.startswith("H03"):
        tools = [(0, 0, 2, 2, 8, 0, 6, 0), (1, 0, 3, -1, 6, 3, 0, 1)]
        if name == "H03r":
            tools.append((1, 1, 7, 8, 10, 1, 2, 0))
    check("tool calls", [ints(r, "id tool_attempt submit_ns start_ns end_ns wait_ns service_ns timeout")
                         for r in read(native, "tools")], tools)
    logical = read(native, "logical")
    check("logical IDs", [r["id"] for r in logical], [r["id"] for r in rows])
    expected = ["success"]*len(rows)
    if name in CANCEL:
        expected[0] = "cancelled"
    if name == "H03f":
        expected[1:] = ["tool_timeout", "skipped"]
    if name == "H10c1":
        expected[1] = "skipped"
    if name.startswith("H11"):
        expected = ["model_timeout", "success", "skipped"]
    check("outcomes", [r["result"] for r in logical], expected)
    for j, r in enumerate(logical):
        latest = [(a, i) for i, (k, a) in enumerate(order) if k == j]
        check("last attempt", ints(r, "attempt dispatch_id"), latest[-1] if latest else (-1, -1))
    if name.startswith(("H09", "H12")):
        check("paired SLO", [int(r["passed"]) for r in logical], [int(name.endswith("p0")), 0, 1])
    if name == "H06":
        together = [ints(r, "start_ns end_ns bytes") for r in read(native, "slices")
                    if int(r["total_weight"]) > int(r["weight"])]
        check("shared service", together, [(2, 10, 4), (2, 10, 4)])
    return dict(users=len(rows), tool_calls=len(tools), page_samples=len(resources),
                views=len(visible), grants=len(grants))


def verify(name, config, completed, transfers, directory):
    native = directory
    order = sorted(ints(r, "dispatch_id id attempt") for r in read(native, "identity"))
    expected_order = [row[:2] for row in completed]
    if name in CANCEL:
        expected_order.insert(0, (0, 0))
    check("physical to logical", order, [(i, *pair) for i, pair in enumerate(expected_order)])
    finished = sorted(ints(r, "id p d arrival_ns admit_ns first_ns finish_ns output")
                      for r in read(native, "requests"))
    cancelled = sorted(ints(r, "id cancel_ns released_ns output") for r in read(native, "cancelled"))
    check("cancelled", cancelled, CANCEL.get(name, []))
    check("terminal dispatch IDs", sorted(r[0] for r in finished + cancelled), list(range(len(order))))
    for i, (physical, *timing, output) in enumerate(finished):
        row, attempt = expected_order[physical]
        check(f"retirement {physical}", (row, attempt, *timing), completed[i])
        check(f"generated {physical}", output, config["requests"][row]["d"])
    check("PD commands", sorted(ints(r, "id start_ns end_ns bytes") for r in read(native, "commands")), transfers)
    last = {}
    for r in read(native, "resources"):
        stage, worker = r["stage"], int(r["worker"])
        used = int(r["used"])
        capacity = config[stage.lower()][worker][0]
        if not 0 <= used <= capacity:
            raise ValueError(f"page bounds: {r}")
        last[stage, worker] = used
    check("final pinned pages", last, {(s, i): 0 for s in "PD" for i in range(len(config[s.lower()]))})
    return dict(dispatches=len(order), retired=len(finished), cancelled=len(cancelled),
                dma_bytes=sum(r[-1] for r in transfers),
                **detail(name, config, expected_order, finished, native))


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def replay(cli, out, name, config, completed, commands):
    folder = out / name
    folder.mkdir()
    spec, target = folder / "config.json", folder / "result"
    save(spec, config)
    rec = dict(case=name, config_sha256=hashlib.sha256(spec.read_bytes()).hexdigest())
    proc = subprocess.run([cli, "live24", "--config", spec, "--out", target],
                          capture_output=True, text=True, encoding="utf8")
    (folder / "stdout.json").write_text(proc.stdout, encoding="utf8")
    (folder / "stderr.txt").write_text(proc.stderr, encoding="utf8")
    if proc.returncode:
        return dict(rec, status="error", difference=proc.stderr.strip(), code=proc.returncode)
    try:
        summary = json.loads((target / "summary.json").read_text(encoding="utf8"))
        check("CLI summary", json.loads(proc.stdout), summary)
        facts = verify(name, config, completed, commands, target)
    except (KeyError, ValueError, FileNotFoundError) as exc:
        return dict(rec, status="mismatch", difference=str(exc))
    return dict(rec, status="pass", **facts)


def main():
    catalog = {k: v for k, *v in cases()}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--servefold", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", choices=catalog, action="append", help="repeat for a subset")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    reports = [replay(args.servefold.resolve(), args.out, name, *catalog[name])
               for name in dict.fromkeys(args.case or catalog)]
    save(args.out / "audit.json", reports)
    bad = [r["case"] for r in reports if r["status"] != "pass"]
    print(json.dumps(dict(cases=len(reports), failed=bad, report=str(args.out / "audit.json"))))
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())

