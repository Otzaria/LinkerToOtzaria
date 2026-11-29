#!/usr/bin/env python3
"""Append phase boundaries without sharing a clock across different machines."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import socket
import time


def record_event(output, phase, event, *, instance="default", status=None):
    if not phase or event not in {"start", "end"}:
        raise ValueError("phase is required; event must be start or end")
    try:
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        boot_id = None
    row = {"schema_version": 1, "type": "phase", "phase": phase,
           "event": event, "instance": instance, "unix": time.time(),
           "monotonic_ns": time.monotonic_ns(), "host": socket.gethostname(),
           "boot_id": boot_id,
           "run_id": os.environ.get("GITHUB_RUN_ID"),
           "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
           "linker_commit": os.environ.get("GITHUB_SHA"), "status": status}
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        stream.flush()
        fcntl.flock(stream, fcntl.LOCK_UN)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--phase", required=True)
    parser.add_argument("--event", choices=("start", "end"), required=True)
    parser.add_argument("--instance", default="default")
    parser.add_argument("--status")
    args = parser.parse_args()
    record_event(args.output, args.phase, args.event, instance=args.instance, status=args.status)


if __name__ == "__main__":
    main()
