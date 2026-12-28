"""Extract conservative isolated-hop evidence from one D-audited arm."""
from sf_calibration import integer


def from_ledger(report, study_id, cell, arm, *, links, rerouted=(), reveal_setup=False):
    """Use D's audited Q24 rows. Keep excluded evidence for the caller."""
    from link_accounting import samples
    if report.get("network") is None:
        raise ValueError("network service was not audited")
    uses = {str(integer(k)):dict(hops=0,isolated=0) for k in links}
    observations = []
    for row in samples(report,study_id,cell,arm,rerouted=rerouted):
        k = str(integer(row["link"]))
        if k not in uses:
            continue
        uses[k]["hops"] += 1
        if row["scope"] == "isolated":
            if row["wait_ns"] or row["shared_ns"]:
                raise ValueError(f"confounded hop {row['source']}")
            uses[k]["isolated"] += 1
            if reveal_setup:
                s = row["start_ns"] - row["ready_ns"]
                row.update(setup_lo_ns=s,setup_hi_ns=s)
        observations.append(row)
    for v in uses.values():
        v["unobserved"] = not v["hops"]
    return dict(study_id=study_id,cell=cell,arm=arm,page_bytes=report["page_bytes"],
                uses=uses,observations=observations)
