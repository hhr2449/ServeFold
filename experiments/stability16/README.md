# Periodic queue stability

This standalone Python experiment asks whether the number of unfinished requests stays bounded for an **infinite** periodic workload. It models a single FCFS device with private TAIL pages, APC on, suffix preemption and strict head reentry. Use Python 3.10+ from the source root.

~~~sh
python3 -B experiments/stability16/orbit.py experiments/stability16/critical.json
python3 -B experiments/stability16/orbit.py experiments/stability16/capacity.json
~~~

Each burst entry is a pair of prompt and output lengths at time zero. The ordered arrivals are triples of offset in integer ns, prompt length and output length. A block repeats at every nonnegative multiple of period. Offsets lie in (0, period] and preserve input order at ties. All inputs are trusted integers. Each request must fit alone. The optional page_size defaults to 16. The minimum chunk fair is positive. At the start of each round, one customer may use the whole budget. With n > 1 unfinished arrivals the cap is max(fair, floor(budget/n)). Set fair equal to budget for ordinary unchunked FCFS. The optional reserve flag requests known-length admission. The default checks just the proposed grant. Clock choices are stages (default) and position, as defined in the [control contract](../../docs/semantics.md).

**Reading the result.** A bounded result exhibits an exact return after a positive number of completions. A divergent result exhibits an indefinitely repeatable segment. It completes served jobs in dt_ns while its head falls drift_ns further behind. The asymptotic backlog increase per ns is arrivals per ns minus served/dt_ns. The witness starts just after start logical rounds and ends after steps. The number of explicit rounds is examined. A jumps entry gives a segment and the number of additional copies skipped. The field peak_seen covers examined boundaries only. A positive limit bounds examined rounds and can return unresolved. With no limit the decision terminates for this model, though runtime and storage can be very large.

**Why the reduction works.** Keep the unconsumed burst count, index of the next periodic job within its block, ordered running rows (prompt, output length, computed position, emitted count) and a stack of returning rows (prompt, output length, emitted count, full pages at eviction, current free-list right endpoint). Each endpoint moves left when fresh pages are allocated. Older endpoints are unaffected by removing a younger hit. The free count follows from the running positions. There are at most batch running plus returning rows combined. The finite key omits IDs, time and the unbounded number of waiting jobs.

If j periodic jobs have been admitted, r jobs arrive per period H and the current time is t, keep a single integer x = t − floor(j/r) H. The next arrival has offset offsets[j mod r] in this frame. At most batch fresh probes are possible in one round. At n ≥ max(batch, 2, 1+floor(budget/(fair+1))) the cap has saturated and there are enough jobs for every possible probe. All larger x have identical control and cost. Below this threshold, fixing n gives a bounded interval of x. Each service step translates x by the charged time less H per crossed block. Idle jumps reset x exactly to the next offset.

On a return of the finite key with difference d in x, every age within the next traversal shifts by d. Intersect the per-step intervals, using inclusive integer endpoints. The minimum directional slack divided by |d| gives the safe number of extra traversals. A reset cancels affine reuse. Zero drift is an exact repeat even across a reset. Positive drift with no upper bound gives divergence. A return consumes a multiple of r periodic jobs and completes as many, since the burst count and unfinished materialized population are unchanged.

For termination, infinitely many visits below saturation must repeat a finite key and age. Repeated idle resets also repeat a finite state. In uninterrupted saturation the finite control is deterministic. On its cycle, zero or positive drift yields a witness and negative drift must leave saturation. The oldest running job can always make progress by evicting younger jobs. An idle server can admit the waiting head. Thus an infinite run cannot remain forever on one unfinished head. The implementation uses arbitrary-precision integer time and ignores simulator diagnostics, resource addresses and absolute job IDs. Policies reading deadlines, arrival ages, shared logical keys or history outside this state need a new reduction.

In critical.json the extra 1 ns of interarrival time at 25 ms would change the result to bounded. In capacity.json decreasing pages from five to four restores boundedness. A fifth slot admits fourteen prompt tokens that the next round discards before a full page can be indexed. The two cases use synthetic service costs.

## Finite sources and exact request records

~~~sh
python3 -B experiments/stability16/finite.py experiments/stability16/critical.json 100000000000 --ids 0 20000046 99999999999 --slo-ns 10000000 20000000 --series rows.jsonl
python3 -B experiments/stability16/check.py
~~~

