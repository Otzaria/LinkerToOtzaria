import json
import os
from pathlib import Path
import sys
import tempfile
import tracemalloc
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from raw_ner_cache import DEFAULT_MAX_ENTRY_BYTES, RawNerCache
from stage_identity import build_stage_identities


def empty_result(text):
    return {"entities": []}


class RawNerCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cache = RawNerCache(self.temp.name, "a" * 64, 10000)
        self.texts = ["בראשית א א", "טקסט 😀", ""]
        self.results = [empty_result(text) for text in self.texts]

    def test_new_request_can_reuse_only_identical_normalized_ordered_inputs(self):
        self.assertIsNone(self.cache.get(self.texts))
        self.assertTrue(self.cache.put(self.texts, self.results))
        other_request = RawNerCache(self.temp.name, "a" * 64, 10000)
        self.assertEqual(other_request.get(self.texts), self.results)
        self.assertIsNone(other_request.get(list(reversed(self.texts))))
        self.assertIsNone(other_request.get(self.texts, lang="en"))
        self.assertIsNone(RawNerCache(self.temp.name, "b" * 64).get(self.texts))
        # A consumer must not mutate the immutable cache through a returned object.
        result = self.cache.get(self.texts)
        result.pop()
        self.assertEqual(self.cache.get(self.texts), self.results)

    def test_corruption_duplicate_keys_and_partial_writes_are_misses(self):
        self.cache.put(self.texts, self.results)
        path = next(Path(self.temp.name).glob("*/*/*.json"))
        for raw in (b'{"incomplete":', b'{"results":[],"results":[]}', b"tampered"):
            path.write_bytes(raw)
            self.assertIsNone(self.cache.get(self.texts))
            self.assertTrue(self.cache.put(self.texts, self.results))
            self.assertEqual(self.cache.get(self.texts), self.results)
        self.assertEqual(self.cache.stats["corrupt"], 3)

    def test_digest_and_result_contract_are_both_checked(self):
        self.cache.put(self.texts, self.results)
        path = next(Path(self.temp.name).glob("*/*/*.json"))
        value = json.loads(path.read_text())
        value["results_sha256"] = "c" * 64
        path.write_text(json.dumps(value))
        self.assertIsNone(self.cache.get(self.texts))
        with self.assertRaises((RuntimeError, ValueError)):
            self.cache.put(self.texts, self.results[:-1])
        with self.assertRaises((RuntimeError, ValueError)):
            self.cache.put(["short"], [{"entities": [{"range": [0, 999], "label": "Citation"}]}])

    def test_budget_and_symlink_fail_closed(self):
        self.assertFalse(RawNerCache(self.temp.name, "a" * 64, 1).put(self.texts, self.results))
        self.cache.put(self.texts, self.results)
        path = next(Path(self.temp.name).glob("*/*/*.json"))
        original = path.read_bytes()
        other = Path(self.temp.name) / "elsewhere.json"
        other.write_bytes(original)
        path.unlink()
        path.symlink_to(other)
        self.assertIsNone(self.cache.get(self.texts))
        self.assertFalse(self.cache.put(self.texts, self.results))
        self.assertEqual(other.read_bytes(), original)

    def test_gc_does_not_touch_handoffs_or_fresh_writes(self):
        self.cache.put(self.texts, self.results)
        path = next(Path(self.temp.name).glob("*/*/*.json"))
        foreign = Path(self.temp.name) / "request-handoff"
        foreign.mkdir()
        (foreign / "manifest.json").write_text("{}")
        self.cache.max_bytes = 1
        self.assertEqual(self.cache.prune()["removed"], 0)
        os.utime(path, (1, 1))
        self.assertEqual(self.cache.prune()["removed"], 1)
        self.assertTrue((foreign / "manifest.json").exists())

    def test_small_entry_with_default_20gb_disk_budget_has_small_read_allocation(self):
        cache = RawNerCache(self.temp.name, "d" * 64)
        self.assertTrue(cache.put(self.texts, self.results))
        tracemalloc.start()
        try:
            self.assertEqual(cache.get(self.texts), self.results)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        # This valid envelope is well below 1 KiB. The old read(20 GiB + 1)
        # temporarily allocated the disk budget even though only that file existed.
        self.assertLess(peak, 1024 * 1024)

    def test_oversize_sparse_entry_misses_before_allocating_or_parsing(self):
        cache = RawNerCache(self.temp.name, "e" * 64)
        path = cache._path(cache._key(self.texts, "he"))
        path.parent.mkdir(parents=True)
        with path.open("wb") as stream:
            stream.truncate(DEFAULT_MAX_ENTRY_BYTES + 1)
        tracemalloc.start()
        try:
            self.assertIsNone(cache.get(self.texts))
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 1024 * 1024)
        self.assertEqual(cache.stats["corrupt"], 1)

    def test_entry_limit_bypasses_cache_without_truncating_valid_results(self):
        cache = RawNerCache(self.temp.name, "a" * 64, max_entry_bytes=1)
        self.assertFalse(cache.put(self.texts, self.results))
        self.assertIsNone(cache.get(self.texts))
        self.assertEqual(self.results, [empty_result(text) for text in self.texts])
        for invalid in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                RawNerCache(self.temp.name, "a" * 64, max_entry_bytes=invalid)

    def test_stage_and_bucket_symlinks_cannot_escape_cache_or_gc_foreign_files(self):
        self.cache.put(self.texts, self.results)
        path = self.cache._path(self.cache._key(self.texts, "he"))
        original = path.read_bytes()
        with tempfile.TemporaryDirectory() as foreign_name:
            foreign = Path(foreign_name)
            outside = foreign / path.name
            outside.write_bytes(original)
            os.utime(outside, (1, 1))
            path.unlink()
            path.parent.rmdir()
            path.parent.symlink_to(foreign, target_is_directory=True)
            self.assertIsNone(self.cache.get(self.texts))
            self.cache.max_bytes = 1
            self.assertEqual(self.cache.prune()["removed"], 0)
            self.assertEqual(outside.read_bytes(), original)
            path.parent.unlink()
            path.parent.parent.rmdir()
            path.parent.parent.symlink_to(foreign, target_is_directory=True)
            (foreign / path.parent.name).mkdir()
            (foreign / path.parent.name / path.name).write_bytes(original)
            self.cache.max_bytes = 10000
            self.assertIsNone(self.cache.get(self.texts))
            self.assertFalse(self.cache.put(self.texts, self.results))

    def test_optional_cache_cleanup_failure_does_not_fail_model_output(self):
        with mock.patch("raw_ner_cache.os.replace", side_effect=OSError("disk full")), \
                mock.patch.object(Path, "unlink", side_effect=PermissionError("cleanup unavailable")):
            self.assertFalse(self.cache.put(self.texts, self.results))
        self.assertGreaterEqual(self.cache.stats["errors"], 1)


class StageIdentityTests(unittest.TestCase):
    def stages(self, **changes):
        values = dict(normalization={"code": "n"}, ner={"weights": "m"},
                      resolution={"dump": "d", "code": "c"}, artifact={"contract": 1})
        values.update(changes)
        return build_stage_identities(**values)["fingerprints"]

    def test_dependency_dag_invalidates_only_descendants(self):
        old = self.stages()
        cpu = self.stages(resolution={"dump": "d", "code": "new-c"})
        self.assertEqual(old["ner"], cpu["ner"])
        self.assertNotEqual(old["resolution"], cpu["resolution"])
        self.assertNotEqual(old["artifact"], cpu["artifact"])
        model = self.stages(ner={"weights": "new-m"})
        self.assertEqual(old["normalization"], model["normalization"])
        for stage in ("ner", "resolution", "artifact"):
            self.assertNotEqual(old[stage], model[stage])
        normalized = self.stages(normalization={"code": "new-n"})
        self.assertTrue(all(old[key] != normalized[key] for key in old))
        self.assertEqual(old, self.stages())


if __name__ == "__main__":
    unittest.main()
