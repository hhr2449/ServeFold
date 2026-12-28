"""A pure one-dispatch proposal. No future jobs, prompt text or outcomes."""
def offer(prompt, unfinished, pages):
    # Legal hit length is bounded by the last position that must be computed.
    h=[min(x,(prompt-1)//16) for x in pages]
    workers=range(len(unfinished))
    base=min(workers,key=lambda j:(-h[j],unfinished[j],j))
    least=min(workers,key=lambda j:(unfinished[j],j))
    alternate=min(workers,key=lambda j:(unfinished[j],-h[j],j))
    credit=min(workers,key=lambda j:(2*unfinished[j]-min(4,h[j]),unfinished[j],-h[j],j))
    allowed=[j for j in workers if unfinished[j]<=unfinished[least]+1]
    capped=min(allowed,key=lambda j:(-h[j],unfinished[j],j))
    gap=unfinished[base]-unfinished[alternate]
    lost=16*(h[base]-h[alternate])
    # Conditional on both observed hits remaining valid until admission.
    a,b=16*h[alternate],16*h[base]
    position_delta=40_000*lost+(b*(b+1)-a*(a+1))//2
    reason='queue_tie' if not gap else 'cache_risk' if lost>128 else 'candidate'
    if reason=='candidate' and not (0<lost<=128):
        raise ValueError('invalid cache/load conflict')
    # One queued request earns 32 positions. A rejected move keeps baseline KV.
    cheap=alternate if reason=='candidate' and lost<=32*gap else base
    return dict(base=base,least=least,capped=capped,credit=credit,alternate=alternate,
                extra_positions=lost,conditional_position_ns=position_delta,queue_gap=gap,
                reason=reason,cheap=cheap)


def choose(view):
    """Use with a fresh policy instance per session. One eligible decision only."""
    global _decided
    q=[x.unfinished for x in view.workers]
    h=[x.visible_prefix_pages for x in view.workers]
    proposal=offer(view.prompt,q,h)
    if view.dispatch_id==0:
        _decided=False
    if _decided or proposal['reason']!='candidate' or view.sample_ns!=view.send_ns:
        return proposal['base']
    _decided=True
    return proposal['cheap']
