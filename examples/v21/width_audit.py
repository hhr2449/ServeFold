"""Compare page policies and verification widths after auditing all logical attempts."""


def audit(root, spec, result):
    from study import rows
    def run(label):
        p = result.arm(label)
        config = dict(spec["runs"][label])
        if config.get("target") is not None or config.get("select_output"):
            raise ValueError("width comparison needs complete, unforced audit arms")
        config.pop("pd_pages", None)
        script = root / config.pop("steps")
        plans = []
        for line in script.read_text(encoding="utf-8").splitlines():
            fields = line.split()
            if fields[:1] == ["plan"]:
                fields[3] = "WIDTH"
            plans.append(fields)
        rates = spec.get("rates")
        fixed = (config, plans, rates[label] if rates else None)
        by_dispatch = {}
        tasks = {}
        tokens = {}
        for m in rows(p, "models"):
            key = (m["id"], m["attempt"])
            by_dispatch[m["dispatch_id"]] = key
            tasks[key] = tuple(m[k] for k in ("tenant", "model", "task", "generated", "result"))
            if m["result"] != "success":
                raise ValueError(f"{label} missing successful attempt {key}")
            tokens[key] = []
        for t in rows(p,"step_tokens"):
            key = by_dispatch[t["dispatch_id"]]
            tokens[key].append((t["kv_input"],t["output"]))
        if not tasks or any(len(tokens[k])+1 != int(v[3]) for k,v in tasks.items()):
            raise ValueError(f"{label} incomplete committed token audit")
        prompts = {by_dispatch[r["dispatch_id"]]:r["tokens"] for r in rows(p,"prompts")}
        tools = sorted((r["id"],r["attempt"],r["tool_attempt"],r["tokens"]) for r in rows(p,"responses"))
        slo = sorted((r["root"],r["terminal"],r["start_ns"],r["model_limit_ns"],r["end_limit_ns"])
                     for r in rows(p,"slo"))
        if prompts.keys() != tasks.keys() or not slo:
            raise ValueError(f"{label} needs explicit prompts and deadlines")
        return fixed, tasks, tokens, prompts, tools, slo

    reference = None
    qualified, ranks = [], []
    for row in result.summary:
        label = row["run"]
        evidence = run(label)
        if reference is None:
            reference = evidence
        for key, a, b in zip(("configuration", "attempts", "committed tokens", "prompts", "tool replies", "objectives"),
                             reference, evidence):
            if a != b:
                raise ValueError(f"{label} changed {key} beyond width and PD order")
        if int(row["fits"]) and row["joint_ok"] == row["objectives"]:
            qualified.append(label)
            ranks.append((int(row["cost_nano"] or row["card_ns"]), int(row["drained_ns"]), int(row["verified"])))
    return dict(attempts=len(reference[1]), decode_pairs=sum(map(len,reference[2].values())),
                objectives=len(reference[5]), compared=len(result.summary), all_met=qualified,
                order=["min cost_nano or card_ns", "min drained_ns", "min verified"],
                best=[label for label,rank in zip(qualified,ranks) if rank==min(ranks)])
