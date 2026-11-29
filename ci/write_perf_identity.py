#!/usr/bin/env python3
"""Record immutable run identities for optional performance diagnostics."""
import argparse
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci.perf_contract import read_json, write_json_atomic


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stack", type=Path, default=Path("stack"))
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache-metrics", type=Path)
    parser.add_argument("--plan", type=Path)
    args = parser.parse_args()
    errors = []
    def optional_object(path):
        if not path.is_file():
            return None
        try:
            value = read_json(path)
            if type(value) is not dict:
                raise ValueError("expected an object")
            return value
        except (OSError, ValueError, UnicodeError) as error:
            errors.append({"path": str(path), "reason": str(error)})
            return None
    stage_path = args.stack / "stage_fingerprints.json"
    # Resolver setup does not regenerate producer runtime/model identities. A
    # surviving producer stack file is not evidence about this resolver attempt.
    stages = optional_object(stage_path) if os.environ.get("LINKER_STACK_ROLE") != "resolver" else None
    component_path = args.stack / "engine_fingerprint.txt"
    engine = None
    if component_path.is_file():
        engine = ";".join(sorted(component_path.read_text().splitlines())) + ";policy=drop;bavli=0"
    plan_path = args.plan or args.run_dir / "ner-plan.json"
    plan = optional_object(plan_path) or {}
    cache_rows = []
    if args.cache_metrics and args.cache_metrics.is_dir():
        for path in sorted(args.cache_metrics.glob("*.json")):
            row = optional_object(path)
            if row is not None:
                cache_rows.append(row)
    ids = stages.get("fingerprints", {}) if stages else {}
    if stages is not None and (type(ids) is not dict or not {"normalization", "ner", "resolution", "artifact"} <= ids.keys()
            or any(type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value) for value in ids.values())):
        errors.append({"path": str(stage_path), "reason": "invalid stage fingerprint set"})
        stages, ids = None, {}
    value = {
        "run_id": os.environ.get("GITHUB_RUN_ID"), "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "linker_commit": os.environ.get("GITHUB_SHA"), "engine_fingerprint": engine,
        "resolution_fingerprint": ids.get("resolution"), "snapshot_sha256": plan.get("snapshot_sha256"),
        "model_identity": ids.get("ner"), "normalizer_identity": ids.get("normalization"),
        "environment": os.environ.get("LINKER_PERF_ENVIRONMENT", os.environ.get("TARGET", "unknown")),
        "cache_mode": "content-addressed" if os.environ.get("LINKER_RAW_NER_CACHE_DIR") else "disabled",
        "stage_identities": stages, "cache": {"workers": cache_rows, "diagnostics": errors},
    }
    write_json_atomic(args.output, value)


if __name__ == "__main__":
    main()
