"""Diagnostic time accounting and fail-closed semantic equivalence/benchmark gates."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from ci.perf_contract import read_json, sha256_file, write_json_atomic
from ci.summarize_perf import Distribution, Reader, estimate_remaining, summarize, summarize_phases
from scripts.compare_linker_outputs import compare_paths, load_corpus
from scripts.benchmark_relink import benchmark, run_command, validate_manifest
from linker_artifact import content_hash
from ner_handoff import SCHEMA_VERSION


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


class SummaryTest(unittest.TestCase):
    def test_declared_json_schemas_and_summary_envelope_are_valid(self):
        schema = read_json(ROOT / "schema/perf_summary.schema.json")
        benchmark_schema = read_json(ROOT / "schema/relink_benchmark.schema.json")
        with tempfile.TemporaryDirectory() as temporary:
            summary = summarize(temporary)
        self.assertEqual(set(schema["required"]), summary.keys())
        self.assertEqual(set(schema["properties"]), summary.keys())
        self.assertIs(schema["additionalProperties"], False)
        self.assertIs(benchmark_schema["additionalProperties"], False)

    def test_concurrent_spans_nested_timers_and_real_cpu_are_separate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            identity = dict(run_id="123", run_attempt="2", linker_commit="a" * 40, engine_fingerprint="engine")
            common = dict(schema_version=1, type="phase", phase="cpu", instance="default", host="host",
                          boot_id="boot", **{k: identity[k] for k in ("run_id", "run_attempt")})
            jsonl(root / "perf/phases.jsonl", [dict(common, event="start", unix=100, monotonic_ns=1_000_000_000),
                dict(common, event="end", unix=111, monotonic_ns=11_000_000_000, status="success")])
            for label in ("w01", "w02"):
                row = dict(identity, event="batch", unix=109, worker=label, worker_generation="one",
                           source_name="Sefaria", canonical_he_title=label, source_book_hash="b" * 16,
                           batch_start=0, batch_end_line=9, lines=10, chars=60, links=2, ner_entities=4,
                           context_seconds=1, resolve_seconds=6, mapping_seconds=1, write_fsync_seconds=.5,
                           gc_seconds=.5, process_cpu_seconds=2, resolve_detail_seconds={"bulk_link": 5},
                           rss_bytes=500, memory_kind="private")
                done = dict(identity, event="book_done", source_name="Sefaria", canonical_he_title=label,
                            source_book_hash="b" * 16, eligible_line_count=10, total_book_lines=10,
                            book_elapsed_s=9000, links=2)
                jsonl(root / f"logs/perf-{label}.jsonl", [row, done])
            jsonl(root / "perf/host.jsonl", [dict(type="sample", unix=105, interval_seconds=5,
                host_cpu_percent=25, memavailable_kib=100, swaptotal_kib=10, swapfree_kib=9,
                processes=[dict(rss_kib=20, pss_kib=10, private_kib=8, cpu_seconds_delta=2)],
                gpu={"available": False, "reason": "no sensor"}),
                dict(type="sample", unix=110, interval_seconds=5, host_cpu_percent=75,
                     processes=[dict(rss_kib=25, cpu_seconds_delta=3)])])
            save(root / "perf/gpu_metrics.json", {"model_seconds": 3, "inference": {"named_entity_seconds": 2}})
            result = summarize(root, identity=identity)
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["phases"][0]["wall_seconds"], 10)  # monotonic, not clock drift
            self.assertEqual(result["cpu"]["batch_worker_wall_seconds"]["sum"], 18)
            self.assertEqual(result["cpu"]["batch_process_cpu_seconds"]["sum"], 4)
            self.assertEqual(result["cpu"]["nested_resolve_spans"]["bulk_link"]["sum"], 10)
            self.assertEqual(result["host"]["weighted_host_cpu_percent"], 50)
            self.assertEqual(result["host"]["tracked_process_cpu_seconds_lower_bound"], 5)
            self.assertEqual(result["host"]["max_observed_sum_pss_kib"], 10)
            self.assertEqual(result["host"]["gpu"]["status"], "unavailable")
            self.assertEqual(result["phases"][0]["attempted_lines_per_second"], 2)
            self.assertTrue(all(book["complete"] for book in result["book_costs"]))
            self.assertEqual(sum(book["worker_wall_seconds"] for book in result["book_costs"]), 18)

    def test_missing_metrics_remain_null_and_corrupt_tail_remains_visible(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "logs/perf-w01.jsonl"
            jsonl(path, [dict(batch_start=0, lines=1, worker="w01", resolve_seconds=2, unix=5)])
            with path.open("a") as stream:
                stream.write('{"partial":\n')
            result = summarize(root)
            self.assertEqual(result["status"], "partial")
            self.assertIsNone(result["cpu"]["batch_process_cpu_seconds"]["sum"])
            self.assertEqual(result["cpu"]["identity_unverified_batches"], 1)
            self.assertEqual(result["cpu"]["unidentified_batches"], 1)
            self.assertIsNone(result["host"]["weighted_host_cpu_percent"])
            self.assertEqual(result["diagnostics"]["issue_count"], 2)
            self.assertGreaterEqual(len(result["diagnostics"]["missing_inputs"]), 3)

    def test_other_boot_or_attempt_never_subtracts_monotonic_clocks(self):
        base = dict(schema_version=1, type="phase", phase="ner", instance="a", host="host", run_id="1")
        reader = Reader()
        phases = summarize_phases([dict(base, boot_id="one", run_attempt="1", event="start", unix=10, monotonic_ns=100),
                                   dict(base, boot_id="two", run_attempt="1", event="end", unix=20, monotonic_ns=1000)], reader)
        self.assertEqual(len(phases), 2)
        self.assertTrue(all(phase["wall_seconds"] is None for phase in phases))
        self.assertEqual(reader.issue_count, 1)

    def test_retry_duplicate_lines_do_not_create_complete_cost_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            common = dict(source_name="S", canonical_he_title="B", engine_fingerprint="e", source_book_hash="a" * 16)
            row = dict(common, event="batch", lines=10, batch_start=0, resolve_seconds=1)
            jsonl(root / "logs/perf-w.jsonl", [row, row, dict(common, event="book_done", eligible_line_count=10)])
            result = summarize(root)
            self.assertEqual(result["book_costs"][0]["line_count"], 20)
            self.assertFalse(result["book_costs"][0]["complete"])

    def test_historical_eta_exposes_unknown_work_and_identity_guard(self):
        plan = {"changed": [{"source_name": "S", "canonical_he_title": title, "ner_ranges": [[0, 20]]}
                            for title in ("known", "unknown")]}
        history = {"identity": {"engine_fingerprint": "e"}, "book_costs": [{"source_name": "S",
                    "canonical_he_title": "known", "worker_wall_seconds": 100, "line_count": 10, "complete": True}]}
        result = estimate_remaining(plan, history, [], 2, {"engine_fingerprint": "e"})
        self.assertEqual(result["matched_books"], 1)
        self.assertEqual(result["unknown_books"], 1)
        self.assertEqual(result["estimated_remaining_worker_seconds"], 200)
        self.assertEqual(result["optimistic_wall_lower_bound_seconds"], 200)  # one unsplittable book
        self.assertEqual(estimate_remaining(plan, history, [], 2, {"engine_fingerprint": "x"})["status"], "unavailable")

    def test_quantiles_state_when_sampled_but_totals_stay_exact(self):
        metric = Distribution(capacity=5)
        for number in range(100):
            metric.add(number)
        result = metric.result()
        self.assertEqual(result["sum"], 4950)
        self.assertEqual(result["max"], 99)
        self.assertEqual(result["quantiles"], "deterministic_reservoir")
        self.assertEqual(result["quantile_sample_count"], 5)


class EqualityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.left, self.right = self.root / "left", self.root / "right"
        content = "A😀בראשית א א והמשך"
        self.row = dict(source="S", title="Book", index=0, content=content, context="Genesis 1:1",
                        normalized="בראשית א א והמשך", ner={"entities": []})
        save(self.root / "corpus.json", [self.row])
        self.corpus = load_corpus(self.root / "corpus.json")
        self.record = dict(book_key={"source_name": "S", "canonical_he_title": "Book"},
                           line_index=0, line_index_base=0, start=1, end=3, target_ref="Genesis 1:1",
                           source_hash=content_hash(content), context_ref="Genesis 1:2", relative_direction="above")
        for folder in (self.left, self.right):
            jsonl(folder / "S/Book.jsonl", [self.record])

    def compare(self, **kwargs):
        return compare_paths(self.left, self.right, corpus=self.corpus, **kwargs)

    def test_exact_artifact_semantics_allow_only_json_format_differences(self):
        path = self.right / "S/Book.jsonl"
        path.write_text(json.dumps(dict(reversed(list(self.record.items()))), ensure_ascii=False) + "\n\n")
        self.assertTrue(self.compare()["equal"])

    def test_each_semantic_field_mutation_fails(self):
        for name, value in {"target_ref": "Genesis 1:2", "start": 0, "end": 4,
                            "context_ref": "Genesis 1:3", "relative_direction": "below",
                            "source_hash": "0" * 16, "source_path": "changed"}.items():
            with self.subTest(field=name):
                candidate = dict(self.record, **{name: value})
                jsonl(self.right / "S/Book.jsonl", [candidate])
                self.assertFalse(self.compare()["equal"])

    def test_missing_duplicate_reordered_or_unknown_records_cannot_certify(self):
        second = dict(self.record, start=4, end=5, target_ref="Genesis 2:1")
        for records in ([], [self.record, self.record], [dict(self.record, extra="oops")],
                        [dict(self.record, line_index_base=False)], [dict(self.record, source_hash=None)]):
            jsonl(self.right / "S/Book.jsonl", records)
            self.assertFalse(self.compare()["equal"])
        jsonl(self.left / "S/Book.jsonl", [self.record, second])
        jsonl(self.right / "S/Book.jsonl", [second, self.record])
        self.assertEqual(self.compare()["status"], "different")

    def test_duplicate_json_keys_surrogate_split_and_file_escape_fail(self):
        path = self.right / "S/Book.jsonl"
        path.write_text(json.dumps(self.record)[:-1] + ', "target_ref":"Genesis 2:1"}\n')
        self.assertEqual(self.compare()["status"], "invalid")
        jsonl(path, [dict(self.record, end=2)])  # bisects UTF-16 surrogate pair
        self.assertEqual(self.compare()["status"], "invalid")
        path.unlink()
        path.symlink_to(self.left / "S/Book.jsonl")
        self.assertEqual(self.compare()["status"], "invalid")

    def test_raw_ner_order_parts_and_count_are_checked_against_pinned_text(self):
        before, after = self.root / "a.json", self.root / "b.json"
        result = {"entities": [{"label": "Citation", "range": [0, 9], "parts": [{"label": "title", "range": [0, 6]}]}]}
        value = {"schema_version": 1, "corpus_sha256": self.corpus["sha256"], "service_identity": "old-helper", "results": [result]}
        save(before, value)
        save(after, dict(value, service_identity="new-helper"))
        report = compare_paths(before, after, kind="raw-ner", corpus=self.corpus)
        self.assertTrue(report["equal"])
        self.assertNotEqual(report["baseline"]["metadata"], report["candidate"]["metadata"])
        changed = copy.deepcopy(value)
        changed["results"][0]["entities"][0]["parts"][0]["range"][1] = 5
        save(after, changed)
        self.assertFalse(compare_paths(before, after, kind="raw-ner", corpus=self.corpus)["equal"])
        for mutation in (dict(value, results=[]), dict(value, corpus_sha256="0" * 64), dict(value, hidden="ignored?")):
            save(after, mutation)
            self.assertEqual(compare_paths(before, after, kind="raw-ner", corpus=self.corpus)["status"], "invalid")

    def test_ner_batch_coverage_digest_and_schema_are_fail_closed(self):
        before, after = self.root / "ner-a", self.root / "ner-b"
        value = {"schema_version": SCHEMA_VERSION, "book": self.record["book_key"], "batch_start": 0,
                 "lines": [{"line_index": 0, "normalized_sha256": hashlib.sha256(self.row["normalized"].encode()).hexdigest(),
                            "result": {"entities": []}}]}
        for root in (before, after):
            save(root / "batch.json", value)
        self.assertTrue(compare_paths(before, after, kind="ner-batches", corpus=self.corpus)["equal"])
        changed = copy.deepcopy(value)
        changed["lines"][0]["normalized_sha256"] = "0" * 64
        save(after / "batch.json", changed)
        self.assertFalse(compare_paths(before, after, kind="ner-batches", corpus=self.corpus)["equal"])
        save(after / "batch.json", value)
        save(after / "duplicate.json", value)
        self.assertEqual(compare_paths(before, after, kind="ner-batches", corpus=self.corpus)["status"], "invalid")


FIXTURE_COMMAND = '''import argparse,hashlib,json,pathlib,time
p=argparse.ArgumentParser(); p.add_argument('--output-dir'); p.add_argument('--corpus'); p.add_argument('--resume',action='store_true'); a=p.parse_args()
root=pathlib.Path(a.output_dir); root.mkdir(parents=True,exist_ok=True)
rows=json.loads(pathlib.Path(a.corpus).read_text()); row=rows[0]
record=dict(book_key=dict(source_name=row['source'],canonical_he_title=row['title']),line_index=row['index'],line_index_base=0,start=0,end=1,target_ref='Genesis 1:1',source_hash=hashlib.sha1(row['content'].encode()).hexdigest()[:16])
out=root/'artifacts'/'S'/'Book.jsonl'; out.parent.mkdir(parents=True,exist_ok=True); out.write_text(json.dumps(record)+'\\n')
'''


class BenchmarkTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ("baseline.py", "candidate.py"):
            (self.root / name).write_text(FIXTURE_COMMAND)
        save(self.root / "corpus.json", [dict(source="S", title="Book", index=0, content="בראשית", context="",
                                            normalized="בראשית", ner={"entities": []})])
        self.manifest = {"schema_version": 1, "profile": "cpu-fixed-ner", "dataset_class": "fixture",
            "cache_mode": "process-cold", "hardware_profile": "local",
            "identities": {name: "a" * 64 for name in ("snapshot_sha256", "model_sha256", "tokenizer_sha256", "normalizer_sha256", "resolver_dump_sha256")},
            "corpus": "corpus.json", "files": [], "workers": [1, 2], "repetitions": 2,
            "timeout_seconds": 5, "max_wall_ratio": 10,
            "output": {"kind": "artifacts", "path": "artifacts"},
            "baseline": {"argv": [sys.executable, "{manifest_dir}/baseline.py", "--output-dir", "{output_dir}", "--corpus", "{corpus}"]},
            "candidate": {"argv": [sys.executable, "{manifest_dir}/candidate.py", "--output-dir", "{output_dir}", "--corpus", "{corpus}"]}}
        self.manifest["identities"].update(baseline_revision="a" * 40, candidate_revision="b" * 40)
        self.pin()

    def pin(self):
        self.manifest["files"] = [dict(path=name, sha256=sha256_file(self.root / name), role=role)
                                  for name, role in (("corpus.json", "recorded-ner"), ("baseline.py", "baseline-code"), ("candidate.py", "candidate-code"))]
        save(self.root / "manifest.json", self.manifest)

    def test_default_is_reviewable_not_run_plan(self):
        result = benchmark(self.root / "manifest.json", self.root / "plan")
        self.assertEqual(result["status"], "not_run")
        self.assertEqual(result["runs"], [])
        self.assertEqual(result["gates"]["full_production_relink"], "not_run")
        self.assertTrue((self.root / "plan/benchmark_report.json").exists())

    def test_seed_matches_production_and_explicit_experiments_are_fixed(self):
        from scripts.benchmark_relink import command_environment
        self.assertEqual(command_environment({}, {}, 1)["PYTHONHASHSEED"], "26")
        self.assertEqual(command_environment({"env": {"PYTHONHASHSEED": "7"}}, {}, 2)["PYTHONHASHSEED"], "7")
        for seed in ("random", "-1", "4294967296"):
            with self.subTest(seed=seed), self.assertRaisesRegex(ValueError, "fixed uint32"):
                command_environment({"env": {"PYTHONHASHSEED": seed}}, {}, 1)

    def test_real_subprocess_pairs_resource_accounting_and_canonical_equality(self):
        result = benchmark(self.root / "manifest.json", self.root / "out", execute=True)
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(len(result["runs"]), 8)
        self.assertTrue(result["gates"]["canonical_equality"])
        self.assertTrue(result["gates"]["baseline_deterministic"])
        self.assertTrue(all(row["wall_seconds"] > 0 and row["user_cpu_seconds"] >= 0 and row["max_reported_rss_bytes"] > 0 for row in result["runs"]))
        self.assertTrue(all(row["scope"] == "fixture harness only" for row in result["curves"]))
        with self.assertRaisesRegex(ValueError, "stale"):
            benchmark(self.root / "manifest.json", self.root / "out", execute=True)

    def test_output_mutation_fails_gate_and_suppresses_timing_ratio(self):
        (self.root / "candidate.py").write_text(FIXTURE_COMMAND.replace("Genesis 1:1", "Genesis 1:2"))
        self.pin()
        result = benchmark(self.root / "manifest.json", self.root / "out", execute=True)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["gates"]["canonical_equality"])
        self.assertTrue(all(row["candidate_to_baseline_wall_ratio"] is None for row in result["curves"]))

    def test_pinned_file_and_production_execution_guards(self):
        (self.root / "candidate.py").write_text(FIXTURE_COMMAND + "# changed\n")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            benchmark(self.root / "manifest.json", self.root / "out")
        self.manifest.update(dataset_class="production", repetitions=3)
        self.pin()
        with self.assertRaisesRegex(ValueError, "allow-production"):
            benchmark(self.root / "manifest.json", self.root / "out", execute=True)

    def test_timeout_reports_failure_and_reaps_process_group(self):
        result = run_command([sys.executable, "-c", "import time; time.sleep(10)"], cwd=self.root,
                             env=os.environ.copy(), output_dir=self.root / "timeout", timeout=.05)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["timed_out"])
        self.assertLess(result["wall_seconds"], 3)
        self.assertLess(result["exit_code"], 0)

    def test_injected_crash_requires_exact_recovery_output(self):
        for name in ("baseline.py", "candidate.py"):
            (self.root / name).write_text(FIXTURE_COMMAND + "\nif not a.resume: time.sleep(.12)\n")
        self.manifest.update(workers=[1], repetitions=1)
        self.manifest["faults"] = [{"name": "process-crash", "kind": "kill-process-group", "after_seconds": .04,
                                   "resume_argv": self.manifest["candidate"]["argv"] + ["--resume"]}]
        self.pin()
        result = benchmark(self.root / "manifest.json", self.root / "out", execute=True, run_faults=True)
        self.assertTrue(result["gates"]["fault_recovery"], result)
        self.assertTrue(result["faults"][0]["injected_run"]["fault_injected"])
        self.assertTrue(result["faults"][0]["comparison"]["equal"])


if __name__ == "__main__":
    unittest.main()
