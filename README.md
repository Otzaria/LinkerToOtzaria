# LinkerToOtzaria

Dedicated store and pipeline for **citation links** detected by the Sefaria linker,
kept as stable, delta-friendly, ref-based artifacts that the SeforimLibrary build
turns into clickable in-app links.

Full design: `SeforimLibrary/LINKER_DELTA_PLAN.md` and
`SeforimLibrary/LINKER_IMPLEMENTATION_STAGES.md`.

## Why ref-based (the core idea)

A link has two ends:
- **source** — a span in a book (line + char range of the citation phrase),
- **target** — a Sefaria **ref** (`"Yoma 55a:5"`), or a versioned local-heading
  ref containing the exact source BookKey and a unique heading content hash.

We store the **ref**, not a resolved target line. The build resolves it to a line
every time (via `resolveRefs`). Because Sefaria line ids are keyed on `REF:$heRef`,
a Sefaria content update keeps the same line id → the link survives with **zero**
delta churn. The expensive step (NER) runs only on **source lines** that are new or
changed. An exact release-only line baseline reuses prior artifacts for identical
lines, including lines that moved inside an edited book. A book with "שם" (ibid) is
re-NERed by line only when the edit cannot move its ibid history: every changed line
is free of NER entities, before and after, and the entity lines keep their order.
Otherwise the whole book is linked again.

## Layout

```
artifacts/<source_name>/<canonical_he_title>.jsonl   # one file per source book
baseline/snapshot_hashes.json                        # per-book content hash of the snapshot last linked
line-baseline/                                       # release-only line fingerprints, NER-entity flags, artifact digests
meta.json                                            # lineage of the last run
schema/artifact.schema.json                          # JSON Schema for one record
src/linker_artifact.py                               # THE format contract (shared code)
tests/                                               # contract tests
examples/                                            # a validated sample artifact
```

`artifacts/` and `line-baseline/` are generated release payload state and are not
committed. `baseline/` and `meta.json` are committed only after the immutable
payload is published.

## Record format

One JSON object per line (see `schema/artifact.schema.json`):

```json
{"book_key": {"source_name": "MoreBooks", "canonical_he_title": "חזון איש"},
 "line_index": 28, "line_index_base": 0,
 "start": 37, "end": 48,
 "target_ref": "Psalms 16:8"}
```

- `book_key` — the source book identity, **identical** to the generator's
  `BookKey(sourceName, canonicalHeTitle)`. Derived from the DB as
  `(source.name, COALESCE(book.heRef, book.title))`. Collision-free (verified across
  the full corpus).
- `line_index` — 0-based, equals `line.lineIndex` in the DB.
- `start` / `end` — offsets of the citation span into the **stored** line content
  (`line.content`, HTML included). The build maps raw→visible via `countVisibleChars`.
- `target_ref` — canonical English ref (`Ref.normal()`), or
  `otzaria-heading:v1/<encoded source>/<encoded title>/<heading hash>` for a
  proved citation to a heading in the source book. Local targets require
  `source_hash`, `context_ref` and `relative_direction`; the consumer checks the
  exact BookKey and unique current heading before importing them.
- Ambiguous citations are **dropped** at detection time — artifacts hold only
  unambiguous links.

`src/linker_artifact.py` is the single source of truth for this format and the
`artifacts/<source>/<title>.jsonl` filename scheme. Import it — never re-implement.

The [local-heading contract and rollout](docs/relative-dicta-targets-4901.md)
describe its canonical encoding, consumer-first compatibility and shared fixture.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

CI additionally prepares exact pinned Sefaria sources for differential CPU tests.
To require those tests locally:

```bash
python3 scripts/prepare_cpu_validation.py --destination /tmp/linker-cpu-upstream
SEFARIA_CPU_SOURCE=/tmp/linker-cpu-upstream/optimized \
SEFARIA_CPU_BASELINE=/tmp/linker-cpu-upstream/baseline \
REQUIRE_CPU_UPSTREAM_TESTS=1 python3 -m unittest discover -s tests -v
```

## Performance and recovery

The [issue #18 implementation and qualification map](docs/performance/issue18-implementation.md)
documents each CPU, GPU and pipeline change, its validation evidence and rollout
limits. [Measurement and benchmark instructions](docs/performance/observability-and-benchmarks.md)
describe strict output comparison, fixed-NER replay, resource accounting and
fault/recovery tests. Optional model batching and whole-book overlap experiments
remain separate from the production defaults until the target hardware qualifies.

The [three-pair complete-book replay](docs/performance/issue18_complete_book_benchmark.md)
records exact output parity and the measured CPU improvement on the development
Mac, with its inputs, all six runs and limits on applying that result to production.
