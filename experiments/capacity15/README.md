# Capacity selection on two Qwen B windows

Run at the repository root with Python 3.10+ and one available CPU. The script uses the standard library. Download the [pinned, page-16 Qwen B JSONL](https://media.githubusercontent.com/media/alibaba-edu/qwen-bailian-usagetraces-anon/5f7439c51ec248a0c585f7d90a41a6f57773b912/qwen_traceB_blksz_16.jsonl) under the source's terms. The script checks its SHA-256. Use a fresh output directory.

~~~bash
make
taskset -c 0 python3 experiments/capacity15/plan.py traceB.jsonl out-study
~~~

The single-pool model uses FCFS, tail return, grant admission, APC and the position clock. Each window starts empty with freshly interned prefix identities. Row numbers start at one. On rows 40,001–50,000 the reference setup is 8,704 pages, batch 32, budget 2,048, unlimited chunk. The two inclusive limits are its nearest-rank TTFT p90 and drain times multiplied by 1.05 and rounded up in ns. Read `events.jsonl` for the frozen limits and exact commands.

Each surface covers 16 page counts × 4 widths × 4 budgets × 4 chunks. The program checks the entire metric surface across reference, exact and exact with shared width certificates. It compares a minimum-page query with exhaustive selection, breaking ties by grid ordinal. It then evaluates the chosen settings, one extra 544-page increment and the starting setup on rows 50,001–60,000 before computing the second surface.

The development choice is ordinal 104, 4,896 pages, batch 64, budget 2,048 and unlimited chunk. It meets both transfer limits. The second window's minimum over this grid is 4,352 pages, batch 64, budget 512 and unlimited chunk. The choice costs 12.5% extra pages on this transfer. The limits come from a synthetic model and the full trace has been used in prior studies. The second window retains all 445 feasible development candidates. It gives limited evidence about transfer.

## Stress the same decision across later arrivals

Keep the original output and run the following optional extension. It evaluates another 11,264 configurations and writes a separate directory.

~~~bash
taskset -c 0 python3 experiments/capacity15/transfer.py traceB.jsonl out-study out-transfer
~~~

The original choice passes only two of these eleven new windows. Seven failures have feasible alternatives. Two windows cannot meet the drain constraint under any grid candidate. Across the eleven feasible windows among all thirteen, ordinal 628 (9,248 pages, width 128, budget 1,024, no chunk cap) is the least-capacity fixed solution. Its worst excess is 112.5%. With a 15% cap on extra pages, the smallest set covering these windows contains four configurations. The script writes the full frontier in `coverage.json`. This calculation assumes perfect knowledge of the window when selecting a member of the set. The study leaves online selection and transition costs open.
