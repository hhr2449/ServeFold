# When eight returning sessions share six slots

In a synthetic burst from a study of [vLLM PR #69910](https://github.com/vllm-project/vllm/pull/69910),
prefix affinity saved 640 prefill tokens across 12 requests. It also sent
eight requests to a replica with six slots. Changing only the output length
can reverse which placement gives the lower 90th-percentile time to first
token (TTFT).

## Replay the two placements

Run from the ServeFold source root after building `bin/servefold-H` with
`make head`. The four CSVs are ready to run. The loop also makes a one-token
variant in a fresh directory. No vLLM installation or device profile is needed.

```sh
case_dir=examples/upstream-studies/vllm-69910
out=$(mktemp -d)
echo "$out"
for policy in load pr; do
  for rank in 0 1; do
    name="$policy-$rank"
    for d in 1 24; do
      sed "s/^30000000000,520,24,/30000000000,520,$d,/" \
        "$case_dir/$name.csv" > "$out/$name-$d.csv"
      python3 ./servefold run "$out/$name-$d.csv" \
        --engine reference --reclaim head --admission known --clock stages \
        --pages 2048 --batch 6 --budget 384 --apc on --requests \
        --out "$out/$name-$d"
    done
  done
done
```

Pool the two replicas **after** dropping warm-up requests. The study used
linear interpolation for P90. The CLI summary uses nearest rank and includes
warm-up requests, so calculate the burst metric from individual records.

```sh
python3 - "$out" <<'PY'
import csv, statistics, sys
from pathlib import Path

print("policy output full_hits prefill_tokens p90_ms max_ms")
for policy in ("load", "pr"):
    for d in (1, 24):
        hits, ttft = [], []
        for rank in (0, 1):
            path = Path(sys.argv[1]) / f"{policy}-{rank}-{d}" / "requests_0.csv"
            with path.open() as f:
                for row in csv.DictReader(f):
                    sent = int(row["send"])
                    if sent == 30_000_000_000:
                        hits.append(int(row["hit"]))
                        ttft.append(int(row["first"]) - sent)
        p90 = statistics.quantiles(ttft, n=10, method="inclusive")[-1]
        print(policy, d, hits.count(512), sum(520 - h for h in hits),
              p90 / 1e6, max(ttft) / 1e6)
PY
```

## Expected behavior

The placement, reuse and prefill counts come from the original ServeFold-H
study. The times below are **hand calculations** for the built-in
[`stages` clock](../../../docs/semantics.md#clocks). The study used a
different service profile. This CSV replay has not been timed on a device.

| Policy | Output tokens | Rank 0 / 1 | Full 512-token hits | Prefill tokens | P90 TTFT | Max TTFT |
|---|---:|---:|---:|---:|---:|---:|
| load | 1 | 6 / 6 | 6 | 2,528 | 29.5 ms | 35 ms |
| pr | 1 | 4 / 8 | 8 | 1,888 | 19.5 ms | 25 ms |
| load | 24 | 6 / 6 | 6 | 2,528 | 49 ms | 60 ms |
| pr | 24 | 4 / 8 | 8 | 1,888 | 116.5 ms | 125 ms |

Inspect `pr-1-24/requests_0.csv` for local IDs 37 and 38, corresponding to
sessions 12 and 15. Both reuse all 512 tokens. The first six sessions on
rank 1 occupy the slots for one prefill round and 23 decode rounds. At
5 ms per round, the other two wait 120 ms before admission and get their
first token at 125 ms relative to the burst. With one output token the
slots free up after just 5 ms. A mixed round on rank 0 costs 10 ms because
both stages run.

## How the inputs were made

The original study recorded routing decisions from the
[load balancer](https://github.com/vllm-project/vllm/blob/924cfcf1a0fb11b6441d6daeb2d6b9eae88e2c50/vllm/v1/engine/core_client.py#L1895-L1956)
and the [proposed affinity router](https://github.com/JinmooSeok-Dev/vllm/blob/4fbbf0b8b33f86f28670f53df81af1c41ee5b8c6/vllm/v1/engine/dp_affinity.py#L124-L168).
One frontend dispatched the entire burst from an idle snapshot with no
refreshes. Before request nine, the in-flight counts were 2 and 6.
The affinity limit was `1.25 × 4 + 1 = 6`, so rank 1 remained eligible
even with all six slots assigned.

Both placements start with the same 48 synthetic sessions, split 17 / 31
across independent replicas. At time zero each session sends 512 tokens
and generates one. Each page has 16 tokens. The first eight page labels
encode one of six shared prefixes (`session % 6`), followed by 24 pages
specific to that session (`6 + session`). After both replicas drain, sessions
`0 2 3 5 6 8 9 11 12 14 15 17` return together at 30 simulated seconds,
each with eight additional input tokens. All twelve originally ran on rank 1.
The CSV `id` labels identify sessions. ServeFold numbers requests by
zero-based data row within each file.

These fixtures freeze the placements and replay each replica independently.
They isolate queueing and cache reuse. They omit network delays, concurrent
clients and routing updates during the burst. The times describe the
synthetic clock and give no hardware latency estimate.
