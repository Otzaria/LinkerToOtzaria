#!/usr/bin/env python3
"""Best-effort verified cost history from the exact artifact-store release."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.unlink(missing_ok=True)
    try:
        value = json.loads(args.release.read_text())
        assets = [asset for asset in value["assets"] if asset["name"] == "perf_summary.json"]
        if not assets:
            return
        if len(assets) != 1:
            raise ValueError("ambiguous performance summary")
        asset = assets[0]
        if (type(asset["id"]) is not int or asset["id"] <= 0
                or type(asset["size"]) is not int or not 0 < asset["size"] <= 64 * 1024**2
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", asset.get("digest", ""))):
            raise ValueError("invalid performance asset descriptor")
        repository = os.environ["GITHUB_REPOSITORY"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise ValueError("invalid repository")
        result = subprocess.run(
            ["gh", "api", "-H", "Accept: application/octet-stream",
             f"repos/{repository}/releases/assets/{asset['id']}"],
            capture_output=True, check=True, timeout=60,
        )
        raw = result.stdout
        if len(raw) != asset["size"] or "sha256:" + hashlib.sha256(raw).hexdigest() != asset["digest"]:
            raise ValueError("performance asset digest mismatch")
        summary = json.loads(raw)
        if summary.get("schema_version") != 1:
            raise ValueError("unsupported performance history schema")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(".tmp")
        temporary.write_bytes(raw)
        temporary.replace(args.output)
        print("restored verified optional per-book cost history")
    except (KeyError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"::warning::optional cost history unavailable: {error}")


if __name__ == "__main__":
    main()
