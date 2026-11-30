"""Verified NER replay preserves exact text, row order and context boundaries."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "src"))
from linker_artifact import BookKey
from ner_handoff import NerBundle, SCHEMA_VERSION, sha256_bytes, write_json_atomic

BOOK = BookKey("Source", "ספר")
KEY = (BOOK.source_name, BOOK.canonical_he_title)
FINGERPRINT = "cpu-replay-test"


class Recognizer:
    normalizer = object()

    def __init__(self):
        self.normalized = []
        self.parsed = []

    def _normalize_input(self, inputs):
        self.normalized.append(list(inputs))
        return [text.replace("־", "-") for text in inputs]

    def _parse_recognize_response(self, text, value):
        self.parsed.append((text, value))
        return [(text, "citation")], [(text, "noncitation")]


class Linker:
    def __init__(self):
        self._ner = Recognizer()
        self.calls = []
        self.inputs_transform = lambda values: values

    def get_ner(self):
        return self._ner

    def bulk_link(self, inputs, **kwargs):
        self.calls.append((list(inputs), kwargs))
        return self._ner.bulk_recognize(self.inputs_transform(inputs))


def make_bundle(root, results=None):
    texts = ["אב־גד", "טקסט ריק"]
    if results is None:
        results = [{"entities": [{"label": "מקור", "range": [0, 5],
                                  "parts": [{"label": "BOOK", "range": [0, 2]}]}]},
                   {"entities": []}]
    batch_path = root / "ner-data" / "book" / "000000000000.json"
    size, digest = write_json_atomic(batch_path, {
        "schema_version": SCHEMA_VERSION, "book": BOOK.to_dict(), "batch_start": 0,
        "lines": [{"line_index": i + 7,
                   "normalized_sha256": sha256_bytes(text.replace("־", "-").encode()),
                   "result": result} for i, (text, result) in enumerate(zip(texts, results))]})
    book_size, book_digest = write_json_atomic(batch_path.parent / "book_manifest.json", {
        "schema_version": SCHEMA_VERSION, "book": BOOK.to_dict(), "source_book_hash": "1" * 16,
        "line_count": 2, "eligible_line_count": 2, "ner_ranges": [[7, 9]],
        "batches": [{"batch_start": 0, "path": "ner-data/book/000000000000.json",
                     "size": size, "sha256": digest}]})
    write_json_atomic(root / "ner_manifest.json", {
        "schema_version": SCHEMA_VERSION, "relink_request_id": "a" * 64,
        "snapshot_sha256": "b" * 64, "engine_fingerprint": FINGERPRINT,
        "batch_lines": 100, "batch_chars": 120000,
        "books": [{"book": BOOK.to_dict(), "manifest_path": "ner-data/book/book_manifest.json",
                   "size": book_size, "sha256": book_digest}]})
    bundle = NerBundle(root, request_id="a" * 64, snapshot_sha256="b" * 64,
                       engine_fingerprint=FINGERPRINT,
                       changed_books=[{**BOOK.to_dict(), "ner_ranges": [[7, 9]]}],
                       expected_book_hashes={KEY: "1" * 16})
    return bundle, batch_path, [(i + 7, text, "context") for i, text in enumerate(texts)]


class ReplayTest(unittest.TestCase):
    def test_normalizes_once_preserves_empty_row_and_bulk_context_contract(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle, _path, batch = make_bundle(Path(temp))
            linker = Linker()
            original = linker._ner
            metrics = {}
            result = bundle.resolve_batch(linker, BOOK, batch, 0,
                                          book_context_refs=["a", "b"], metrics=metrics)
            self.assertEqual(result, [[("אב-גד", "citation"), ("אב-גד", "noncitation")], []])
            self.assertEqual(original.normalized, [[row[1] for row in batch]])
            self.assertEqual(len(original.parsed), 1)
            self.assertIs(linker._ner, original)
            self.assertEqual(linker.calls[0][1], {"book_context_refs": ["a", "b"],
                                                "type_filter": "citation", "with_failures": True})
            self.assertEqual(metrics["ner_entities"], 1)
            self.assertEqual(metrics["ner_empty_lines"], 1)
            self.assertEqual(metrics["source_book_hash"], "1" * 16)
            self.assertEqual(metrics["engine_fingerprint"], FINGERPRINT)
            self.assertEqual(set(metrics["resolve_detail_seconds"]),
                             {"descriptor_lookup", "read_verify_json", "normalize", "validate_payload", "bulk_link"})
            self.assertTrue(all(value >= 0 for value in metrics["resolve_detail_seconds"].values()))

    def test_normalization_equivalent_but_wrong_original_text_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle, _path, batch = make_bundle(Path(temp))
            linker = Linker()
            original = linker._ner
            linker.inputs_transform = lambda values: [value.replace("־", "-") for value in values]
            with self.assertRaisesRegex(RuntimeError, "inputs differ"):
                bundle.resolve_batch(linker, BOOK, batch, 0)
            self.assertIs(linker._ner, original)

    def test_same_size_same_mtime_file_replacement_is_reverified(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle, path, batch = make_bundle(Path(temp))
            stat = path.stat()
            raw = path.read_bytes()
            changed = raw.replace(b'"line_index":7', b'"line_index":6')
            self.assertNotEqual(raw, changed)
            self.assertEqual(len(raw), len(changed))
            path.write_bytes(changed)
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            with self.assertRaisesRegex(RuntimeError, "descriptor mismatch"):
                bundle.resolve_batch(Linker(), BOOK, batch, 0)

    def test_descriptor_lookup_does_not_rescan_manifest(self):
        class MustNotIterate(list):
            def __iter__(self):
                raise AssertionError("linear batch-descriptor scan")

        with tempfile.TemporaryDirectory() as temp:
            bundle, _path, batch = make_bundle(Path(temp))
            bundle.books[KEY]["batches"] = MustNotIterate(bundle.books[KEY]["batches"])
            bundle.resolve_batch(Linker(), BOOK, batch, 0)
            with self.assertRaisesRegex(RuntimeError, "missing batch"):
                bundle.resolve_batch(Linker(), BOOK, batch, 100)

    def test_empty_result_still_requires_valid_schema_and_normalized_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle, _path, batch = make_bundle(Path(temp), [{"entities": []}, {"entities": []}])
            batch[1] = (8, "different", "context")
            with self.assertRaisesRegex(RuntimeError, "normalization digest mismatch"):
                bundle.resolve_batch(Linker(), BOOK, batch, 0)
        with tempfile.TemporaryDirectory() as temp:
            bundle, _path, batch = make_bundle(Path(temp), [{"entities": [], "extra": 1}, {"entities": []}])
            with self.assertRaises(RuntimeError):
                bundle.resolve_batch(Linker(), BOOK, batch, 0)

    def test_wrong_normalizer_length_fails_before_zip_can_drop_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle, _path, batch = make_bundle(Path(temp))
            linker = Linker()
            linker._ner._normalize_input = lambda _inputs: ["אב-גד"]
            with self.assertRaisesRegex(RuntimeError, "wrong NER batch length"):
                bundle.resolve_batch(linker, BOOK, batch, 0)

    def test_verified_reader_reads_once_and_rejects_duplicate_json_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "payload.json"
            raw = b'{"a":1,"a":2}'
            path.write_bytes(raw)
            descriptor = {"size": len(raw), "sha256": sha256_bytes(raw)}
            original_open = Path.open
            opens = []

            def open_once(self, *args, **kwargs):
                opens.append(self)
                return original_open(self, *args, **kwargs)

            with mock.patch.object(Path, "open", open_once):
                with self.assertRaisesRegex(RuntimeError, "duplicate"):
                    NerBundle._read_verified_json(path, descriptor, "test")
            self.assertEqual(opens, [path])


if __name__ == "__main__":
    unittest.main()
