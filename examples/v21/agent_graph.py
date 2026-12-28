"""Validate the declared graph before emitting any C28 native input."""
from collections import deque
from agent_input import check_fields, integer, names, require, source_index

MAX_ID = (1 << 31)-1
OUTCOMES = ("success", "tool_timeout", "model_failure", "model_timeout", "cancelled")


def resolve(node, record, field, observed_field=None):
    seen = record.get(observed_field or field)
    if field in node:
        require(seen is None or node[field] == seen, f"{node['key']}: conflicting {field}")
        return node[field], "declared" if seen is None else "observed+declared"
    require(seen is not None, f"{node['key']}: unknown {field}")
    return seen, "observed"


def graph(observation, mode):
    require(mode in ("replay","generate"), "expected replay or generate")
    spec = observation["declaration"]
    index = source_index(observation)
    require(0 < len(index) <= MAX_ID, "empty or oversized registry")
    policy = spec["generation"]
    check_fields(policy, "ceiling width accept seed stop_ppm", "generation")
    ceiling = integer(policy["ceiling"], "ceiling", 1, 262144)
    width = integer(policy["width"], "width", 1, 4097)
    integer(policy["accept"], "accept", 0, width)
    integer(policy["seed"], "seed", 0, (1 << 64)-1)
    if mode == "generate":
        integer(policy["stop_ppm"], "stop_ppm", 0, 1000000)

    nodes = {}
    for i, n in enumerate(spec["slots"]):
        key = n["key"]
        attempts = index[key]
        first = attempts.get(0, {})
        parents, edge_source = resolve(n, first, "parents")
        names(parents, "parents")
        require(all(p in index and p != key for p in parents), f"{key}: unknown or self parent")
        prompt, prompt_source = resolve(n, first, "prompt")
        integer(prompt, "prompt", 1, 262144)
        when = n.get("when", "success")
        require(when in OUTCOMES, f"{key}: unsupported condition")
        if parents:
            require("at_ns" not in n, f"{key}: declare a dependency delay, not an absolute release")
            require("delay_ns" in n, f"{key}: unknown dependency delay")
            clock, clock_source = n["delay_ns"], "declared_delay"
        else:
            require("delay_ns" not in n and "when" not in n, f"{key}: root cannot have an edge rule")
            clock, clock_source = resolve(n, first, "at_ns", "arrival_ns")
        integer(clock, "release or delay")
        retry = n.get("retry", {"timeout_ns":-1,"max_retries":0,"backoff_ns":0})
        check_fields(retry, "timeout_ns max_retries backoff_ns", "retry")
        retries = integer(retry["max_retries"], "max_retries", 0, 65535)
        integer(retry["timeout_ns"], "model timeout", -1)
        integer(retry["backoff_ns"], "model backoff")
        require(len(attempts) <= retries+1, f"{key}: observed retry absent from declaration")
        for r in attempts.values():
            require(r["prompt"] in (None, prompt) and r["parents"] in (None, parents),
                    f"{key}: retry changed prompt length or dependencies")
        if mode == "replay":
            require(len(attempts) == retries+1, f"{key}: missing possible retry output")
            for a, r in attempts.items():
                integer(r["output"], f"{key}/{a} replay output", 1, ceiling)
        tools = n.get("tools", [])
        require(isinstance(tools, list), f"{key}: expected tool attempts")
        for b, t in enumerate(tools):
            check_fields(t, "server duration_ns timeout_ns backoff_ns", "tool")
            integer(t["server"], "tool server", 0, MAX_ID-1)
            integer(t["duration_ns"], "tool duration", 1)
            integer(t["timeout_ns"], "tool timeout", -1)
            integer(t["backoff_ns"], "tool backoff")
            require(b or not t["backoff_ns"], "first tool has no retry backoff")
        nodes[key] = dict(id=i, parents=parents, when=when, clock_ns=clock, prompt=prompt,
                          tenant=integer(n.get("tenant",0), "tenant", 0, MAX_ID),
                          model=integer(n.get("model",0), "model", 0, MAX_ID),
                          retry=retry, tools=tools, origins=dict(parents=edge_source,
                          clock=clock_source, prompt=prompt_source))

    # Validate all edges, including non-primary conditions, independently of
    # the registry order. Never use a topological sort to allocate policy IDs.
    degree = {k:len(n["parents"]) for k,n in nodes.items()}
    children = {k:[] for k in nodes}
    for k,n in nodes.items():
        for p in n["parents"]:
            children[p].append(k)
            child_at = index[k].get(0, {}).get("arrival_ns")
            if child_at is not None:
                for event in index[p].values():
                    known = event["finish_ns"] if event["finish_ns"] is not None else event["arrival_ns"]
                    require(known is None or known <= child_at, f"{k}: observed before parent {p}")
    ready = deque(k for k,d in degree.items() if not d)
    visited = 0
    while ready:
        visited += 1
        for child in children[ready.popleft()]:
            degree[child] -= 1
            if not degree[child]:
                ready.append(child)
    require(visited == len(nodes), "cycle through declared parents")
    for objective in spec.get("objectives", []):
        check_fields(objective, "root terminal model_ns end_ns", "objective")
        i,t = objective["root"],objective["terminal"]
        require(i in nodes and t in nodes and not nodes[i]["parents"], "unknown objective or non-root")
        require(t == i or nodes[t]["parents"][:1] == [i], "terminal must be root or its primary child")
        integer(objective["model_ns"], "model limit")
        integer(objective["end_ns"], "end limit")
    return nodes, index


def registered(arms,name,cfg,provenance):
    # Both execution methods are registered before freezing. The stable
    # comparison labels p0,p1 keep the same worker across both methods.
    if "locked06" in provenance and cfg["branch"]=="replay":
        return arms["replay_"+name]
    return arms[name]


def scenarios(spec, nodes):
    runs = {"local": {}}
    for name, arm in spec.get("arms", {}).items():
        require(name.isascii() and name.replace("_","").isalnum() and name.lower() not in
                {label.lower() for label in runs}, f"invalid or duplicate arm {name}")
        key = arm["key"]
        require(key in nodes, f"unknown intervention key {key}")
        n = nodes[key]
        if "cancel_ns" in arm:
            check_fields(arm, "key cancel_ns", "cancel")
            at = integer(arm["cancel_ns"], "cancel time", 1)
            require(n["parents"] or at > n["clock_ns"], "cancel must follow the first dispatch")
            runs[name] = {"cancel":[[n["id"],at]]}
        else:
            check_fields(arm, "key attempt worker branch", "override")
            require(arm["branch"] in ("fork","replay"), "expected fork or replay")
            runs[name] = dict(target=[n["id"],integer(arm["worker"], "P", 0, 1)],
                              attempt=integer(arm["attempt"], "attempt", 0, n["retry"]["max_retries"]),
                              branch=arm["branch"])
    return runs
