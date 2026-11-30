import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
import precompute_ner as producer
from linker_artifact import BookKey
from link_books import claim_id
from ner_handoff import load_json_strict, write_json_atomic


class ProducerJournalTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.book = BookKey("Source", "ספר")
        self.cid = claim_id(self.book)
        for name in ("partial", "ner-data", "done", "claims", "worker-heartbeats"):
            (self.root / name).mkdir()
        self.partial = self.root / "partial" / self.cid
        self.partial.mkdir()
        (self.root / "claims" / self.cid).mkdir()
        self.hb = self.root / "worker-heartbeats" / "test"
        self.hb.touch()
        self.args = SimpleNamespace(ner_url="unused", worker_label="test")
        self.normalizer = SimpleNamespace(_normalize_input=lambda values: values)
        self.lines = [(i, "אב גד", None) for i in range(3)]
        self.layout = ((0, 3),)
        self.source_hash = "a" * 16

    def validate(self):
        return producer._validate_partial_book(self.root, self.book, self.source_hash, self.layout)

    def run_layout(self, descriptors=()):
        with patch.object(producer, "transport_batches", lambda lines, selected: ((i, [line]) for i, line in enumerate(lines))):
            return producer._produce_layout(self.args, self.normalizer, self.book, self.source_hash,
                self.lines, self.layout, self.root, self.hb, list(descriptors))

    def test_header_written_once_and_recovery_skips_committed_batches(self):
        responses = Mock(return_value=[{"entities": []}])
        real_commit = producer._commit_partial_batch
        def commit_then_crash(directory, descriptor):
            real_commit(directory, descriptor)
            if descriptor["batch_start"] == 1:
                raise SystemExit("simulated kill after durable descriptor")
        with patch.object(producer, "_recognize_batch", responses), \
                patch.object(producer, "_commit_partial_batch", commit_then_crash):
            with self.assertRaises(SystemExit):
                self.run_layout()
        header = (self.partial / "partial_manifest.json").read_bytes()
        manifest = self.validate()
        self.assertEqual([item["batch_start"] for item in manifest["batches"]], [0, 1])
        self.assertEqual(load_json_strict(self.partial / "partial_manifest.json")["batches"], [])
        responses.reset_mock()
        with patch.object(producer, "_recognize_batch", responses):
            descriptors, eligible, found = self.run_layout(manifest["batches"])
        self.assertEqual(responses.call_count, 1)
        self.assertEqual([item["batch_start"] for item in descriptors], [0, 1, 2])
        self.assertEqual((self.partial / "partial_manifest.json").read_bytes(), header)
        self.assertEqual((eligible, found), (3, False))

    def test_uncommitted_shard_is_recomputed_and_corrupt_commit_fails(self):
        responses = Mock(return_value=[{"entities": []}])
        with patch.object(producer, "_recognize_batch", responses), \
                patch.object(producer, "_commit_partial_batch", side_effect=SystemExit("before commit")):
            with self.assertRaises(SystemExit):
                self.run_layout()
        self.assertTrue((self.partial / "000000000000.json").exists())
        self.assertEqual(self.validate()["batches"], [])
        with patch.object(producer, "_recognize_batch", responses):
            self.run_layout()
        self.assertEqual(responses.call_count, 4)
        (self.partial / "000000000000.json").write_bytes(b"corrupt")
        with self.assertRaisesRegex(RuntimeError, "digest mismatch"):
            self.validate()

    def test_duplicate_journal_sequence_and_unknown_version_fail_closed(self):
        with patch.object(producer, "_recognize_batch", return_value=[{"entities": []}]):
            self.run_layout()
        first = load_json_strict(self.partial / "batch-commits" / "000000000000.json")
        write_json_atomic(self.partial / "batch-commits" / "000000000099.json", first)
        with self.assertRaisesRegex(RuntimeError, "sequence mismatch"):
            self.validate()
        (self.partial / "batch-commits" / "000000000099.json").unlink()
        header = load_json_strict(self.partial / "partial_manifest.json")
        header["journal_version"] = True
        write_json_atomic(self.partial / "partial_manifest.json", header)
        with self.assertRaisesRegex(RuntimeError, "journal version"):
            self.validate()

    def test_legacy_prefix_migrates_without_reinference(self):
        with patch.object(producer, "_recognize_batch", return_value=[{"entities": []}]):
            descriptors, _, _ = self.run_layout()
        import shutil
        shutil.rmtree(self.partial / "batch-commits")
        header = load_json_strict(self.partial / "partial_manifest.json")
        del header["journal_version"]
        header["batches"] = descriptors[:2]
        write_json_atomic(self.partial / "partial_manifest.json", header)
        validated = self.validate()
        with patch.object(producer, "_recognize_batch", return_value=[{"entities": []}]) as infer:
            self.run_layout(validated["batches"])
        self.assertEqual(infer.call_count, 1)
        self.assertEqual(len(self.validate()["batches"]), 3)

    def test_conflicting_immutable_commit_is_not_overwritten(self):
        with patch.object(producer, "_recognize_batch", return_value=[{"entities": []}]):
            descriptors, _, _ = self.run_layout()
        changed = {**descriptors[0], "sha256": "b" * 64}
        with self.assertRaisesRegex(RuntimeError, "conflicting immutable"):
            producer._commit_partial_batch(self.partial, changed)
        self.assertEqual(self.validate()["batches"][0], descriptors[0])


