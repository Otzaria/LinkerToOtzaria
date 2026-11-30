import json
from pathlib import Path
import tempfile
import unittest
from ci.relink_profile import load_profile


class RelinkProfileTests(unittest.TestCase):
    def test_hosts_keep_independent_qualified_budgets(self):
        local, oracle, server = map(load_profile, ("local", "oracle", "server"))
        self.assertEqual([local["workers"], oracle["workers"], server["workers"]], [12, 2, 3])
        self.assertTrue(local["pool"])
        self.assertFalse(oracle["pool"])
        self.assertEqual(local["heavy_slots"], 2)
        with self.assertRaisesRegex(ValueError, "experimental"):
            load_profile("local_overlap_experiment")
        overlap = load_profile("local_overlap_experiment", experimental=True)
        self.assertLess(overlap["workers"], local["workers"])
        self.assertGreater(overlap["hard_floor_bytes"], local["hard_floor_bytes"])
        with self.assertRaisesRegex(ValueError, "experimental"):
            load_profile("development")
        self.assertFalse(load_profile("development", experimental=True)["production_qualified"])

    def test_invalid_budget_cannot_silently_remove_memory_protection(self):
        profile = load_profile("local")
        profile["hard_floor_bytes"] = profile["soft_floor_bytes"] + 1
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "profile.json"
            path.write_text(json.dumps({"schema_version": 1, "profiles": {"local": profile}}))
            with self.assertRaisesRegex(ValueError, "floors"):
                load_profile("local", path=path)
