# ServeFold V30 cross-version replay

Use one script of requests and one virtual clock. Run each vLLM source tree in a separate process. Do not change the input to select which version Fast targets. A stored audit receipt can be reused across reference revisions.

## Selecting a scheduler

The original six required config fields stay unchanged. The following settings are optional.

|Setting|Default|Effect|
|---|---|---|
|config.policy|fcfs|Use priority for vLLM's priority queue. Request priority is a signed 32-bit integer. Smaller values take precedence.|
|config.long_prefill_token_threshold|0|Cap prefill grants when multiple requests are eligible. Zero disables the cap. The single-request exemption follows the scheduler at the start of the round.|
|config.prefill_schedule_interval|1|At a772dcc2 this can defer local prefill while decoding. e14cdc39 and the 0.31.0 reference accept the setting but have no such local gate in the single-instance configuration.|

Use the launcher's `--fast-target a772dcc2` (default), `--fast-target e14cdc39`, or `--fast-target 0.31.0`. Python uses `sf29.Runner(fast_target="e14cdc39")`. This selects Fast's scheduler behavior. The native source is selected by SF29_VLLM_SRC and checked independently. A target label on Fast does not load that version of vLLM.

Set SF29_PYTHON as described in [ENVIRONMENT.md](ENVIRONMENT.md) and build Fast from the current source. In a shell with HEAD_SRC and OLD_SRC set to the two pinned source directories, run the following for your own case.

```bash
./servefold run job.json --audit --backend fast --out fast.json
SF29_VLLM_SRC="$HEAD_SRC" ./servefold run job.json --audit --backend native --out head.json
SF29_VLLM_SRC="$HEAD_SRC" ./servefold run job.json --audit --backend depth --out head-depth.json
SF29_VLLM_SRC="$OLD_SRC" ./servefold run job.json --audit --backend native --out old.json
SF29_VLLM_SRC="$OLD_SRC" ./servefold run job.json --audit --backend depth --out old-depth.json
```

When the requested interval exceeds one, also record the version-specific answer.

```bash
./servefold run job.json --audit --backend fast --fast-target e14cdc39 --out old-fast.json
```

## Offline audit

Use `./servefold port manifest.json --out report.json` with the following manifest. Paths resolve relative to the manifest and may end in .json.gz. Omit targeted if you only have the shared Fast receipt. Provide an optional top-level release path to add the isolated CPU wheel reference. Every named receipt must use the same case digest and include the full audit.

```json
{
  "case": "job.json",
  "fast": "fast.json",
  "revisions": {
    "a772dcc2fc59a838d5ec3f3f56b9588aa0929d98": {"native":"head.json","depth":"head-depth.json"},
    "e14cdc393bf9ad6c9862d67b729945a012132954": {"native":"old.json","depth":"old-depth.json"}
  },
  "targeted": {
    "e14cdc393bf9ad6c9862d67b729945a012132954": "old-fast.json"
  }
}
```

Read transfers first. A difference here means the native revisions themselves produced different observations. The revisions section compares each implementation against its own native reference. The fast column always retains the shared prediction. The targeted column records the optional target-specific result separately.

- native_transfer_agreement covers observed reference trajectories on this input.
- per_revision_agreement uses the targeted answer where supplied, checks the local cadence, and includes the requested accelerators. It excludes the separate release cross-check.
- agreement covers every reported observation, including the unadapted shared result. An expected cross-version difference yields exit status 1 even when target-specific agreement holds. A command error yields 2.
- Check covered_steps and fallback before attributing a speedup. A matching result with zero covered steps is possible.
- The v2 audit retains original IDs, actual priority and logical enqueue keys, withdrawal events, empty preemption schedules, grants, and block counts. The local gate records state at job start, after preemptions and at end. Detailed gate state is compared only when both sides run the same active local gate. Audit observations do not include every physical block ID or tensor value.
