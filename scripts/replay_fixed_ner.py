#!/usr/bin/env python3
"""Run the real pinned resolver with a recorded NER corpus, one engine per process.

Run inside the selected patched Sefaria checkout/venv. No GPU endpoint is used:
each whole book is materialized as a strict NerBundle and resolved through the
selected checkout's production handoff reader. Complete-book claims additionally
require exact comparison with a pinned read-only lines_snapshot SQLite database.
"""
from __future__ import annotations

import argparse
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor
import gzip
import hashlib
import importlib.util
import json
import multiprocessing
import os
from pathlib import Path
import re
import resource
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ci.perf_contract import canonical_json, require_keys, sha256_file, strict_json, write_json_atomic

_STATE = {}
ROW_FIELDS = {"source", "title", "index", "content", "context", "normalized", "ner"}
FIXTURE_FIELDS = {"id", "book_id", "kinds", "expected", "forbidden_targets", "forbidden_links",
                  "captured", "case_id", "expected_link_count", "full_replay_expected", "ner_scope_note",
                  "note", "position_headings", "synthetic"}


def source_book_hash(rows):
    digest = hashlib.sha1()
    for row in rows:
        for item in (str(row["index"]), row["content"] or "", row["context"] or ""):
            digest.update(item.encode("utf-8"))
            digest.update(b"\0")
    return digest.hexdigest()[:16]


def load_replay_corpus(path, *, allow_sparse=False, snapshot_db=None):
    path = Path(path)
    raw = path.read_bytes()
    corpus_digest = hashlib.sha256(raw).hexdigest()
    value = strict_json(gzip.decompress(raw) if path.suffix == ".gz" else raw)
    complete = isinstance(value, dict) and value.get("coverage") == "complete-books"
    if complete:
        require_keys(value, {"schema_version", "coverage", "provenance", "books", "rows"}, where="complete corpus")
        if type(value["schema_version"]) is not int or value["schema_version"] != 1:
            raise ValueError("unsupported complete corpus schema")
        rows = value["rows"]
    else:
        if not allow_sparse:
            raise ValueError("sparse corpus requires --allow-sparse-regression; it cannot certify full-book/ibid parity")
        rows = value.get("cases", value.get("rows")) if isinstance(value, dict) else value
    if type(rows) is not list or not rows:
        raise ValueError("recorded NER corpus must have non-empty ordered source rows")
    books = OrderedDict()
    for number, row in enumerate(rows):
        require_keys(row, ROW_FIELDS, FIXTURE_FIELDS, where=f"corpus row {number}")
        if any(type(row[name]) is not str or not row[name] for name in ("source", "title")):
            raise ValueError(f"row {number}: invalid book identity")
        if type(row["index"]) is not int or row["index"] < 0 or type(row["content"]) is not str or type(row["normalized"]) is not str:
            raise ValueError(f"row {number}: invalid source index/text")
        if row["context"] is not None and type(row["context"]) is not str:
            raise ValueError(f"row {number}: invalid source context")
        if type(row["ner"]) is not dict:
            raise ValueError(f"row {number}: raw NER object required")
        key = (row["source"], row["title"])
        group = books.setdefault(key, [])
        if group and row["index"] <= group[-1]["index"]:
            raise ValueError(f"book {key}: source indices must be unique and ordered")
        group.append(row)
    snapshot_digest = None
    if complete:
        if type(value["books"]) is not list or type(value["provenance"]) is not dict:
            raise ValueError("complete corpus requires book coverage and provenance")
        descriptors = {}
        for item in value["books"]:
            require_keys(item, {"source_name", "canonical_he_title", "line_count", "source_book_hash"}, where="corpus book")
            key = item["source_name"], item["canonical_he_title"]
            if key in descriptors or key not in books:
                raise ValueError("duplicate/unknown complete corpus book")
            descriptors[key] = item
            if type(item["line_count"]) is not int or item["line_count"] != len(books[key]) or item["source_book_hash"] != source_book_hash(books[key]):
                raise ValueError(f"book coverage/hash mismatch: {key}")
        if descriptors.keys() != books.keys():
            raise ValueError("complete corpus book set differs from its rows")
        if snapshot_db is None:
            raise ValueError("complete-books replay requires --snapshot-db to verify the whole book, not self-reported coverage")
        snapshot_db = Path(snapshot_db).resolve()
        snapshot_digest = sha256_file(snapshot_db)
        if value["provenance"].get("snapshot_sha256") != snapshot_digest:
            raise ValueError("complete corpus snapshot digest mismatch")
        with sqlite3.connect(snapshot_db.as_uri() + "?mode=ro", uri=True) as connection:
            for key, group in books.items():
                actual = connection.execute("SELECT line_index,content,context_ref FROM lines_snapshot "
                    "WHERE source_name=? AND canonical_he_title=? ORDER BY line_index", key).fetchall()
                wanted = [(row["index"], row["content"], row["context"]) for row in group]
                if actual != wanted:
                    raise ValueError(f"complete source rows differ from pinned snapshot: {key}")
    return {"sha256": corpus_digest, "snapshot_sha256": snapshot_digest,
            "coverage": "complete-books-verified-against-snapshot" if complete else "sparse-regression",
            "provenance": value.get("provenance", {}) if isinstance(value, dict) else {},
            "books": books}


