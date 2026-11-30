#!/usr/bin/env bash
# A diagnostic wrapper, with argv and the child command's status preserved.
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/perf_shell.sh"
events=${1:?events path is required}
phase=${2:?phase name is required}
shift 2
[ "$#" -gt 0 ] || { echo "missing timed command" >&2; exit 2; }
perf_phase_begin "$events" "$phase"
"$@"
