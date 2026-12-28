# Shared prompt pages in CSV

Add an optional `prefix` column to the ordinary request CSV. Each field lists unsigned 32-bit decimal labels separated by whitespace, starting at the first prompt page. Leave it blank for a private prompt. The commands `run`, `search`, `ask`, `judge` and `cluster` accept this format.

~~~bash
./servefold run examples/shared17/requests.csv --engine stream --pages 32 --batch 4 --budget 256 --requests --out out/shared
./servefold search examples/shared17/requests.csv --engine adaptive --grid examples/shared17/grid.json --requests --out out/shared-grid
./servefold cluster examples/shared17/requests.csv --config examples/shared17/pool.json --engine prefix --route kv --requests --out out/shared-kv
~~~

## Choosing labels

Use a common label when the page content and all earlier pages match in the same cache namespace. A page's identity includes its entire path from the root. For example, `0 1 2 3` and `0 1 4 3` share exactly two pages. The two final labels of 3 have different ancestors. The paths `0 1 2 3 17` and `0 1 2 3 19` share four pages. Unlabeled suffixes stay private.

Each request can label at most floor(input_length / P) complete prompt pages. P is 16 for `cluster` and defaults to 16 for the single-pool commands. When using `--page-size`, prepare labels at the selected granularity. The first admission can reuse at most floor((input_length − 1) / P) pages, since it needs a position to compute the first output token. Request 2 in the [example](../examples/shared17/requests.csv) has 64 prompt tokens and four matching labels. It hits 48 tokens.

Rows with nonpositive input or output length are skipped before assigning IDs or collecting shared paths. A positive `stop_after` caps output. The retained prompt and capped output must total at most 262,144 tokens. With APC on, the native [KVT1 packer](semantics.md#kvt1) reads the retained paths once before simulation. It drops suffixes used by a single request and groups consecutive pages with identical users. This step needs temporary disk space for text rows and memory for the labeled paths. Replay starts with empty caches. A CSV without a `prefix` column uses the flat writer directly. With `--apc off`, labels are checked and the flat writer omits all identities. Routing by `kv` requires APC.

## Time and routing

Use nonnegative, nondecreasing `arrival_ns` or `timestamp` in milliseconds. Single-pool and cluster CSV conversion subtracts the first retained arrival. The original value appears in `run.json` under `input.origin_ns`. Cancellation and cluster sampling times use that normalized clock. Trusted KVT1 files keep their stored times. [PD](pd.md) preserves absolute CSV arrivals and requires positive lengths. [Tier](tier.md) uses normalized CSV arrivals and ignores shared labels.

The sample starts at 1,000,000 ns. Requests 0 and 1 reach different instances at simulated time zero. At 1,000,000 ns, requests 2 and 3 match the second and first instances respectively. With `--route kv` the first four assignments are `0 1 1 0` and the eight requests hit 240 tokens in total. With `--route least` the first four assignments are `0 1 0 1` and total hits are 128 tokens. In `requests.csv`, use `id` to compare assignments across runs.