def _load_engine(path):
    raw = path.read_bytes()
    name = "_fixed_ner_replay_engine"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    exec(compile(raw, str(path), "exec"), module.__dict__)
    module._audit_source_sha256 = hashlib.sha256(raw).hexdigest()
    module.quiet_sefaria_linker_logs()
    return module


def initialize_worker(engine_path, output_dir, corpus_identity):
    # spawn starts a fresh interpreter; no baseline modules or Mongo connection
    # pools can be inherited from the candidate (or from another worker).
    initialized_at = time.perf_counter()
    initialized_cpu = time.process_time()
    path = Path(engine_path)
    sys.path.insert(0, str(path.parent))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "sefaria.settings")
    import django
    django.setup()
    from sefaria.model import Ref, library
    from scripts.compare_citation_replay import validate_resolver_data
    import ner_handoff
    engine = _load_engine(path)
    data_counts = validate_resolver_data()
    prepared_at = time.perf_counter()
    # Match the selected checkout's real startup path, including the old full
    # named-entity graph. Building the citation-only pipeline for BOTH sides
    # would hide C7's startup/memory benefit and could hide a missing dependency.
    if callable(getattr(engine, "build_citation_linker", None)):
        linker = engine.build_citation_linker(library)
        constructor = "engine.build_citation_linker"
    else:
        linker = library.get_linker("he")
        constructor = "library.get_linker"
    ready_at = time.perf_counter()
    # Fail loudly if any path accidentally falls back to a live NER service.
    def forbidden_transport(_texts):
        raise RuntimeError("fixed-NER replay attempted a live inference request")
    linker.get_ner()._bulk_recognize_entities_api_request = forbidden_transport
    _STATE.update(engine=engine, linker=linker, Ref=Ref, ner_handoff=ner_handoff,
                  output_dir=Path(output_dir), corpus_identity=corpus_identity, resolver_data=data_counts,
                  dependency_sha256={name: sha256_file(path.parent / name)
                                     for name in ("ner_handoff.py", "linker_artifact.py")})
    usage = resource.getrusage(resource.RUSAGE_SELF)
    write_json_atomic(Path(output_dir) / "workers" / f"{os.getpid()}.json", {
        "pid": os.getpid(), "constructor": constructor, "engine_sha256": engine._audit_source_sha256,
        "dependency_sha256": _STATE["dependency_sha256"], "resolver_data": data_counts,
        "initialization_wall_seconds": ready_at - initialized_at,
        "django_engine_data_validation_wall_seconds": prepared_at - initialized_at,
        "linker_construction_wall_seconds": ready_at - prepared_at,
        "initialization_process_cpu_seconds": time.process_time() - initialized_cpu,
        "initialization_max_reported_rss_bytes": int(usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)),
    })


def _ranges(indices):
    result = []
    for index in indices:
        if result and result[-1][1] == index:
            result[-1][1] = index + 1
        else:
            result.append([index, index + 1])
    return result


