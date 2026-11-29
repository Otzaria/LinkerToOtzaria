# Issue #18: repeated complete-book CPU benchmark

On this four-book development fixture, the candidate reduced median elapsed time
from **242.131 to 69.208 seconds** across three paired repetitions, with exactly
the same **2,316 ordered canonical link records** in every run. Median measured
user-plus-system CPU time fell from **149.444 to 46.423 seconds**. The median
maximum reported RSS was essentially unchanged: **874.484 to 879.281 MiB**.

This is a measured improvement for a fixed-NER CPU replay on one Mac development
host. It does not establish a production GPU speedup, full-corpus completion time,
Linux fork-pool memory budget, or interruption/recovery qualification.

The [machine-readable report](issue18_complete_book_benchmark.json) is the
finalized, successful runner output from 2026-11-29. Its only byte substitution
replaces the absolute Mac validation-directory prefix with `${VALIDATION_ROOT}`;
measurements, hashes, statuses, commands and gate results are preserved.

## All six runs

Each repetition resolves all four complete books. The runner alternated execution
order: baseline/candidate, candidate/baseline, baseline/candidate. Runs were
sequential, with one spawned resolver worker and native math threads set to one.

| Execution order | Pair | Engine | Wall seconds | User CPU seconds | System CPU seconds | Total CPU seconds | Maximum reported RSS, MiB |
|---:|---:|---|---:|---:|---:|---:|---:|
| 1 | 1 | Baseline | 242.131 | 135.255 | 14.190 | 149.444 | 874.484 |
| 2 | 1 | Candidate | 69.208 | 38.668 | 7.074 | 45.742 | 891.531 |
| 3 | 2 | Candidate | 64.770 | 39.792 | 6.631 | 46.423 | 860.766 |
| 4 | 2 | Baseline | 215.846 | 127.387 | 12.416 | 139.803 | 884.047 |
| 5 | 3 | Baseline | 272.188 | 134.043 | 17.357 | 151.400 | 823.172 |
| 6 | 3 | Candidate | 80.099 | 46.096 | 7.711 | 53.807 | 879.281 |

| Metric: median of three runs per engine | Baseline | Candidate | Candidate change |
|---|---:|---:|---:|
| Elapsed time, seconds | 242.131 | 69.208 | −71.42% |
| User + system CPU, seconds | 149.444 | 46.423 | −68.94% |
| Maximum reported RSS, MiB | 874.484 | 879.281 | +0.55% |

The ratio of median wall times is `69.20798341697082 / 242.13099450001027 =
0.2858286836011318`, equivalent to about **3.50×** faster on this fixture. This is
a ratio of the two medians, not the median of per-pair ratios. Each run's total
CPU is computed as its user CPU plus its system CPU **before** taking the median.
MiB means 1,048,576 bytes. Values in the tables are rounded; the JSON retains the
original precision. No memory reduction is claimed.

## What was measured

- Host reported by the runner: macOS 27.2.1, ARM64, 10 logical CPUs; Python
  3.12.13. The selected `development` resource profile explicitly has
  `production_qualified: false`.
- Every timed command starts a fresh Python replay coordinator and one fresh
  `spawn` worker. The baseline uses `library.get_linker("he")`; the candidate uses
  its production `build_citation_linker` constructor. Both then use their own
  production NER-bundle reader and `process_book` path.
- `PYTHONHASHSEED=26`; `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS`
  and `NUMEXPR_NUM_THREADS` are all `1`.
- `process-cold` describes the Python processes. The same pre-existing MongoDB
  service and OS caches remain warm across runs; neither was cleared. Other
  development and validation activity on the host was not globally excluded.
  The observed wall-time variation is retained in the six-run table.
- The corpus contains fixed raw NER recorded from the official real models on the
  NumPy CPU backend, using the 100-line / 120,000-character transport policy.
  Each timed replay rejects any attempt to call a live NER endpoint. Model
  inference and recording time are excluded from this comparison.
