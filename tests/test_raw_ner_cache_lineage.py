"""Which older raw NER cache directories may answer for the current producer."""
import copy
import hashlib
import io
import json
import os
from contextlib import redirect_stderr
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from raw_ner_cache import RawNerCache
from stage_identity import (
    CACHE_BOOKKEEPING_SOURCES, build_stage_identities, compatible_cache_stages,
    fingerprint, load_lineage, raw_ner_content_document,
)

REGISTRY = ROOT / "baseline/raw_ner_cache_lineage.json"
EMPTY = {"schema_version": 1, "identities": [], "equivalences": []}


def ner_inputs(**changes):
    value = {
        "language": "he", "input_contract": "batch-v1", "upstream": "gpu-commit",
        "models": {"he_ref_ner": {"wheel_sha256": "w1", "tree_sha256": "t1"}},
        "sources": {"ci/gpu_inference.py": "g1", "ci/gpu_server_microbatch.py": "b1",
                    **{name: "k1" for name in CACHE_BOOKKEEPING_SOURCES}},
        "runtime": {"packages": [["spacy", "3.8.16"]], "accelerator": {"device": "card", "driver": 7}},
        "settings": {"NER_WORKERS": "1", "hash_seed": "26"},
    }
    for path, item in changes.items():
        target = value
        *parents, last = path.split("__")
        for part in parents:
            target = target[part]
        if item is None:
            del target[last.replace("|", "/")]
        else:
            target[last.replace("|", "/")] = item
    return value


def legacy(normalizer="n1", python="py1", **changes):
    """The identity of a directory written before content identities existed."""
    stages = build_stage_identities(
        normalization={"source_sha256": normalizer, "producer_runtime": python}, ner=ner_inputs(**changes),
        resolution={"dump": "d"}, artifact={"contract": 1},
    )["stages"]
    return {"ner": stages["ner"], "normalization": stages["normalization"]}


def name_of(identity):
    return fingerprint(identity.get("ner", identity))


def content(python="py1", **changes):
    return raw_ner_content_document(ner_inputs(**changes), python)


def registry(identities=(), *equivalences):
    return {"schema_version": 1, "identities": list(identities), "equivalences": [
        {"path": path, "from": old, "to": new, "review": "same model calls"}
        for path, old, new in equivalences]}