def materialize_bundle(key, rows):
    engine, linker, handoff = _STATE["engine"], _STATE["linker"], _STATE["ner_handoff"]
    source_hash = source_book_hash(rows)
    identifier = hashlib.sha256(canonical_json(key)).hexdigest()
    root = _STATE["output_dir"] / "ner-input" / identifier
    root.mkdir(parents=True, exist_ok=False)
    for row in rows:
        handoff.validate_ner_result(row["ner"], row["normalized"], f"recorded NER {key}/{row['index']}")
    book = engine.BookKey(*key)
    lookup = {row["index"]: row for row in rows}
    lines = [(row["index"], row["content"], row["context"]) for row in rows]
    ranges = _ranges([row["index"] for row in rows])
    descriptors = []
    eligible = 0
    for batch_start, batch in engine.transport_batches(lines):
        normalized = linker.get_ner()._normalize_input([content for _, content, _ in batch])
        payload_lines = []
        for (line_index, _content, _context), text in zip(batch, normalized):
            row = lookup[line_index]
            if row["normalized"] != text:
                raise RuntimeError(f"normalizer drift at {key}/{line_index}")
            handoff.validate_ner_result(row["ner"], text, f"recorded NER {key}/{line_index}")
            payload_lines.append({"line_index": line_index, "normalized_sha256": hashlib.sha256(text.encode()).hexdigest(), "result": row["ner"]})
        if len(normalized) != len(batch):
            raise RuntimeError("normalizer returned short batch")
        value = {"schema_version": handoff.SCHEMA_VERSION, "book": book.to_dict(), "batch_start": batch_start, "lines": payload_lines}
        name = f"batch-{batch_start}.json"
        size, digest = handoff.write_json_atomic(root / name, value)
        descriptors.append({"batch_start": batch_start, "path": name, "size": size, "sha256": digest})
        eligible += len(batch)
    book_manifest = {"schema_version": handoff.SCHEMA_VERSION, "book": book.to_dict(), "source_book_hash": source_hash,
                     "line_count": len(lines), "eligible_line_count": eligible, "ner_ranges": ranges, "batches": descriptors}
    size, digest = handoff.write_json_atomic(root / "book_manifest.json", book_manifest)
    identity = _STATE["corpus_identity"]
    snapshot = identity.get("snapshot_sha256") or identity["sha256"]
    engine_id = engine._audit_source_sha256
    handoff.write_json_atomic(root / "ner_manifest.json", {"schema_version": handoff.SCHEMA_VERSION,
        "relink_request_id": identity["sha256"], "snapshot_sha256": snapshot, "engine_fingerprint": engine_id,
        "batch_lines": engine.BATCH_LINES, "batch_chars": engine.BATCH_CHARS,
        "books": [{"book": book.to_dict(), "manifest_path": "book_manifest.json", "size": size, "sha256": digest}]})
    bundle = handoff.NerBundle(root, request_id=identity["sha256"], snapshot_sha256=snapshot, engine_fingerprint=engine_id,
                               changed_books=[dict(book.to_dict(), ner_ranges=ranges)], expected_book_hashes={key: source_hash},
                               expected_batch_lines=engine.BATCH_LINES, expected_batch_chars=engine.BATCH_CHARS)
    return book, lines, bundle, eligible


