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
The raw-NER disk cache is pruned at producer-driver start/end, never once per batch.
Each worker persists its cache counters under `<handoff>/cache-metrics/<worker>.json`.
Microbatch completion counters are published before HTTP waiters wake, so an
immediate metrics snapshot cannot miss the just-completed request's model batch.

## Inference lanes

`LINKER_NER_LANES` (default 1) is the number of inference threads inside the one GPU
process. `target=local` runs two.

A profile of run 52335458910 on the RX 9060 XT (2026-12-28; `py-spy`, one lane)
explains the ~68% the card reaches. The single thread does everything in turn: about
42% of its time it only waits for the card, 11% it tokenizes, 7% it decodes
transitions on the CPU, and the rest goes to launching kernels, small synchronous reads and
collecting spans. While it does the CPU parts, the card has nothing queued.

Two processes were the first answer and failed (`2978be1`): each kept its own CuPy
pool, together they filled the 16 GB, and Windows paged instead of refusing. Lanes
share the loaded models and one pool. `setup_stack.sh` also bounds that pool
(`CUPY_GPU_MEMORY_LIMIT`, 70% of the card): at the limit CuPy gives its cached blocks
back, collects garbage and allocates again. A call that still does not fit is repeated
with the whole bounded pool to itself, and counted in `memory_retries`.

What keeps the answers exact:

- A lane runs one whole request (100 lines), never a mix. With one lane, how the lines
  of different requests are grouped into 150-line calls depends on timing; with lanes
  it depends on the request alone. The two lines that v45 recomputed differently from
  the cache show that near a tie the model's answer can follow such details.
- Each call keeps its own documents and step model; the lanes share only weights and
  the vocabulary. Tokenizing, which writes to the vocabulary, is done under a lock, by the
  same `make_doc` that `pipe()` calls.
- Options that assume one thread are refused together with lanes: the reference-part
  cache and `LINKER_NER_MICROBATCH_CHARS`.

Checked with the real models on CPU: the pinned code, and one to four lanes, gave
byte-identical answers, on macOS ARM64 and in the production ROCm environment on the
runner's x86 CPU (1,500 lines of the recorded whole books, every eligible line equal
to its recorded golden answer). **Not yet measured on the card:** throughput, memory
under a long run, and ROCm parity with two lanes. This has to be measured with the probe
below before the change that turns lanes on is merged. Record `--expected-output` from
one lane at `--concurrency 1`, so that its calls also hold whole requests.
With lanes, `named_entity_seconds`, `ref_part_seconds` and `model_seconds` add up the
lanes and exceed wall time; compare `texts` per second of wall time.

## Raw NER cache identity

A cache entry is keyed by the exact normalized texts of one transport batch and by
the directory it stands in. The directory is named by the `raw_ner_content` document
of `stack/stage_fingerprints.json`: the models, their runtime, device and packages
(names, versions and the digest of the full freeze), the inference sources and the
numerical settings. It is deliberately not the strict
`ner` stage, which also names the normalizer's source. In v45 an optimization of
`normalization.py` changed that stage, and a full library of valid answers (77,548
batches) was computed again. The texts in the key already carry everything a
normalizer can change: other characters are another key, the same characters are the
same question to the same models. The normalizer still binds the resolution stage,
the engine fingerprint and the live service, exactly as before.

Before the producer starts, `src/stage_identity.py` decides which older directories
it may also read:

- The candidates are the directories that hold an `identity.json`, and the two that
  predate it, whose identities are committed in
  `baseline/raw_ner_cache_lineage.json`. An identity must hash to the name of its
  directory.
- Every value must equal the current one. A difference in `sources` or `settings`
  can be allowed by a reviewed, directed, exact `from`/`to` entry in `equivalences`
  (`null` is "not set"). A difference in models, packages, device, driver or upstream
  commit can never be allowed.
- An entry is read under its own key with all the usual checks (envelope, digest,
  cardinality, offsets against the text) and then written into the current directory.
  A damaged entry is a miss. The `migrated` counters appear in the cache metrics.

So a change of an inference file needs one of two decisions, and a test asks for it:
register why the answers are the same, or remove the old identities and let the
library be computed again.

An answer read from an older directory is written into the current one as its own.
Withdrawing an equivalence that turned out wrong therefore also means deleting the
directories written while it stood; removing the registry entry is not enough.

Measured on 2026-12-28, during the v45 relink: that run had recomputed 17,482 batches
(about 1.74 million lines) whose answers were already cached, and all but 2 lines came
out the same. In both, one citation at the edge of the model's decision was cut
differently, with identical NER inputs. On 555 random books (399,836 lines) the
two old directories answered 99.7% of the lines, and the 930 batches found in both
were identical.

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

