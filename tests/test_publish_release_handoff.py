"""Exercise the actual handoff publisher with tiny files and a stateful fake API."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "ci/publish_release_handoff.sh"
TAG = "handoff-run-123-1"
TARGET = "a" * 40
GH_STUB = r'''
#!/usr/bin/env python3
import hashlib,json,os,sys
from pathlib import Path
root=Path(os.environ["FIXTURE"])
state_path=root/"api.json"
state=json.loads(state_path.read_text())
args=sys.argv[1:]
with (root/"calls.jsonl").open("a") as log:
    log.write(json.dumps({"args":args,"token":os.environ.get("GH_TOKEN")})+"\n")
def finish(code=0,error=""):
    state_path.write_text(json.dumps(state))
    if error: print(error,file=sys.stderr)
    raise SystemExit(code)
def exact_asset(path):
    data=Path(path).read_bytes()
    return {"name":Path(path).name,"size":len(data),
            "digest":"sha256:"+hashlib.sha256(data).hexdigest()}
if args[0]=="api":
    if state.get("read_errors"):
        error=state["read_errors"].pop(0)
        finish(error.get("rc",1),error["stderr"])
    release=state["release"]
    if release is None: finish(1,"gh: Not Found (HTTP 404)")
    if state.get("pending"):
        item=state["pending"]
        if item["remaining"]<=0:
            release["assets"]=[item["exact"]]
            state["pending"]=None
        else:
            item["remaining"]-=1
    print(json.dumps(release))
    finish()
if args[:2]==["release","create"]:
    if state["release"] is not None: finish(1,"release already exists (HTTP 422)")
    state["release"]={"id":123,"tagName":args[2],"isDraft":False,
                      "isPrerelease":True,"targetCommitish":args[args.index("--target")+1],
                      "assets":[]}
    finish()
if args[:2]==["release","upload"]:
    plan=state["uploads"].pop(0) if state["uploads"] else {}
    asset=exact_asset(args[3])
    effect=plan.get("effect","exact")
    if effect in ("exact","pending","conflict"):
        state["release"]["assets"]=[dict(asset)]
        if effect=="conflict":
            state["release"]["assets"][0]["digest"]="sha256:"+"0"*64
        elif effect=="pending":
            state["release"]["assets"][0]["digest"]=None
            state["pending"]={"remaining":plan.get("polls",2),"exact":asset}
    if plan.get("new_id"): state["release"]["id"]=plan["new_id"]
    if plan.get("read_errors"): state["read_errors"]=plan["read_errors"]
    if plan.get("mutate_local"): Path(args[3]).write_bytes(b"changed local payload")
    finish(plan.get("rc",0),plan.get("stderr",""))
finish(2,"unexpected fake gh command")
'''


class PublishReleaseHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.runner_temp = self.root / "runner-temp"
        self.runner_temp.mkdir()
        self.asset = self.root / "publisher_handoff.tar"
        self.asset.write_bytes(b"small synthetic publisher handoff\n" * 8)
        self.release = {
            "id": 123, "tagName": TAG, "isDraft": False,
            "isPrerelease": True, "targetCommitish": TARGET, "assets": [],
        }
        self.write_executable("gh", GH_STUB)
        self.write_executable("sleep", "#!/bin/sh\nexit 0\n")
        # Linux commands are adapted for the macOS development host only. The
        # production command and its exact deadline arguments are still asserted.
        self.write_executable("stat", """#!/usr/bin/env python3
import os,sys
assert sys.argv[1]=="--format=%s"
print(os.stat(sys.argv[2]).st_size)
""")
        self.write_executable("timeout", """#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
args=sys.argv[1:]
with (Path(os.environ["FIXTURE"])/"timeouts.jsonl").open("a") as log:
    log.write(json.dumps(args)+"\\n")
