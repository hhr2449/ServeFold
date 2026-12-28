"""A 32-token grant per extra outstanding request, with a two-request cap."""
def choose(view):
    def key(worker):
        hits = min(worker.visible_prefix_pages, (view.prompt - 1) // 16)
        return (2 * worker.unfinished - min(hits, 4), worker.unfinished, -hits, worker.instance)
    return min(view.workers, key=key).instance
