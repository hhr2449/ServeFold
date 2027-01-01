"""Fixed-price independent FCFS simulation, adapted from V25 review/gaps.py.

Preserve keys for potentially shared prefixes and queue positions of
anonymous pages. No engine or trace dependency. See docs/history31.md.
"""
from collections import deque

from .fixed import BUDGET, CAP, CLOCK, LIMIT_NS, PAGE as P, STEP, _ceil, validate
from .resident import WIDTH, expand


def pages(n):
    return (n+P-1)//P


def lcp(a,b):
    lo=0
    hi=min(len(a),len(b))//P
    size=1
    while lo<hi:
        stop=min(hi,lo+size)
        if a[P*lo:P*stop]==b[P*lo:P*stop]:
            lo=stop
            size*=2
        elif stop==lo+1:
            break
        else:
            hi=stop-1
            size//=2
    return lo


def chains(seq):
    """Equal prefixes form lexicographic intervals. Either neighbour can
    witness the longest whole-page prefix shared with another request.
    """
    order=sorted(range(len(seq)),key=seq.__getitem__)
    common=[0]+[lcp(seq[a],seq[b]) for a,b in zip(order,order[1:])]+[0]
    result=[None]*len(seq)
    last=[]
    count=0
    for k,i in enumerate(order):
        shared=common[k]
        end=max(shared,common[k+1])
        extra=end-shared
        last=last[:shared]+list(range(count,count+extra))
        count+=extra
        result[i]=last
    return result,count


class _Page:
    __slots__=('key','ref','before','prev','next')

    def __init__(self,key):
        self.key=key
        self.ref=1
        self.before=0


