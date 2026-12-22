"""Offline accounting from CLI journals, child process timings and request tables."""
from collections import defaultdict
import csv
from pathlib import Path
import sys

from bench import load, metrics, save, table
from grids import GROUPS, MASTER, PLAN
from select_views import OUTCOMES, feasible


def timing(out, job):
    return load(out / (job + ".timing.json"))


def timeline(out, target):
    limits = target["limits_ns"]
    base = target["default"]["pages"]
    workflow = load(out/"workflow.json")
    events, records = [], []
    for job in ("coarse", "primary", "ask", "delta"):
        expected = GROUPS[{"coarse":"coarse","delta":"extended"}.get(job, "primary")]
        run = load(out/job/"run.json")
        wall = timing(out, job)["wall_s"]
        rows = metrics(out/job)
        if job == "delta":
            # Conditional timeline only. The 1280 existing results and
            # incumbent are available before the incremental search starts.
            rows.extend(dict(r, elapsed_s=0) for r in metrics(out/"primary"))
        best = min(r["ordinal"] for r in rows if feasible(r, limits))
        first = min(r["elapsed_s"] for r in rows if feasible(r, limits))
        improve = min((r["elapsed_s"] for r in rows if feasible(r, limits) and r["pages"] < base),
                      default=None)
        # The master enumerates pages in ascending order. Earlier cells
        # include ties of better ordinal. No monotonicity assumption.
        ids = {c["ordinal"] for c in expected if c["ordinal"] <= best}
        prefix = {r["ordinal"]:r["elapsed_s"] for r in rows if r["ordinal"] <= best}
        if ids != prefix.keys():
            raise ValueError("incomplete optimum proof")
        proof = max(prefix.values())
        events.append(dict(job=job, first_feasible_s=first, first_improvement_s=improve, proof_s=proof,
            execute_s=run["elapsed_s"], process_wall_s=wall, best=best, pages=MASTER[best]["pages"],
            completed=len(rows), after_best=sum(r["ordinal"] > best for r in rows)))
        if job == "primary":
            # Cell timestamps start inside execute(), after CLI startup.
            # We have no timestamp for interpreter startup alone. Bound the
            # event offset by the entire outside-execute overhead.
            t0 = timing(out,job)["start_s"] - workflow["calibration_start_s"]
            save(out/"calibrated.json", dict(from_default_start_to_search_start_s=t0,
                 first_better_in_s=[t0+improve, t0+improve+wall-run["elapsed_s"]],
                 optimum_certified_in_s=[t0+proof, t0+proof+wall-run["elapsed_s"]],
                 pick_returned_s=workflow["calibration_to_decision_s"]))
        for budget in PLAN["objective"]["wall_budgets_s"]:
            seen = {r["ordinal"]:r for r in rows if r["elapsed_s"] <= budget}
            available = [i for i,r in seen.items() if feasible(r, limits)]
            i = min(available, default=None)
            prior = sum(c["ordinal"] not in seen and (i is None or c["ordinal"]<i) for c in expected)
            pages = MASTER[i]["pages"] if i is not None else None
            records.append(dict(job=job, budget_s=budget, completed=len(seen), best_ordinal=i,
                feasible_pages=pages, pending_earlier=prior, confirmed_pages=pages if prior==0 else None,
                gap_pages=pages-MASTER[best]["pages"] if pages is not None else None,
                command_exited=int(wall <= budget)))
    table(out/"timeline.csv", events)
    table(out/"checkpoints.csv", records)


def jobs(out):
    result = []
    for action in ("convert","default","coarse","primary","delta","ask","pick","pick_default_limits",
                   "analysis/transfer/auto","posthoc","posthoc_delta"):
        t = timing(out, action)
        run = load(out/action/"run.json") if (out/action/"run.json").exists() else {}
        result.append(dict(job=action, wall_s=t["wall_s"], cpu_s=t["cpu_s"],
            **{k:run.get(k) for k in ("workers","unique","executed","peak_rss_kib","native_peak_kib",
                                     "launches","index_s","kernel_s","kernel_cpu_s","write_s")}))
    table(out/"jobs.csv", result)


