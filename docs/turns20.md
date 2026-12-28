# Replay a conversation with known continuations

The [synthetic fixture](../examples/online20/turns.json) has three roots, four follow-ups and a branch. It includes known token IDs. No model is run. The importer creates a 16-token shared KVT and a dependency graph. The simulator releases each child after its parent actually finishes and its thinking time elapses. Use this when you know the messages and their relationship. Use [external arrivals](ingest20.md) when you only know request times or shared prefix labels.

After [installation](platform20.md) and copying examples, run the following commands.

~~~sh
SF=./sf/bin/servefold
"$SF" turns examples/online20/turns.json --out messages
"$SF" online --config messages/config.json --events --out conversation
"$SF" online --config messages/config.json --events --override '{"id":4,"instance":0}' --out same
"$SF" compare conversation same --ttft-ms 15 --out conversation-pair
"$SF" explore conversation-pair
~~~

The SDK entry is `servefold.turns(source, out, prompt_only=False)`. Input JSON contains an inline [pool](cluster.md) and an ordered array called turns. The ID of a turn is its zero-based array index. Supply one tokenizer and cache domain per namespace.

|Field|Meaning|
|---|---|
|append|Nonempty list of new user or template token IDs after the inherited history. For a root this is its entire prompt.|
|reply|Nonempty known continuation in token IDs. Both lists contain unsigned 32-bit integers.|
|parent|Optional earlier row. A child inherits the entire parent prompt and reply. Multiple children can branch from a parent.|
|namespace|Nonnegative integer for roots, default 0. Children always use the parent's namespace. Use separate values to forbid sharing.|
|release_ns|Nonnegative int64 absolute lower bound, default 0. Keep rows nondecreasing. KVT retains the supplied origin.|
|lag_ns|Optional nonnegative int64 thinking time after a parent finishes. The later of release_ns and finish plus lag sets the actual send.|

The total history, new prompt and reply must fit within 262,144 tokens per row. This importer materializes the supplied forest and paths in memory. For large request streams use the external arrivals interface. The shared graph mode needs at least one repeated complete page with a common ancestry. Initial settings are a position clock, grant admission, immediate feedback and the default least-unfinished router. Edit the generated config to select KV routing, change the pool or add a trusted policy. Keep sibling files together. The raw token lists stay in the input. Keep derived artifacts private when the original inputs or shared identities are sensitive.

## Where a generated page ends

For a prompt of length p and a reply of length d the child receives all p+d tokens in its history. The parent computes only through p+d−1. The importer labels every processed complete page up to that position. The native packer preserves the entire ancestry and removes unshared suffixes. An initial lookup is limited by the new prompt and the need to compute at least one position.

For a 17-token prompt and a 15-token reply, the next turn inherits 32 tokens but just one full page of KV. Increase the reply to 16 tokens and the parent has computed two complete pages. The sample uses 17 additional tokens for the next turn. Inspect ids.csv for lengths, decisions.csv for what was visible at dispatch, and requests.csv for actual cumulative hits.

Run the importer with `--prompt-only` in another directory to suppress labels for pages finished during generation. This tests the information lost when only prompt-page identity is retained. It changes the KVT digest, so compare the per-ID records against the same source and graph metadata. The ordinary compare command requires identical normalized traces. The two sibling requests can see the same prefix at dispatch and get different hits on admission when a grant to the first sibling completes an additional shared page.

In the prompt-only fixture set pool.chunk to 15, then to 16, and run each configuration in a fresh directory. Both siblings see one page at dispatch. A grant of 15 to request 4 reaches position 31, so request 5 hits 16 tokens. With a grant of 16 the first sibling fills position 32 and request 5 hits 32 tokens. The two assignments in the same round have a defined admission order. Completion order can reverse. Check IDs instead of comparing CSV line numbers.
