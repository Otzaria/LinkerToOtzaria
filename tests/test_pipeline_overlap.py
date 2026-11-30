import importlib.util
from contextlib import closing
import os
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "src"))
spec = importlib.util.spec_from_file_location("overlap", ROOT / "scripts/benchmark_pipeline_overlap.py")
overlap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(overlap)
import precompute_ner as producer
import incremental
from linker_artifact import BookKey
from ner_handoff import SCHEMA_VERSION, load_json_strict, sha256_file, write_json_atomic


class OverlapSchedulerTest(unittest.TestCase):
    def test_count_and_bytes_backpressure_and_cancellation(self):
        cancel = threading.Event()
        queue = overlap.ReadyQueue(2, 10, cancel)
        queue.put("first", 7)
        entered, done = threading.Event(), threading.Event()
        def put():
            entered.set()
            queue.put("second", 4)
            done.set()
        thread = threading.Thread(target=put)
        thread.start()
        self.assertTrue(entered.wait(1))
        self.assertFalse(done.wait(.02))
        self.assertEqual(queue.get(), "first")
        self.assertTrue(done.wait(1))
        thread.join()
        self.assertLessEqual(queue.high_bytes, 10)
        self.assertLessEqual(queue.high_count, 2)
        with self.assertRaisesRegex(RuntimeError, "byte budget"):
            queue.put("oversize", 11)
        cancel.set()
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            queue.put("cancelled", 1)

    def test_sequential_and_overlap_preserve_fixed_group_order(self):
        outputs = []
        for mode in ("sequential", "overlap"):
            seen = []
            def produce(group, cancel):
                seen.append(("produce", group))
                return group, 2
            def consume(group, cancel):
                seen.append(("consume", group))
                return f"book-{group}"
            result = overlap.schedule(list(range(12)), produce, consume, mode=mode,
                max_ready_groups=1, max_ready_bytes=2, cancel=threading.Event())
            outputs.append(result["completed_groups"])
            if mode == "sequential":
                self.assertEqual(seen[:12], [("produce", i) for i in range(12)])
            else:
                self.assertLessEqual(result["ready_queue_high_groups"], 1)
                self.assertLessEqual(result["ready_queue_high_bytes"], 2)
        self.assertEqual(outputs[0], outputs[1])

    def test_producer_kill_or_consumer_failure_prevents_final_barrier(self):
        for failed_stage in ("producer", "consumer"):
            cancel = threading.Event()
            def produce(group, stopped):
                if failed_stage == "producer" and group == 1:
                    raise RuntimeError("killed producer")
                return group, 1
            def consume(group, stopped):
                if failed_stage == "consumer":
                    raise RuntimeError("failed consumer")
                return group
            with self.assertRaisesRegex(RuntimeError, "producer|consumer"):
                overlap.schedule(list(range(5)), produce, consume, mode="overlap",
                    max_ready_groups=1, max_ready_bytes=1, cancel=cancel)
            self.assertTrue(cancel.is_set())

    def test_inherited_real_lease_and_killed_child(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "host.lock"
            with path.open("a") as lease, overlap.inherited_lease(path, lease.fileno()):
                with self.assertRaisesRegex(RuntimeError, "exited"):
                    overlap.run_command([sys.executable, "-c", "import os,signal; os.kill(os.getpid(), signal.SIGKILL)"],
                        Path(temporary) / "child.log", threading.Event(), lease.fileno(), dict(os.environ))
                # A child failure never releases the parent's exclusive lease.
                with path.open("a") as other:
                    with self.assertRaises(BlockingIOError):
                        overlap.fcntl.flock(other, overlap.fcntl.LOCK_EX | overlap.fcntl.LOCK_NB)
            wrong = Path(temporary) / "wrong.lock"
            wrong.touch()
            with path.open("a") as lease:
                with self.assertRaisesRegex(RuntimeError, "different file"):
                    with overlap.inherited_lease(wrong, lease.fileno()):
                        pass

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "waitid"),
                         "real orphan identity/cleanup uses Linux WNOWAIT and /proc")
    def test_orphan_ignoring_term_cannot_keep_lease_after_dead_or_cancelled_master(self):
        for killed in (True, False):
            with self.subTest(killed_master=killed), tempfile.TemporaryDirectory() as temporary:
                path, ready = Path(temporary) / "host.lock", Path(temporary) / "worker.pid"
                cancel = threading.Event()
                code = f"""
import os, signal, time
from pathlib import Path
ready = Path({str(ready)!r})
worker = os.fork()
if worker == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    ready.write_text(str(os.getpid()))
    time.sleep(60)
    os._exit(0)
while not ready.exists():
    time.sleep(.01)
if {killed!r}:
    os.kill(os.getpid(), signal.SIGKILL)
time.sleep(60)
"""
                def stop_after_worker_ready():
                    deadline = time.monotonic() + 5
                    while not ready.exists() and time.monotonic() < deadline:
                        time.sleep(.01)
                    if not killed:
                        cancel.set()
                monitor = threading.Thread(target=stop_after_worker_ready)
                monitor.start()
                try:
                    with path.open("a") as lease, overlap.inherited_lease(path, lease.fileno()):
                        with self.assertRaisesRegex(RuntimeError, "exited|cancelled"):
                            overlap.run_command([sys.executable, "-c", code], Path(temporary) / "child.log",
                                cancel, lease.fileno(), dict(os.environ), terminate_grace_seconds=.15)
                    # Once the coordinator releases its descriptor, no orphan may
                    # continue holding that same open description of the lease.
                    with path.open("a") as probe:
                        deadline = time.monotonic() + 2
                        while True:
                            try:
                                overlap.fcntl.flock(probe, overlap.fcntl.LOCK_EX | overlap.fcntl.LOCK_NB)
                                break
                            except BlockingIOError:
                                if time.monotonic() >= deadline:
                                    self.fail("orphan retained the host lease after bounded group cleanup")
                                time.sleep(.01)
                finally:
                    monitor.join(timeout=6)
                    if ready.exists():
                        try:
                            os.kill(int(ready.read_text()), signal.SIGKILL)
                        except ProcessLookupError:
                            pass

    def test_leader_is_not_reaped_before_authenticated_group_cleanup(self):
        with tempfile.TemporaryDirectory() as temporary:
            events = []
            process = SimpleNamespace(pid=12345, returncode=None,
                poll=Mock(side_effect=AssertionError("ordinary poll would release PID ownership")),
                wait=Mock(side_effect=lambda **kwargs: events.append("reap")))
            def cleanup(group, grace, log):
                self.assertIsNone(process.returncode)
                self.assertIs(group["proc"], process)
                self.assertEqual(group["pgid"], process.pid)
                self.assertEqual(group["token"], popen.call_args.kwargs["env"]["LINKER_ENGINE_SESSION_TOKEN"])
                events.append("verified cleanup")
                return True
            environment = {"EXISTING": "preserved"}
            with patch.object(overlap.subprocess, "Popen", return_value=process) as popen, \
                    patch.object(overlap, "_poll_engine_without_reaping", return_value=0), \
                    patch.object(overlap, "_terminate_owned_group", side_effect=cleanup):
                overlap.run_command(["unused"], Path(temporary) / "child.log",
                    threading.Event(), 9, environment)
            self.assertEqual(events, ["verified cleanup", "reap"])
            self.assertEqual(environment, {"EXISTING": "preserved"})
            self.assertEqual(popen.call_args.kwargs["env"]["EXISTING"], "preserved")
            process.poll.assert_not_called()

    def test_unverified_reused_group_is_never_signalled(self):
        with tempfile.TemporaryDirectory() as temporary:
            process = SimpleNamespace(pid=12345, returncode=0, wait=Mock())
            with patch.object(overlap.subprocess, "Popen", return_value=process), \
                    patch.object(overlap, "_poll_engine_without_reaping", return_value=0), \
                    patch.object(incremental, "_process_group_members", return_value=([], [12346])), \
                    patch.object(os, "killpg") as signal_group:
                with self.assertRaisesRegex(RuntimeError, "refusing to signal.*unverified"):
                    overlap.run_command(["unused"], Path(temporary) / "child.log",
                        threading.Event(), 9, {})
            signal_group.assert_not_called()
            process.wait.assert_not_called()

    def test_combined_budget_rejects_overcommit(self):
        value = dict(cpu_slots=5, model_cpu_slots=1, memory_bytes=100,
            host_reserve_bytes=10, model_bytes=10, mongo_bytes=10,
            producer_worker_bytes=5, resolver_worker_bytes=20, resolver_master_bytes=10)
        self.assertEqual(overlap.validate_budget(value, 2, 2)["reserved_memory_bytes"], 90)
        for changed in ({**value, "cpu_slots": 4}, {**value, "memory_bytes": 89}):
            with self.assertRaisesRegex(RuntimeError, "exceed"):
                overlap.validate_budget(changed, 2, 2)


class FrozenHandoffTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.snapshot = self.root / "snapshot.db"
        self.book = BookKey("Source", "ספר")
        with closing(sqlite3.connect(self.snapshot)) as con, con:
            con.execute("CREATE TABLE lines_snapshot_meta(key TEXT, value TEXT)")
            con.executemany("INSERT INTO lines_snapshot_meta VALUES (?,?)", [("schema_version", "2"), ("context_policy", "explicit-relative-v1")])
            con.execute("CREATE TABLE lines_snapshot(source_name TEXT, canonical_he_title TEXT, line_index INTEGER, content TEXT, context_ref TEXT)")
            con.executemany("INSERT INTO lines_snapshot VALUES (?,?,?,?,?)", [("Source", "ספר", 0, "אב גד", None), ("Source", "ספר", 1, "דה וז", "ספר א")])
        self.plan = dict(schema_version=SCHEMA_VERSION, relink_request_id="a" * 64,
            snapshot_sha256=sha256_file(self.snapshot), changelog_sha256=None, engine_fingerprint="engine",
            changed=[{**self.book.to_dict(), "ner_ranges": [[0, 2]]}], removed=[],
            current_books=[{**self.book.to_dict(), "hash": "b" * 16}])
        write_json_atomic(self.root / "plan.json", self.plan)
        self.args = SimpleNamespace(snapshot=str(self.snapshot), plan=str(self.root / "plan.json"),
            output=str(self.root / "produced"), relink_request_id="a" * 64, engine_fingerprint="engine",
            checkpoint_engine_fingerprint=None, ner_url="unused", worker_label="test")
        self.normalizer = SimpleNamespace(_normalize_input=lambda texts: texts)
        produced = producer._prepare_root(self.args, [self.book], {("Source", "ספר"): "b" * 16}, {("Source", "ספר"): ((0, 2),)})
        hb = produced / "worker-heartbeats/test"
        hb.touch()
        (produced / "claims" / producer.claim_id(self.book)).mkdir()
        with closing(sqlite3.connect(self.snapshot)) as con, con, patch.object(producer, "_recognize_batch", return_value=[{"entities": []}, {"entities": []}]):
            producer._produce_book(self.args, self.normalizer, con, self.book, "b" * 16, ((0, 2),), produced, hb)
        producer.finalize(self.args)

    def freeze(self):
        return overlap.freeze_group(self.root / "produced", self.root / "frozen", self.plan,
            self.snapshot, self.normalizer, 100000)

    def test_frozen_copy_survives_later_source_mutation(self):
        size = self.freeze()
        self.assertGreater(size, 0)
        relative = load_json_strict(self.root / "produced/ner_manifest.json")["books"][0]["manifest_path"]
        frozen = (self.root / "frozen" / relative).read_bytes()
        (self.root / "produced" / relative).write_bytes(b"corrupt")
        self.assertEqual((self.root / "frozen" / relative).read_bytes(), frozen)

    def test_snapshot_connection_is_closed_after_success_or_validation_failure(self):
        connect = sqlite3.connect
        for failed in (False, True):
            with self.subTest(validation_failure=failed):
                frozen = self.root / "frozen"
                if frozen.exists():
                    overlap.shutil.rmtree(frozen)
                opened = []
                def tracked_connect(*args, **kwargs):
                    con = connect(*args, **kwargs)
                    opened.append(con)
                    return con
                with patch.object(overlap.sqlite3, "connect", side_effect=tracked_connect), \
                        patch.object(overlap, "validate_snapshot_contract", side_effect=RuntimeError("validation failed") if failed else None):
                    if failed:
                        with self.assertRaisesRegex(RuntimeError, "validation failed"):
                            self.freeze()
                    else:
                        self.freeze()
                self.assertEqual(len(opened), 1)
                with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
                    opened[0].execute("SELECT 1")

    def test_corruption_and_digest_consistent_missing_coverage_fail(self):
        manifest = load_json_strict(self.root / "produced/ner_manifest.json")
        descriptor = manifest["books"][0]
        path = self.root / "produced" / descriptor["manifest_path"]
        book = load_json_strict(path)
        shard = self.root / "produced" / book["batches"][0]["path"]
        old = shard.read_bytes()
        shard.write_bytes(b"corrupt")
        with self.assertRaisesRegex(RuntimeError, "mismatch"):
            self.freeze()
        shard.write_bytes(old)
        book["batches"] = []
        descriptor["size"], descriptor["sha256"] = write_json_atomic(path, book)
        write_json_atomic(self.root / "produced/ner_manifest.json", manifest)
        with self.assertRaisesRegex(RuntimeError, "missing a snapshot batch"):
            self.freeze()
        self.assertFalse((self.root / "frozen").exists())


