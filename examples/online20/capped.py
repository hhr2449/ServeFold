"""Prefer a shared prefix up to one queued request above the minimum."""


def choose(view):
    low = min(w.unfinished for w in view.workers)
    slack = PARAMETERS.get("slack", 1)
    if type(slack) is not int or slack < 0:
        raise ValueError("slack must be a nonnegative integer")
    eligible = (w for w in view.workers if w.unfinished <= low + slack)
    best = min(eligible, key=lambda w: (-w.visible_prefix_pages, w.unfinished, w.instance))
    return best.instance