class CompatibilityTests(unittest.TestCase):
    def test_a_normalizer_source_change_keeps_the_answers(self):
        # Exactly what v45 did: another normalization.py, everything else the same.
        first, second = legacy("n1"), legacy("n2")
        self.assertNotEqual(name_of(first), name_of(second))
        self.assertEqual(compatible_cache_stages(content(), registry([first, second])),
                         [name_of(first), name_of(second)])

    def test_bookkeeping_sources_do_not_decide_an_answer(self):
        for name in CACHE_BOOKKEEPING_SOURCES:
            changed = legacy(**{"sources__" + name.replace("/", "|"): "k2"})
            self.assertEqual(compatible_cache_stages(content(), registry([changed])), [name_of(changed)])

    def test_every_other_difference_is_another_answer(self):
        for changes in (
            {"models__he_ref_ner__wheel_sha256": "w2"}, {"models__he_ref_ner__tree_sha256": "t2"},
            {"upstream": "other"}, {"language": "en"}, {"input_contract": "batch-v2"},
            {"runtime__packages": [["spacy", "3.8.17"]]}, {"runtime__accelerator__device": "other"},
            {"runtime__accelerator__driver": 8}, {"runtime__accelerator__driver": "7"},
            {"settings__NER_WORKERS": "2"}, {"settings__NER_WORKERS": None},
            {"settings__CUPY_NEW": "1"}, {"sources__ci|gpu_inference.py": "g2"},
            {"sources__ci|gpu_inference.py": None}, {"sources__ci|new.py": "x"},
            # The same versions installed from other builds or commits.
            {"python": "py2"},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(compatible_cache_stages(content(), registry([legacy(**changes)])), [])
                self.assertEqual(compatible_cache_stages(content(**changes), registry([legacy()])), [])

    def test_an_unknown_field_is_not_the_same_as_an_unreadable_one(self):
        now = content()
        now["inputs"]["runtime"]["accelerator"]["local_runtime"] = None
        self.assertEqual(compatible_cache_stages(now, registry([legacy()])), [])

    def test_a_parent_that_is_not_the_named_one_is_refused(self):
        mixed = {"ner": legacy("n1")["ner"], "normalization": legacy("n1", python="py2")["normalization"]}
        with self.assertRaisesRegex(ValueError, "do not match"):
            compatible_cache_stages(content(python="py2"), registry([mixed]))

    def test_reviewed_steps_are_exact_directed_and_chain(self):
        path = ["sources", "ci/gpu_inference.py"]
        old, now = legacy(), content(**{"sources__ci|gpu_inference.py": "g3"})
        name = [name_of(old)]
        one, two = (path, "g1", "g2"), (path, "g2", "g3")
        self.assertEqual(compatible_cache_stages(now, registry([old], one, two)), name)
        self.assertEqual(compatible_cache_stages(now, registry([old], one)), [])
        self.assertEqual(compatible_cache_stages(now, registry([old], two)), [])
        self.assertEqual(compatible_cache_stages(now, registry([old], (path, "g3", "g1"))), [])
        elsewhere = ["sources", "ci/gpu_server_microbatch.py"]
        self.assertEqual(compatible_cache_stages(now, registry([old], (elsewhere, "g1", "g3"))), [])
        # A cycle in the registry terminates.
        self.assertEqual(compatible_cache_stages(now, registry([old], one, (path, "g2", "g1"))), [])

    def test_a_new_setting_is_reviewed_from_absent(self):
        now = content(settings__LINKER_NER_LANES="2")
        step = (["settings", "LINKER_NER_LANES"], None, "2")
        self.assertEqual(compatible_cache_stages(now, registry([legacy()])), [])
        self.assertEqual(compatible_cache_stages(now, registry([legacy()], step)), [name_of(legacy())])
        self.assertEqual(compatible_cache_stages(content(settings__LINKER_NER_LANES="3"),
                                                 registry([legacy()], step)), [])

    def test_one_reviewed_difference_does_not_excuse_another(self):
        now = content(**{"sources__ci|gpu_inference.py": "g2", "models__he_ref_ner__wheel_sha256": "w2"})
        step = (["sources", "ci/gpu_inference.py"], "g1", "g2")
        self.assertEqual(compatible_cache_stages(now, registry([legacy()], step)), [])


class DirectoryDiscoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def store(self, document, name=None, age=0):
        path = self.root / (name or fingerprint(document)) / "identity.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(document))
        os.utime(path, (1_000_000 - age, 1_000_000 - age))
        return path.parent.name

    def test_identities_on_disk_are_compared_newest_first(self):
        step = (["sources", "ci/gpu_inference.py"], "g1", "g2")
        step0 = (["sources", "ci/gpu_inference.py"], "g0", "g1")
        older = self.store(content(**{"sources__ci|gpu_inference.py": "g0"}), age=50)
        newer = self.store(content())
        other = self.store(content(upstream="other"))
        now = content(**{"sources__ci|gpu_inference.py": "g2"})
        self.store(now)
        found = compatible_cache_stages(now, registry([legacy()], step0, step), self.root)
        self.assertEqual(found, [newer, older, name_of(legacy())])
        self.assertNotIn(other, found)
        self.assertNotIn(fingerprint(now), found)

    def test_a_directory_cannot_claim_another_identity(self):
        self.store(content(), name="b" * 64)
        broken = self.root / ("c" * 64)
        broken.mkdir()
        (broken / "identity.json").write_text("{")
        (self.root / ("d" * 64)).mkdir()
        self.store(content(settings__X="1"), name="not-a-stage")
        real = self.root / "elsewhere"
        real.mkdir()
        (real / "identity.json").write_text(json.dumps(content(settings__Y="1")))
        (self.root / fingerprint(content(settings__Y="1"))).symlink_to(real, target_is_directory=True)
        with redirect_stderr(io.StringIO()) as messages:
            self.assertEqual(compatible_cache_stages(content(upstream="x"), EMPTY, self.root), [])
        self.assertIn("does not hash", messages.getvalue())

    def run_cli(self, document, lineage):
        stack = self.root / "stage_fingerprints.json"
        stack.write_text(json.dumps({"raw_ner_content": document}))
        table = self.root / "lineage.json"
        table.write_text(json.dumps(lineage))
        return subprocess.run([sys.executable, str(ROOT / "src/stage_identity.py"), "--identity", str(stack),
            "--lineage", str(table), "--cache-dir", str(self.root / "cache")], text=True, capture_output=True)

    def test_command_line_reports_and_records(self):
        done = self.run_cli(content(), registry([legacy()]))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, f"{fingerprint(content())},{name_of(legacy())}\n")
        saved = self.root / "cache" / fingerprint(content()) / "identity.json"
        self.assertEqual(json.loads(saved.read_text()), content())
        # The next identity finds this directory by itself.
        now = content(**{"sources__ci|gpu_inference.py": "g2"})
        done = self.run_cli(now, registry([], (["sources", "ci/gpu_inference.py"], "g1", "g2")))
        self.assertEqual(done.stdout, f"{fingerprint(now)},{fingerprint(content())}\n")
        # Alone, the comma still separates the own stage from an empty list.
        done = self.run_cli(content(upstream="other"), EMPTY)
        self.assertEqual(done.stdout, fingerprint(content(upstream="other")) + ",\n")

    def test_workflow_step_hands_both_values_to_the_producer(self):
        workflow = (ROOT / ".github/workflows/relink.yml").read_text(encoding="utf-8")
        start = workflow.index('if [ -n "$LINKER_RAW_NER_CACHE_DIR" ]; then')
        step = workflow[start:workflow.index("CHECKPOINT_ARGS=()", start)]
        (self.root / "stack").mkdir()
        (self.root / "baseline").mkdir()
        (self.root / "src").symlink_to(ROOT / "src", target_is_directory=True)
        (self.root / "stack/stage_fingerprints.json").write_text(json.dumps({"raw_ner_content": content()}))
        own, old = fingerprint(content()), name_of(legacy())
        for lineage, cache, expected in (
            (registry([legacy()]), "cache", f"{own}|{old}"), (EMPTY, "cache", f"{own}|"), (EMPTY, "", "unset|unset"),
        ):
            (self.root / "baseline/raw_ner_cache_lineage.json").write_text(json.dumps(lineage))
            done = subprocess.run(["bash", "-c", "set -euo pipefail\n" + step +
                'echo "${LINKER_NER_STAGE_FINGERPRINT-unset}|${LINKER_RAW_NER_CACHE_COMPATIBLE-unset}"'],
                cwd=self.root, text=True, capture_output=True,
                env={"PATH": os.environ["PATH"], "LINKER_RAW_NER_CACHE_DIR": cache and str(self.root / cache)})
            self.assertEqual((done.returncode, done.stdout.strip()), (0, expected), done.stderr)
        # Nothing to resolve with is an error, not an empty identity.
        (self.root / "baseline/raw_ner_cache_lineage.json").write_text("{}")
        done = subprocess.run(["bash", "-c", "set -euo pipefail\n" + step], cwd=self.root, capture_output=True,
            env={"PATH": os.environ["PATH"], "LINKER_RAW_NER_CACHE_DIR": str(self.root / "cache")})
        self.assertNotEqual(done.returncode, 0)


