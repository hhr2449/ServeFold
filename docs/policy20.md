# Native single-worker policy extensions

Build in a Linux or WSL source tree. A single reference execution can call three independent C functions. The [ABI header](../src/policy20.h) and [example](../examples/policy20.cpp) show the full types. Use only trusted libraries. Each runs in the engine process with its privileges. Pass an explicit path such as `./policy.so` to each enabled extension. Pointers are borrowed for the duration of one call only.

~~~bash
make bin/servefold-policy bin/servefold-H
python3 tests/policy20.py run-policy
g++ -std=c++20 -O2 -shared -fPIC -Isrc examples/policy20.cpp -o ./policy.so
bin/servefold-policy run-policy/shared.kvt 1 1 3 40 16 20 ./policy.so - - run-policy/by-length.csv run-policy/by-length.events.csv
~~~

The test creates a fresh directory, synthetic inputs, a separately compiled C policy, example library, CSVs and per-case logs. The last command enables only the scheduler. In the example the second round starts at 6,600,740 ns. Request 1 receives four tokens before request 0. The default gives request 0 twenty tokens first. To replace the model and admission rule as well, use the same library in all three positions and new output names.

## Command and supported domain

~~~text
bin/servefold-policy INPUT.kvt APC RESERVE BATCH BUDGET PAGES CHUNK SCHEDULER_SO|- ADMISSION_SO|- MODEL_SO|- REQUESTS|- EVENTS|-
~~~

Use one trusted, sorted, nonempty KVT1 external input with 16-token pages. Shared identities must fit the prompt. All requests must fit the capacity individually. The input APC bit must match APC (0 or 1). RESERVE 0 checks the actual grant, 1 the known length at admission. BATCH is 1–2048, BUDGET is BATCH–65536, PAGES is positive and CHUNK is 0–65536 with 0 meaning unlimited. The path uses one synchronous HEAD pool with immediate registration and explicit round advancement. Graphs, cancellation, alternate page sizes, other reservation modes, jump engines and multi-worker execution are outside this contract.

Each `-` selects the corresponding built-in policy or suppresses the corresponding CSV. Output paths must be new and distinct. A rejected configuration or action reports a message on stderr and exits with code 2. A partial event log may remain. Keep successful and failed runs in separate paths.

## Decisions

The plugin reads temporary copies. The engine retains all queues, leases, page ownership and token production. No callback receives target output length, future arrivals, future cache users or mutable simulation objects. Round numbers start at one. Request IDs are zero based.

| Entry point | Observation | Action and constraints |
|---|---|---|
| `sf20_schedule` | Start of a round with at least one running request, after arrivals have joined the wait queue. Running rows include ID, prompt, generated count, context, preemptions and send time. | Fill one entry per running ID, in execution order. Grant 1 through the minimum of remaining budget, CHUNK if nonzero and prompt + generated − context. Only rows after budget exhaustion get zero. Missing IDs, nonmembers, duplicates and page overcommit fail before application. |
| `sf20_admit` | FCFS wait head, including retries, after the engine has checked capacity. The head has a proposed token grant, prefix and pinned counts in pages. Running count includes new grants this round, waiting includes the head. | Return 1 for admission or 0 to defer the waiting queue until the next round. Deferring the only possible work is an error. |
| `sf20_predict` | Batch actually granted this round, before token production. Each row supplies prompt, generated count, context before the grant including hits, and tokens granted. | Fill a positive signed 64-bit total in nanoseconds and coverage 0 or 1. Uncovered estimates are charged. The engine rejects invalid values and clock overflow. |

The scheduler and model return zero for success. An enabled scheduler must stay within the currently free pages. For preemption studies leave the scheduler slot at `-` and optionally use custom admission and timing. The built-in scheduler serves the running list greedily with tail preemption. Newly admitted rows receive their first grant through the built-in FCFS path. A custom scheduler's order becomes the next round's survivor order. The default admission rule allows every eligible head. The default position cost adds 5,000,000 ns per round and 40,000 ns plus the one-based position per computed token. The example model is synthetic and defines its own coverage limits.

## Output

The JSON summary includes nearest-rank p90 TTFT and E2E in ns, token work, hit tokens, preemptions, page counts, actual callback counts, deferrals and coverage. `covered_steps` is null without a custom model. The requests CSV preserves the eight single-worker fields in ID order. Its send, admit, first and finish times are absolute simulation ns.

The optional event CSV uses `event_id,time_ns,seq,kind,id,resource_id,amount,unit,cause`. The worker ID is 0. The sequence starts at 0 for each timestamp. A blank request ID denotes a batch event. Cause is empty. Queue time is when an arrival joins the scheduler at a boundary. Round, admission, deferral, hit, pin, reserve, grant, preemption, cost, first-token, completion and release events record committed actions. Reconstruct free pages from PAGES by subtracting `pin` (previously free cached pages) and `reserve` (fresh pages), then adding `release` (net pages made free). Hits count pages even when a prior holder already pins them. Batch duration is logged at its start. At a common finish time, first-token rows precede completion and release rows.

## First-token deadlines

Run `python3 -B tests/deadline20.py /tmp/new-deadlines` after building servefold-policy. The script compiles [deadline20.cpp](../examples/deadline20.cpp) against the public ABI. Replace only the scheduler slot of the native command with the resulting deadline.so. New admissions remain FCFS. For requests awaiting a first token, the policy ranks earlier absolute deadlines first, breaking ties by ID. Prompts through 32 tokens get a 15 ms limit from arrival, longer prompts get 25 ms. Requests that already produced a token follow prefill, using their original deadline order. This can delay decode. The example assumes sufficient page headroom for each grant.

Two simultaneous private requests carry 72 and 32 input tokens and one output token each. With batch size 2, budget 32 and chunk 24, the second round changes the grants from (24, 8) to (8, 24). The short request's first token moves from 24.163156 to 12.561056 ms, while the long one moves from 18.842928 to 24.163156 ms. Both now satisfy their limits. Both runs finish after the same 104 token computations and four launches. Scoring the same traces against a tighter 20 ms limit for the long request exchanges one miss for another. This two-class example exercises actual grants within a single worker. It gives no optimality or starvation guarantee.
