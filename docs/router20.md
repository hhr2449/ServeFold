# Online decisions for external arrivals

Build with `make bin/servefold-cluster` on Linux or WSL. To exercise the native sample, use `python3 -B tests/router20.py /tmp/router-sample` with a new directory. The test generates seven synthetic requests. It compiles [a policy that prefers the colder worker](../examples/router20/cold.cpp) and compares a Python implementation over the interactive pipe.

~~~sh
printf '1 2 4 64 32 0 4 64 32 0\n' | bin/servefold-cluster /tmp/router-sample/tiny.kvt 1 1 position 2 reference 0 0 - jobs.csv --online20 builtin decisions.csv 2:1 events.csv
~~~

Arguments after the binary are INPUT, APC, RESERVE, CLOCK, ROUTE, reference, PERIOD_NS, DELAY_NS, a literal dash, REQUESTS, --online20, POLICY, DECISIONS, OVERRIDE and optional EVENTS. Use distinct, fresh paths or a dash for unwanted outputs. The input is trusted sorted external KVT1, P16. Use 0/1 for APC. The original grant and known admission settings are 0 and 1. Supply position, stages or a compatible binary [profile](../src/profile.hpp) for CLOCK. Users must establish the hardware, width, context and scheduler domain independently. The binary layout alone cannot establish applicability. Send one grid cell on stdin, then the worker count, then batch, budget, usable pages and chunk (0 for unlimited) per worker. Finish the grid with a newline.

The only override is a single zero-based ID:INSTANCE or a dash. The proposed result is validated before applying an override. Request 2 would go to worker 0. Sending it to 1 changes the subsequent least-loaded decision for ID 3. Even earlier arrivals may finish differently after this decision. Only the decision prefix is guaranteed identical under a deterministic policy.

- builtin takes route 0 (round robin), 2 (least unfinished) or 5 (largest visible prefix, then least unfinished, APC on). Equal scores select the lowest worker index.
- so:/path/to/lib.so takes route code 2 and [the borrowed C view](../src/router20.h). Build the example with `g++ -shared -fPIC -Isrc examples/router20/cold.cpp -o /tmp/cold.so`. Use trusted code. It runs with process privileges.
- pipe takes route code 2. A line beginning with a question mark contains space-delimited dispatch_id, id, attempt, send_ns, sample_ns, prompt length, worker count, followed by a pair of unfinished count and visible prefix pages for each worker, in index order. Respond to each line with one decimal worker index and flush. The final stdout line is the original JSON summary. Code 2 on process exit indicates a rejected action or invalid run. Keep diagnostics on stderr and discard partial files on failure.

Sampling subtracts delay from send time, clips at zero, then rounds down to the preceding period boundary when period is positive. Steps starting strictly before this instant have been submitted. Completion through the sample is reflected in the count. Prior local assignments including same-time actions are known. Reserved full prefix pages can differ from actual token hits in the request result, which include re-entry hits. No output length, future arrivals, next uses or work estimate is in the callback. Built-in fast methods and graph execution use separate paths. The bridge never prunes a candidate.

The decisions file reports the actual destination's snapshot before assignment. The optional event file collects four rows per request, sorts them by time, kind (first token, finish, dispatch, admit) and global ID, and resets seq at each new timestamp. This deterministic display order for ties does not imply causality. No causal edge is inferred. Events consume linear storage. The default legacy path creates no per-decision candidate history.

## Graph dispatch

Use kv-live-step instead of reference and supply a [normalized V18 interaction file](live18.md) in the owners slot. Use shared KVT input, APC, immediate feedback, position pricing and a graph without a fixed owner map. The pipe and C bridge receive the original request ID and its actual zero-based dispatch ordinal. RR uses that ordinal. A single override still addresses the original ID. The engine does not reissue inference for a retried tool. The attempt in a dispatch therefore remains zero. The additional tool_attempt column in SCENARIO.events.csv is 0 for the first tool attempt and 1 for its retry. On a reservation or registration the ID in that log is the copy order index. Each run needs its own scenario file.

In this path the decisions file gives the operational order of same-time dispatches by priority and ID. The generic event file preserves the dispatch ordinal for tied assignments. Compare by original ID. The summary separates finish_ns for inference from flow_end_ns for the last inference, successful transfer or tool completion. Run `python3 -B tests/graph20.py /tmp/graph-sample` for the six-request example with an actual registration, delayed dispatch, timeout, retry and override.

The graph log and the request events have disjoint kinds. Each seq is scoped to one file and timestamp. To merge for display at ties, show graph register, request first/finish, remaining graph rows in seq order, request dispatch in dispatch_id order, request admit. The dispatch rows in events.csv use that actual order, including priority. The order among first, finish and admit rows of a given kind is by ID.

## Least-loaded native callback baseline

[least.cpp](../examples/router20/least.cpp) implements the same action as built-in route 2, with the smaller instance ID winning ties. Build it with `g++ -O3 -std=c++20 -shared -fPIC -Isrc examples/router20/least.cpp -o /tmp/least20.so`. Use `--online20 so:/tmp/least20.so decisions.csv - events.csv` on the same reference call to compare the full decision and event records. The callback scans all workers at each step. A dash for the two file names disables detailed logging.

## When is a prefix visible?

On a static reference pool, the sender advances steps whose start is strictly earlier than the sample time. The routing view counts reserved complete prefix pages (at most floor((prompt − 1) / 16)). A request already assigned in this dispatch loop also affects the unfinished count. These signals have different clocks. A page can be counted before the reserving step returns its first output. The consumer still has to wait for a grant.

For example, take two equal 24-token prompts sharing their first page and arriving 4 ms apart. The first starts at u, its first output is at u + 5.960300 ms, and the second samples at 10 × floor((u + 2) / 10) ms under a 10 ms reporting period and a 2 ms delay. Here the reserved page is visible exactly when u modulo 10 ms is in [8, 10) ms. Moving both arrivals by one nanosecond across that boundary can change the choice. Preserve the reporting clock when cutting a trace.

The real two-worker collector uses a different reporting contract. The worker calls engine.step(), queries its block pool after the step returns and timestamps its snapshot. The sender uses the most recent snapshot received from each worker before that choice. It adds its own assignments immediately and removes completions on receipt. Snapshot ages may differ between workers. The collector checks up to the first eight blocks of each labeled prefix. A fixed reporting period alone does not reproduce those asynchronous snapshots. Compare decisions, grants and received reports separately.
