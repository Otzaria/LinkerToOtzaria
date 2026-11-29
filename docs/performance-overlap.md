# Optional whole-book overlap qualification

Production continues to finish raw NER before starting CPU resolution. The
experimental command below makes the proposed overlap measurable without adding
a dynamic queue to the production resolver or publishing partial baselines.

`scripts/benchmark_pipeline_overlap.py` runs the actual producer and resolver
CLIs. It partitions a fixed, sorted **full-book** NER plan into deterministic
groups. Contextful books remain intact and preserve every stored row and transport
boundary. Partial incremental plans, removals and context probes are rejected:
their reused artifacts require the incremental driver's final merge semantics.

The default `--mode sequential` completes all producer groups, then all CPU groups.
With `--mode overlap`, one producer group can run beside one CPU group. The CPU
group may use the existing warm fork pool on Linux. Only one such pool is active;
each new group reloads Sefaria. Its startup and copy/verification costs are in the
reported wall time. A group of one book is useful for failure tests, but many small
groups can erase the theoretical overlap benefit.

## Integrity and failure boundaries

Every group uses the original request, engine and snapshot identities. Its final
handoff is copied to a separate root after successful production. The copy's
manifests, source hashes, file digests, exact eligible batch coverage, normalized
text digests, entity labels/ranges and nested part ranges are checked before queue
admission. Files are read-only and contain no links to producer files. A later
producer mutation cannot alter a queued or active consumer's bytes. CPU `NerBundle`
validation still runs independently.

The ready queue has both a group-count cap and an actual-file-byte cap. A completed
group larger than the byte cap fails before admission. **The producer's working
directory and the active consumer are separate reservations**, not counted in the
ready queue. At most one group is being produced, one is being consumed, and the
configured number are ready. Raw producer files are removed after the frozen copy
is verified; frozen files are removed only after the CPU completion barrier. The
sequential control retains all frozen groups until its GPU phase is complete.

The coordinator requires the inherited file descriptor of the real exclusive
host lease and passes it to every owned process. It owns every producer worker
directly, so a killed intermediate producer driver cannot leave untracked worker
sessions. A producer/consumer failure cancels the other stage, writes a failed
report, and cannot complete the final barrier. Cleanup checks the entire owned
process group after the leader exits and escalates to SIGKILL after a bounded
grace period. On Linux it observes the leader with `waitid(WNOWAIT)` and reaps it
only after verified group cleanup, retaining kernel ownership of the numeric
PID/PGID throughout. The shared production cleanup helper authenticates inherited
session tokens and refuses unverified/reused groups. Full orphan-cleanup
qualification requires Linux with `/proc`; other platforms fail closed when a
reaped leader leaves an unverifiable group.
Cache maintenance runs only after lease verification, and its failures are
recorded without hiding the original child failure or suppressing the report.
The experiment is run in a fresh
output directory; reusing a partially completed directory is rejected. Production
checkpoint recovery remains the responsibility of the normal workflow.

The combined budget document explicitly reserves the model process, Mongo,
producer workers, resolver workers/master, and host headroom. CPU slots include
model CPU support work. The command rejects arithmetic overcommit, preserves the
existing resolver memory governor, limits heavy-book concurrency to one, and sets
the supplied resolver address-space ceiling. These are conservative reservations
and a virtual-address ceiling, **not measurements of resident memory**. Run host
telemetry alongside the experiment to qualify actual peak RAM, swap and GPU memory.

## Run the controlled comparison

Prepare a small complete-book NER plan with the normal plan builder, a verified
snapshot, a pinned runtime/model/dump benchmark manifest, and a budget file with
these integer keys (bytes, except the two slot counts):

```json
{
  "cpu_slots": 8,
  "model_cpu_slots": 2,
  "memory_bytes": 34359738368,
  "host_reserve_bytes": 4294967296,
  "model_bytes": 8589934592,
  "mongo_bytes": 2147483648,
  "producer_worker_bytes": 1073741824,
  "resolver_worker_bytes": 6442450944,
  "resolver_master_bytes": 2147483648
}
```

These numbers illustrate the format; choose reservations from the target host's
actual telemetry. The model service must already be ready under the same lease.
Use an isolated service/cache and identical cache state for both timed variants.

The runtime-manifest content is an **external attestation**: this harness binds
its bytes, but does not independently reconstruct the loaded service's model,
runtime, or Mongo identities from that manifest. The invoking qualification
workflow must verify them before execution. Reports state this limitation as
`runtime_identity_verification: external-attestation`; they are not an automatic
production qualification certificate. The plan, snapshot and manifest hashes are
checked again before the final completion barrier.

Reports also label cache-state preparation as `cache_protocol: external-attestation`
and record whether the raw-NER cache was enabled. Cache-state equality remains the
invoker's responsibility. Baseline comparison requires the same producer/CPU worker
counts, Bavli convention, grouping, reservations, identities and raw-cache setting.

```bash
exec 9>>"$HOST_LEASE_PATH"
flock -n 9
python scripts/benchmark_pipeline_overlap.py \
  --snapshot "$SNAPSHOT" --plan "$PLAN" \
  --runtime-manifest "$RUNTIME_MANIFEST" --budget-json "$BUDGET" \
  --lease-path "$HOST_LEASE_PATH" --lease-fd 9 \
  --producer-workers 2 --cpu-workers 1 --group-books 16 \
  --output experiment-sequential

python scripts/benchmark_pipeline_overlap.py \
  --snapshot "$SNAPSHOT" --plan "$PLAN" \
  --runtime-manifest "$RUNTIME_MANIFEST" --budget-json "$BUDGET" \
  --lease-path "$HOST_LEASE_PATH" --lease-fd 9 \
  --producer-workers 2 --cpu-workers 1 --group-books 16 \
  --mode overlap --max-ready-groups 1 --max-ready-bytes 536870912 \
  --baseline-output experiment-sequential --output experiment-overlap
```

Reports include per-group producer, freeze and resolver times, total elapsed time,
queue high-water counts/bytes, backpressure time, runtime/plan identities and
artifact digests. The comparison verifies that sequential artifacts still match
their recorded digests and that all candidate artifacts match exactly, including
absence for books with no links. Unexpected files anywhere in either result
inventory cause failure. `elapsed_seconds` measures the scheduled pipeline;
`experiment_elapsed_seconds` also includes preparation and final validation.
No release, baseline update or push is performed.

## Qualification status

Deterministic tests cover queue backpressure, cancellation, real killed leaders
and TERM-ignoring orphan children, exclusive-lease retention/release,
producer/consumer failure, combined-budget rejection, ordered
sequential/overlap parity, immutable copying, corruption, digest-consistent
missing batch coverage, unexpected artifacts, mutated pinned inputs, and cache
cleanup failure without losing the report. They exercise actual
handoff production/validation with a tiny SQLite snapshot and injected NER results.

They do not establish a production speedup or safe combined RAM/VRAM limits. A
target-host replay with the real model, resolver and dump, exact final artifacts,
resource telemetry, repeated timings, and interruption/retry rehearsal must pass
before any workflow enables overlap. The harness intentionally leaves that rollout
decision separate from implementation of the experiment.
