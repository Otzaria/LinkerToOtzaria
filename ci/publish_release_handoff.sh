#!/usr/bin/env bash
# Publish an exact, immutable set of files as a non-draft pre-release.
set -euo pipefail

tag=${1:?tag is required}
title=${2:?title is required}
target=${3:?target commit is required}
shift 3
[ "$#" -gt 0 ] || { echo "::error::at least one handoff asset is required"; exit 2; }
[[ "$tag" =~ ^[A-Za-z0-9._-]{1,240}$ ]]
[[ "$target" =~ ^[0-9a-f]{40}$ ]]
: "${GH_TOKEN:?GH_TOKEN is required}"

for path in "$@"; do
  [ -f "$path" ] || { echo "::error::missing handoff asset $path"; exit 1; }
  name=${path##*/}
  [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$ ]] || {
    echo "::error::release asset basename is unsafe or would be normalized by GitHub: $name"
    exit 2
  }
  [ "$(stat --format='%s' "$path")" -le 2147483647 ] || {
    echo "::error::handoff asset exceeds GitHub's 2 GiB limit: $path"; exit 1;
  }
done

work="$(mktemp -d "$RUNNER_TEMP/release-handoff.XXXXXX")"
trap 'rm -rf "$work"' EXIT
state="$work/release.json"
expected="$work/expected.json"
missing="$work/missing"
err="$work/stderr"
assets=("$@")
release_id=""
max_upload_attempts=3
# Preserve the previous 24-poll digest propagation window on every attempt.
settle_polls=24

# Freeze the expected bytes once. Polling metadata must not silently adopt a
# changed local payload, nor repeatedly hash a large archive during every GET.
python3 - "$expected" "$@" <<'PY'
import hashlib,json,sys
from pathlib import Path
expected={}
for path in map(Path,sys.argv[2:]):
    if path.name in expected: raise SystemExit("handoff assets must have unique basenames")
    digest=hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda:source.read(1024*1024),b""): digest.update(chunk)
    expected[path.name]=[path.stat().st_size,"sha256:"+digest.hexdigest()]
Path(sys.argv[1]).write_text(json.dumps(expected),encoding="utf-8")
PY

transient_error() {
  grep -qE 'HTTP (408|429|5[0-9][0-9])|TLS handshake timeout|i/o timeout|Client\.Timeout|context deadline exceeded|timed out|connection reset|connection refused|broken pipe|unexpected EOF|no such host|temporary failure in name resolution|server misbehaving|stream error|http2: |API rate limit exceeded|secondary rate limit' "$1"
}

read_release() {
  # Older gh versions omit asset.digest from release view; REST is authoritative.
  # Bound GETs so a failed state query cannot consume the upload retry window.
  local attempt rc
  for attempt in 1 2 3; do
    if timeout --kill-after=5s 30s gh api "repos/$GITHUB_REPOSITORY/releases/tags/$tag" --jq \
        '{id,tagName:.tag_name,isDraft:.draft,isPrerelease:.prerelease,targetCommitish:.target_commitish,assets:[.assets[]|{name,size,digest}]}' \
        > "$work/query.json" 2> "$work/query.err"; then
      cat "$work/query.json"
      return 0
    else
      rc=$?
    fi
    if [ "$attempt" -eq 3 ] || { [ "$rc" -ne 124 ] && ! transient_error "$work/query.err"; }; then
      cat "$work/query.err" >&2
      echo "::error::handoff release query failed (exit $rc)" >&2
      return 1
    fi
    sleep $((5 * attempt))
  done
}

if ! read_release > "$state" 2> "$err"; then
  # An unavailable API or rejected credential is not evidence of absence.
  if ! grep -q 'HTTP 404' "$err"; then cat "$err" >&2; exit 1; fi
  if ! gh release create "$tag" --target "$target" --title "$title" \
      --notes "Immutable workflow handoff. Consumers verify every asset digest." --prerelease; then
    read_release > "$state"
  fi
fi

