import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
import incremental
from plan_cache import load_plan


class PlanCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "baseline").mkdir()
        self.snapshot = self.root / "snapshot.db"
        with closing(sqlite3.connect(self.snapshot)) as con, con:
            con.execute("CREATE TABLE lines_snapshot(source_name TEXT, canonical_he_title TEXT,"
                        "line_index INTEGER, content TEXT, context_ref TEXT)")
            con.executemany("INSERT INTO lines_snapshot VALUES(?,?,?,?,?)",
                            [("S", "ספר", 0, "בראשית א א", "Genesis 1"),
                             ("S", "ספר", 1, "שם", "Genesis 1")])
        self.args = argparse.Namespace(
            repo=str(self.root), snapshot=str(self.snapshot), changelog=None,
            engine_fingerprint="engine", relink_request_id="a" * 64,
            adopt_fingerprint=None, forbid_full_relink=False, bavli_convention=False,
        )
        self.path = self.root / "plan.json"
        incremental.write_incremental_plan(self.args, str(self.path), self.args.relink_request_id)

    def test_cached_plan_is_the_same_full_semantic_plan(self):
        expected = incremental.compute_incremental_plan(self.args)
        self.assertEqual(load_plan(self.path, self.args), expected)
        with patch.object(incremental, "compute_incremental_plan", side_effect=AssertionError("rescan")):
            self.assertEqual(load_plan(self.path, self.args), expected)

    def test_snapshot_engine_policy_and_request_drift_invalidate(self):
        for field, value in (
            ("engine_fingerprint", "changed"), ("relink_request_id", "b" * 64),
            ("adopt_fingerprint", "old::new"), ("forbid_full_relink", True),
            ("bavli_convention", True),
        ):
            old = getattr(self.args, field)
            setattr(self.args, field, value)
            self.assertIsNone(load_plan(self.path, self.args), field)
            setattr(self.args, field, old)
        with closing(sqlite3.connect(self.snapshot)) as con, con:
            con.execute("UPDATE lines_snapshot SET content='changed' WHERE line_index=1")
        self.assertIsNone(load_plan(self.path, self.args))

    def test_baseline_and_per_book_reuse_metadata_drift_invalidate(self):
        (self.root / "baseline/snapshot_hashes.json").write_text("{}")
        self.assertIsNone(load_plan(self.path, self.args))
        (self.root / "baseline/snapshot_hashes.json").unlink()
        (self.root / "line-baseline/books").mkdir(parents=True)
        import line_baseline
        book = incremental.BookKey("S", "ספר")
        line_baseline._book_path(self.root / "line-baseline", book).write_text("{}")
        self.assertIsNone(load_plan(self.path, self.args))

    def test_corrupt_companion_or_raw_plan_falls_back_without_mutating_inputs(self):
        companion = Path(str(self.path) + ".resolver.json")
        original = companion.read_bytes()
        companion.write_text('{"body":{},"sha256":"wrong"}')
        self.assertIsNone(load_plan(self.path, self.args))
        companion.write_bytes(original)
        self.path.write_text("{}")
        self.assertIsNone(load_plan(self.path, self.args))
        self.assertEqual(companion.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