The second argument truncates the same input after N requests, counting the initial burst. The engine drains to completion. Each requested ID is zero based. Returned columns are ID, send, first admission, first token, last token, cumulative hit tokens, preemptions and computed tokens. Summary ranks use the nearest rank with no interpolation. TPOT excludes single-output rows and is an exact numerator/denominator pair in ns or null. A joint violation means either TTFT or E2E exceeds its corresponding limit. Check result before reading individual rows. An unresolved run has no complete table.

Each JSON line in the series file represents a rectangle of rows. See Series.at(i,j) for expansion, with 0 ≤ i < count and 0 ≤ j < copies. Inside a rectangle, successive IDs advance by stride, each admission and output timestamp advances by dt and send advances by dt minus drift. The second dimension adds outer_stride to IDs and outer_dt to all timestamps. The engine records unfinished work relative to the current time and input cursor. It jumps only after the burst retires, while enough fresh jobs remain to preserve all probes. The oldest materialized job progresses every round. A materialized job has fewer than batch older jobs ahead of it and cannot be overtaken by a fresh job in the service order. Its residence in rounds is bounded by batch times the longest prompt plus output length. Hence relative offsets and partial records use a finite alphabet for each fixed workload.

For each inner repetition, all latencies have the same signed drift. Counts meeting one or both limits follow by integer division. TPOT is constant inside each rectangle. The outer dimension records exact returns between resets, including returns after finite inner jumps. It needs no additional drift. Holding the input block and control fixed, even a very long run eventually has a repeatable divergence or an exact return. Thus the number of explicit rounds and stored rows is bounded independently of N, with possibly large constants and integer sizes growing with N. Printing N rows still requires linear output.

Two optional boolean job fields change the search for repeats.

* **sparse** retains every low-population or reset point, but samples an uninterrupted saturated run only when the fresh cursor changes. Its skipped checkpoints still contribute to the minimum directional guard slack. Saturation cannot continue without further admissions.
* **probe** uses the effective cap k after clipping to the budget Q. For k above fair, legal populations producing this cap are floor(Q/(k+1))+1 through floor(Q/k). At the minimum cap the interval has no upper bound. Always preserve enough jobs for actual admissions. If the round stops for want of arrivals, keep the upper bound at the current population only when the next hypothetical request could fit in the remaining budget and free pages. A blocked queue head or a full batch makes a larger queue invisible. This reasoning requires strict FCFS and a controller that reads the population only to choose this cap.

Synthetic time values can exceed 64 bits. The algorithms live in this experiment and do not change the regular run command. No shared prefixes, cancellation, stage overlap, future deadline observations or multi-instance feedback are modeled here.

## Proving boundedness before an exact return

Set enclose to true in an infinite job to accept an inductive interval as an alternative certificate. For each repeated key, retain the interval of ages for which the observed path returns to this key with the given drift. Combine guards across a jump by intersecting their translations. Seek a connected union containing the current age. Trim branches whose translated endpoints escape, and take the connected component containing that age, until it is closed or empty. Every point of a successful interval has a path back into the interval. Between returns there are finitely many paths of finite duration. The backlog is therefore bounded. If the test fails, the ordinary search continues.

In this case the invariant field lists an inclusive interval and a finite cover of return paths. The start and end indices count logical rounds, and drift_ns translates relative age over that path. These paths may overlap. They need not have the same duration or number of completions. Boundedness implies the long-run departure rate equals the arrival rate. To obtain a specific exact period or run finite.py, omit enclose.

## Certifying the maximum population

~~~sh
python3 -B experiments/stability16/orbit.py experiments/stability16/peak.json
python3 -B experiments/stability16/bounds.py experiments/stability16/peak.json --certificate spans.jsonl
~~~

In this example the orbit search sees at most two unfinished customers at the boundaries it visits. The true maximum is three. It first occurs at round 20, 96,280,043 ns. Bounds starts with the empty pool at time zero and stores a closed integer age interval for each projected control key. It splits every interval by population through saturation and applies the original single-round transition. Idle maps to one arrival age. Each service piece translates by a constant. A new image extends the interval at its target by taking the smallest containing integer interval. The target is then scheduled for another expansion.

An empty work queue certifies that all reachable states are covered. The highest possible population is at a right endpoint. A separate concrete prefix supplies a lower bound. Only a matching witness earns a peak field. The optional certificate contains one [key, low, high] triple per line. This method can cover unreachable ages. Failure to close is inconclusive. Use --limit to bound key expansions and --witness to bound concrete service rounds, both defaulting to 3000. These limits are separate from the input file's orbit search options. Use orbit.py for divergence and cycle detection.
