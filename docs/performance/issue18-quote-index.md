# Issue #18 C5 follow-up: exact quote candidate index

PR #19 already added a 4,096-entry LRU for exact Tanakh quote occurrences.
On current main (`5c63fc4`), each new phrase still searches all 39 normalized
books. `abbreviated_biblical_ibid_ref` also repeats that complete scan outside
the cache. This follow-up addresses those remaining C5 scans only.

The new lazy index maps each exact word to a bit mask of books containing it.
A phrase can occur only in books containing all of its words. The intersection
is a candidate superset: the existing `str.find` predicate still decides phrase
order, spaces and multiplicity, including overlapping occurrences. Book order
and the two occurrence markers for a repeated phrase are unchanged. Partial-word
or irregularly spaced queries retain the complete scan. Corpus replacement
invalidates both the index and the LRU; an unavailable complete corpus still
cannot establish uniqueness. No final resolution or ibid state is cached.

The index is built only after 32 distinct cacheable queries. A small hot working
set keeps using the existing LRU without index construction. Index memory is
bounded by the immutable corpus vocabulary, not query count. Abbreviated ibid
recovery now uses this same exact occurrence helper; its candidate, printed
address, verse-text and work-attribution checks remain unchanged.

## Paired lookup measurements

[Raw samples, CPU timings, input/engine hashes and result digests](issue18_quote_index_benchmark.json).
Three alternating baseline/candidate pairs per workload; Python 3.12.13 on
macOS ARM64, one process. Inputs, imports and normalization are outside timing.
Each cold pass clears the query LRU and discards the index, so its construction
is **included**. Warm-index samples are reported separately in JSON; they are
not substituted for cold results. Timing is variable on this shared development
machine. No GPU, Mongo, complete resolver or production relink is timed.

| Workload, 3,000 queries each | Baseline median cold wall | Candidate median cold wall | `str.find` calls, baseline → candidate |
| --- | ---: | ---: | ---: |
| Four-word windows sampled from all 39 Tanakh books | 2.824 s | 0.621 s | 117,909 → 15,429 |
| Four-word source windows sampled from recorded fixtures | 2.775 s | 0.085 s | 117,001 → 1,659 |
| Sixteen repeated quotes within the existing LRU | 0.0146 s | 0.0147 s | 643 → 643 |

Every compared result is exactly equal, including ordering and repeated markers,
in cold, warm-index and independently instrumented passes. The first two rows
are about 4.5× and 32.6× faster **for lookup only**; they do not establish an
end-to-end relink speedup. The cache-hit row shows why tiny working sets do not
build the index. No production batching, workers or resource caps change.

The corpus has 23,206 verse rows, 310,803 normalized words and 39,973 distinct
words from the local library's 39 base Tanakh books. Source windows come from
`issue18_complete_books_v41`, `citation_cases_v41` and
`citation_cases_v41_review2`; these are source-text lookup workloads, not a new
full-book NER/resolver parity run. Every workload and output has a SHA-256 digest.
The sample may differ from the production Mongo dump's text; equality is always
checked against the baseline on the **same exact corpus bytes**.

Index activation retains 4,709,604 traced bytes (4.49 MiB), with a 5,822,901-byte
peak (5.55 MiB), excluding previously loaded corpus/query strings. This is
`tracemalloc` allocation accounting, not RSS/private/PSS. It is per process;
twelve independent indexes would retain about 54 MiB in total. Actual fork/COW
sharing and the end-to-end target-host benefit remain unmeasured.

## Reproduce

Use a JSON export with `books: [{title, corpus}, ...]` and the exact already
normalized, space-delimited book strings from the chosen dump. Keep it alongside
the report: its digest is an input identity. The benchmark accepts any such
immutable corpus and compares the real selected baseline/candidate functions.

For the measurements above, the local read-only `seforim.db` was exported with
Python 3.14's zstd decoder (the benchmark itself uses Python 3.12):

```python
import json, re, sqlite3, sys
from compression import zstd
from pathlib import Path
sys.path.insert(0, 'src')
import link_books as lb
c = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
d = zstd.ZstdDict(c.execute('select dict from zstd_dict limit 1').fetchone()[0])
books = []
# IDs 1..39 are the verified base-Tanakh books in THIS library snapshot.
for bid, title, content_hash in c.execute('select id,title,contentHash from book where id between 1 and 39 order by id'):
    words, count = [], 0
    for href, raw in c.execute('select l.heRef,c.content from line l join line_content c using(id) where l.bookId=? order by l.lineIndex', (bid,)):
        if href is None or len(href.split(', ')) != 3:
            continue
        text = zstd.decompress(raw, zstd_dict=d).decode() if isinstance(raw, bytes) else raw
        words.extend(lb.hebrew_quote_words(re.sub(r'^\([^)]+\)\s*', '', text)))
        count += 1
    books.append(dict(title=title, corpus=' ' + ' '.join(words) + ' ',
                      source_book_id=bid, source_content_hash=content_hash, verses=count))
provenance = dict(kind='read-only local SeforimLibrary seforim.db; 39 base Tanakh books, verse rows in line order, opening verse markers removed, production hebrew_quote_words normalization')
Path(sys.argv[2]).write_bytes(json.dumps(dict(schema_version=1, provenance=provenance, books=books), ensure_ascii=False).encode())
```

Save that snippet as `export_books.py`, then run:

```bash
python3.14 export_books.py /path/to/seforim.db /tmp/quote-books.json
git show 5c63fc4:src/link_books.py > /tmp/quote-baseline.py
python3.12 scripts/benchmark_quote_lookup.py \
  --books-json /tmp/quote-books.json \
  --baseline-engine /tmp/quote-baseline.py \
  --fixture tests/fixtures/issue18_complete_books_v41.json.gz \
  --fixture tests/fixtures/citation_cases_v41.json.gz \
  --fixture tests/fixtures/citation_cases_v41_review2.json.gz \
  --output /tmp/quote-benchmark.json
```

Regression tests compare the original scan with 1,009 deterministic queries over
70 books, including partial words, whitespace, Unicode, absent words, repeated
and overlapping matches. They also verify candidate false positives remain
subject to the exact predicate, query churn cannot grow the vocabulary index,
corpus reorder/replacement invalidates it, tiny hot sets never build it, and
abbreviated ibid recovery reaches the shared helper.

The engine fingerprint changes. This patch is an exact lookup optimization,
but the cumulative transition from the published baseline still contains the
semantic citation fixes through PR #25 and `5c63fc4`. Its registry entry retains
the required **full relink**; it does not adopt old link artifacts as neutral.
Raw-NER identity remains separate. Reverting the engine change restores the
previous scan. Full relink/delta/resource qualification remains required before
closing #18; this follow-up does not close it.

## Local validation

Python 3.12.13: `unittest discover -s tests -v` completed 1,102 tests in
30.833 seconds, with 15 environment skips. The pinned Sefaria upstream AST
cases were required (`REQUIRE_CPU_UPSTREAM_TESTS=1`) and passed. The fingerprint
lineage guard ran against committed engine blobs and passed.

Ten tests in `test_citation_audit_snapshot` and `test_linker_artifact` were then
run with `zstandard` and `jsonschema` installed in an isolated uv environment;
all passed with no skips, including the two dependency skips above. The other
13 skips require Linux facilities absent on this Mac. The export snippet above
was executed and reproduced the benchmark's input JSON byte for byte. This
validation does not replace full resolver replay and resource qualification on
the production target.