verify_and_list_missing() {
  read_release > "$state" || return 1
  python3 - "$state" "$expected" "$target" "$tag" "$release_id" "${assets[@]}" <<'PY'
import json,sys
from pathlib import Path
value=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
expected=json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
if value.get("isDraft") is not False or value.get("isPrerelease") is not True:
    raise SystemExit("handoff release is not a published pre-release")
if value.get("targetCommitish") != sys.argv[3] or value.get("tagName") != sys.argv[4]:
    raise SystemExit("handoff release target commit or tag differs")
release_id=value.get("id")
if type(release_id) is not int or release_id <= 0 or (sys.argv[5] and str(release_id)!=sys.argv[5]):
    raise SystemExit("handoff release identity changed")
remote=value.get("assets",[])
actual={item["name"]:[item["size"],item.get("digest")] for item in remote}
if len(actual)!=len(remote): raise SystemExit("duplicate remote handoff asset names")
unexpected=set(actual)-set(expected)
if unexpected: raise SystemExit(f"unexpected handoff assets: {sorted(unexpected)}")
for name in actual:
    if actual[name][0]!=expected[name][0]: raise SystemExit(f"handoff size conflict: {name}")
    if actual[name][1] not in (None,"",expected[name][1]):
        raise SystemExit(f"handoff digest conflict: {name}")
for path in map(Path,sys.argv[6:]):
    if path.name not in actual: print(path)
PY
}

verify_local_asset() {
  python3 - "$expected" "$1" <<'PY'
import hashlib,json,sys
from pathlib import Path
expected=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
path=Path(sys.argv[2])
digest=hashlib.sha256()
with path.open("rb") as source:
    for chunk in iter(lambda:source.read(1024*1024),b""): digest.update(chunk)
if [path.stat().st_size,"sha256:"+digest.hexdigest()] != expected[path.name]:
    raise SystemExit("local handoff asset changed after its digest was frozen")
PY
}

asset_state() {
  verify_and_list_missing > "$missing" || return 1
  python3 - "$state" "$1" <<'PY'
import json,sys
value=json.load(open(sys.argv[1],encoding="utf-8"))
asset=next((item for item in value["assets"] if item["name"]==sys.argv[2]),None)
print("absent" if asset is None else "pending" if not asset.get("digest") else "exact")
PY
}

settled_asset_state() {
  local name="$1" wait_absent="$2" poll current
  for ((poll=1; poll<=settle_polls; poll++)); do
    current=$(asset_state "$name") || return 1
    case "$current" in
      exact) echo exact; return 0 ;;
      absent) [ "$wait_absent" = true ] || { echo absent; return 0; } ;;
      pending) ;;
      *) echo "::error::unknown handoff asset state" >&2; return 1 ;;
    esac
    [ "$poll" -eq "$settle_polls" ] || sleep 5
  done
  echo "$current"
}

upload_asset() {
  local path="$1" name="${1##*/}" attempt current rc
  for ((attempt=1; attempt<=max_upload_attempts; attempt++)); do
    current=$(settled_asset_state "$name" false) || return 1
    case "$current" in
      exact) return 0 ;;
      absent) ;;
      *) echo "::error::handoff asset digest remains unresolved: $name" >&2; return 1 ;;
    esac
    verify_local_asset "$path" || return 1
    rc=0
    # No new transfer-speed deadline: even a slow valid upload must retain the
    # caller's job budget. Retry only once gh reports a transient failure.
    if gh release upload "$tag" "$path" 2> "$err"; then
      :
    else
      rc=$?
      cat "$err" >&2
    fi
    # A failed request may have committed. Reconcile even on the final attempt;
    # wait out listing/digest lag and never clobber an existing asset.
    current=$(settled_asset_state "$name" true) || return 1
    case "$current" in
      exact) return 0 ;;
      absent) ;;
      *) echo "::error::handoff asset digest remains unresolved: $name" >&2; return 1 ;;
    esac
    if [ "$rc" -eq 0 ] || [ "$attempt" -eq "$max_upload_attempts" ] || ! transient_error "$err"; then
      echo "::error::handoff upload did not become byte-exact: $name (exit $rc, attempt $attempt)" >&2
      return 1
    fi
    echo "::warning::handoff upload attempt $attempt/$max_upload_attempts failed; rechecking before retry: $name" >&2
    sleep $((15 * attempt))
  done
}

verify_and_list_missing > "$missing"
release_id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$state")"
for path in "${assets[@]}"; do
  upload_asset "$path"
done

verified=false
for _ in $(seq 1 24); do
  verify_and_list_missing > "$missing" || exit 1
  if [ ! -s "$missing" ] && python3 - "$state" "$expected" <<'PY'
import json,sys
from pathlib import Path
remote=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["assets"]
actual={item["name"]:[item["size"],item.get("digest")] for item in remote}
expected=json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
if actual!=expected: raise SystemExit(1)
PY
  then verified=true; break; fi
  sleep 5
done
[ "$verified" = true ] || { echo "::error::release handoff never became byte-exact"; exit 1; }
for path in "${assets[@]}"; do verify_local_asset "$path"; done
echo "Published immutable release handoff $tag"