assert args[:2]==["--kill-after=5s","30s"],args
os.execvp(args[2],args[2:])
""")

    def write_executable(self, name, source):
        path = self.bin / name
        path.write_text(textwrap.dedent(source).lstrip(), encoding="utf-8")
        path.chmod(0o755)

    def run_helper(self, uploads=(), release="default", read_errors=()):
        state = {
            "release": self.release if release == "default" else release,
            "uploads": list(uploads), "read_errors": list(read_errors),
        }
        (self.root / "api.json").write_text(json.dumps(state), encoding="utf-8")
        env = dict(os.environ)
        env.update(
            PATH=str(self.bin) + os.pathsep + env.get("PATH", ""),
            FIXTURE=str(self.root), RUNNER_TEMP=str(self.runner_temp),
            GH_TOKEN="fixture-token", GITHUB_TOKEN="fixture-automatic",
            GITHUB_REPOSITORY="Example/Linker", GITHUB_RUN_ID="123",
            GITHUB_RUN_ATTEMPT="1",
        )
        result = subprocess.run(
            ["bash", str(HELPER), TAG, "Fixture handoff", TARGET, str(self.asset)],
            cwd=self.root, env=env, text=True, capture_output=True, timeout=30,
        )
        self.calls = [json.loads(line) for line in (self.root / "calls.jsonl").read_text().splitlines()]
        self.uploads = [row for row in self.calls if row["args"][:2] == ["release", "upload"]]
        self.creates = [row for row in self.calls if row["args"][:2] == ["release", "create"]]
        for row in self.calls:
            self.assertNotIn("--clobber", row["args"])
            self.assertEqual(row["token"], "fixture-token")
        for line in (self.root / "timeouts.jsonl").read_text().splitlines():
            args = json.loads(line)
            self.assertEqual(args[:4], ["--kill-after=5s", "30s", "gh", "api"])
        return result

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Published immutable release handoff", result.stdout)

    def test_408_retries_with_the_same_token_after_confirmed_absence(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408: Request Timeout", "effect": "absent"},
            {"effect": "exact"},
        ])
        self.assert_success(result)
        self.assertEqual(len(self.uploads), 2)
        upload_indexes = [i for i, row in enumerate(self.calls)
                          if row["args"][:2] == ["release", "upload"]]
        between = self.calls[upload_indexes[0] + 1:upload_indexes[1]]
        self.assertGreaterEqual(sum(row["args"][0] == "api" for row in between), 12)

    def test_timeout_accepted_by_server_does_not_upload_twice(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "Post uploads: context deadline exceeded", "effect": "exact"},
        ])
        self.assert_success(result)
        self.assertEqual(len(self.uploads), 1)

    def test_pending_digest_after_failed_request_settles_without_duplicate(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408", "effect": "pending", "polls": 3},
        ])
        self.assert_success(result)
        self.assertEqual(len(self.uploads), 1)

    def test_pending_digest_never_becomes_permission_to_write(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408", "effect": "pending", "polls": 100},
        ])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("digest remains unresolved", result.stderr)
        self.assertEqual(len(self.uploads), 1)

    def test_conflict_after_reported_error_stops_retries(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408", "effect": "conflict"},
        ])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("digest conflict", result.stderr)
        self.assertEqual(len(self.uploads), 1)

    def test_401_is_not_retried_or_given_another_token(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 401: Bad credentials", "effect": "absent"},
        ])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.uploads), 1)

    def test_403_permission_failure_is_not_retried(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 403: Forbidden", "effect": "absent"},
        ])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.uploads), 1)

    def test_retry_limit_is_three_uploads(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408", "effect": "absent"},
        ] * 4)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("attempt 3", result.stderr)
        self.assertEqual(len(self.uploads), 3)

    def test_last_failed_attempt_is_still_reconciled(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408", "effect": "absent"},
            {"rc": 1, "stderr": "HTTP 408", "effect": "absent"},
            {"rc": 1, "stderr": "HTTP 408", "effect": "exact"},
        ])
        self.assert_success(result)
        self.assertEqual(len(self.uploads), 3)

    def test_post_upload_query_errors_never_trigger_another_write(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408", "effect": "absent",
             "read_errors": [{"stderr": "HTTP 503"}] * 3},
        ])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.uploads), 1)

    def test_initial_query_error_is_not_release_absence(self):
        result = self.run_helper(read_errors=[{"stderr": "HTTP 503"}] * 3)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.uploads), 0)
        self.assertEqual(len(self.creates), 0)

    def test_transient_get_timeout_is_bounded_and_retried_before_any_write(self):
        result = self.run_helper(read_errors=[{"rc": 124, "stderr": ""}])
        self.assert_success(result)
        self.assertEqual(len(self.uploads), 1)

    def test_changed_release_id_fails_closed(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408", "effect": "absent", "new_id": 456},
        ])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release identity changed", result.stderr)
        self.assertEqual(len(self.uploads), 1)

    def test_local_payload_is_not_redefined_between_upload_attempts(self):
        result = self.run_helper([
            {"rc": 1, "stderr": "HTTP 408", "effect": "absent", "mutate_local": True},
        ])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("local handoff asset changed", result.stderr)
        self.assertEqual(len(self.uploads), 1)

    def test_successful_cli_response_still_requires_remote_digest(self):
        result = self.run_helper([{"effect": "absent"}])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.uploads), 1)

    def test_exact_existing_asset_is_reused_without_upload(self):
        data = self.asset.read_bytes()
        self.release["assets"] = [{
            "name": self.asset.name, "size": len(data),
            "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        }]
        result = self.run_helper()
        self.assert_success(result)
        self.assertEqual(len(self.uploads), 0)

    def test_wrong_release_target_fails_before_upload(self):
        self.release["targetCommitish"] = "b" * 40
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.uploads), 0)

    def test_genuine_404_can_create_and_publish(self):
        result = self.run_helper(release=None)
        self.assert_success(result)
        self.assertEqual(len(self.creates), 1)
        self.assertEqual(len(self.uploads), 1)


if __name__ == "__main__":
    unittest.main()
