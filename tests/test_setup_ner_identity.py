"""Exercise setup's real identity shell block with a bounded stage-writer stub."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SetupNerIdentityTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.stack = self.root / "stack"
        self.gpu = self.stack / "gpu-server"
        self.models = self.root / "models"
        self.models.mkdir()
        (self.gpu / ".venv/bin").mkdir(parents=True)
        self.events = self.root / "stage-events.jsonl"
        for name in ("he_ref_ner", "he_subref_ner"):
            (self.models / f"{name}-test.whl").write_bytes(name.encode())
        self.patch = self.root / "resolver.patch"
        self.patch.write_text("test overlay\n")
        interpreter = self.gpu / ".venv/bin/python"
        interpreter.write_text(f"#!{sys.executable}\n" + '''
import json, os, pathlib, sys
assert pathlib.Path(sys.argv[1]).name == "write_stage_fingerprints.py"
components = pathlib.Path(sys.argv[sys.argv.index("--engine-components") + 1]).read_text()
event = {"components": components, "require_gpu": "--require-gpu" in sys.argv,
         "workers": os.environ["NER_WORKERS"], "threads": os.environ["NER_THREADS"],
         "texts": os.environ["LINKER_NER_MICROBATCH_TEXTS"],
         "wait_ms": os.environ["LINKER_NER_MICROBATCH_WAIT_MS"],
         "lanes": os.environ.get("LINKER_NER_LANES"), "limit": os.environ.get("CUPY_GPU_MEMORY_LIMIT")}
with open(os.environ["TEST_STAGE_EVENTS"], "a") as stream:
    stream.write(json.dumps(event) + "\\n")
if os.environ.get("TEST_PROBE_FAIL") == "1":
    raise SystemExit(7)
path = pathlib.Path(sys.argv[sys.argv.index("--output") + 1])
path.write_text(json.dumps({"fingerprints": {"ner": os.environ["TEST_NER_STAGE_ID"]}}))
''')
        interpreter.chmod(0o755)
        self.setup = (ROOT / "ci/setup_stack.sh").read_text(encoding="utf-8")
        # Execute the maintained block, including engine-component serialization,
        # role guard, interpreter choice, digest validation and live-service ID.
        start = self.setup.index('GUNICORN_WORKERS="')
        stop = self.setup.index('NER_MARKER=', start)
        self.block = self.setup[start:stop]

    def run_identity(self, *, role="ner", digest="a" * 64, previous="", fail=False, extra=None):
        if self.events.exists():
            self.events.unlink()
        environment = {**os.environ,
            "STACK": str(self.stack), "GPU": str(self.gpu), "SEF": str(self.stack / "Sefaria-Project"),
            "MODELS": str(self.models), "PATCH": str(self.patch), "LINKER_REPO": str(ROOT),
            "STACK_ROLE": role, "SEFARIA_SOURCE_ID": "a" * 40, "GPU_SOURCE_ID": "b" * 40,
            "PYTHON_RUNTIME_ID": "runtime-identity", "DUMP_CONTENT_ID": "dump-identity",
            "MODELS_TAG": "models-v1", "MODEL_CONTENT_ID": "verified-model-content",
            "LINKER_REQUIRE_GPU": "1", "TEST_NER_STAGE_ID": digest,
            "TEST_STAGE_EVENTS": str(self.events), "TEST_PREVIOUS_SERVICE_ID": previous,
            "TEST_PROBE_FAIL": "1" if fail else "0",
        }
        for key in ("NER_WORKERS", "NER_THREADS", "LINKER_NER_MICROBATCH_TEXTS",
                    "LINKER_NER_MICROBATCH_WAIT_MS", "LINKER_NER_REQUEST_TIMEOUT_SECONDS",
                    "LINKER_NER_LANES", "CUPY_GPU_MEMORY_LIMIT"):
            environment.pop(key, None)
        environment.update(extra or {})
        script = "set -euo pipefail\n" + self.block + '''
printf 'service:%s\\n' "$NER_ID"
if [ "$TEST_PREVIOUS_SERVICE_ID" = "$NER_ID" ]; then echo decision:reuse; else echo decision:restart; fi
'''
        completed = subprocess.run(["bash", "-c", script], env=environment,
            text=True, capture_output=True, timeout=10)
        events = [json.loads(line) for line in self.events.read_text().splitlines()] if self.events.exists() else []
        values = dict(line.split(":", 1) for line in completed.stdout.splitlines()
                      if line.startswith(("service:", "decision:")))
        return completed, values, events

    def test_stage_identity_precedes_every_live_service_decision(self):
        # Match the interpreter call, not the earlier source-hash recipe entry.
        stage = self.setup.index('"$GPU/.venv/bin/python" "${LINKER_REPO:-$PWD}/ci/write_stage_fingerprints.py"')
        self.assertEqual(self.setup.count('"$GPU/.venv/bin/python" "${LINKER_REPO:-$PWD}/ci/write_stage_fingerprints.py"'), 1)
        for token in ('NER_ID="', 'elif [ "$(cat "$NER_MARKER"', 'setsid env APP_CONFIG='):
            self.assertLess(stage, self.setup.index(token))
        self.assertLess(self.setup.index('PYTHON_RUNTIME_ID=$(printf'), stage)
        self.assertLess(self.setup.index('git -C "$GPU" apply --directory=app'), stage)
        self.assertLess(self.setup.index('--output "$STACK/model_identity.json"'), stage)

    def test_changed_stage_identity_forces_restart_and_same_identity_allows_reuse(self):
        first, initial, events = self.run_identity()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(len(events), 1)
        self.assertIn("python_runtime=runtime-identity\n", events[0]["components"])
        self.assertTrue(events[0]["require_gpu"])
        self.assertEqual((events[0]["workers"], events[0]["threads"], events[0]["texts"], events[0]["wait_ms"]),
                         ("3", "8", "150", "8"))
        self.assertIn("ner" + "a" * 64, initial["service"])
        same, reused, _ = self.run_identity(previous=initial["service"])
        self.assertEqual(same.returncode, 0, same.stderr)
        self.assertEqual(reused["decision"], "reuse")
        changed, restarted, _ = self.run_identity(digest="b" * 64, previous=initial["service"])
        self.assertEqual(changed.returncode, 0, changed.stderr)
        self.assertEqual(restarted["decision"], "restart")
        self.assertNotEqual(initial["service"], restarted["service"])

    def test_probe_or_digest_failure_cannot_authorize_stale_service_identity(self):
        stale = self.stack / "stage_fingerprints.json"
        stale.write_text(json.dumps({"fingerprints": {"ner": "c" * 64}}))
        for arguments in ({"fail": True}, {"digest": "malformed"}):
            with self.subTest(arguments=arguments):
                result, values, events = self.run_identity(**arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(values)
                self.assertEqual(len(events), 1)

    def test_resolver_skips_gpu_identity_but_prepare_computes_it_once(self):
        resolver, disabled, events = self.run_identity(role="resolver")
        self.assertEqual(resolver.returncode, 0, resolver.stderr)
        self.assertEqual(events, [])
        self.assertIn("nerresolver-disabled", disabled["service"])
        prepared, ready, events = self.run_identity(role="prepare")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        self.assertEqual(len(events), 1)
        self.assertIn("ner" + "a" * 64, ready["service"])
        # Both roles still skip the actual service-launch branch.
        self.assertIn('[ "$STACK_ROLE" != resolver ] && [ "$STACK_ROLE" != prepare ] && ! curl', self.setup)

    def test_lanes_bound_the_pool_and_one_lane_leaves_the_identity_alone(self):
        for extra, expected in (
            ({}, (None, None)), ({"LINKER_NER_LANES": "1"}, (None, None)),
            ({"LINKER_NER_LANES": "2"}, ("2", "70%")),
            ({"LINKER_NER_LANES": "2", "CUPY_GPU_MEMORY_LIMIT": "50%"}, ("2", "50%")),
        ):
            with self.subTest(extra=extra):
                result, _, events = self.run_identity(extra=extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((events[0]["lanes"], events[0]["limit"]), expected)
        for lanes in ("0", "two", "-1"):
            result, _, events = self.run_identity(extra={"LINKER_NER_LANES": lanes})
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(events, [])

    def test_timeout_and_gpu_requirement_remain_live_service_policies(self):
        first, initial, _ = self.run_identity()
        self.assertEqual(first.returncode, 0, first.stderr)
        for extra in ({"LINKER_NER_REQUEST_TIMEOUT_SECONDS": "600"}, {"LINKER_REQUIRE_GPU": "0"}):
            with self.subTest(extra=extra):
                result, current, _ = self.run_identity(previous=initial["service"], extra=extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(current["decision"], "restart")


if __name__ == "__main__":
    unittest.main()
