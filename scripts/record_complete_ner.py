#!/usr/bin/env python3
"""Record complete pinned snapshot books with the original real-model NER helper.

All source rows are retained, including ineligible rows with empty NER, so CPU
replay preserves heading/context/ibid state. One model instance per type, one CPU
process, original transport batches. No Mongo import or live GPU service needed.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from linker_artifact import BookKey
from link_books import BATCH_CHARS, BATCH_LINES, book_lines, transport_batches, validate_snapshot_contract
from ner_handoff import canonical_json, sha256_file, validate_ner_result
from precompute_ner import build_producer_normalizer


def source_book_hash(rows):
    digest = hashlib.sha1()
    for index, content, context in rows:
        for value in (str(index), content, context or ""):
            digest.update(value.encode("utf-8"))
            digest.update(b"\0")
    return digest.hexdigest()[:16]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--sefaria", type=Path, required=True)
    parser.add_argument("--gpu-server", type=Path, required=True)
    parser.add_argument("--models-dir", type=Path, required=True)
    parser.add_argument("--source", default="Sefaria")
    parser.add_argument("--title", action="append", required=True)
    parser.add_argument("--max-lines", type=int, default=10000)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.max_lines < 1 or len(set(args.title)) != len(args.title):
        parser.error("invalid line limit or duplicate title")
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ.setdefault(key, "1")
    sys.path[:0] = [str(args.sefaria.resolve()), str((args.gpu_server / "app").resolve())]
    from app_helper import make_bulk_recognize_entities_output
    from named_entity_recognizer import SpacyNER
    normalizer = build_producer_normalizer()
    snapshot = args.snapshot.resolve()
    print("Hashing exact snapshot", flush=True)
    snapshot_sha = sha256_file(snapshot)
    books, rows, raw_digest = [], [], hashlib.sha256()
    selected = []
    with sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True) as con:
        validate_snapshot_contract(con)
        counts = []
        for title in sorted(args.title):
            count = con.execute("SELECT COUNT(*) FROM lines_snapshot WHERE source_name=? AND canonical_he_title=?",
                                (args.source, title)).fetchone()[0]
            if not count:
                raise RuntimeError(f"requested book is absent: {title!r}")
            counts.append(count)
        if sum(counts) > args.max_lines:
            raise RuntimeError("selected complete books exceed the explicit recording limit")
        for title in sorted(args.title):
            book = BookKey(args.source, title)
            lines = book_lines(con, book)
            if not lines:
                raise RuntimeError(f"requested book is absent: {book!r}")
            selected.append((book, lines))
    model_paths = {"named_entity": args.models_dir / "he_ref_ner/he_ref_ner-1.0.0",
                   "ref_part": args.models_dir / "he_subref_ner/he_subref_ner-1.0.0"}
    models = {kind: SpacyNER(str(path.resolve())) for kind, path in model_paths.items()}
    model_files = {kind: {str(path.relative_to(directory)): sha256_file(path)
        for path in sorted(directory.rglob("*")) if path.is_file()} for kind, directory in model_paths.items()}
    started = time.monotonic()
    for book, lines in selected:
        normalized = normalizer._normalize_input([content for _, content, _ in lines])
        by_index = {index: {"source": book.source_name, "title": book.canonical_he_title,
            "index": index, "content": content, "context": context, "normalized": norm,
            "ner": {"entities": []}} for (index, content, context), norm in zip(lines, normalized)}
        for batch_start, batch in transport_batches(lines):
            texts = [by_index[index]["normalized"] for index, _, _ in batch]
            output = make_bulk_recognize_entities_output(texts, models["named_entity"], models["ref_part"])
            output = json.loads(json.dumps(output, ensure_ascii=False))["results"]
            if len(output) != len(batch):
                raise RuntimeError("real model changed the recorded row count")
            for (index, _, _), text, result in zip(batch, texts, output):
                validate_ner_result(result, text, "recording")
                by_index[index]["ner"] = result
            print(f"{book.canonical_he_title}: batch {batch_start}, {len(batch)} eligible rows", flush=True)
        books.append({**book.to_dict(), "line_count": len(lines), "source_book_hash": source_book_hash(lines)})
        for index, content, context in lines:
            raw_digest.update(canonical_json([book.source_name, book.canonical_he_title, index, content, context]))
            rows.append(by_index[index])
        print(f"Completed {book.canonical_he_title}: {len(lines)} rows", flush=True)
    document = {"schema_version": 1, "coverage": "complete-books", "books": books, "rows": rows,
        "provenance": {"snapshot_sha256": snapshot_sha, "raw_inputs_sha256": raw_digest.hexdigest(),
            "normalizer_sha256": sha256_file(args.sefaria / "sefaria/helper/normalization.py"),
            "producer_sha256": sha256_file(ROOT / "src/precompute_ner.py"),
            "upstream_helper_sha256": sha256_file(args.gpu_server / "app/app_helper.py"),
            "model_files": model_files, "model_backends": {key: model.runtime_info() for key, model in models.items()},
            "spacy": importlib.metadata.version("spacy"), "ne_span": importlib.metadata.version("ne-span"),
            "python": platform.python_version(), "batch_lines": BATCH_LINES, "batch_chars": BATCH_CHARS,
            "recording_seconds": time.monotonic() - started, "device_scope": "inspect model_backends; CPU capture is not a GPU performance qualification"}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(args.output.name + f".tmp-{os.getpid()}")
    try:
        raw = canonical_json(document)
        with temporary.open("xb") as stream:
            if args.output.suffix == ".gz":
                with gzip.GzipFile(fileobj=stream, mode="wb", filename="", mtime=0) as compressed:
                    compressed.write(raw)
            else:
                stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, args.output)
    finally:
        temporary.unlink(missing_ok=True)
    print(json.dumps({"output": str(args.output), "sha256": sha256_file(args.output),
        "snapshot_sha256": snapshot_sha, "books": len(books), "rows": len(rows),
        "entities": sum(len(row["ner"]["entities"]) for row in rows)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
