"""Check a stream of independent replay cases in one resident process."""
from collections import Counter
from hashlib import sha256
import json
from time import perf_counter_ns

from .api import encoded
from .diff.report import scheduler_target


def check_corpus(engine, source, destination, backends, audit, keep_all):
    cases = []
    counts = Counter()
    folder = destination.with_name(destination.name + ".cases")
    folder.mkdir()
    digest = sha256()
    with source.open("rb") as f:
        for line_no, raw in enumerate(f, 1):
            digest.update(raw)
            if not raw.strip():
                continue
            case = json.loads(raw)
            tick = perf_counter_ns()
            report = engine.compare(case, backends, audit)
            elapsed = perf_counter_ns() - tick
            checks = report["checks"]
            statuses = {name: value["status"] for name, value in checks.items()}
            counts.update(statuses.values())
            row = dict(line=line_no, name=case.get("name"), case_sha256=report["case_sha256"],
                       checks=statuses, triage=report.get("triage", {}).get("pattern"),
                       compare_ns=elapsed, runs={})
            for name, receipt in report["results"].items():
                row["runs"][name] = dict(backend=receipt["backend"], invocation=receipt["invocation"],
                                         version=receipt["version"], target=scheduler_target(receipt),
                                         summary=receipt["summary"], fallback=receipt.get("fallback"),
                                         calls=receipt["counters"]["schedule_calls"])
            if keep_all or any(status != "equal" for status in statuses.values()):
                prefix = folder / str(line_no)
                prefix.with_suffix(".input.json").write_bytes(encoded(case))
                path = prefix.with_suffix(".json")
                path.write_bytes(encoded(report))
                row["report"] = path.relative_to(destination.parent).as_posix()
            cases.append(row)
            del report, checks, case
            receipt = None
    if not cases:
        raise ValueError("empty corpus")
    summary = dict(jobs=len(cases), counts=dict(counts), reference=backends[0])
    result = dict(summary, cases=cases, input_sha256=digest.hexdigest(), backends=backends,
                  level="audit" if audit else "light", keep_all=keep_all)
    return result, summary, set(counts) == {"equal"}
