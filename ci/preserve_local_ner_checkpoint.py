#!/usr/bin/env python3
"""Preserve an attested local raw-NER checkpoint before its engine migration.

The caller holds the host lease after the old producer has stopped. Producer JSON
files are replaced atomically, so hardlinks preserve their old immutable bytes
without duplicating the payload. The normal producer still validates every batch
and the complete request/snapshot/book identity before adopting any progress.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ner_handoff import HEX64, SCHEMA_VERSION, load_json_strict


def preserve(source, backup, request_id, engine_fingerprint):
    source, backup = Path(source), Path(backup)
    if not isinstance(request_id, str) or not HEX64.fullmatch(request_id):
        raise RuntimeError("invalid recovery request id")
    if source.is_symlink() or not source.is_dir():
        raise RuntimeError("explicit raw-NER recovery checkpoint is missing or is a symlink")
    for path in source.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise RuntimeError(f"raw-NER recovery requires regular files/directories: {path}")
    checkpoint = load_json_strict(source / "checkpoint.json")
    if (type(checkpoint) is not dict
            or type(checkpoint.get("schema_version")) is not int
            or checkpoint["schema_version"] != SCHEMA_VERSION
            or checkpoint.get("relink_request_id") != request_id
            or not engine_fingerprint or checkpoint.get("engine_fingerprint") != engine_fingerprint):
        raise RuntimeError("durable raw-NER checkpoint differs from the attested request/engine")
    if backup.exists() or backup.is_symlink():
        raise RuntimeError("refusing to replace an existing raw-NER recovery backup")
    if backup.resolve().is_relative_to(source.resolve()):
        raise RuntimeError("recovery backup must be outside the active checkpoint")
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, backup, copy_function=os.link)
    print(f"preserved attested raw-NER checkpoint: {backup}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--backup", required=True, type=Path)
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--engine-fingerprint", required=True)
    args = parser.parse_args()
    preserve(args.source, args.backup, args.request_id, args.engine_fingerprint)


if __name__ == "__main__":
    main()
