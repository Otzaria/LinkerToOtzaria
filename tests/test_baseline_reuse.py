from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
import line_baseline as baseline
from linker_artifact import BookKey, LinkRecord, content_hash, write_artifact, book_key_to_relpath


class BaselineReuseTests(unittest.TestCase):
    def test_unchanged_book_skips_sql_rows_and_keeps_exact_metadata_and_link_count(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db = root / "snapshot.db"
            book = BookKey("Source", "ספר")
            with sqlite3.connect(db) as con:
                con.execute("CREATE TABLE lines_snapshot(source_name TEXT, canonical_he_title TEXT,"
                            "line_index INTEGER, content TEXT, context_ref TEXT)")
                con.execute("INSERT INTO lines_snapshot VALUES(?,?,?,?,?)",
                            ("Source", "ספר", 0, "טקסט", "Genesis 1"))
            artifact = root / book_key_to_relpath(book)
            write_artifact(artifact, [LinkRecord(book, 0, 0, 1, "Genesis 1:1", source_hash=content_hash("טקסט"))])
            hashes = {("Source", "ספר"): "1" * 16}
            kwargs = dict(current_hashes=hashes, snapshot_sha256="2" * 64,
                          engine_fingerprint="engine", artifacts_root=str(root / "artifacts"))
            self.assertEqual(baseline.build_line_baseline(str(db), str(root / "line-baseline"), **kwargs), 1)
            before = baseline._book_path(root / "line-baseline", book).read_bytes()
            with patch.object(baseline, "_read_book_rows", side_effect=AssertionError("redundant SQL")):
                self.assertEqual(baseline.build_line_baseline(
                    str(db), str(root / "line-baseline"), reusable_hashes=hashes, **kwargs), 1)
            self.assertEqual(baseline._book_path(root / "line-baseline", book).read_bytes(), before)
            # A target-only rename changes the artifact digest, so metadata rebuilds.
            write_artifact(artifact, [LinkRecord(book, 0, 0, 1, "Exodus 1:1", source_hash=content_hash("טקסט"))])
            original = baseline._read_book_rows
            with patch.object(baseline, "_read_book_rows", wraps=original) as read:
                self.assertEqual(baseline.build_line_baseline(
                    str(db), str(root / "line-baseline"), reusable_hashes=hashes, **kwargs), 1)
                self.assertEqual(read.call_count, 1)
            self.assertNotEqual(baseline._book_path(root / "line-baseline", book).read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
