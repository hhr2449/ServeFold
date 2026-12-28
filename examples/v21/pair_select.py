"""Select one comparison using a frozen plan. No terminal records are inputs."""
from pathlib import Path
from study import read_json


class NotPairable(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise NotPairable(message)


def identity(root, provenance):
    if "pair" in provenance:
        keys = read_json(root/provenance["pair"])
        need(keys["schema"] == "ServeFold.pair/1", "unknown pairing schema")
        return keys
    # Older G03 stores the registry alongside observations. Project keys only.
    need("agent" in provenance, "missing Agent registry")
    declaration = read_json(root/provenance["agent"])["observation"]["declaration"]
    return dict(scope=declaration["scope"], namespace=declaration["namespace"],
                ids={n["key"]:i for i,n in enumerate(declaration["slots"])})


def choose(runs, registry, *, treated=None, control=None, key=None, attempt=0, worker=None):
    """Pure selector. Inputs are declarations, never length, success, or coverage."""
    ids = registry["ids"]
    reverse = {i:k for k,i in ids.items()}
    need(sorted(reverse)==list(range(len(ids))), "invalid registry")
    need(registry["scope"] in ("persistent","snapshot"), "no stable pairing domain")
    if key is not None:
        need(registry["scope"] == "persistent" and key in ids, "unknown or nonpersistent business key")
        matches = [label for label,cfg in runs.items() if cfg.get("branch") and
                   cfg["target"][0]==ids[key] and cfg.get("attempt",0)==attempt and
                   (worker is None or cfg["target"][1]==worker)]
        if treated is not None:
            matches = [x for x in matches if x+".changed"==treated]
        need(len(matches)==1, f"need one predeclared override; candidates {matches}")
        treated = matches[0]+".changed"
    else:
        need(worker is None and not attempt, "worker and attempt require a business key")
    need(bool(treated), "choose a treatment arm or a business-key intervention")
    name, _, tail = treated.partition(".")
    need(name in runs, "unknown treatment arm")
    need(name!="local" or control is not None, "local is the reference; specify an explicit reverse control")
    cfg = runs[name]
    if cfg.get("branch"):
        need(tail=="changed", "treatment must be the changed half of a branch")
        sibling = name+".base"
        need(control in (None,sibling), "only the sibling of this cut is admissible")
        target,p = cfg["target"]
        need(target in reverse, "target outside registry")
        return dict(kind="override", control=sibling, treated=treated, key=reverse[target],
                    attempt=cfg.get("attempt",0), worker=p, method=cfg["branch"])
    need(not tail and "target" not in cfg, "not an independent policy or cancellation arm")
    field = "cancel" if cfg.get("cancel") else "online"

    def equivalent(label):
        if label not in runs or label == name:
            return False
        other = runs[label]
        if other.get("branch") or other.get("target") or other.get("cancel"):
            return False
        return {k:v for k,v in cfg.items() if k!=field} == {k:v for k,v in other.items() if k!=field}

    options = [k for k in runs if equivalent(k)]
    if control is None:
        # local is the G03 predeclared reference. Never rank controls by outcome.
        if "local" in options:
            control = "local"
        else:
            need(len(options)==1, f"specify one of the eligible controls {options}")
            control = options[0]
    need(control in options, f"requested control changes another factor; eligible {options}")
    if field=="cancel":
        need(len(cfg["cancel"])==1, "need a single cancellation")
        i,t = cfg["cancel"][0]
        need(i in reverse, "unknown cancellation target")
        return dict(kind="cancel",control=control,treated=treated,key=reverse[i],attempt=0,at_ns=t)
    return dict(kind="policy", control=control, treated=treated,
                old=runs[control].get("online",["builtin",0,0]), new=cfg.get("online",["builtin",0,0]))


def select(directory, **criteria):
    root = Path(directory)
    spec = read_json(root/"study.json")
    need("runs" in spec and "common" not in spec, "select from a frozen bundle or result")
    registry = identity(root, spec.get("provenance",{}))
    return choose(spec["runs"],registry,**criteria)
