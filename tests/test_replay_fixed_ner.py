"""Whole-book coverage must be proved before a real fixed-NER replay can claim it."""
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from ci.perf_contract import sha256_file
from scripts import replay_fixed_ner as replay
import link_books
import ner_handoff


class CoverageTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.rows = [dict(source="S", title="Book", index=index, content=text, context="Genesis 1:1",
                          normalized=text, ner={"entities": []})
                     for index, text in enumerate(("<h1>כותרת</h1>", "טקסט בראשית", "שם א א"))]
        self.snapshot = self.root / "snapshot.db"
        with sqlite3.connect(self.snapshot) as connection:
            connection.execute("CREATE TABLE lines_snapshot(source_name TEXT,canonical_he_title TEXT,line_index INTEGER,content TEXT,context_ref TEXT)")
            connection.executemany("INSERT INTO lines_snapshot VALUES(?,?,?,?,?)",
                [(r["source"], r["title"], r["index"], r["content"], r["context"]) for r in self.rows])
        self.corpus = {"schema_version": 1, "coverage": "complete-books",
            "provenance": {"snapshot_sha256": sha256_file(self.snapshot)},
            "books": [{"source_name": "S", "canonical_he_title": "Book", "line_count": len(self.rows),
                       "source_book_hash": replay.source_book_hash(self.rows)}], "rows": self.rows}
        self.path = self.root / "corpus.json"
        self.save(self.corpus)

    def save(self, value):
        self.path.write_text(json.dumps(value), encoding="utf-8")

    def test_whole_book_including_heading_is_checked_against_snapshot(self):
        value = replay.load_replay_corpus(self.path, snapshot_db=self.snapshot)
        self.assertEqual(value["coverage"], "complete-books-verified-against-snapshot")
        self.assertEqual(len(value["books"]["S", "Book"]), 3)
        self.assertEqual(value["snapshot_sha256"], sha256_file(self.snapshot))

    def test_self_consistent_truncation_still_fails_actual_snapshot_coverage(self):
        truncated = copy.deepcopy(self.corpus)
        truncated["rows"] = truncated["rows"][1:]
        truncated["books"][0].update(line_count=2, source_book_hash=replay.source_book_hash(truncated["rows"]))
        self.save(truncated)
        with self.assertRaisesRegex(ValueError, "differ from pinned snapshot"):
            replay.load_replay_corpus(self.path, snapshot_db=self.snapshot)

    def test_full_claim_requires_snapshot_even_if_sparse_flag_was_given(self):
        with self.assertRaisesRegex(ValueError, "snapshot-db"):
            replay.load_replay_corpus(self.path, allow_sparse=True)

    def test_sparse_case_fixture_is_explicit_and_cannot_claim_full_coverage(self):
        self.save({"schema_version": 1, "cases": self.rows[1:]})
        with self.assertRaisesRegex(ValueError, "allow-sparse-regression"):
            replay.load_replay_corpus(self.path)
        value = replay.load_replay_corpus(self.path, allow_sparse=True)
        self.assertEqual(value["coverage"], "sparse-regression")
        self.assertIsNone(value["snapshot_sha256"])

    def test_source_context_order_duplicates_and_snapshot_digest_fail(self):
        for change in ("context", "duplicate", "order", "snapshot", "extra"):
            value = copy.deepcopy(self.corpus)
            if change == "context":
                value["rows"][1]["context"] = "Genesis 1:2"
            elif change == "duplicate":
                value["rows"].append(value["rows"][-1])
            elif change == "order":
                value["rows"] = value["rows"][::-1]
            elif change == "snapshot":
                value["provenance"]["snapshot_sha256"] = "0" * 64
            else:
                value["rows"][1]["unknown"] = 1
            self.save(value)
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay.load_replay_corpus(self.path, snapshot_db=self.snapshot)

    def test_real_handoff_contract_is_materialized_with_exact_eligible_coverage(self):
        engine = SimpleNamespace(BookKey=link_books.BookKey, transport_batches=link_books.transport_batches,
                                 BATCH_LINES=link_books.BATCH_LINES, BATCH_CHARS=link_books.BATCH_CHARS,
                                 _audit_source_sha256="e" * 64)
        recognizer = SimpleNamespace(_normalize_input=lambda values: values)
        linker = SimpleNamespace(get_ner=lambda: recognizer)
        old = dict(replay._STATE)
        self.addCleanup(lambda: (replay._STATE.clear(), replay._STATE.update(old)))
        replay._STATE.update(engine=engine, linker=linker, ner_handoff=ner_handoff,
                             output_dir=self.root / "out", corpus_identity={"sha256": "a" * 64})
        book, lines, bundle, eligible = replay.materialize_bundle(("S", "Book"), self.rows)
        self.assertEqual(len(lines), 3)
        self.assertEqual(eligible, 2)
        self.assertEqual(bundle.books["S", "Book"]["line_count"], 3)
        self.assertEqual(bundle.books["S", "Book"]["source_book_hash"], replay.source_book_hash(self.rows))
        self.assertEqual(bundle.entity_lines(("S", "Book")), {1: False, 2: False})

    def test_existing_real_v41_fixture_can_be_loaded_without_claiming_full_books(self):
        value = replay.load_replay_corpus(ROOT / "tests/fixtures/citation_cases_v41.json.gz", allow_sparse=True)
        self.assertEqual(value["coverage"], "sparse-regression")
        self.assertEqual(sum(map(len, value["books"].values())), 13)


if __name__ == "__main__":
    unittest.main()
