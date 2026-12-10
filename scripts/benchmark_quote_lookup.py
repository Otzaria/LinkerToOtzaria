#!/usr/bin/env python3
"""Compare exact quote lookup against a selected baseline engine (no resolver/GPU).

Books JSON: {"books": [{"title": str, "corpus": str}, ...], "provenance": ...}.
Corpora must use the production space-delimited normalization. Timings exclude
input loading, normalization and engine imports. Equality includes book order and
repeated-occurrence markers, not just the number of matches.
"""
from __future__ import annotations

import argparse
import gc
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import platform
import random
import statistics
import sys
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def load_engine(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reset(engine, books):
    engine._tanakh_quote_books = lambda: books
    engine._QUOTE_OCCURRENCE_CORPUS = None
    engine._QUOTE_OCCURRENCE_CACHE.clear()
    if hasattr(engine, '_QUOTE_WORD_BOOKS'):
        engine._QUOTE_WORD_BOOKS = None


def measure(engine, queries):
    wall, cpu = time.perf_counter(), time.process_time()
    result = [engine._tanakh_quote_occurrences(quote) for quote in queries]
    return result, {'wall_seconds': time.perf_counter() - wall,
                    'cpu_seconds': time.process_time() - cpu}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--books-json', type=Path, required=True)
    parser.add_argument('--baseline-engine', type=Path, required=True)
    parser.add_argument('--candidate-engine', type=Path, default=ROOT / 'src/link_books.py')
    parser.add_argument('--fixture', type=Path, action='append', default=[])
    parser.add_argument('--queries', type=int, default=3000)
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.queries < 1 or args.repetitions < 1:
        parser.error('queries and repetitions must be positive')
    value = json.loads(args.books_json.read_bytes())
    books = tuple((book['title'], book['corpus']) for book in value['books'])
    if not books or any(not title or not corpus.strip() for title, corpus in books):
        parser.error('nonempty corpus required for each book')
    engines = {name: load_engine(path, '_quote_bench_' + name) for name, path in (
        ('baseline', args.baseline_engine), ('candidate', args.candidate_engine))}
    candidate = engines['candidate']
    rng = random.Random(18)
    tokens = [corpus.split() for _, corpus in books]
    hits = []
    for _ in range(args.queries):
        words = rng.choice(tokens)
        if len(words) < 4:
            parser.error('sampled book has fewer than four words')
        start = rng.randrange(len(words) - 3)
        hits.append(' ' + ' '.join(words[start:start + 4]) + ' ')
    workloads = {'sampled_tanakh': hits}
    source_queries = set()
    for fixture in args.fixture:
        raw = fixture.read_bytes()
        data = json.loads(gzip.decompress(raw) if fixture.suffix == '.gz' else raw)
        rows = data.get('rows', data.get('cases', []))
        for row in rows:
            words = candidate.hebrew_quote_words(row['content'])
            source_queries.update(' ' + ' '.join(words[i:i + 4]) + ' ' for i in range(len(words) - 3))
    if source_queries:
        workloads['source_windows'] = rng.sample(sorted(source_queries), min(args.queries, len(source_queries)))
    # Same tiny set repeats without thrashing the existing 4,096-entry LRU.
    workloads['cache_hits'] = (hits[:16] * ((args.queries + 15) // 16))[:args.queries]
    report = {'schema_version': 1, 'scope': 'quote lookup only; no inference or full resolver replay',
        'python': sys.version, 'platform': platform.platform(), 'seed': 18,
        'inputs': {'books_sha256': sha256(args.books_json), 'provenance': value.get('provenance'),
            'baseline_engine_sha256': sha256(args.baseline_engine),
            'candidate_engine_sha256': sha256(args.candidate_engine),
            'fixtures': {p.name: sha256(p) for p in args.fixture}},
        'book_count': len(books), 'corpus_words': sum(map(len, tokens)), 'workloads': {}}
    for workload, queries in workloads.items():
        samples = {name: [] for name in engines}
        expected = None
        # Alternate order and include lazy index construction in every cold pass.
        for repetition in range(args.repetitions):
            for name in (('baseline', 'candidate') if repetition % 2 == 0 else ('candidate', 'baseline')):
                engine = engines[name]
                reset(engine, books)
                result, cold = measure(engine, queries)
                if expected is None:
                    expected = result
                if result != expected:
                    raise RuntimeError(f'exact occurrence mismatch: {workload}/{name}/{repetition}')
                # Unique misses with an already built index, then the usual LRU hits.
                engine._QUOTE_OCCURRENCE_CACHE.clear()
                result, warm_index = measure(engine, queries)
                if result != expected:
                    raise RuntimeError('warm-index output changed')
                samples[name].append({'cold': cold, 'warm_index': warm_index})
        scans = {}
        for name, engine in engines.items():
            calls = []

            class Counted(str):
                def find(self, *args):
                    calls.append(1)
                    return super().find(*args)

            reset(engine, tuple((title, Counted(text)) for title, text in books))
            result, _ = measure(engine, queries)
            if result != expected:
                raise RuntimeError('instrumented output changed')
            scans[name] = len(calls)
        report['workloads'][workload] = {'queries': len(queries), 'distinct_queries': len(set(queries)),
            'query_sha256': hashlib.sha256(json.dumps(queries, ensure_ascii=False).encode()).hexdigest(),
            'equal': True, 'result_sha256': hashlib.sha256(json.dumps(expected, ensure_ascii=False).encode()).hexdigest(),
            'substring_find_calls': scans, 'samples': samples,
            'median_cold_wall_seconds': {name: statistics.median(s['cold']['wall_seconds'] for s in values)
                                         for name, values in samples.items()}}
    reset(candidate, books)
    for i in range(candidate._QUOTE_INDEX_MIN_QUERIES):
        candidate._tanakh_quote_occurrences(f' index memory warmup {i} ')
    gc.collect()
    tracemalloc.start()
    candidate._tanakh_quote_occurrences(' benchmark index memory ')
    gc.collect()
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    report['index_memory'] = {'traced_retained_bytes': current, 'traced_peak_bytes': peak,
        'vocabulary_entries': len(candidate._QUOTE_WORD_BOOKS),
        'scope': 'index activation allocations after admission warmup, including one cache entry; excludes already-loaded books, engine and queries; not process RSS/PSS'}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({name: result['median_cold_wall_seconds'] for name, result in report['workloads'].items()}))


if __name__ == '__main__':
    main()
