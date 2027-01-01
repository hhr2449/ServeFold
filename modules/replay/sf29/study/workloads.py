"""Generated two-turn clients. All token identities and timings are synthetic."""


def pressure(sessions=6, phase_ns=0):
    """Six simultaneous long prompts nearly fill the default 2048 usable P32 pages."""
    if type(sessions) is not int or sessions < 1 or type(phase_ns) is not int or phase_ns < 0:
        raise ValueError("expected positive sessions and nonnegative phase_ns, both integers")

    def stream(seed, size):
        return [100 + (seed + 31*i) % 8000 for i in range(size)]

    system = stream(0, 64*32)
    requests = []
    edges = []
    for client in range(sessions):
        root, child = f"lookup-{client}", f"answer-{client}"
        # Encode the client in the first private page, so only the system prefix is shared.
        private = [100 + (client >> shift) % 8000 for shift in (0, 8, 16, 24)]
        prompt = system + private + stream(1000 + client, 320*32 - len(private))
        generated = stream(2000 + client, 512)
        requests.append(dict(id=root, arrival_ns=client*phase_ns, prompt_ids=prompt, output_ids=generated))
        requests.append(dict(id=child, arrival_ns=0, prompt_ids=prompt + generated + stream(3000 + client, 32),
                             output_ids=stream(4000 + client, 128)))
        edges.append(dict(parent=root, child=child, lag_ns=10_000_000))
    return dict(name="tool-pressure", model="llama-8192",
                config=dict(page_size=32, pages=2048, max_seqs=16, budget=2048, apc=True, full_isl=True),
                clock=dict(kind="step", step_ns=5_000_000), requests=requests, links=dict(edges=edges))
