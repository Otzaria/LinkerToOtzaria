#!/usr/bin/env python3
"""Record immutable run identities for optional performance diagnostics."""
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ner_handoff import load_json_strict, write_json_atomic


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stack", type=Path, default=Path("stack"))
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache-metrics", type=Path)
    parser.add_argument("--plan", type=Path)
    args = parser.parse_args()
    stage_path = args.stack / "stage_fingerprints.json"
    stages = load_json_strict(stage_path) if stage_path.is_file() else None
    component_path = args.stack / "engine_fingerprint.txt"
    engine = None
    if component_path.is_file():
        engine = ";".join(sorted(component_path.read_text().splitlines())) + ";policy=drop;bavli=0"
    plan_path = args.plan or args.run_dir / "ner-plan.json"
    plan = load_json_strict(plan_path) if plan_path.is_file() else {}
    cache_rows = []
    if args.cache_metrics and args.cache_metrics.is_dir():
        for path in sorted(args.cache_metrics.glob("*.json")):
            cache_rows.append(load_json_strict(path))
    ids = stages.get("fingerprints", {}) if stages else {}
    value = {
        "run_id": os.environ.get("GITHUB_RUN_ID"), "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "linker_commit": os.environ.get("GITHUB_SHA"), "engine_fingerprint": engine,
        "resolution_fingerprint": ids.get("resolution"), "snapshot_sha256": plan.get("snapshot_sha256"),
        "model_identity": ids.get("ner"), "normalizer_identity": ids.get("normalization"),
        "environment": os.environ.get("LINKER_PERF_ENVIRONMENT", os.environ.get("TARGET", "unknown")),
        "cache_mode": "content-addressed" if os.environ.get("LINKER_RAW_NER_CACHE_DIR") else "disabled",
        "stage_identities": stages, "cache": {"workers": cache_rows},
    }
    write_json_atomic(args.output, value)


if __name__ == "__main__":
    main()