class FinalBarrierTest(unittest.TestCase):
    def test_cache_pruning_requires_verified_lease_and_cannot_hide_primary_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.json"
            cache = SimpleNamespace(prune=lambda: (_ for _ in ()).throw(RuntimeError("cleanup exploded")))
            for verified in (False, True):
                report = {"complete": False, "error": "primary child failure"}
                with patch.object(overlap.signal, "signal") as restore:
                    error = overlap.finish_report(report, path, threading.Event(), {signal.SIGTERM: signal.SIG_DFL}, cache, verified)
                    restore.assert_called_once_with(signal.SIGTERM, signal.SIG_DFL)
                recorded = load_json_strict(path)
                self.assertEqual(recorded["error"], "primary child failure")
                self.assertEqual("cache_cleanup_error" in recorded, verified)
                self.assertEqual(error is not None, verified)
            report = {"complete": True}
            self.assertIsNotNone(overlap.finish_report(report, path, threading.Event(), {}, cache, True))
            self.assertFalse(load_json_strict(path)["complete"])

    def test_unplanned_result_and_changed_input_prevent_final_barrier(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            books = [{"source_name": "Source", "canonical_he_title": "ספר"}]
            inventory = overlap.artifact_inventory(root, books)
            self.assertEqual(list(inventory.values()), [None])
            (root / "unplanned.jsonl").write_text("unexpected")
            with self.assertRaisesRegex(RuntimeError, "unplanned"):
                overlap.artifact_inventory(root, books)
            paths = {key: root / key for key in ("plan", "snapshot", "runtime")}
            for path in paths.values():
                path.write_bytes(b"pinned")
            identities = {key: sha256_file(path) for key, path in paths.items()}
            overlap.verify_input_hashes(paths, identities)
            for path in paths.values():
                path.write_bytes(b"changed")
                with self.assertRaisesRegex(RuntimeError, "input changed"):
                    overlap.verify_input_hashes(paths, identities)
                path.write_bytes(b"pinned")


if __name__ == "__main__":
    unittest.main()