def mechanisms(out):
    rows, sets = [], []
    for name, jobs in (("primary", ["primary"]), ("extended", ["primary","delta"]),
                       ("posthoc", ["posthoc","posthoc_delta"])):
        by_engine = defaultdict(list)
        counts = defaultdict(int)
        outcomes = {}
        for job in jobs:
            for r in metrics(out/job):
                by_engine[(r["mode"],r["selected"],r["policy"])].append(r)
                signature = tuple(r[k] for k in OUTCOMES)
                counts[signature] += 1
                outcomes[r["ordinal"]] = signature
        unlimited = [i for i in outcomes if MASTER[i]["chunk"]==0 and MASTER[i]["policy"]=="fcfs"]
        matched = sum(outcomes[i]==outcomes[i+1] for i in unlimited)
        sets.append(dict(grid=name, cells=sum(counts.values()), distinct_aggregate_results=len(counts),
                         largest_tie=max(counts.values()), no_chunk_pairs=len(unlimited),
                         no_chunk_equal_summaries=matched, no_chunk_cells=2*len(unlimited)))
        for (mode, selected, policy), group in sorted(by_engine.items()):
            row = dict(grid=name, policy=policy, mode=mode, selected=selected, cells=len(group))
            for key in ("executed","proof_domain","steps","iterations","preempt","failed",
                        "jumps","jump_steps","fill_runs","fill_rounds","group_jump",
                        "group_fill","reorders","changes","paused","event_fallback"):
                values = [r[key] for r in group if key in r]
                if len(values) != len(group):
                    row[key+"_cells"] = row[key] = None
                else:
                    row[key+"_cells"] = sum(v>0 for v in values)
                    row[key] = sum(values)
            row["fallback_reason_cells"] = sum(bool(r["fallback_reason"]) for r in group)
            rows.append(row)
    table(out/"coverage.csv", rows)
    table(out/"distinct.csv", sets)


def contrast(root, out):
    with (root/"publication/contrast.csv").open() as f:
        controls = list(csv.DictReader(f))
    rows = []
    for name, parts in (("development",("primary","delta")), ("transfer",("posthoc","posthoc_delta"))):
        matched = [r for part in parts for r in metrics(out/part)
                   if (r["batch"],r["budget"],r["policy"]) == (64,2048,"fcfs") and r["chunk"] in (0,64)]
        for c in controls:
            if c["window"] != name:
                continue
            for r in sorted(matched, key=lambda v:v["pages"]):
                if r["chunk"] != int(c["chunk"]):
                    continue
                hits = r["initial_hits"]//16
                rows.append(dict(window=name, **{k:r[k] for k in ("ordinal","pages","batch","budget",
                    "chunk","policy","p90_ttft_ns","drain_ns","preempt","redo_tokens","computed","steps")},
                    initial_pages=hits, fraction=hits/int(c["full_prompt_blocks"]),
                    no_eviction_pages=int(c["pages"]), no_eviction_hits=int(c["online"]),
                    hit_gap=int(c["online"])-hits,
                    ttft_delta_ns=r["p90_ttft_ns"]-int(c["p90_ttft_ns"]),
                    drain_delta_ns=r["drain_ns"]-int(c["drain_ns"])))
    table(out/"capacity.csv", rows)


def queue(out, bounds):
    result = []
    winners = [c["ordinal"] for c in load(out/"analysis/transfer.json")]
    for window in ("dev", "transfer"):
        for i in winners:
            file = out/f"analysis/{window}/auto/requests_{i}.csv"
            with file.open() as f:
                rows = [{k:int(v) for k,v in r.items()} for r in csv.DictReader(f)]
            limit = bounds["p90_ttft_ns"]
            tail = [r for r in rows if r["first"]-r["send"]>limit]
            result.append(dict(window=window, ordinal=i, n=len(rows), late=len(tail),
                late_before_admission=sum(r["admit"]-r["send"]>limit for r in tail),
                preempted_requests=sum(r["preempt"]>0 for r in rows),
                late_preempted=sum(r["preempt"]>0 for r in tail)))
    table(out/"queue.csv", result)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    out = root/"application"
    target = load(out/"target.json")
    timeline(out, target)
    jobs(out)
    mechanisms(out)
    contrast(root, out)
    queue(out, target["limits_ns"])