## Recorded real-model validation

`scripts/replay_gpu_models.py` additionally runs the original pinned upstream
helper and the candidate helper with the official Hebrew models in a single
process. `docs/performance/issue18_gpu_cpu_parity.json` records the actual result:
60 normalized texts, including 40 captured source cases, repeats, empty strings
and a non-BMP Unicode case; 34,510 characters and a longest text of 5,039 characters.
All five profiles matched every serialized entity/part exactly: original batch
sizes, exact citation deduplication, a cold/warm 1 MiB cache, and independent 32/64
model batch sizes with a 16,000-character model-call bound. The corpus had 167
citation occurrences and 74 unique citation strings; dedup reduced second-model
inputs to 74 and the warm cache inferred none of those parts again.

The same process exercised the actual patched Flask endpoints with real models,
dedup/cache enabled and a 12,000-character microbatch cap: 36 requests over four
windows at concurrency 1/2/4/8 matched the upstream golden output, with zero failed
batches/timeouts. The report also confirms that `LINKER_REQUIRE_GPU=1` rejects the
observed NumPy CPU backend. Model, tokenizer, corpus and helper digests are saved
with the evidence; a reproducible invocation is:

```sh
python scripts/replay_gpu_models.py \
  --gpu-server /path/to/pinned-gpu-server --models-dir /path/to/extracted-models \
  --corpus tests/fixtures/citation_cases_v41.json.gz \
  --corpus tests/fixtures/citation_cases_v41_review2.json.gz \
  --limit 64 --http-probe --output replay.json
```

These runs used macOS ARM64, Python 3.12.13, spaCy 3.8.16 and ne-span 0.7.0 on CPU.
The original models declare training with spaCy 3.4.1; their compatibility warning
was retained. Other validation tasks were active on the host, so recorded durations
are observations, not a controlled speedup benchmark. CPU parity is useful evidence
for routing and cache correctness; the ROCm/CUDA numerical parity, memory and
sustained-soak gates remain required before enabling the tuning switches by default.

`scripts/record_complete_ner.py` records whole pinned snapshot books with the
**original upstream helper** for independent CPU resolver comparisons. It retains
all rows, heading/context fields, skipped-row empty NER, normalized input and raw
results, and binds every model file, normalizer, source-book hash and snapshot hash.
The `complete-books` corpus is accepted by the strict replay harness; a sparse
selection of convenient citation rows is not equivalent to this whole-book test.

The committed `tests/fixtures/issue18_complete_books_v41.json.gz` contains the
following independently recorded whole books from the verified v41 snapshot:

| Source book (Sefaria) | Stored rows | Raw entities | Source-book hash |
|---|---:|---:|---|
| ר"ן על גיטין | 1,495 | 1,050 | `ff1c87a8b4012808` |
| ר"ש משאנץ על משנה טהרות | 396 | 396 | `a6771b916de22057` |
| רי"ף בבא מציעא | 1,023 | 568 | `d5c1e24183bcfd1a` |
| תוספות על יבמות | 1,551 | 2,407 | `4120fbdec71f00bb` |

Corpus SHA-256 is
`4bff763a9bca9a575b8c7258c9921573a4a9ae4da7090d66e70245cecd0cd7de`.
The exact SQLite snapshot SHA-256 is
`7b8a8ff975097595d54963280e10e89cee8f020bf161f5bd93cdbea75a3311f4`;
its downloaded `lines_snapshot.db.zst` SHA-256 is
`6d3cd9271c964b135d38e292238b440080b6ced38e82f9ea6cb827ba99c39002`.
The file retains all 4,465 rows and 4,421 entities; the production normalizer and
original upstream helper recorded the models on CPU in 188.9 seconds (model load
and snapshot hashing excluded). This duration describes corpus preparation,
not production GPU performance. The enclosing CPU replay reports establish final
resolver/link equality separately.

The historical `scripts/tests/real_split_equivalence.py` was refreshed for schema 3,
the character budget, context-aware source tuples and current bulk-link arguments.
It also completed against the real restored Sefaria/Mongo runtime and an isolated
local CPU model service: **24 source words and 6 identical link records** through
live transport and verified raw-NER replay. Its recognizer override is restored in
`finally`, a failed/dropped-row path cannot pass as two empty outputs, and an explicit
`--ner-url` avoids changing persistent runtime settings. No production service was
used by this verification.

See `docs/performance-overlap.md` for the separate, disabled-by-default whole-book
GPU/CPU overlap experiment and its combined resource/identity gates.
