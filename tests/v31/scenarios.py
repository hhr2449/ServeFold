"""Small, deterministic scheduler contracts for the public audit CLI."""
import json
import subprocess

MS = 1_000_000


def expect(label, actual, expected):
    if actual != expected:
        raise ValueError(f"{label}: expected {expected!r}, got {actual!r}")


def job(rows, *, pages=8, width=2, policy="fcfs", threshold=0, interval=1, page=32):
    requests = []
    for n, (rid, at_ms, prompt, output, priority) in enumerate(rows):
        requests.append(dict(id=rid, arrival_ns=at_ms*MS, prompt_ids=[100+n]*prompt,
                             output_ids=[500+n]*output, priority=priority))
    config = dict(page_size=page, pages=pages, max_seqs=width, budget=64, apc=True,
                  full_isl=True, policy=policy, long_prefill_token_threshold=threshold,
                  prefill_schedule_interval=interval)
    return dict(config=config, requests=requests, clock=dict(kind="step", step_ns=5*MS))


def check_receipt(name, case, result, target):
    expect(name+" backend", result["backend"], "fast")
    expect(name+" target", result["fast_runtime"]["target"], target)
    expect(name+" fallback", result.get("fallback"), None)
    config = dict({"policy": "fcfs", "long_prefill_token_threshold": 0,
                   "prefill_schedule_interval": 1}, **case["config"])
    expect(name+" config", result["effective_config"], config)
    interval = config["prefill_schedule_interval"] if target == "a772dcc2" else 1
    expect(name+" local interval", result["local_prefill_interval"], interval)
    for request, row in zip(case["requests"], result["rows"], strict=True):
        expect(name+" id", row["id"], request["id"])
        expect(name+" output", row["output_ids"], request["output_ids"])
        times = row["token_ns"]
        expect(name+" count", len(times), len(request["output_ids"]))
        expect(name+" first/last", [times[0], times[-1]], [row["first_ns"], row["finish_ns"]])


def run_suite(launcher, env, out):
    def run(name, case, target="a772dcc2", *, reject=False):
        source, dest = out/(name+".input.json"), out/(name+".json")
        source.write_text(json.dumps(case)+"\n", encoding="utf-8")
        cmd = [launcher, "audit", "run", source, "--backend", "fast", "--audit",
               "--fast-target", target, "--out", dest]
        child = subprocess.run(cmd, cwd=out, env=env, capture_output=True, text=True)
        if reject:
            if child.returncode != 2 or "requires policy=priority" not in child.stderr or dest.exists():
                raise ValueError(f"{name}: expected FCFS rejection, got {child.returncode} {child.stderr}")
            (out/(name+".stderr")).write_text(child.stderr, encoding="utf-8")
            return
        if child.returncode:
            raise ValueError(f"{name}: audit run exited {child.returncode}: {child.stderr}")
        result = json.loads(dest.read_bytes())
        check_receipt(name, case, result, target)
        return result

    # A cap of one is ignored for a lone request only on the newer release.
    solo = job([("solo", 0, 2, 1, 0)], threshold=1)
    for target, grants in (("0.30.0", [1, 1]), ("0.31.0", [2])):
        r = run("solo-"+target, solo, target)
        expect("solo "+target, [s["grants"] for s in r["steps"]], [[["solo", n]] for n in grants])
        expect("solo finish", r["rows"][0]["first_ns"], len(grants)*5*MS)
    pair = job([("x", 0, 2, 1, 0), ("y", 0, 2, 1, 0)], threshold=1, page=64)
    paired = run("paired-p64", pair, "0.31.0")
    expect("cap with two eligible", paired["steps"][0]["grants"], [["x", 1], ["y", 1]])

    # Distinct string/integer IDs, stable ties and explicit policy enforcement.
    queue = [(2, 0, 1, 1, 7), ("2", 0, 1, 1, -1), ("later", 0, 1, 1, -1)]
    priority = run("priority", job(queue, width=1, policy="priority"))
    expect("priority order", [s["grants"] for s in priority["steps"]],
           [[["2", 1]], [["later", 1]], [[2, 1]]])
    run("invalid-fcfs", job(queue, width=1), reject=True)

    # At step 3 both need a page. A revoked grant still consumed a physical page.
    pressure = [("A", 0, 31, 4, 9), ("B", 5, 32, 4, 0)]
    revoke = run("revoke", job(pressure, pages=3, policy="priority"))
    third = revoke["steps"][2]
    expect("priority victim", third["victims"], ["A"])
    expect("committed grant", third["grants"], [["B", 1]])
    expect("actual allocations", third["new_blocks"], 2)
    expect("withdrawal", revoke["withdrawals"], [dict(step=3, id="A", tokens=1, new_blocks=1)])
    control = job([("A", 0, 31, 4, 0), ("B", 5, 32, 4, 0)], pages=3)
    fcfs = run("fcfs", control)
    expect("FCFS victim", fcfs["steps"][2]["victims"], ["B"])
    expect("FCFS grant", fcfs["steps"][2]["grants"], [["A", 1]])
    expect("FCFS withdrawals", fcfs["withdrawals"], [])
    empty = run("empty", job(pressure, pages=2, policy="priority"))["steps"][2]
    expect("self-preemption", (empty["victims"], empty["grants"]), (["A"], []))
    expect("empty round clock", (empty["start_ns"], empty["end_ns"]), (10*MS, 10*MS))

    # Only the newer PR delays an outstanding prefill while decoding.
    def arrival(name, target, interval, prompt):
        case = job([("A", 0, 31, 6, 0), ("H", 5, prompt, 1, 0)], interval=interval)
        return run(name, case, target)

    early = arrival("interval-old", "e14cdc39", 4, 8)
    late = arrival("interval-new", "a772dcc2", 4, 8)
    expect("first round unchanged", late["steps"][0]["grants"], early["steps"][0]["grants"])
    expect("old round 2", early["steps"][1]["grants"], [["A", 1], ["H", 8]])
    expect("new round 2", late["steps"][1]["grants"], [["A", 1]])
    expect("old H first", early["rows"][1]["first_ns"], 10*MS)
    expect("new H first", late["rows"][1]["first_ns"], 25*MS)
    unit = arrival("interval-unit", "a772dcc2", 1, 8)
    last = arrival("interval-last", "a772dcc2", 4, 1)
    expect("unit interval", unit["steps"], early["steps"])
    expect("one position left", last["rows"][1]["first_ns"], 10*MS)
