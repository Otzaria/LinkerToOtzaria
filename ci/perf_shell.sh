#!/usr/bin/env bash
# Source in a fresh workflow step. Diagnostics never replace an existing EXIT trap
# or change the command's original exit code.
LINKER_PERF_EVENT_SCRIPT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/perf_event.py"

perf_phase_begin() {
  if [ -n "$(trap -p EXIT)" ]; then
    echo "::warning::performance timer skipped: this shell already owns an EXIT trap" >&2
    return 0
  fi
  LINKER_PERF_EVENTS=${1:?performance events path required}
  LINKER_PERF_PHASE=${2:?performance phase required}
  python3 "$LINKER_PERF_EVENT_SCRIPT" --output "$LINKER_PERF_EVENTS" \
    --phase "$LINKER_PERF_PHASE" --event start || true
  trap 'linker_perf_phase_finish "$?"' EXIT
}

linker_perf_phase_finish() {
  local linker_perf_exit=$1
  local linker_perf_status=success
  trap - EXIT
  [ "$linker_perf_exit" -eq 0 ] || linker_perf_status="failed:$linker_perf_exit"
  python3 "$LINKER_PERF_EVENT_SCRIPT" --output "$LINKER_PERF_EVENTS" \
    --phase "$LINKER_PERF_PHASE" --event end --status "$linker_perf_status" || true
  exit "$linker_perf_exit"
}
