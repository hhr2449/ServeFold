"""Reconstruct vLLM 0.31.0 n-gram proposals using only the already delivered prefix."""
import argparse,json

def propose(prefix,width,max_context=2048):
    if width not in (0,1,2,3):raise ValueError("unsupported proposal width")
    budget=min(width,max_context-len(prefix))
    if budget<=0:return []
    for n in range(min(3,len(prefix)-1),0,-1):
        suffix=prefix[-n:]
        for i in range(len(prefix)-n):
            if prefix[i:i+n]==suffix:return prefix[i+n:i+n+budget]
    return []

def explain(grant):
    # The sampled correction after a rejection is not a bonus.
    draft=grant["draft"];raw=grant["raw"];sent=grant["emitted"]
    if not raw:return dict(accepted=0,visible=0,kind="partial",tail=None)
    n=len(raw)-1
    if n>len(draft) or raw[:-1]!=draft[:n] or sent!=raw[:len(sent)]:raise ValueError("inconsistent verification")
    kind="ordinary" if not draft else "correction" if n<len(draft) else "bonus"
    return dict(accepted=n,visible=min(n,len(sent)),kind=kind,tail=raw[-1] if len(sent)>n else None)

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("prefix",type=int,nargs="+");p.add_argument("--width",type=int,default=3)
    a=p.parse_args(argv)
    print(json.dumps(propose(a.prefix,a.width)))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
