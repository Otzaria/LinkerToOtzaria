#!/usr/bin/env python3
"""Fail-closed semantic equality for canonical linker artifacts and raw NER.

JSON whitespace and object-key order are immaterial. Record order, duplicates,
file coverage, source identity/hash, UTF-16 offsets, target, context and relative
direction are material. Raw NER entities/parts and their order are material too.
There is no user-configurable ignore-fields switch that can hide semantic drift.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
from itertools import zip_longest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "src"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
from ci.perf_contract import canonical_json, read_json, require_keys, sha256_file, strict_json, write_json_atomic
from linker_artifact import BookKey, book_key_to_relpath, content_hash, validate_record
from ner_handoff import validate_batch, validate_ner_result

KINDS = ("artifacts", "raw-ner", "ner-batches")


def load_corpus(path):
    """Accept the existing recorded-NER fixtures and the GPU probe text corpus.

    The exact file digest is retained, including gzip bytes. This intentionally
    does not claim a sparse regression fixture is a complete production book.
    """
    path = Path(path)
    data = path.read_bytes()
    value = strict_json(gzip.decompress(data) if path.suffix == ".gz" else data)
    if isinstance(value, dict):
        if "cases" in value:
            value = value["cases"]
        elif "texts" in value:
            value = value["texts"]
        elif "rows" in value:
            value = value["rows"]
    if type(value) is not list or not value:
        raise ValueError("corpus must contain a non-empty ordered list of texts/rows/cases")
    texts, rows = [], {}
    for index, item in enumerate(value):
        if isinstance(item, str):
            texts.append(item)
            continue
        if type(item) is not dict or type(item.get("normalized")) is not str:
            raise ValueError(f"corpus[{index}] requires normalized text")
        texts.append(item["normalized"])
        if "ner" in item:
            validate_ner_result(item["ner"], item["normalized"], f"corpus[{index}].ner")
        if {"source", "title", "index", "content"} <= item.keys():
            if any(type(item[k]) is not str for k in ("source", "title", "content")) or type(item["index"]) is not int or item["index"] < 0:
                raise ValueError(f"corpus[{index}] invalid source line")
            key = (item["source"], item["title"], item["index"])
            if key in rows:
                raise ValueError(f"duplicate corpus line {key}")
            rows[key] = item
    return {"sha256": hashlib.sha256(data).hexdigest(), "texts": texts, "rows": rows}


def _files(path, suffix):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"symlink output: {path}")
    if path.is_file():
        if path.suffix != suffix:
            raise ValueError(f"expected {suffix} file: {path}")
        return {"$file": path}
    if not path.is_dir():
        raise ValueError(f"missing output: {path}")
    found = {}
    for item in sorted(path.rglob("*")):
        if item.is_symlink():
            raise ValueError(f"symlink output: {item}")
        if item.is_dir():
            continue
        if not item.is_file() or item.suffix != suffix:
            raise ValueError(f"unexpected output file: {item}")
        found[item.relative_to(path).as_posix()] = item
    return found


def _artifact_rows(path, relative, corpus):
    book = None
    seen = set()
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            record = strict_json(line)
            validate_record(record)
            # Enforce JSON schema types even for optional fields whose legacy
            # dataclass loader permits explicit null or Python False == 0.
            if "line_index_base" in record and type(record["line_index_base"]) is not int:
                raise ValueError(f"{relative}:{number}: line_index_base must be integer")
            for key in ("source_path", "source_hash", "context_ref", "relative_direction"):
                if key in record and type(record[key]) is not str:
                    raise ValueError(f"{relative}:{number}: {key} must be string when present")
            key = (record["book_key"]["source_name"], record["book_key"]["canonical_he_title"])
            if book is not None and key != book:
                raise ValueError(f"{relative}:{number}: multiple books in one artifact")
            book = key
            if relative != "$file":
                expected = Path(book_key_to_relpath(BookKey(*key))).relative_to("artifacts").as_posix()
                if relative != expected:
                    raise ValueError(f"{relative}:{number}: artifact path disagrees with book identity ({expected})")
            anchor = (record["line_index"], record["start"], record["end"])
            if anchor in seen:
                raise ValueError(f"{relative}:{number}: duplicate citation anchor {anchor}")
            seen.add(anchor)
            if corpus is not None:
                row = corpus["rows"].get((*key, record["line_index"]))
                if row is None:
                    raise ValueError(f"{relative}:{number}: source line absent from pinned corpus")
                if record.get("source_hash") != content_hash(row["content"]):
                    raise ValueError(f"{relative}:{number}: source_hash mismatch")
                encoded = row["content"].encode("utf-16-le")
                if record["end"] > len(encoded) // 2:
                    raise ValueError(f"{relative}:{number}: UTF-16 range exceeds source")
                # A boundary inside a surrogate pair cannot be a valid anchor.
                encoded[record["start"] * 2:record["end"] * 2].decode("utf-16-le")
            yield record


def artifact_snapshot(path, corpus=None):
    files = _files(path, ".jsonl")
    result = {}
    total = 0
    for relative, source in files.items():
        digest = hashlib.sha256()
        count = 0
        for record in _artifact_rows(source, relative, corpus):
            digest.update(canonical_json(record) + b"\n")
            count += 1
        result[relative] = {"records": count, "sha256": digest.hexdigest()}
        total += count
    return {"files": result, "records": total, "sha256": hashlib.sha256(canonical_json(result)).hexdigest(),
            "metadata": None}


def raw_ner_snapshot(path, corpus):
    if corpus is None:
        raise ValueError("raw NER equality requires --corpus for exact count/order/span validation")
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValueError("raw NER output must be a regular JSON file")
    value = read_json(path)
    require_keys(value, {"results"}, {"schema_version", "corpus_sha256", "service_identity", "model_backends"}, where="raw NER output")
    if "schema_version" in value and (type(value["schema_version"]) is not int or value["schema_version"] != 1):
        raise ValueError("unsupported raw NER output schema")
    if "corpus_sha256" in value and value["corpus_sha256"] != corpus["sha256"]:
        raise ValueError("raw NER corpus digest does not match pinned input")
    results = value["results"]
    if type(results) is not list or len(results) != len(corpus["texts"]):
        raise ValueError("raw NER result count does not match ordered corpus")
    for index, (result, text) in enumerate(zip(results, corpus["texts"])):
        validate_ner_result(result, text, f"raw NER result[{index}]")
    digest = hashlib.sha256(canonical_json(results)).hexdigest()
    # This is a payload comparison. Service identity includes helper code/tuning
    # and intentionally differs in an experiment; retain it, never silently drop
    # it or substitute it for the stable model content pins in the benchmark plan.
    return {"files": {"$file": {"records": len(results), "sha256": digest}},
            "records": len(results), "sha256": digest,
            "metadata": {key: item for key, item in value.items() if key != "results"}}


def ner_batch_snapshot(path, corpus):
    if corpus is None or not corpus["rows"]:
        raise ValueError("NER batches require pinned source/normalized corpus rows")
    files = _files(path, ".json")
    descriptors = {}
    seen = set()
    records = 0
    for relative, source in files.items():
        value = read_json(source)
        if type(value) is not dict or type(value.get("book")) is not dict:
            raise ValueError(f"{relative}: invalid NER batch")
        book = value["book"]
        key = (book.get("source_name"), book.get("canonical_he_title"))
        normalized = []
        for line in value.get("lines", []):
            if not isinstance(line, dict) or type(line.get("line_index")) is not int:
                raise ValueError(f"{relative}: invalid NER source line")
            source_key = (*key, line["line_index"])
            if source_key in seen:
                raise ValueError(f"{relative}: repeated NER source line {source_key}")
            row = corpus["rows"].get(source_key)
            if row is None:
                raise ValueError(f"{relative}: unknown NER source line {source_key}")
            seen.add(source_key)
            normalized.append((line["line_index"], row["normalized"]))
        start = value.get("batch_start")
        if type(start) is not int or start < 0 or not normalized or normalized != sorted(normalized):
            raise ValueError(f"{relative}: unordered or empty NER batch")
        validate_batch(value, expected_book=key, expected_start=start, normalized_lines=normalized)
        digest = hashlib.sha256(canonical_json(value)).hexdigest()
        descriptors[relative] = {"records": len(normalized), "sha256": digest}
        records += len(normalized)
    if seen != corpus["rows"].keys():
        raise ValueError(f"NER batch coverage incomplete: {len(seen)}/{len(corpus['rows'])} source lines")
    return {"files": descriptors, "records": records,
            "sha256": hashlib.sha256(canonical_json(descriptors)).hexdigest(), "metadata": None}


def snapshot(path, kind, corpus=None):
    if kind == "artifacts":
        return artifact_snapshot(path, corpus)
    if kind == "raw-ner":
        return raw_ner_snapshot(path, corpus)
    if kind == "ner-batches":
        return ner_batch_snapshot(path, corpus)
    raise ValueError(f"unknown output kind: {kind}")


def compare_paths(baseline, candidate, *, kind="artifacts", corpus=None, allow_empty=False):
    report = {"schema_version": 1, "kind": kind, "equal": False, "status": "invalid",
              "corpus_sha256": corpus["sha256"] if corpus else None, "baseline": None, "candidate": None,
              "differences": [], "errors": [],
              "scope": "all semantic records in exact order; identity metadata retained separately"}
    for label, path in (("baseline", baseline), ("candidate", candidate)):
        try:
            value = snapshot(path, kind, corpus)
            if not allow_empty and value["records"] == 0:
                raise ValueError("empty output cannot certify a run; use --allow-empty only for a pinned zero-link case")
            report[label] = value
        except (OSError, ValueError, RuntimeError, UnicodeError, TypeError, KeyError) as exc:
            report["errors"].append({"side": label, "error": str(exc)})
    if report["errors"]:
        return report
    left, right = report["baseline"], report["candidate"]
    for name in sorted(left["files"].keys() | right["files"].keys()):
        a, b = left["files"].get(name), right["files"].get(name)
        if a != b:
            report["differences"].append({"file": name, "baseline": a, "candidate": b})
    report["equal"] = not report["differences"] and left["sha256"] == right["sha256"]
    report["status"] = "equal" if report["equal"] else "different"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--kind", choices=KINDS, default="artifacts")
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--allow-empty", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    corpus = load_corpus(args.corpus) if args.corpus else None
    report = compare_paths(args.baseline, args.candidate, kind=args.kind, corpus=corpus, allow_empty=args.allow_empty)
    write_json_atomic(args.output, report)
    print(f"output equality: {report['status']}; {args.output}")
    return 0 if report["equal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
