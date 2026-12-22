# ServeFold 0.1.0-rc1

ServeFold is a CPU simulator for one continuously batched LLM serving pool. Given arrival times and fixed prompt and output lengths, it finds the smallest KV page budget in a candidate set that meets two latency limits. It preserves integer nanoseconds and can export a row for every request.

## Quick start

Use a little-endian Linux system or WSL Ubuntu with GCC 11 or newer, GNU Make, coreutils and Python 3.10 or newer. The four commands use the Python standard library. Run them from the repository root with fresh output paths.

~~~bash
make && ./servefold run examples/requests.csv --pages 4096 --chunk 64 --requests --out out/one
~~~

This builds for the current CPU. For a portable binary on the same architecture, run `make CXXFLAGS='-O2 -Wall -Wextra'` in a clean checkout. The build records its compiler, flags and source hashes in `bin/servefold.build.txt`. Rebuild from clean sources when changing flags.

## From requests to a decision

The example has 64 simultaneous requests. The first two prompts are 8,192 tokens long. The remaining 62 requests each ask for 128 output tokens. The run above should complete all 64 requests with no preemption. Its p90 time to first token (TTFT) is 12,604,222 ns. Read `out/one/requests_0.csv` to inspect the individual requests.

~~~bash
./servefold search examples/requests.csv --grid examples/small.json --workers 1 --out out/surface
./servefold pick out/surface/surface.csv --ttft-ms 500 --finish-s 20
./servefold ask examples/requests.csv --grid examples/small.json --ttft-ms 500 --finish-s 20 --out out/decision
~~~

The grid contains 12 candidates. Both selectors return `optimal` at ordinal 0. That means **1,024 pages, batch 64, budget 2,048, chunk 64, FCFS**. The chosen run has 62 preemptions and finishes in 2.184361362 simulated seconds. The two limits are inclusive. These are behavioral predictions under the simulator's clock.

| Command | Use it to | Main files |
|---|---|---|
| `run` | Inspect one configuration | `surface.csv`, optional `requests_0.csv` |
| `search` | Obtain every candidate's metrics | `surface.csv`, `metrics.jsonl` |
| `pick` | Change limits without replay | JSON on stdout |
| `ask` | Start without a surface and stop once the answer is proved | `decision.json`, `decision.csv`, `metrics.jsonl` |

Use `--drain-s` in place of `--finish-s` to measure the interval from the last arrival. Finish starts at the first arrival. Both end at the final completion. The objective minimizes pages, breaking ties by the original grid ordinal. A result of `infeasible` applies to the supplied candidate set. An `unknown` decision lists unresolved ordinals and any best known candidate. The count `feasible_seen` in an early query covers only completed or certified rows.

## Shared prefixes and dynamic grants

~~~bash
./servefold run examples/ouro.kvt --pages 2048 --batch 64 --budget 2048 --chunk 64 --epoch 16,512,256 --requests --out out/ouro
~~~

This attributed [shared trace](examples/ouro.json) has 2,048 requests. Every 16 logical rounds the token budget and per-request chunk limit alternate between (2048,64) and (512,256). The expected preemption count is 24,039. To examine one round at a time with a page-level model use `--engine reference`. See [NOTICE](NOTICE) for sample licensing.

## Bring your own input

~~~csv
arrival_ns,input_length,output_length
0,256,32
5000000,512,64
~~~

Use nonnegative, nondecreasing integer nanoseconds or a `timestamp` column in milliseconds. Nonpositive lengths are skipped and counted. CSV rows are normalized to the first valid arrival and have private prefixes. Automatic prefix caching (APC) is on by default, so a preempted request can reuse its resident full pages. Use `--apc off` for a cold restart. Trusted KVT1 files carry the APC flag, shared identities and optional task dependencies.

The [example grid](examples/small.json) shows the five ordered axes. A JSON array of objects with these five scalar fields and optional nonnegative `ordinal` also works. Use `--subset primary` with a named filter in the [public application grid](experiments/application/grid.json). The same output directory can be resumed with the original command plus `--resume`. Use `--seconds` to stop dispatching new waves after a soft deadline. A completed wave is always collected.

### Return order matters

`make head` builds the optional alternative for `--reclaim head`. It returns anonymous pages before cached pages. The default `--reclaim tail` places these returns behind earlier available pages. Cached whole pages still follow release order. This choice can change the next victim, the prefix hit and even which capacity passes a service objective. Select the rule used by the system being studied.

## Research examples and limitations

* [Public input adapters](experiments/workload/README.md), [scale runs](experiments/scale/README.md) and the [Qwen B application](experiments/application/README.md) cover raw data through time-separated validation. The development choice saved 43.75% of pages. No candidate in the 10,240-cell transfer grid met the original TTFT limit.
* [Model and file formats](docs/semantics.md) define scheduling, clocks and output metrics. [Exact reuse](docs/methodology.md) describes validity conditions. [Reproduction](docs/reproduction.md) covers differential checks and paired experiments. [Limits](docs/known_limits.md) lists unsupported cases.
* The model assumes fixed lengths in one pool. The default synthetic clock is useful for controlled comparisons. Estimating a deployment requires calibration against that deployment.

For command options run `./servefold --help` or `./servefold ask --help`.