def replay_book(item):
    key, rows = item
    engine, linker, Ref = _STATE["engine"], _STATE["linker"], _STATE["Ref"]
    started = time.perf_counter()
    book, lines, bundle, eligible = materialize_bundle(key, rows)
    prepared = time.perf_counter()
    cpu_started = time.process_time()
    def fail(message):
        raise RuntimeError(message)
    records, words = engine.process_book(linker, book, lines, fail, lambda: None,
                                         precomputed=bundle, context_ref_factory=Ref)
    finished = time.perf_counter()
    cpu_elapsed = time.process_time() - cpu_started
    source = {row["index"]: row["content"] for row in rows}
    seen = set()
    for record in records:
        anchor = record.line_index, record.start, record.end
        if anchor in seen:
            raise RuntimeError(f"duplicate citation anchor: {key}/{anchor}")
        seen.add(anchor)
        raw = source[record.line_index].encode("utf-16-le")
        if not 0 <= record.start < record.end <= len(raw) // 2:
            raise RuntimeError(f"out-of-range UTF-16 citation: {key}/{anchor}")
        raw[record.start * 2:record.end * 2].decode("utf-16-le")
        if record.source_hash != engine.content_hash(source[record.line_index]):
            raise RuntimeError(f"source hash drift: {key}/{anchor}")
        target = Ref(record.target_ref)
        if target.normal() != record.target_ref or not engine.target_has_text(target):
            raise RuntimeError(f"invalid/noncanonical/unavailable target: {record.target_ref}")
    # The artifact writer enforces one book and publishes atomically. No sorting
    # or set conversion may hide ordering changes or duplicate records.
    artifact = _STATE["output_dir"] / engine.book_key_to_relpath(book)
    if records:
        engine.write_artifact(str(artifact), records)
    report = {"source_name": key[0], "canonical_he_title": key[1], "line_count": len(lines),
              "eligible_line_count": eligible, "source_book_hash": source_book_hash(rows), "records": len(records), "words": words,
              "worker_pid": os.getpid(), "prepare_handoff_wall_seconds": prepared - started,
              "resolve_map_wall_seconds": finished - prepared, "resolve_map_process_cpu_seconds": cpu_elapsed,
              "engine_sha256": engine._audit_source_sha256, "dependency_sha256": _STATE["dependency_sha256"]}
    name = hashlib.sha256(canonical_json(key)).hexdigest()
    write_json_atomic(_STATE["output_dir"] / "books" / f"{name}.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--snapshot-db", type=Path)
    parser.add_argument("--allow-sparse-regression", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.workers <= 256:
        parser.error("workers must be in 1..256")
    engine_path = args.engine.resolve()
    corpus = load_replay_corpus(args.corpus, allow_sparse=args.allow_sparse_regression, snapshot_db=args.snapshot_db)
    output_dir = args.output_dir.resolve()
    for name in ("artifacts", "ner-input", "books", "workers", "replay_report.json"):
        if (output_dir / name).exists():
            parser.error(f"refusing stale replay output: {output_dir / name}")
    (output_dir / "artifacts").mkdir(parents=True)
    started = time.perf_counter()
    identity = {key: corpus[key] for key in ("sha256", "snapshot_sha256", "coverage", "provenance")}
    report = {"schema_version": 1, "status": "running", "profile": "cpu-fixed-ner", "coverage": corpus["coverage"],
              "corpus_sha256": corpus["sha256"], "snapshot_sha256": corpus["snapshot_sha256"],
              "engine_sha256": sha256_file(engine_path), "workers": args.workers, "worker_start_method": "spawn",
              "production_fork_pool_qualification": "not_run", "books": []}
    report_path = output_dir / "replay_report.json"
    write_json_atomic(report_path, report)
    try:
        with ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context("spawn"),
                                 initializer=initialize_worker, initargs=(str(engine_path), str(output_dir), identity)) as executor:
            # Whole books only. map's chunksize=1 prevents a large book from
            # becoming a chunk of unrelated books with avoidable scheduling skew.
            for result in executor.map(replay_book, corpus["books"].items(), chunksize=1):
                report["books"].append(result)
                write_json_atomic(report_path, report)
        report.update(status="passed", wall_seconds=time.perf_counter() - started,
                      worker_initialization=[strict_json(path.read_bytes()) for path in sorted((output_dir / "workers").glob("*.json"))],
                      records=sum(book["records"] for book in report["books"]),
                      eligible_lines=sum(book["eligible_line_count"] for book in report["books"]),
                      engine_unchanged=sha256_file(engine_path) == report["engine_sha256"],
                      corpus_unchanged=sha256_file(args.corpus) == corpus["sha256"])
        if not report["engine_unchanged"] or not report["corpus_unchanged"]:
            raise RuntimeError("engine or corpus changed during replay")
    except BaseException as exc:
        report.update(status="failed", error=f"{type(exc).__name__}: {exc}", wall_seconds=time.perf_counter() - started)
        write_json_atomic(report_path, report)
        raise
    write_json_atomic(report_path, report)
    print(json.dumps({key: value for key, value in report.items() if key != "books"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
