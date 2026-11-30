import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from ci.preserve_local_ner_checkpoint import preserve
from ner_handoff import write_json_atomic, SCHEMA_VERSION


ROOT = Path(__file__).resolve().parents[1]
REQUEST = "a" * 64


class StandaloneNerPreflightTest(unittest.TestCase):
    """Execute the maintained shell gate, including the formerly rejected case."""
    def run_gate(self, **changes):
        workflow = (ROOT / ".github/workflows/relink.yml").read_text()
        start = workflow.index('          if [ -n "$RECOVERY_MODE" ] && [ -z "$LIBRARY_RUN_ID" ]; then')
        end = workflow.index('          if [ -n "$ALLOW_FULL_RELINK" ]; then', start)
        block = "\n".join(line[10:] for line in workflow[start:end].splitlines())
        environment = dict(os.environ, RECOVERY_MODE="1", LIBRARY_RUN_ID="", TARGET="local",
            LOCAL_CHECKPOINT_SOURCE_RUN_ID="", NER_CHECKPOINT_SOURCE_ENGINE_FINGERPRINT="old-engine",
            SNAPSHOT_SHA256="b" * 64, SEFARIA_METADATA_SHA256="c" * 64,
            SEFARIA_TAG_INPUT="pinned-sefaria")
        environment.update(changes)
        return subprocess.run(["bash", "-c", "set -euo pipefail\n" + block],
                              env=environment, capture_output=True, text=True, timeout=5)

    def test_raw_ner_only_recovery_does_not_require_cpu_checkpoint(self):
        result = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_cpu_only_recovery_keeps_the_existing_contract(self):
        result = self.run_gate(LOCAL_CHECKPOINT_SOURCE_RUN_ID="123", NER_CHECKPOINT_SOURCE_ENGINE_FINGERPRINT="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_missing_recovery_evidence_or_any_input_pin_is_rejected(self):
        for changes in ({"NER_CHECKPOINT_SOURCE_ENGINE_FINGERPRINT": ""},
                        {"SNAPSHOT_SHA256": ""}, {"SEFARIA_METADATA_SHA256": ""},
                        {"SEFARIA_TAG_INPUT": ""}, {"TARGET": "server"}):
            with self.subTest(changes=changes):
                self.assertNotEqual(self.run_gate(**changes).returncode, 0)

    def test_preservation_holds_the_host_lease_and_precedes_setup(self):
        workflow = (ROOT / ".github/workflows/relink.yml").read_text()
        backup = workflow.index("python3 ci/preserve_local_ner_checkpoint.py")
        self.assertLess(workflow.index("flock -n 9"), backup)
        self.assertLess(backup, workflow.index("bash ci/setup_stack.sh 9>&-"))


class PreserveNerCheckpointTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source, self.backup = self.root / "active", self.root / "backups" / "before-run"
        self.source.mkdir()
        self.value = dict(schema_version=SCHEMA_VERSION, relink_request_id=REQUEST,
                          engine_fingerprint="old-engine")
        write_json_atomic(self.source / "checkpoint.json", self.value)
        self.shard = self.source / "partial" / "book" / "000000000000.json"
        write_json_atomic(self.shard, {"completed": True})

    def preserve(self):
        preserve(self.source, self.backup, REQUEST, "old-engine")

    def test_atomic_migration_cannot_change_preserved_json_bytes(self):
        self.preserve()
        relative = self.shard.relative_to(self.source)
        self.assertEqual(self.shard.stat().st_ino, (self.backup / relative).stat().st_ino)
        original = (self.backup / "checkpoint.json").read_bytes()
        write_json_atomic(self.source / "checkpoint.json", {**self.value, "engine_fingerprint": "new-engine"})
        write_json_atomic(self.shard, {"completed": "new"})
        self.assertEqual((self.backup / "checkpoint.json").read_bytes(), original)
        self.assertNotEqual(self.shard.read_bytes(), (self.backup / relative).read_bytes())

    def test_missing_checkpoint_or_wrong_attestation_fails_before_copying(self):
        for changes in ({"relink_request_id": "b" * 64}, {"engine_fingerprint": "other"},
                        {"schema_version": True}):
            write_json_atomic(self.source / "checkpoint.json", {**self.value, **changes})
            with self.assertRaisesRegex(RuntimeError, "attested"):
                self.preserve()
            self.assertFalse(self.backup.exists())
        (self.source / "checkpoint.json").unlink()
        with self.assertRaises(RuntimeError):
            self.preserve()
        self.assertFalse(self.backup.exists())

    def test_links_and_overwriting_existing_backups_are_rejected(self):
        link = self.source / "unexpected-link"
        link.symlink_to(self.shard)
        with self.assertRaisesRegex(RuntimeError, "regular"):
            self.preserve()
        link.unlink()
        self.preserve()
        with self.assertRaisesRegex(RuntimeError, "existing"):
            self.preserve()
        self.assertTrue(self.shard.exists())

    def test_missing_source_or_backup_inside_active_tree_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "missing"):
            preserve(self.root / "missing", self.backup, REQUEST, "old-engine")
        with self.assertRaisesRegex(RuntimeError, "outside"):
            preserve(self.source, self.source / "backup", REQUEST, "old-engine")
        self.assertFalse((self.source / "backup").exists())


if __name__ == "__main__":
    unittest.main()
