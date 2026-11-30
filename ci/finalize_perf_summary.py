#!/usr/bin/env python3
"""Refresh optional performance evidence after packing and pool-accounting fixes.

The exact validated publication work provenance wins over the driver's earlier
copy. Stale/malformed optional diagnostics never become a release's evidence.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ci.perf_contract import read_json, write_json_atomic
from ci.summarize_perf import summarize


def finalize(run_dir, workspace):
    run_dir, workspace = Path(run_dir), Path(workspace)
    # Remove stale prior-attempt files before any optional parser can fail.
    for path in (run_dir / "perf_summary.json", workspace / "perf_summary.json"):
        path.unlink(missing_ok=True)
    identity_path = run_dir / "perf/identity.json"
    errors = []
    identity = None
    if identity_path.is_file():
        try:
            identity = read_json(identity_path)
            if type(identity) is not dict:
                raise ValueError("performance identity must be an object")
        except (OSError, ValueError, UnicodeError) as exc:
            errors.append(f"identity unavailable: {exc}")
            identity = None
    summary = summarize(run_dir, identity=identity)
    work_path = workspace / "relink_work.json"
    if work_path.is_file():
        try:
            work = read_json(work_path)
            current = summary["identity"]
            if type(work) is not dict or any(current.get(key) is None or str(work.get(work_key)) != str(current[key])
                    for key, work_key in (("run_id", "relink_run_id"), ("run_attempt", "relink_run_attempt"))):
                raise ValueError("publication work provenance has no matching run/attempt")
            # The producer's existing validate_relink_work gate remains authoritative.
            # This retains its corrected pool-replacement numbers without editing it.
            summary["work"] = work
        except (OSError, ValueError, UnicodeError) as exc:
            errors.append(f"publication work provenance ignored: {exc}")
    for error in errors:
        summary["diagnostics"]["issue_count"] += 1
        if len(summary["diagnostics"]["issues"]) < 100:
            summary["diagnostics"]["issues"].append({"path": "finalize", "line": None, "reason": error})
        summary["status"] = "partial"
    write_json_atomic(run_dir / "perf_summary.json", summary)
    write_json_atomic(workspace / "perf_summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    summary = finalize(args.run_dir, args.workspace)
    print(f"refreshed performance summary: {summary['status']}; {len(summary['phases'])} phase intervals")


if __name__ == "__main__":
    main()
