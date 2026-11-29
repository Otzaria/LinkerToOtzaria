# GPU performance controls and qualification

The GPU service still owns one copy of each spaCy model per configured process.
`ci/gpu_inference.py` is copied to `app/otzaria_inference.py` alongside the existing
ordered batcher. The maintained patch applies to the pinned GPU server's `app.py`
and `named_entity_recognizer.py`; setup must reset both before reapplying it.

## Controls

| Variable | Default | Effect |
|---|---:|---|
| `LINKER_NER_ENTITY_BATCH_SIZE` | 150 | First model's actual spaCy pipe batch size |
| `LINKER_NER_REF_PART_BATCH_SIZE` | 150 | Reference-part model pipe batch size |
| `LINKER_NER_MODEL_MAX_CHARS` | 0 | Optional aggregate character bound for each model call |
| `LINKER_NER_MICROBATCH_CHARS` | 0 | Optional character bound across coalesced HTTP tickets |
| `LINKER_NER_REF_PART_DEDUP` | 0 | Infer exact repeated citation strings once, then restore every occurrence |
| `LINKER_NER_REF_CACHE_BYTES` | 0 | Byte-accounted immutable result LRU; requires dedup=1 |
| `LINKER_REQUIRE_GPU` | 0 | If 1, fail when GPU selection or loaded component backends disagree |
| `LINKER_NER_SERVICE_ID` | empty | Setup-provided exact identity, included in readiness and verified by producer |

Zero character budgets preserve existing batching. Long individual texts are never
truncated or skipped; they travel alone when a character bound is enabled. Enabling
dedup or changing model batch shapes requires real-model golden replay and sustained
hardware qualification, because structural routing tests alone do not prove
floating-point inference invariance. These switches are deliberately off by default.
Keep all model/runtime/normalizer and inference-affecting knobs in the stage identity.

`/otzaria-microbatch-metrics` retains existing counters and adds `inference` substage
timings, occurrence/unique/inferred counts, cache accounting and backend descriptions.
`/otzaria-ready` checks the inference thread, fatal state, active-call deadline and
service identity without issuing a redundant model call. Setup's initial real probe
and the producer's first actual bulk request still exercise inference. A worker reuses
one HTTP Session, creates another after a fork and checks readiness on cache misses
at most once per minute (and again after an error). Exact raw-cache hits need no server.

## Durable producer journal

The partial manifest header is written once. New batches commit immutable, fsynced
descriptors in `partial/<book-id>/batch-commits/`; existing legacy descriptors remain
a validated read-only prefix. The data shard and its directory are durable before a
descriptor is linked into place without overwriting an existing commit. A conflicting
commit fails. On restart, committed descriptors are validated and merged; an interrupted
temporary descriptor is ignored and an uncommitted data shard is recomputed. Missing
or corrupt committed data fails closed. Metadata growth is linear in batch count.

The final book manifest and handoff schemas do not change. Final publication renames
the complete directory, syncs its parent and then marks the book done. Recovery also
recognizes a validated final directory when a crash prevented the done marker. Partial
metadata is retained until that rename, closing the previous unlink/rename loss window.

## Real-model replay and soak

Use a fixed corpus of normalized strings, `{texts:[...]}`, or `{cases:[{normalized,
ner}, ...]}`. `.json.gz` is accepted. The checksum binds the exact input file bytes;
case order, every entity/part and all Unicode character offsets are checked. Do not
substitute raw source text for the training-time normalized model input.

```sh
python3 ci/ner_shared_model_probe.py http://127.0.0.1:5051 \
  --corpus fixed-normalized.json.gz --service-id "$LINKER_NER_SERVICE_ID" \
  --output baseline-raw.json --summary baseline-perf.json

# After an explicit candidate configuration change with the same models/runtime:
python3 ci/ner_shared_model_probe.py http://127.0.0.1:5051 \
  --corpus fixed-normalized.json.gz --expected-output baseline-raw.json \
  --service-id "$LINKER_NER_SERVICE_ID" --concurrency 1,2,4,8 \
  --soak-seconds 5400 --output candidate-raw.json --summary candidate-perf.json
```

Use an isolated service: unexpected external requests invalidate accounting. Pin the
model hashes, runtime, accelerator and source corpus in the enclosing benchmark
manifest; service identities may intentionally differ between implementation variants.
The probe records real latency windows and exact-output checks, not an inferred GPU
utilization. The 90-minute example is a qualification run, not a routine unit test.

Unit tests cover ordered mixed-length concurrent tickets, immutable dedup/cache
expansion, bounded memory, corrupt/missing/conflicting journal records, crashes before
and after batch commit, legacy resume, live-engine identity, fork-aware sessions and
probe ordering. They use deterministic models and make no GPU speedup claim.
