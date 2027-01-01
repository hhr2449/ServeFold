# Separate P reuse from D reuse

Run in a fresh directory with an installed prefix named `sf`. The hand cases use synthetic integer nanoseconds. The examples do not require a GPU.

```sh
P="$PWD/sf/libexec/servefold"
sf/bin/servefold live24 --config "$P/examples/audit24/cache-chain.json" --out chain
sf/bin/servefold inspect24 chain --arm live --id B
python3 -IB "$P/python/audit_cache24.py" --servefold sf/bin/servefold --out matrix \
  --case R03-00 --case R03-01 --case R03-10 --case R03-11 --case R03-off
```

## Which pages actually save work?

R03 gives A and B identical first two pages of a 33-token prompt. The private last token still costs one position. A uses P0 and D0. B arrives at 60 ns and changes placement. The following numbers apply to B alone.

|P,D|P positions computed|D hit pages|Bytes sent|Last token (ns)|
|---|---:|---:|---:|---:|
|0,0|1|2|4|68|
|0,1|1|0|12|76|
|1,0|33|2|4|100|
|1,1|33|0|12|108|

Read the first P grant in grants.csv. The starting cursor is 32 for the first two rows and zero for the others. The D hit count in reservations.csv and bytes in commands.csv depend on the decoder. In R03-off the same P0,D0 placement costs 33 positions and only 4 bytes. P storage is disabled by default. The audit checks the actual work and rebuilds physical source occupancy from lease intervals and matching prefix identities.

## Does passing individual deadlines guarantee the chain deadline?

The cache-chain example gives A and B identical prompts but different decoders. K waits for B. Every logical request passes its own TTFT and E2E limit in every arm. The workflow must also finish within 70 ns.

|Arm|B first|B last|K last|P work|PD bytes|
|---|---:|---:|---:|---:|---:|
|base|49|64|65|35|24|
|live|81|96|97|67|24|
|frozen|81|96|65|67|24|

Keep the baseline. Moving B to P1 discards its P0 reuse. The frozen result allows K to arrive 32 ns before B finishes. See the early flag for K in comparison.csv. Disabling prefill_cache makes all three arms finish at 97. No D cache hit is necessary for this reversal.

## Additional cases

- R01 and R02 check whole-page boundaries, chunking and parent identity. For the 32-token case only one full page is reusable on P, even when D can use both.
- R04 checks pressure. With two pages C is directed back to P0 after eviction and recomputes all 17 tokens. With three pages it computes only one. The historical hint stays the same.
- R05, R06 and R10 check concurrent source readers, cancellation, and the time pages become available. R08 checks that a dispatched prompt cannot stand in for an unpublished page. R09 links saved work to retry success.
- R07 requires the resident routing option. It checks the exact instant an eviction report becomes visible. R11 checks a missing root with a retained suffix. R12 checks an in-flight cancellation on a second hop.

Use `--emit --out inputs` in place of `--servefold ... --out matrix` to export configurations without execution. With no case filter the tool requests every case, including resident routing. Use `--implementation fast` to choose the optimized implementation or `--inspect matrix --out review` to reuse existing outputs with the same case filter. A failed CLI call or a mismatch returns a nonzero status. The report keeps the first mismatch per case.

## Who paid for the page?

Use an installation with `prefill_coalesce` for the B cases. Reuse before admission and sharing within a single batch have separate receipts. For a completed prompt, positions computed plus 16 times the sum of reused pages and batch pages must equal the prompt length.

```sh
python3 -IB "$P/python/audit_cache24.py" --servefold sf/bin/servefold --out shared \
  --case B01 --case B01-off --case B02 --case B05 --case B08-A
```

B01 has two identical 17-token prompts going to different decoders. With sharing, A computes 17 positions and B computes 1, so both first tokens arrive at 18 ns. Turning sharing off gives 34 ns. Both settings send 16 bytes in total. Before publication, four physical pages must be reserved. The shared prefix lets the two outstanding sends hold three pages after publication. With only three pages available at admission, B02 waits until 17 ns and uses an already published page. Read batch_share.csv for producer IDs and prefill_cache.csv for the separate reuse counts.

B03 checks the final whole page. B04 changes the parent key. B05 has two producers for C. B06 and B08 cancel the first producer, the consumer, or both. A paid batch can supply a surviving consumer even when the producer is cancelled. Only a surviving publisher can give the next request a resident page.

The B cases expect the carried-page contract and the prior_pages column from V24-dev.10. In B07-split the producer already paid for 16 positions in an earlier batch. The next batch finishes its prompt and can supply that private page to the consumer. Both finish at 18 ns. In B07-unaligned and B09, one full page was already paid for, and the other is completed during the current batch. The consumer only pays for position 33. A producer cancelled before its final batch cannot donate the incomplete prompt.

## Which device supplied the bytes?

R14-2-17-0 and R14-1-17-0 both drain at 86 ns and pay 32 bytes. The first reads four bytes back from host memory and needs 20 PD bytes. The second lacks host space and needs 24 PD bytes. Both pay eight bytes to write pages out. Check the command kinds in commands.csv and the held pages in resources.csv. The 16-token variants release the P lease before the host read finishes.

R15 moves the first token to D. R16 checks private retry keys. The V cases cover same-tick publication followed by eviction and a 65-page key path. The script runs on full receipts. The B cases use `prefill_coalesce` where indicated.
