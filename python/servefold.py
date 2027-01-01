"""Public configuration API for source and offline installs."""
from importlib import import_module
from pathlib import Path

from version20 import VERSION as __version__


# Resolve the requested study without importing unrelated research workflows.
_EXPORTS = {
    "search": ("api18", "search"),
    "simulate": ("api18", "simulate"),
    "Dispatch": ("online20", "Dispatch"),
    "Worker": ("online20", "Worker"),
    "online": ("online20", "online"),
    "compare": ("compare20", "compare"),
    "extend": ("extensions20", "extend"),
    "ingest": ("ingest20", "ingest"),
    "turns": ("turns20", "turns"),
    "study": ("study20", "study"),
    "device": ("device20", "device"),
    "export_study": ("export20", "export_study"),
    "export_windows": ("export20", "export_windows"),
    "replay": ("export20", "replay"),
    "counterexample": ("counter20", "counterexample"),
    "windows": ("windows20", "windows"),
    "research": ("research22", "research"),
    "placement": ("cluster22", "run"),
    "calibrate": ("device22", "build"),
    "quote": ("device22", "quote"),
    "intervene": ("intervene22", "evaluate"),
    "choose": ("select22", "choose"),
    "recheck": ("recheck22", "recheck"),
    "replay_grid": ("replay22", "run"),
    "decision": ("decision22", "audit"),
    "generator_profile": ("timing22", "calibrate"),
    "generator_predict": ("timing22", "predict"),
    "generator_choose": ("timing22", "choose"),
    "holdout": ("holdout22", "evaluate"),
    "public_build": ("public22", "build"),
    "public_query": ("public22", "query"),
    "public_select": ("public22", "select"),
    "first_prepare": ("first22", "prepare"),
    "first_recommend": ("first22", "recommend"),
    "report": ("report22", "report"),
    "forecast_profile": ("free22", "build"),
    "forecast": ("free22", "recommend"),
    "lead_train": ("lead22", "train"),
    "lead": ("lead22", "forecast"),
    "restart": ("sarathi22", "replay"),
    "Provider": ("sku22", "Provider"),
    "sku": ("sku22", "decide"),
    "tensor_profile": ("tensor22", "build"),
    "tensor": ("tensor22", "predict"),
    "deploy": ("deploy22", "panel"),
    "audit_deployment": ("deploy22", "judge"),
    "advise": ("action22", "advise"),
    "rescore": ("rescore22", "rescore"),
    "explore": ("explore22", "run"),
    "budgets": ("budgets22", "run"),
    "QueryIndex": ("online22", "Index"),
    "Prices": ("price22", "Prices"),
    "price_grid": ("price22", "build"),
    "speculate": ("specstudy22", "forecast"),
    "audit_speculation": ("specstudy22", "judge"),
    "robust_grid": ("robust22", "run"),
    "pipeline_forecast": ("pipepool22", "predict"),
    "pool_choice": ("choice22", "pool_choice"),
    "decode_choice": ("choice22", "select"),
    "kv_ready": ("kvready22", "select"),
    "fit_device24": ("device24", "fit"),
    "inspect_device24": ("device24", "inspect_profile"),
    "quote24": ("device24", "quote"),
    "check_live24": ("device24", "check_live"),
    "probe24": ("probe24", "plan"),
    "bridge24": ("bridge24", "project"),
    "inspect24": ("inspect24", "run"),
    "verify24": ("inspect24", "verify"),
    "prepared24": ("prepared24", "choose"),
    "clockgap24": ("clockgap24", "audit"),
    "pick24": ("study24", "pick"),
    "replay24": ("study24", "replay"),
    "batch24": ("entry24", "batch"),
    "live24": ("entry24", "run"),
    "j1": ("j1_23", "run"),
    "j2": ("j2_23", "run"),
    "experiment": ("experiment23", "experiment"),
    "replay23": ("experiment23", "replay23"),
    "verify23": ("experiment23", "verify23"),
    "prepare23": ("prepare23", "prepare"),
    "audit23": ("audit23", "audit"),
    "explain23": ("explain23", "run"),
    "transfer_grid23": ("transfer_grid23", "run"),
    "overlap23": ("overlap23", "run"),
    "fitclock23": ("fitclock23", "fit"),
    "inspect_clock23": ("fitclock23", "inspect"),
    "slo_tree23": ("slo_tree23", "run"),
    "check_tree23": ("check_tree23", "run"),
    "recover_tree23": ("recover_tree23", "run"),
    "budget23": ("budget23", "run"),
    "explain_budget23": ("budget23", "explain"),
    "cohort23": ("polaris23", "run"),
    "tree_workflow23": ("tree_workflow23", "run"),
    "sweep23": ("sweep23", "run"),
    "frontier23": ("frontier23", "run"),
    "limits23": ("limits23", "run"),
    "select23": ("select23", "run"),
    "align23": ("align23", "run"),
    "diagnose23": ("diagnose23", "diagnose"),
    "paired23": ("paired23", "study"),
    "review23": ("review23", "review"),
    "queue23": ("queue23", "select"),
    "risk23": ("risk23", "sensitivity"),
    "quote23": ("device23", "quote"),
    "timeline23": ("device23", "timeline"),
    "range24": ("range24", "support"),
}
__all__ = [*_EXPORTS, "demo"]


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(f"module 'servefold' has no attribute {name!r}")
    module, attribute = _EXPORTS[name]
    value = getattr(import_module(module), attribute)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))


def demo(out):
    """Run eight shared requests on two replicas and save per-request data."""
    from api18 import simulate
    return simulate(Path(__file__).resolve().parents[1] / 'examples/api18/cluster.json', out=out)