class RegistryTests(unittest.TestCase):
    def load(self, value):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "registry.json"
            path.write_text(json.dumps(value))
            return load_lineage(path)

    def test_only_sources_and_settings_can_be_reviewed(self):
        self.load(registry([legacy()], (["settings", "A"], None, "1")))
        for path in (["models", "he_ref_ner", "wheel_sha256"], ["runtime", "packages"], ["python_runtime"], ["upstream"], [], "settings"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.load(registry([], (path, "a", "b")))

    def test_malformed_registry_is_refused(self):
        good = registry([legacy()], (["settings", "A"], None, "1"))
        for change in (
            lambda v: v.update(extra=1), lambda v: v.update(schema_version=2),
            lambda v: v["equivalences"][0].update(review=" "), lambda v: v["equivalences"][0].update(to=None),
            lambda v: v["equivalences"][0].pop("from"), lambda v: v["identities"][0]["ner"].update(stage="resolution"),
            lambda v: v["identities"][0]["ner"]["inputs"].pop("runtime"),
            lambda v: v["identities"][0].pop("normalization"), lambda v: v["identities"].append("text"),
        ):
            value = copy.deepcopy(good)
            change(value)
            with self.assertRaises(ValueError):
                self.load(value)

    def test_committed_identities_prove_their_directories_and_cover_head(self):
        """The two libraries computed under v44 and v45 stay readable at HEAD.

        When answers really change (new models, another runtime or inference code), the
        old identities are of no more use: remove them from the registry.
        """
        lineage = load_lineage(REGISTRY)
        self.assertEqual([name_of(document) for document in lineage["identities"]], [
            "366bcc874af97ae02890b7410764d455d61c43b6ff2bc12cfb7eb0f90e1b5708",
            "f74de582cc518e93a3ea6335ecdbe043321452b135621381ae7103c8cc1fdf7c",
        ])
        inputs = copy.deepcopy(lineage["identities"][0]["ner"]["inputs"])
        python = lineage["identities"][0]["normalization"]["inputs"]["producer_runtime"]
        for name in inputs["sources"]:
            inputs["sources"][name] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
        self.assertEqual(len(compatible_cache_stages(raw_ner_content_document(inputs, python), lineage)), 2,
                         "inference sources changed: review them in baseline/raw_ner_cache_lineage.json")
        # As target=local runs it; another lane count has not been reviewed.
        for lanes, expected in (("2", 2), ("3", 0)):
            inputs["settings"].update(LINKER_NER_LANES=lanes, CUPY_GPU_MEMORY_LIMIT="70%")
            self.assertEqual(len(compatible_cache_stages(raw_ner_content_document(inputs, python), lineage)), expected)


class CompatibleReadTests(unittest.TestCase):
    TEXTS = ["בראשית א א", "טקסט 😀", ""]
    RESULTS = [{"entities": [{"label": "x", "range": [0, 4]}]}, {"entities": []}, {"entities": []}]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name
        self.old = RawNerCache(self.root, "a" * 64)
        self.assertTrue(self.old.put(self.TEXTS, self.RESULTS))

    def test_hit_is_served_and_moved_forward(self):
        cache = RawNerCache(self.root, "c" * 64, compatible=["b" * 64, "a" * 64])
        self.assertEqual(cache.get(self.TEXTS), self.RESULTS)
        self.assertEqual({k: cache.stats[k] for k in ("hits", "misses", "migrated", "writes", "migrated_texts")},
                         {"hits": 1, "misses": 0, "migrated": 1, "writes": 1, "migrated_texts": 3})
        # Now it stands on its own, byte for byte what this stage would have written.
        alone = RawNerCache(self.root, "c" * 64)
        self.assertEqual(alone.get(self.TEXTS), self.RESULTS)
        with tempfile.TemporaryDirectory() as other:
            RawNerCache(other, "c" * 64).put(self.TEXTS, self.RESULTS)
            self.assertEqual(*[next((Path(root) / ("c" * 64)).glob("*/*.json")).read_bytes()
                               for root in (self.root, other)])
        self.assertEqual(self.old.get(self.TEXTS), self.RESULTS)

    def test_other_texts_order_or_language_never_hit(self):
        cache = RawNerCache(self.root, "c" * 64, compatible=["a" * 64])
        for texts, lang in ((self.TEXTS[::-1], "he"), (self.TEXTS[:2], "he"), (self.TEXTS, "en"),
                            ([self.TEXTS[0] + " ", *self.TEXTS[1:]], "he")):
            self.assertIsNone(cache.get(texts, lang))
        self.assertEqual((cache.stats["misses"], cache.stats["migrated"]), (4, 0))
        self.assertIsNone(RawNerCache(self.root, "c" * 64).get(self.TEXTS))

    def test_damaged_old_entry_is_a_miss_and_the_next_directory_is_asked(self):
        path = next((Path(self.root) / ("a" * 64)).glob("*/*.json"))
        value = json.loads(path.read_text())
        value["results"][0]["entities"][0]["range"] = [0, 5]
        path.write_text(json.dumps(value))
        cache = RawNerCache(self.root, "c" * 64, compatible=["a" * 64, "b" * 64])
        self.assertIsNone(cache.get(self.TEXTS))
        self.assertEqual((cache.stats["corrupt"], cache.stats["misses"], cache.stats["writes"]), (1, 1, 0))
        RawNerCache(self.root, "b" * 64).put(self.TEXTS, self.RESULTS)
        self.assertEqual(cache.get(self.TEXTS), self.RESULTS)

    def test_disabled_cache_and_bad_stage_lists(self):
        cache = RawNerCache(self.root, "c" * 64, 0, compatible=["a" * 64])
        self.assertIsNone(cache.get(self.TEXTS))
        self.assertEqual(cache.stats["misses"], 1)
        for compatible in (["short"], ["c" * 64], ["a" * 64, "a" * 64]):
            with self.assertRaises(ValueError):
                RawNerCache(self.root, "c" * 64, compatible=compatible)


if __name__ == "__main__":
    unittest.main()
