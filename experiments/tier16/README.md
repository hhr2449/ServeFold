# Two-tier private KV experiment

This standalone CPU program connects a private host spill pool to ServeFold's [Engine](../../src/sim.hpp). It uses the same grants, tail preemption, FCFS queue, synthetic position clock and optional pure-decode jumps. A dispatch can wait for device slots or a host read. This changes the arrivals visible in later batches. The two-instance driver can also change subsequent routes. This is an experimental model outside the standard CLI.

## Build and run

From the repository root with a C++20 compiler and Python 3.10 or newer for the checks

~~~sh
g++ -std=c++20 -O3 -march=native -Wall -Wextra experiments/tier16/tier.cpp -o /tmp/tier16
/tmp/tier16 examples/ouro.kvt 192 2048 8 1024 192 16 async one reverse 1 /tmp/rows.csv
python3 -B experiments/tier16/check.py /tmp/tier16
~~~

The positional arguments are

~~~text
tier16 INPUT GPU HOST BATCH BUDGET CHUNK GiBps POLICY ROUTE TRACK JUMP [ROWS.csv [AUDIT.txt]]
~~~

- Use trusted [KVT1 or pre-pack text](../../docs/semantics.md) with P=16. All shared identities are ignored. The one-instance driver supports task trees with four lanes and external rows. Two instances require external rows in stable arrival order.
- GPU and HOST are page counts **per instance**. Each sequence must fit on one GPU. HOST=0 drops victim pages and recomputes them. BATCH, BUDGET and CHUNK are the standard limits. CHUNK=0 removes the independent cap. The bandwidth is an integer in GiB/s. One page represents 2 MiB. Each command takes 5,000 ns plus its page count times ceil(1,953,125/GiBps) ns. Times and aggregate counters must fit signed 64-bit integers.
- POLICY accepts `sync` (wait for each entire write), `async` (overlap writes with computation), `prefix` (async with partial host admission) and `profit` (async with a local cost rule). The default whole-victim choice for sync, async and profit drops all full pages if they would exceed host capacity. Prefix keeps the longest full-page prefix that fits. Profit additionally drops a fitting prefix of k tokens when its round trip costs at least 40,000k + k(k+1)/2 ns. This local estimate ignores batch overhead, contention and repeated preemptions.
- ROUTE accepts `one`, `rr` (alternating), `least` (fewest assigned but undelivered requests) and `separate` (same least-outstanding rule, independent links). Both rr and least use one shared half-duplex FIFO link. Ties choose the lower instance ID. Each actor has its own device, waiting queue and host quota.
- TRACK accepts `page` (one timestamp per outbound page), `span` (one FIFO record per burst) and `reverse` (query release times from the waiting list). All three execute the same policy. JUMP=0 executes individual rounds. JUMP=1 enables conservative pure-decode jumps and suppresses repeated failed head probes until the logical conditions can change. Audit output requires JUMP=0.

## Resource and event contract

1. Each decision freezes its batch. A dispatch reserves all of its transfer commands in grant order before another dispatch can reserve commands. The next command starts no earlier than its own local ready time and the previous link tail. Other actors can still compute concurrently. Dispatches are ordered by boundary time, then by instance ID. Completion deliveries take effect before tied arrivals, which are routed in input order before the next dispatch. An arrival during the wait for a committed batch enters the next decision. The route sees committed results only at their delivery time.
2. Logical free pages include promised source releases. A victim discards any partial last page and reserves host space immediately for the retained prefix. The deepest retained page moves first. Slots release one at a time as pages finish. A grant needs both logical space under the standard admission rule and enough physically released pages to start. Physical shortage stalls compute. It cannot trigger a second victim choice within the same logical decision.
3. A host prefix is served before its missing suffix. Its read is queued behind all earlier commands. The GPU destination is available by read start, and all prefix pages must arrive before the request computes. No other local grant can inspect per-page read progress. Reads return pages shallowest first. Host reservations include pending writes and clear by read completion. Completion wins a tie with a new allocation. No request bypasses a preempted head. Hits in this program count restored tokens, including repeated restores.
4. For reverse lookup, let L be the logical free count after the debit. The actor can proceed as soon as no more than L source pages remain in flight. Only the (L+1)-st newest outbound release could block it. Victims are pushed onto the waiting front in reverse write order. No owner disappears before the next full read barrier, except rows holding zero host pages. Therefore scanning the front in page-count order identifies this release. On an isolated link, unexpired commands are contiguous, so the actor's last write end, fixed setup and lengths suffice. On a shared link the owner also retains its individual write end in the drained request's unused ready field. Full reads discard all prior release state. Pure jumps charge only space guaranteed available throughout the jump.
5. This model does not implement shared prefixes, cancellation, writeback of completed requests, host eviction, changing bandwidth, DMA interruption, speculative reads, address-sensitive transfers or cross-instance cache reuse. The reverse lookup relies on the ordering rules above. Both drivers keep the input and a full request array per instance.

## Results

The optional request file adds `actor` to the standard timing and work fields. The JSON contains p90 TTFT and E2E in ns and per-actor counters. CPU and wall seconds span actor construction through finishing all dispatches. Reading input, preparing the route output array, ranking, output and destruction are excluded. Each actor's final time equals idle_ns + compute + space + sync + readq + read. The latter four terms charge capacity waiting, synchronous writes, queuing before a read, and the read itself. Busy time includes setup. Overlap counts compute time with outstanding local transfers. On shared links this includes time queued behind foreign traffic. Foreign counts additional waiting at command reservation due to another actor's link tail. Out, in and drop are page counts. Updates count scheduled transfer units under the selected representation, scanned counts reverse-lookup row visits and peak_records counts explicit release records.

Each audit line starts with a kind, actor and local time in ns. The remaining fields follow the table. Lines follow dispatch reservation order, so timestamps from two actors can interleave.

| Kind | Additional fields |
|---|---|
| A | routed ID, two instances only |
| V / F | victim or completed ID, context tokens, logical free pages after release |
| W / R | ID, pages, service start, service end |
| S | logical free pages after debit, first feasible time |
| G | ID, grant tokens, resulting context, hit tokens or −1, logical free pages |
| E | compute start, logical free pages, host pages reserved at round end |