- Wall time covers the entire replay command: independent source/snapshot
  verification, Python/Django/library initialization, handoff materialization,
  resolution and mapping, target validation, and artifact writing.
- CPU comes from `wait4`: the command and descendants whose usage it reaped.
  **The pre-existing MongoDB service's CPU is excluded.** It is not a measurement
  of total host CPU cost.
- RSS comes from `wait4`'s maximum reported RSS. It is **not simultaneous aggregate
  process-tree memory, private memory, or PSS**, and does not include external
  MongoDB. The 4,000,000,000-byte report threshold is a fixture acceptance check,
  not a production memory-cap qualification.

The replay exercises complete-book context and the selected CPU implementation.
It does not time the production incremental planner, raw-NER cache, workflow
setup/publishing, pool scheduler, cooperative recycling, or fault recovery. The
earlier exploratory runs are excluded from this repeated comparison.

## Corpus coverage and exact equality

All books are from `Sefaria`. The fixture retains headings, skipped rows, original
line indices, text and context in source order. The 4,465 complete source rows
contain 3,878 transport-eligible rows; the report's `corpus_lines_per_second`
uses all source rows as its numerator.

| Book | Complete source rows | Transport-eligible rows | Link records in every run |
|---|---:|---:|---:|
| ר"ן על גיטין | 1,495 | 1,394 | 466 |
| ר"ש משאנץ על משנה טהרות | 396 | 299 | 215 |
| רי"ף בבא מציעא | 1,023 | 877 | 376 |
| תוספות על יבמות | 1,551 | 1,308 | 1,259 |
| **Total** | **4,465** | **3,878** | **2,316** |

The replay independently checks every complete book against the pinned read-only
SQLite snapshot, checks normalized input, source hashes, UTF-16 anchor bounds and
duplicate anchors, and verifies that each resolved target is canonical and has
text in the restored resolver dump. The strict artifact comparator checks all
semantic record fields in exact order and exact file coverage. It does not sort
records or deduplicate them to obtain equality.

All three baseline/candidate comparisons have `equal: true`, no differences and
no errors. All baseline repetitions have the same canonical output digest, and
every candidate has that digest too:

```text
01b6d9a37faf68586fb0352695a0e976b4e66e34e11e320ba5c5da5830c32198
```

This is the comparator's digest of ordered canonical records and file coverage.
It does not claim equality of an entire release archive or JSON whitespace.

The finalized gates report successful commands, exact canonical equality,
baseline determinism, unchanged pinned input files, the configured RSS threshold,
and the wall-regression threshold as passed. `fault_recovery`, `soak`, and
`full_production_relink` remain explicitly **`not_run`**.

## Pinned implementation and inputs

| Input | Exact identity |
|---|---|
| Baseline Linker revision | `d32a1adba00867e5233f1666bb742e20a9a5fed9` |
| Archived candidate Linker revision | `f2056bb8c660482a7d8de044399df5f0665c4bdc` |
| Sefaria upstream revision | `59291d9f8754de0062711bc1cd49214b0e618fc5` |
| Baseline maintained patch SHA-256 | `9417fd1aba7bf2480d539239472f3821b44ae4dcfdb5a531c6ffc526a4c08aaf` |
| Candidate maintained patch SHA-256 | `5eeed603b3102c66b861e8a7e6bf18b1dbfebf39fbec9b21bae0fbf2a9317006` |
| Recorded complete-book corpus SHA-256 | `4bff763a9bca9a575b8c7258c9921573a4a9ae4da7090d66e70245cecd0cd7de` |
| SQLite snapshot SHA-256 | `7b8a8ff975097595d54963280e10e89cee8f020bf161f5bd93cdbea75a3311f4` |
| Resolver dump archive SHA-256 | `5b2e63e17d4284754184f938cdbd7f10798e11e20cb46c286c3fe2e821a7081d` |
| Original benchmark manifest SHA-256 | `0bab86e116969a2da6ae4221a5b781d04ef58624cda5f076812cd9304eb0e72c` |

