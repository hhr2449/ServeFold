# Exact execution and decision rules

## Dispatch

[engine.py](../python/engine.py) resolves one normalized candidate before dispatch. Each worker owns one native stream. Changing the backend, budget or policy starts another stream. Page budget, batch and chunk can change between simulations. Each candidate starts with an empty serving pool. The trace, prefix index and any certified results may outlive that pool. The manifest records requested options and eligibility. Results include the stream mode and, where applicable, the actual selected path.

| Condition under auto | Implementation |
|---|---|
| APC off | Immediate registration, mode 0, static FCFS only |
| APC on with an epoch or decode-first | Epoch8, mode 73 |
| Other private external rows without a prefix index | Array8 with mixed advance, mode 82 |
| Other shared inputs and task trees | Adaptive mode 58, see selected in the log |

The page-level reference uses mode 1 with APC on. With APC off, reference also selects 0. The experimental names compact, mixed, span, segments, epoch, scan, pause and head request modes 71, 82, 79, 81, 73, 85, 86 and 101. The last requests a static fill strategy, resolving to 58 without a chunk limit and 93 with one. It is unrelated to the free-list option `--reclaim head`. The switches `--no-pure` and `--no-mixed` operate independently on the listed array and span engines. The `--step` control disables jumps together. A switch can only remove work from a mechanism already supported by that engine.

During a stable decode interval the remaining outputs move together. Event boundaries limit a jump. With the position clock the successive position costs form an arithmetic progression. A mixed interval also has to preserve the identities and grants of its prompt requests. The private mixed and scan shortcuts require an empty shared index. Epoch changes and reordering invalidate assumptions about grants. The interval implementation can freeze a group of non-granted decoders and shift their future events on resumption. Partial intervals and preemptions require member-level processing. See [epoch.hpp](../src/epoch.hpp), [mixed10.hpp](../src/mixed10.hpp) and [scan11.hpp](../src/scan11.hpp).

## Exact surface reuse

Reuse copies semantic metrics. Physical work, failed probes and timing belong only to the execution that incurred them. A missing certificate results in simulation. Whole-candidate copying is disabled with `--requests`.

* **Batch width.** Let H be the maximum number of live requests after grants and before releases. It includes requests completing that round. A run at B proves the same semantic result for H ≤ B′ ≤ B. Before any first difference both states coincide. The smaller cap would have to prevent a successful admission in the larger run, violating H ≤ B′. A failed head probe has no semantic side effect. If H < B, a wider cap also cannot introduce a first difference because the old cap never binds. Jumps preserve the same membership or account for its maximum. Disable with `--no-batch-reuse`.
* **Capacity.** In the private, static, synthetic-clock domain, a larger pool can reuse an execution with no refused allocation or admission and no preemption. A request cannot benefit from another request's released pages as prefix hits. Its own earlier pages would matter only after preemption. Induction on grants gives identical outputs. Two simultaneous 17-token prompts with two pages demonstrate why zero preemptions alone are insufficient. Disable with `--no-capacity-reuse`.
* **Subtraces.** Opt in with `--tiles` on private static FCFS in modes 71 or 82. The index looks for a gap exceeding 10 s within 96 rows of each 256-row boundary. These proposals are heuristics. A piece is cached only if drained by the next arrival. Private identities then make the earlier cache irrelevant. Overlap triggers whole-candidate replay. Each slice stores up to eight executed pieces per stream. Its certificate records offset, count, source ordinal, peak live width, minimum free pages, failures, preemptions and completion time. Source pages can be equal or smaller subject to the capacity rule. Tiled width reuse is downward only. No candidate is rejected from a local p90.
* **Shared external inputs.** `--shared-width` enables the width rule at equal capacity. `--policy-reuse` can also cross the two policies in the absence of epochs. Without an independent chunk limit (zero or at least the budget), a partial prompt exhausts the remaining budget and must be last. All preceding decoders fit because budget ≥ batch. After tail eviction and admission the invariant holds again. Stable decode-first sorting therefore changes nothing. With a smaller chunk, a completed decode-first execution reporting zero actual reorders also proves its FCFS counterpart. Sharing makes the larger-capacity rule unsafe. The two shared switches are opt-in and never enable the private lower bound.

## Minimum-page queries

`search` sorts work to share indices and emits the full grid in canonical order. `pick` requires a single surface identity. `ask` sorts candidates by (pages, ordinal) and dispatches at most one wave ahead. It stops after all earlier candidates have been rejected and a valid winner is found. A more expensive unresolved result cannot change an already proved winner. A better unresolved candidate prevents an optimal answer. No capacity monotonicity assumption is needed.

On private external static FCFS with APC, a synthetic clock and a supported array mode, put g = min(budget, chunk) with zero chunk replaced by budget, r = ceil(p/g), and W(x) = 40000x + x(x+1)/2. Even with a later self-hit, each position must first be computed. TTFT is at least 5000000r + W(p). Absolute completion is at least arrival + 5000000(r+d−1) + W(p+d−1). A strictly excessive p90 or maximum rejects a cell. `--no-bound` suppresses this filter.

An execution can reject on more than floor(N/10) late first tokens or a clock strictly beyond the absolute completion limit. With external arrivals, a monotone cursor visits each elapsed TTFT deadline once. A first token missing after its deadline is already a miss. The cursor and issued counts are alternative witnesses and are never added together. `--issued-only` removes the cursor, `--no-early` disables in-run rejection. Trees use completed metrics. Limit equality always passes.

## Recovery

The journal appends one result at a time. On resume a short final line is dropped, failed work is retried, and the input, build, code, ordered candidates, options, question, complete rows, row digests, sources and requested dump hashes are checked. Reuse caches inside a native process are transient. CPU, peak memory samples and elapsed time in run.json cover the current invocation. The states are complete, reused, tile_reuse, bound, early_reject, unneeded, pending and failed. Only the first three certify full metrics. A tiled complete row can mix execution and copying, so use simulated_requests, reused_requests and rollbacks for accounting. A decision log cannot substitute for a complete surface under different thresholds.
