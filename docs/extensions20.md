# Write a policy and inspect its effect

Use the [internal install](platform20.md) and a working copy of the examples. Policies are trusted local code. C ABI views are temporary and read-only. Never retain pointers or read the input file to discover future requests. The engine checks actions and owns the queues, pages and clocks. The examples below use separate execution modes.

|Decision|Entry|Information and action|Evidence|
|---|---|---|---|
|Route|Python `choose(view)`, or native `sf_route20`|One current prompt and sampled loads and shared pages. Return the worker index.|decisions.csv, requests.csv|
|Schedule|`sf20_schedule`|A running set and round budget. Write the permutation of all IDs with a legal grant per ID.|grant order and tokens in events.csv|
|Admit|`sf20_admit`|One eligible FCFS head. Admit or delay until the next round. Idle delay is invalid.|admission time and gate calls|
|Price a batch|`sf20_predict`|Only the current batch shapes. Return a positive duration in ns and a binary coverage flag.|step times and coverage in the native summary|
|Evict|`sf_pd_evict20`|Idle eligible runs ordered oldest first. Return one listed key. The engine excludes locked or reserved pages.|PD host events and transfer totals|

## Python route

To test choosing a cold worker when a warm one is available, request `--views`. In views.jsonl each member of workers is [unfinished requests, visible prefix pages] in instance order. See [reading skipped workers](online20.md#see-both-the-chosen-and-skipped-workers). The picker receives named fields on the live worker objects.

Save the following as choose.py in the current directory. Worker IDs break ties. Higher load is acceptable only up to the value passed as slack. Try zero to prefer the least busy workers first.

~~~python
def choose(view):
    low = min(w.unfinished for w in view.workers)
    allowed = [w for w in view.workers if w.unfinished <= low + PARAMETERS.get("slack", 1)]
    return min(allowed, key=lambda w: (-w.visible_prefix_pages, w.unfinished, w.instance)).instance
~~~

~~~sh
./sf/bin/servefold online --config examples/online20/pool.json --policy choose.py --events --out mine
./sf/bin/servefold online --config examples/online20/pool.json --events --out least
./sf/bin/servefold compare least mine --ttft-ms 6.5 --out comparison
~~~

A policy file receives PARAMETERS and SEED from the configuration. A Python callable receives only a Dispatch object. Use a plain integer worker ID, including at a timestamp tie. Compare the actual instance in decisions.csv with instance in requests.csv by ID. A router can deliberately ignore an available warm worker. Use grant admission if the scheduler must also be unaware of final lengths. See [Python details](online20.md) and the [native route](router20.md).

## Single-worker grants, admission and timing

This example needs a C compiler and a C++20 compiler. Run it once in the copied example directory's parent.

~~~sh
SDK=sf/libexec/servefold
X=examples/extensions20
cc -O2 -fPIC -shared -I"$SDK/src" "$X/rotate.c" -o "$X/rotate.so"
g++ -std=c++20 -O2 -fPIC -shared -I"$SDK/src" examples/policy20.cpp -o "$X/policy.so"
./sf/bin/servefold extend --config "$X/queue.json" --events --out normal
./sf/bin/servefold extend --config "$X/rotate.json" --events --out rotate
./sf/bin/servefold extend --config "$X/trio.json" --events --out trio
./sf/bin/servefold compare normal rotate --ttft-ms 16 --out grants
~~~

Start with [rotate.c](../examples/extensions20/rotate.c) and [policy20.h](../src/policy20.h). Edit a copy of the C file, compile under a fresh library name, and edit a copy of rotate.json in the same directory. Set extensions.scheduler to the new file name. Give each active ID exactly one slot. The maximum available work is prompt + generated − context. Cap a grant by that amount, by the remaining budget and by a nonzero chunk. Fill remaining slots with zero only after exhausting the budget. The reference implementation requires sufficient capacity for these grants without preemption.

The normal and rotate arms isolate the scheduler. The trio arm loads all three symbols from the same library. Remove two keys in a copy of trio.json to test one component. The sample cost function is synthetic. Its declared coverage refers to its own formula. For full field definitions see [the native contract](policy20.md).

## Evict from the decode cache

~~~sh
cc -O2 -fPIC -shared -Isf/libexec/servefold/src examples/host20/newest.c -o examples/extensions20/newest.so
./sf/bin/servefold extend --config examples/extensions20/host.json --events --out shared
./sf/bin/servefold extend --config examples/extensions20/evict.json --events --out newest
~~~

[The eviction header](../src/pd_evict20.h) and [the PD guide](pd20.md) describe the offered runs. The policy returns a key even when several legal runs are the same size. Compare the host write, read and KV transfer intervals. A policy invocation can choose the same key as the default. Always check the event rows before claiming a change. Use `link: separate` in a copy of host.json to test independent service. Set host_pages to zero and omit events and eviction to disable this path.

## Share a prefill budget between two tenants

With the installed examples and a C compiler, run the following in a fresh workspace. From a built checkout omit `--prefix ./sf` and use `python3`.

~~~sh
./sf/bin/python -I examples/extensions20/tenants.py --prefix ./sf tenants
~~~

[The C scheduler](../examples/extensions20/tenants.c) treats even IDs as bulk and odd IDs as interactive in these synthetic traces. Two requests arrive together and each produces one token. The first round admits both and gives each 32 tokens. The built-in scheduler continues with the same chunk limit. The fixed policy caps the bulk grant at eight tokens. The adaptive policy applies that cap only while an interactive request is running. All three use the same 64-token budget and 16 pages.

Open `tenants/tenants.csv` and then `tenants/p105-adaptive/events.csv`. At the second round, the bulk share of work drops from 32/64 to 8/40. The interactive request finishes 961,260 ns sooner. With 104 bulk tokens the adaptive policy keeps the same final completion time as the built-in policy. With 105 tokens, the extra tail round adds 5 ms. In both cases the adaptive policy restores the 32-token limit after the interactive request finishes. These times follow the position cost formula. ID parity is a controlled assignment. The example measures work shares during contention and makes no long-term fairness guarantee.