class ProducerTransportLifecycleTest(unittest.TestCase):
    def test_cache_pruned_at_driver_boundaries_only(self):
        cache = Mock()
        child = Mock(returncode=0)
        child.poll.return_value = 0
        with tempfile.TemporaryDirectory() as temporary:
            args = SimpleNamespace(output=temporary, snapshot="snapshot", plan="plan", workers=1,
                deadline_seconds=None, relink_request_id="a" * 64, engine_fingerprint="engine", ner_url="gpu")
            with patch.object(producer, "_load_plan", return_value=({"changed": []}, [], {}, {})), \
                    patch.object(producer, "_prepare_root", return_value=Path(temporary)), \
                    patch.object(producer, "_raw_cache", return_value=cache), \
                    patch.object(producer.subprocess, "Popen", return_value=child), \
                    patch.object(producer, "finalize", return_value=0):
                self.assertEqual(producer.driver(args), 0)
            self.assertEqual(cache.prune.call_count, 2)

    def test_worker_persists_cache_metrics_and_closes_transport(self):
        cache = SimpleNamespace(stats={"hits": 4, "misses": 2})
        session, con = Mock(), Mock()
        with tempfile.TemporaryDirectory() as temporary:
            args = SimpleNamespace(output=temporary, snapshot="unused", worker_label="w01")
            with patch.object(producer, "_load_plan", return_value=({"changed": []}, [], {}, {})), \
                    patch.object(producer, "build_producer_normalizer"), \
                    patch.object(producer.sqlite3, "connect", return_value=con), \
                    patch.object(producer, "validate_snapshot_contract"), \
                    patch.object(producer, "_largest_books_first", return_value=[]), \
                    patch.object(producer, "_RAW_CACHE", cache), \
                    patch.object(producer, "_HTTP_SESSION", session):
                self.assertEqual(producer.worker(args), 0)
            metrics = load_json_strict(Path(temporary) / "cache-metrics/w01.json")
            self.assertEqual((metrics["hits"], metrics["misses"]), (4, 2))
            session.close.assert_called_once()
            con.close.assert_called_once()

    def test_session_reused_and_replaced_after_fork(self):
        sessions = [Mock(), Mock()]
        requests = SimpleNamespace(Session=Mock(side_effect=sessions))
        with patch.dict(sys.modules, {"requests": requests}), \
                patch.object(producer, "_HTTP_SESSION", None), patch.object(producer, "_HTTP_SESSION_KEY", None), \
                patch.object(producer.os, "getpid", side_effect=[1, 1, 2]):
            self.assertIs(producer._http_session(), sessions[0])
            self.assertIs(producer._http_session(), sessions[0])
            self.assertIs(producer._http_session(), sessions[1])
        self.assertEqual(requests.Session.call_count, 2)
        sessions[0].close.assert_called_once()

    def test_wrong_live_engine_fails_without_retry_or_model_probe(self):
        response = Mock(text=json.dumps({"ready": True, "inference_thread_alive": True,
                                         "service_identity": "wrong"}))
        session = Mock()
        session.get.return_value = response
        with patch.object(producer, "_http_session", return_value=session), \
                patch.dict(os.environ, {"LINKER_NER_SERVICE_ID": "expected"}), \
                patch.object(producer.time, "sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "identity"):
                producer._wait_for_ner("http://gpu", "test")
        session.post.assert_not_called()
        sleep.assert_not_called()

    def test_cache_hit_never_calls_gpu_and_miss_checks_once(self):
        cache = Mock()
        empty = [{"entities": []}]
        cache.get.side_effect = [empty, None, None]
        with patch.object(producer, "_raw_cache", return_value=cache), \
                patch.object(producer, "_wait_for_ner") as ready, \
                patch.object(producer, "_post_bulk", return_value=empty) as post, \
                patch.dict(producer._READY_UNTIL, {}, clear=True):
            self.assertEqual(producer._recognize_batch("gpu", ["אב"], "test"), empty)
            ready.assert_not_called()
            post.assert_not_called()
            producer._recognize_batch("gpu", ["אב"], "test")
            producer._recognize_batch("gpu", ["גד"], "test")
            ready.assert_called_once()
            self.assertEqual(cache.put.call_count, 2)


if __name__ == "__main__":
    unittest.main()