The candidate was archived before the timed runs so continuing integration could
not change its bytes. Its `src/link_books.py`, `src/ner_handoff.py`,
`src/linker_artifact.py`, and `ci/sefaria_resolver.patch` were verified byte-for-byte
against the integrated implementation when this report was prepared. Later
orchestration and identity/reporting changes do not become measured CPU changes
merely because they share the final PR.

The JSON also preserves model, tokenizer and normalizer identities, exact executed
arguments, the resource-profile digest and per-book canonical output digests.
The original report SHA-256 is
`940a668dfc73a09a66a4b994c25f33c0e45215df3ff27c1e7a83befb3ab55691`;
after the documented path-prefix substitution the committed JSON SHA-256 is
`97e6e427abb9646f610852e14b49d370b64051c43a13cff8ea333c886f02289d`.

## Reproduction

Use the pinned validation inputs and the committed
[executable manifest template](issue18_complete_book_benchmark.manifest.json).
The large snapshot, dump and recorded corpus are external inputs, not embedded
in this report. Under `${VALIDATION_ROOT}/paired-benchmark`, retain `baseline/`
and `candidate/` source archives at the revisions above,
`inputs/complete-books-v41.json.gz`, and `inputs/lines_snapshot.db`. The manifest
pins the executed code, inputs, harness and runtime-lock bytes and checks them
again after execution.

The template preserves the original manifest bytes except for the same absolute
validation-prefix substitution used in the report. Its SHA-256 is
`d763a170993b05910988fd59443ea343c72542134ef2cee38215d05e745f308f`.
From the repository root, expand that marker into a **new** local manifest:

```bash
export VALIDATION_ROOT="/absolute/path/to/validation"
python3 - <<'PY'
import hashlib
import json
import os
from pathlib import Path

root = Path(os.environ["VALIDATION_ROOT"]).resolve(strict=True)
template = Path("docs/performance/issue18_complete_book_benchmark.manifest.json")
# JSON-escape the replacement so quoted or non-ASCII directory names stay valid.
prefix = json.dumps(str(root), ensure_ascii=False)[1:-1].encode("utf-8")
content = template.read_bytes().replace(b"${VALIDATION_ROOT}", prefix)
json.loads(content)
destination = root / "paired-benchmark/manifest.reproduction.json"
with destination.open("xb") as stream:  # Refuse to overwrite an existing file.
    stream.write(content)
print(destination)
print("manifest SHA-256:", hashlib.sha256(content).hexdigest())
PY
```

Changing the validation root changes the expanded manifest's digest; record that
new digest with the new run. The original manifest/report hashes above continue
to identify the original evidence. The expansion command refuses an existing
destination, and does not modify the committed template or original manifest.

Use Python 3.12.13 with the pinned resolver dependencies, and two separate Sefaria
checkouts at the upstream revision above: `${VALIDATION_ROOT}/Sefaria-runtime`
with the baseline patch and `${VALIDATION_ROOT}/Sefaria-candidate` with the
candidate patch. Both point at the same private MongoDB restored from the pinned
dump. The archived manifest sets the environment listed above, one worker, three
repetitions, a 1,200-second per-command timeout, a maximum wall ratio of `1.1`, and
the 4,000,000,000-byte maximum-reported-RSS threshold.

From that prepared workspace, choose a new output directory and run:

```bash
BENCH_ROOT="${VALIDATION_ROOT}/paired-benchmark"
"${VALIDATION_ROOT}/runtime-venv/bin/python" \
  "${BENCH_ROOT}/candidate/scripts/benchmark_relink.py" \
  --manifest "${BENCH_ROOT}/manifest.reproduction.json" \
  --resource-profiles "${BENCH_ROOT}/candidate/ci/relink_profiles.json" \
  --output-dir "${BENCH_ROOT}/results-reproduction" \
  --execute
```

The report retains the fully expanded replay command for every run. The runner
refuses stale output directories; do not overwrite the original evidence. General
manifest and comparator instructions are in
[observability and benchmarks](observability-and-benchmarks.md), and the broader
implementation and rollout limits are in
[issue #18 implementation](issue18-implementation.md).