class _Pool:
    """Only zero-ref visible pages are linked. Each node's before count
    represents the anonymous slots preceding it, including at the sentinel.
    Key version dictionaries preserve original publication order.
    """

    def __init__(self,model):
        self.lengths=model.totals
        self.chains=model.chains
        self.owned=[[] for _ in self.chains]
        self.versions=[{} for _ in range(model.key_count)]
        self.tail=_Page(None)
        self.tail.next=self.tail.prev=self.tail
        self.tail.before=CAP
        self.free=CAP

    def take(self,count):
        assert 0<=count<=self.free
        self.free-=count
        while count:
            block=self.tail.next
            if count<=block.before:
                block.before-=count
                return
            assert block is not self.tail
            count-=block.before+1
            block.next.prev=self.tail
            self.tail.next=block.next
            del self.versions[block.key][block]

    def attempt(self,i,p):
        chain=self.chains[i]
        active=0
        chosen=[]
        for key in chain[:(p-1)//P]:
            copies=self.versions[key]
            if not copies:
                break
            block=next(iter(copies))
            chosen.append(block)
            active+=block.ref>0
        # Full ISL checks the entire prompt. Only pinned hits are already
        # paid for. A failed check must not touch any free page.
        if pages(p)-active>self.free:
            return None
        for s in chosen:
            if not s.ref:
                s.next.before+=s.before
                s.next.prev=s.prev
                s.prev.next=s.next
                s.prev=s.next=None
                self.free-=1
            s.ref+=1
        self.owned[i]=chosen
        return len(chosen)*P

    def publish(self,i,depth):
        key=self.chains[i][depth]
        node=_Page(key)
        self.versions[key][node]=None
        self.owned[i].append(node)

    def grant(self,i,start,n):
        end=start+n
        self.take(pages(end)-pages(start))
        for k in range(start//P,min(end//P,len(self.chains[i]))):
            self.publish(i,k)

    def decode(self,running,progress,d,charge):
        # No lookups or releases inside this interval. Every newly published
        # page is pinned to its owner. Evictions can only take old free pages.
        events=[]
        for lane,i in enumerate(running):
            x=progress[i]
            for k in range(x//P,min((x+d)//P,len(self.chains[i]))):
                events.append(((k+1)*P-x,lane,k))
        self.take(charge)
        for _,lane,k in sorted(events):
            self.publish(running[lane],k)

    def release(self,i):
        n=self.lengths[i]
        # Only the partial page goes to the front. Release private full
        # pages before visible pages, all in reverse request order.
        if n%P:
            self.tail.next.before+=1
            self.free+=1
        suffix=n//P-len(self.owned[i])
        self.tail.before+=suffix
        self.free+=suffix
        for s in reversed(self.owned[i]):
            s.ref-=1
            if not s.ref:
                s.before=self.tail.before
                self.tail.before=0
                s.prev=self.tail.prev
                s.next=self.tail
                s.prev.next=s
                self.tail.prev=s
                self.free+=1
        self.owned[i].clear()


def _decode_pages(live,progress,d):
    return sum(pages(progress[i]+d)-pages(progress[i]) for i in live)


def _first_shortage(live,progress,d,free):
    """Find the first unaffordable grant, not the beginning of the span."""
    lo,hi=1,d
    while lo<hi:
        m=(lo+hi)//2
        if _decode_pages(live,progress,m)>free:
            hi=m
        else:
            lo=m+1
    left=free-_decode_pages(live,progress,lo-1)
    for i in live:
        if (progress[i]+lo-1)%P==0:
            if left==0:
                return lo,i
            left-=1
    raise AssertionError('no failing allocation in an over-budget decode span')


def _refuse(reason,step,now,**fields):
    return dict(certified=False,profile=CLOCK.copy(),reason=reason,step=step,start_ns=now,**fields)


class Model:
    """Retain only the compiled job description between cold runs."""
    def __init__(self,case):
        graph=validate(case)
        if any(graph.parents) or case['clock']!=CLOCK:
            raise NotImplementedError('gaps requires independent arrivals and a fixed 5000000 ns step')
        jobs=graph.rows
        self.ids=[j['id'] for j in jobs]
        self.prompt=[len(j['prompt_ids']) for j in jobs]
        self.totals=[p+len(j['output_ids'])-1 for p,j in zip(self.prompt,jobs)]
        self.arrivals=sorted((j['arrival_ns'],i) for i,j in enumerate(jobs))
        self.chains,self.key_count=chains([j['prompt_ids']+j['output_ids'][:-1] for j in jobs])

    def run(self,audit=False):
        q=self._run(audit)
        ok=q['certified']
        stats=dict(requests=len(self.ids),prices=1,audit=audit,certified=int(ok),
                   logical_steps=q['logical_steps'] if ok else 0,
                   segments=q['stats']['segments'] if ok else 0)
        return [q],stats

    def _run(self,audit):
        pool=_Pool(self)
        p=self.prompt
        total=self.totals
        pending=deque(self.arrivals)
        waiting=deque()
        live=[]
        progress=[0]*len(p)
        rows=[dict(id=uid) for uid in self.ids]
        now=steps=0
        spans=[]
        stats=dict(segments=0,rejects=0,max_width=0,full=sum(n//P for n in total),
                   tracked=sum(map(len,self.chains)))
        while pending or waiting or live:
            if not live and not waiting:
                now=max(now,pending[0][0])
            while pending and pending[0][0]<=now:
                release,i=pending.popleft()
                rows[i].update(arrival_ns=release,submitted_ns=now)
                waiting.append(i)

            if live and (not waiting or len(live)==WIDTH) and all(progress[i]>=p[i] for i in live):
                d=min(total[i]-progress[i] for i in live)
                if pending:
                    d=min(d,_ceil(pending[0][0]-now,STEP))
                # Do not infer a later failure beyond the timestamp contract.
                d=min(d,_ceil(LIMIT_NS-now,STEP))
                need=_decode_pages(live,progress,d)
                if need>pool.free:
                    offset,i=_first_shortage(live,progress,d,pool.free)
                    return _refuse('decode_budget',steps+offset,now+(offset-1)*STEP,
                                   id=self.ids[i],needed_pages=1,free_pages=0,
                                   segment_start_ns=now,segment_steps=d,
                                   segment_pages=need,segment_free_pages=pool.free)
                grants=dict.fromkeys(live,1)
                pref,dec,kv=0,len(live),sum(progress[i]+1 for i in live)
                pool.decode(live,progress,d,need)
                for i in live:
                    progress[i]+=d
            else:
                d=1
                grants={}
                pref=dec=kv=0
                left=BUDGET
                for i in live:
                    if not left:
                        break
                    x=progress[i]
                    if x<p[i]:
                        give=min(p[i]-x,left)
                        pref+=give
                    else:
                        give=1
                        dec+=1
                        kv+=x+1
                    need=pages(x+give)-pages(x)
                    if need>pool.free:
                        return _refuse('grant_budget',steps+1,now,id=self.ids[i],
                                       needed_pages=need,free_pages=pool.free)
                    pool.grant(i,x,give)
                    grants[i]=give
                    progress[i]+=give
                    left-=give
                while left and waiting and len(live)<WIDTH:
                    i=waiting[0]
                    h=pool.attempt(i,p[i])
                    if h is None:
                        stats['rejects']+=1
                        break
                    waiting.popleft()
                    give=min(left,p[i]-h)
                    pool.grant(i,h,give)
                    progress[i]=h+give
                    left-=give
                    pref+=give
                    live.append(i)
                    grants[i]=give
                    rows[i].update(admit_ns=now,hit_tokens=h,cumulative_hit_tokens=h,
                                   admission_hits=[[now,h]],computed_tokens=total[i]-h,preemptions=0)
            if not grants:
                return _refuse('stalled',steps+1,now)
            end=now+STEP*d
            if end>=LIMIT_NS:
                return _refuse('precision_limit',steps+d,end-STEP,end_ns=end)
            if audit:
                spans.append(dict(start_ns=now,grants=[[self.ids[i],k] for i,k in grants.items()],
                                  length=d,first_cost_ns=STEP,slope_ns=0,price_shape=[pref,dec,kv]))
            stats['segments']+=1
            stats['max_width']=max(stats['max_width'],len(live))
            now=end
            steps+=d
            after=[]
            for i in live:
                if i in grants and progress[i]==p[i]:
                    rows[i]['first_ns']=now
                if progress[i]==total[i]:
                    rows[i]['finish_ns']=now
                    pool.release(i)
                else:
                    after.append(i)
            live=after

        assert pool.free==CAP
        q=dict(certified=True,profile=CLOCK.copy(),logical_steps=steps,rows=rows,stats=stats)
        if audit:
            q['spans']=spans
        return q
