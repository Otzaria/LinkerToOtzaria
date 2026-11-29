"""Restored diagnostics cannot borrow completion or timings from another attempt."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ci.summarize_perf import OUTER_SPANS, Reader, summarize, summarize_cpu


IDENTITY = dict(run_id="123", run_attempt="2", linker_commit="a" * 40, engine_fingerprint="e")
BOOK = dict(source_name="S", canonical_he_title="B", source_book_hash="b" * 16)


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def batch(**changes):
    return dict(IDENTITY, **BOOK, **{name: 1 for name in OUTER_SPANS},
                event="batch", batch_start=0, lines=10) | changes


def done(**changes):
    return dict(IDENTITY, **BOOK, event="book_done", eligible_line_count=10) | changes


class PerformanceIdentityIsolationTest(unittest.TestCase):
    def costs(self, rows):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "perf.jsonl"
            write_rows(path, rows)
            reader = Reader()
            cpu, books = summarize_cpu([path], reader, IDENTITY)
            return cpu, books, reader

    def test_foreign_completion_cannot_overwrite_this_attempts_completion(self):
        cpu, books, reader = self.costs([batch(), done(), done(run_attempt="1")])
        self.assertTrue(books[0]["complete"])
        self.assertEqual(cpu["counts"]["lines"], 10)
        self.assertEqual(reader.issue_count, 1)

    def test_unidentified_history_stays_visible_without_certifying_current_cost(self):
        for selected in ("batch", "done"):
            rows = [batch(), done()]
            del rows[0 if selected == "batch" else 1]["run_attempt"]
            with self.subTest(selected=selected):
                cpu, books, _ = self.costs(rows)
                self.assertEqual(cpu["counts"]["lines"], 10)
                self.assertFalse(books[0]["complete"])

    def test_duplicate_completions_or_mixed_engines_are_not_clean_history(self):
        for rows in ([batch(), done(), done()],
                     [batch(), batch(batch_start=10, engine_fingerprint="other"), done(eligible_line_count=20)]):
            _, books, reader = self.costs(rows)
            self.assertFalse(books[0]["complete"])
            self.assertGreater(reader.issue_count, 0)

    def test_foreign_phase_and_host_sample_do_not_contribute_to_current_rates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            common = dict(IDENTITY, schema_version=1, type="phase", phase="cpu", instance="default",
                          host="host", boot_id="boot")
            phases = [dict(common, event="start", unix=100, monotonic_ns=1_000_000_000),
                      dict(common, event="end", unix=110, monotonic_ns=11_000_000_000)]
            write_rows(root / "perf/phases.jsonl", [dict(row, run_attempt="1") for row in phases] + phases)
            sample = dict(IDENTITY, type="sample", unix=105, interval_seconds=5, host_cpu_percent=25)
            write_rows(root / "perf/host.jsonl", [sample, dict(sample, run_attempt="1", host_cpu_percent=99)])
            write_rows(root / "logs/perf-w.jsonl", [batch(), done()])
            result = summarize(root, identity=IDENTITY)
            self.assertEqual(len(result["phases"]), 1)
            self.assertEqual(result["phases"][0]["wall_seconds"], 10)
            self.assertEqual(result["phases"][0]["attempted_lines_per_second"], 1)
            self.assertEqual(result["host"]["samples"], 1)
            self.assertEqual(result["host"]["weighted_host_cpu_percent"], 25)
            self.assertEqual(result["phases"][0]["host_sample_window"]["weighted_host_cpu_percent"], 25)
            self.assertEqual(result["diagnostics"]["issue_count"], 3)


if __name__ == "__main__":
    unittest.main()
