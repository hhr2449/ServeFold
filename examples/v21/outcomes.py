"""Join logical attempts to physical request outcomes, inside an arm only."""

def check_outcomes(table, count, steps, target=None, *, routing=None):
    # All tables are streamed once, including the base-prefix / suffix view.
    # Compare by dispatch ID, never by arrival or terminal row order.
    def indexed(name):
        seen=bytearray(count)
        for r in table(name):
            i=int(r['dispatch_id'])
            if not 0<=i<count or seen[i]:
                raise ValueError(f'{name}: unexpected dispatch {i}')
            seen[i]=1
            yield i,(int(r['id']),int(r['attempt'])),r
        if 0 in seen:
            raise ValueError(f'{name}: missing dispatch {seen.index(0)}')

    dispatched=[None]*count
    arrivals=[None]*count
    assignments=[None]*count
    overrides=[]
    for i,key,r in indexed('dispatches'):
        dispatched[i]=key
        arrivals[i]=int(r['arrival_ns'])
        assignments[i]=(r["proposed_p"],r["actual_p"],r["action"])
        proposed,actual,action = assignments[i]
        if action not in ("policy","override","fixed"):
            raise ValueError(f"unknown routing action at dispatch {i}")
        if action=="policy" and proposed!=actual:
            raise ValueError(f"policy proposal not honored at dispatch {i}")
        if action=="fixed" and routing is not None and routing[0]!="fixed":
            raise ValueError(f"undeclared fixed placement at dispatch {i}")
        if r["action"]=="override":
            overrides.append((*key,int(r["actual_p"])))
    models=[None]*count
    for name in ('decisions','models')+ (('generation',) if steps else ()):
        for i,key,r in indexed(name):
            if key!=dispatched[i]:
                raise ValueError(f'{name}: logical attempt differs at dispatch {i}')
            if name=='decisions' and assignments[i]!=(r["proposed_instance"],r["actual_instance"],r["action"]):
                raise ValueError(f'decisions: proposed or actual assignment differs at dispatch {i}')
            if name=='decisions' and routing is not None:
                _,period,delay = routing
                send = int(r["send_ns"])
                watermark = max(0,send-delay)
                if period:
                    watermark -= watermark%period
                if (send!=arrivals[i] or (i and send<arrivals[i-1]) or
                        int(r["sample_ns"])!=watermark):
                    raise ValueError(f"wrong dispatch time or report watermark at dispatch {i}")
            if name=='models':
                if int(r['arrival_ns'])!=arrivals[i]:
                    raise ValueError(f'model arrival differs at dispatch {i}')
                models[i]=(r['result'],int(r['finish_ns']),int(r['generated']))
            elif name=='generation':
                result,_,tokens=models[i]
                first = r["first_token"]
                if (tokens and not (first.isdigit() and int(first)<1<<64)) or (not tokens and first!=""):
                    raise ValueError(f'missing or extra prefill token at dispatch {i}')
                if (r['result'],int(r['generated']))!=(result,tokens):
                    raise ValueError(f'generation differs at dispatch {i}')
    previous={}
    for i,(logical,attempt) in enumerate(dispatched):
        prior=previous.get(logical)
        if attempt!=(0 if prior is None else dispatched[prior][1]+1):
            raise ValueError(f'nonconsecutive model attempt {logical}/{attempt}')
        if prior is not None:
            result,finish,_=models[prior]
            if result not in ('model_failure','model_timeout') or arrivals[i]<finish:
                raise ValueError(f'illegal retry after dispatch {prior}')
        previous[logical]=i
    # Capacity stops are written under finished. Cancelled dispatches have their own file.
    seen=bytearray(count)
    for name in ('requests','cancelled'):
        for r in table(name):
            i=int(r['id'])
            if not 0<=i<count or seen[i]:
                raise ValueError(f'{name}: unexpected physical outcome {i}')
            seen[i]=1
            if r["p"]!=assignments[i][1]:
                raise ValueError(f'{name}: physical P differs from actual assignment at dispatch {i}')
            result,finish,tokens=models[i]
            if name=='cancelled':
                valid=result=='cancelled' and (int(r['released_ns']),int(r['outputs']))==(finish,tokens)
            else:
                valid=(result in ('success','model_failure','model_timeout') and
                       (int(r['finish_ns']),int(r['output']))==(finish,tokens))
            if not valid:
                raise ValueError(f'{name}: wrong result, time or token count at dispatch {i}')
    if 0 in seen:
        raise ValueError(f'missing request outcome for dispatch {seen.index(0)}')
    if target is not None and (not 0<=target[0]<count or dispatched[target[0]]!=target[1:]):
        raise ValueError('pending dispatch differs from logical target')
    return overrides
