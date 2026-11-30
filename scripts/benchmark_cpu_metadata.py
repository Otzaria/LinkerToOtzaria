#!/usr/bin/env python3
"""Small reproducible structural benchmarks, not an end-to-end production claim.

Uses the same extracted pinned upstream ASTs as the differential tests. Run
prepare_cpu_validation.py first and pass its two source directories. No Mongo,
network, corpus, transformer, or production host is touched by this benchmark.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
from pathlib import Path
import platform
import statistics
import sys
import time
import tracemalloc
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_cpu_upstream import passage_matcher, ref_factory


def passage_case(baseline, optimized):
    # Distinct books, overlapping passages and out-of-order segment insertion.
    passages = [SimpleNamespace(ref_list=[f"Book{i:05d} 1:2", f"Book{i:05d} 1:1"], ordinal=i)
                for i in range(12_000)]
    titles = [f"Book{i:05d}" for i in range(0, 12_000, 60)]
    refs = [SimpleNamespace(book=title, regex=lambda title=title: rf"^{title}( 1:.*)")
            for title in titles]
    result, instances = {}, {}
    for name, path in (("baseline", baseline), ("optimized", optimized)):
        start = time.perf_counter()
        instances[name] = passage_matcher(path, passages)
        result[name] = {"initialization_seconds": time.perf_counter() - start}
    expected = [instances["baseline"].get_passages(ref) for ref in refs]
    assert [instances["optimized"].get_passages(ref) for ref in refs] == expected
    for name, matcher in instances.items():
        times = []
        for _ in range(3):
            start = time.perf_counter()
            found = [matcher.get_passages(ref) for ref in refs]
            times.append(time.perf_counter() - start)
            assert found == expected
        result[name]["lookup_seconds_samples"] = times
        result[name]["lookup_seconds_median"] = statistics.median(times)
    return dict(segment_keys=24_000, lookups_per_sample=len(refs), samples=3,
                candidate_keys_per_lookup=2, exact_output_equal=True, **result)


def churn_case(path):
    ref = ref_factory(path, limit=4)
    gc.collect()
    tracemalloc.start()
    ref.clear_cache()
    points = []
    start = time.perf_counter()
    for step in range(1, 20_001):
        ref(f"alias|Book:{step % 8}")
        if step in (10_000, 20_000):
            gc.collect()
            current, peak = tracemalloc.get_traced_memory()
            points.append(dict(calls=step, live_primary_entries=ref.cache_size(),
                               live_reverse_entries=sum(len(values) for values in
                                                        ref._RefCacheType__index_tref_map.values()),
                               traced_current_bytes=current, traced_peak_bytes=peak))
    elapsed = time.perf_counter() - start
    tracemalloc.stop()
    return dict(elapsed_seconds=elapsed, samples=points)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--optimized", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = {
        "scope": "dependency-isolated pinned AST microbenchmarks; no production speedup extrapolation",
        "python": platform.python_version(), "platform": platform.platform(),
        "candidate_patch_sha256": hashlib.sha256((ROOT / "ci/sefaria_resolver.patch").read_bytes()).hexdigest(),
        "passage_index": passage_case(args.baseline, args.optimized),
        "ref_reverse_index": {name: churn_case(path) for name, path in
                              (("baseline", args.baseline), ("optimized", args.optimized))},
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
