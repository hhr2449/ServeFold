# Import a shared trace

Use a new directory per window. The bundled [four requests](../examples/ingest20/shared.csv)
have a timestamp tie, a repeated prompt, a private prompt and an output cap.
Run these commands from the source tree, or replace the executable and example
paths with their installed locations.

~~~sh
./servefold ingest examples/ingest20/shared.csv --out run/import
./servefold cluster run/import/trace.csv --config examples/shared17/pool.json \
    --route kv --requests --out run/replay
~~~

The importer prints the manifest as JSON. The Python entry point
`ingest(source, out, *, format="csv", start=0, limit=None, page_size=16)`
returns the same dictionary. Paths resolve from the caller's working directory.

| File | How to use it |
|---|---|
| `trace.csv` | Pass this to the simulator. Rows have zero-based `arrival_ns`, effective lengths and complete prompt labels. |
| `ids.csv` | Join simulator records on `id`. It maps to `external_id`, zero-based `source_row` and absolute `source_arrival_ns`. Treat IDs as text to preserve leading zeros. |
| `manifest.json` | Check the full input SHA-256, hashes of both CSVs, selected interval, time origin, page size and sharing counts. |

### Your CSV

Supply a UTF-8 header and one row per external request. The fields may appear
in any order. Unknown columns, including dependency edges, are rejected.

| Column | Contract |
|---|---|
| `id` or `request_id` | Optional unique text without surrounding spaces or line breaks. Omit both to use the original zero-based row number. |
| `arrival_ns` or `timestamp` | Exactly one. Supply nonnegative integer nanoseconds or decimal **milliseconds** respectively, in nondecreasing order. Converted times must fit signed 64-bit nanoseconds. |
| `input_length`, `output_length` | Required positive integer token counts. After applying the cap, their sum must be at most 262,144. |
| `stop_after` | Optional positive output cap. Blank keeps the original length. |
| `page_size` | Optional source declaration. The default and only cluster size is 16. A different granularity requires labels regenerated from the original prompts. |
| `prefix` | Optional whitespace-separated decimal uint32 labels for up to floor(input_length / 16) whole pages from the start. Unlabeled suffixes are private. Blank or omitted means all pages are private. |

Keep requests for one model and cache namespace together. Label identity
includes **all earlier labels**. In the example `7 8 2` and `7 9 2` share
only the first page. A third row repeats `7 8 2`. Across the four requests
there are three distinct shared identities (`shared_ids`) and seven uses of
those identities (`shared_page_uses`). Actual cache hits also depend on
placement, admission time and eviction. See [shared prompt pages](prefix.md).

### Windows and time

`--start 1 --limit 2` selects source rows 1 and 2, skipping the header.
`--limit` is exact. Omit it to read through the end. The manifest records
`[start, stop)`. Validation of IDs, arrival order and page counts applies
within the selected window. Duplicate IDs, missing lengths and short windows
fail the import. No rows are silently dropped.

Times are converted using decimal arithmetic, truncating fractional
nanoseconds before subtracting the first selected arrival. The importer
preserves source order on ties. Add `origin_ns` from the **import manifest**
to replay time to recover the source clock. The simulator receives an already
normalized CSV. Each separate replay starts with empty caches. For a warm
window, replay the preceding rows with the window and filter measurements by ID.
For sampled feedback, also check [the reporting phase](study20.md#keep-the-reporting-clock-when-slicing-a-trace).
Two cold replays can differ even if all interarrival times match.

The importer hashes the **entire source** even for a slice. Keep it unchanged
during import. It streams the selected rows and uses a temporary SQLite index
beside the destination for external IDs and distinct label paths. Allow disk
space for the index and the two output files. Subsequent native packing has
its own memory requirements.

### Qwen Bailian B

Use the original [Alibaba page-16 JSONL](https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon/tree/5f7439c51ec248a0c585f7d90a41a6f57773b912)
under its [source terms](https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon/blob/5f7439c51ec248a0c585f7d90a41a6f57773b912/LICENSE).
The importer reads a local file. The release is pinned to SHA-256
`68e3f98e2d601d60d0abf4b89bc8a3654372abab7b1cde6373a13d0054379d59`.
Use the complete file even for the second window.

~~~sh
q=/data/qwen_traceB_blksz_16.jsonl
./servefold ingest "$q" --format qwen-b --limit 1000 --out run/qwen-first
./servefold ingest "$q" --format qwen-b --start 10000 --limit 10000 --out run/qwen-transfer
~~~

This trace uses **seconds** and stores external IDs in `chat_id`. Only the
first floor(input_length / 16) entries in `hash_ids` describe complete prompt
pages. The importer preserves relative arrivals and treats each request as an
external submission. For the first 1,000 rows, expect 832,444 prompt tokens,
87,821 output tokens, a 40,161,000,000 ns span, 51,540 complete prompt pages,
3,059 shared identities and 26,980 shared page uses.
