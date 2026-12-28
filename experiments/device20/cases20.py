"""Frozen synthetic token identities and access-independent case order."""
def tokens(i,p,key):
    head=[] if key<0 else [10000+key*512+j for j in range(128)]
    tail=[35000+i]+[100+(i*31+17*j)%30000 for j in range(len(head)+1,p)]
    return head+tail

def train():
    for rep in range(3):
        for k,p in enumerate([32,64,96,128,192,256,320,384,512,768,1024]):
            yield f"prefill{rep}-{k}",288,[[0,p,3,-1]]
        for b in [1,2,3,4,6,8,10,12]:
            yield f"batch{rep}-{b}",288,[[0,32+80*rep,9,-1] for _ in range(b)]
    for k in range(5):
        yield f"mixed{k}",288,[[i//3*24000000,180+(137*i+47*k)%670,6+(13*i+k)%19,-1] for i in range(16)]

def workload(offset,stress):
    rows=[]
    for i in range(36):
        t=(i//6)*125000000+(i%6//2)*9000000 if stress else i//3*155000000
        p=16*(41+(7*i+offset)%22) if stress else 152+(127*i+offset*13)%536
        n=8+(17*i+offset)%33
        key=(i//2+offset)%4 if stress else -1
        if i<2:n=(7,48)[i]
        rows.append([t,p,n,key])
    return rows

def hold(offset=7,capacities=(144,145,288)):
    for stress in [False,True]:
        window="shared" if stress else "private"
        rows=workload(offset,stress)
        for cap in capacities:
            yield f"{window}-{offset}-{cap}",cap,rows

def warm():
    for p in [32,384,1024]:
        yield "warm"+str(p),288,[[0,p,4,-1]]

def capacity_grid(layout):
    n=342097920//layout['page_bytes']-layout['reserved']
    if not 1 <= n <= 288:
        raise ValueError('KV payload budget outside the configured pool')
    return sorted({144,145,288,n})
