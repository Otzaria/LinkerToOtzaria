"""Reuse a previously computed plan only while every planning input is unchanged."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from linker_artifact import BookKey
from line_baseline import LineDelta, DIRECTORY_NAME, _book_path
from ner_handoff import canonical_json, load_json_strict, sha256_file, validate_plan, write_json_atomic


def _digest(path):
    path = Path(path)
    return sha256_file(path) if path.is_file() else None


def _identity(args, books, request_id=None):
    root = Path(args.repo).resolve()
    files = ["baseline/snapshot_hashes.json", "meta.json", f"{DIRECTORY_NAME}/manifest.json"]
    files.extend(str(_book_path(DIRECTORY_NAME, book)) for book in books)
    return {
        "snapshot_sha256": sha256_file(args.snapshot),
        "changelog_sha256": _digest(args.changelog) if args.changelog else None,
        "engine_fingerprint": args.engine_fingerprint,
        "relink_request_id": request_id or getattr(args, "relink_request_id", None),
        "adopt_fingerprint": getattr(args, "adopt_fingerprint", None),
        "forbid_full_relink": bool(getattr(args, "forbid_full_relink", False)),
        "bavli_convention": bool(getattr(args, "bavli_convention", False)),
        "files": {name: _digest(root / name) for name in files},
    }


def save_plan(path, args, plan):
    """The raw-NER plan stays schema 3; this local companion is an optional cache."""
    serialized = {
        "current": [[*key, digest] for key, digest in sorted(plan["current"].items())],
        "baseline": [[*key, digest] for key, digest in sorted(plan["baseline"].items())],
        "changed": [book.to_dict() for book in plan["changed"]],
        "removed": [book.to_dict() for book in plan["removed"]],
        "line_deltas": [
            {"book": list(key), "delta": asdict(delta)}
            for key, delta in sorted(plan["line_deltas"].items())
        ],
        "engine_fingerprint": plan["engine_fingerprint"],
        "stored_engine_fingerprint": plan["stored_engine_fingerprint"],
        "line_identity_valid": plan["line_identity_valid"],
    }
    body = {
        "schema_version": 1, "ner_plan_sha256": sha256_file(path),
        "identity": _identity(args, plan["changed"], load_json_strict(path)["relink_request_id"]),
        "plan": serialized,
    }
    write_json_atomic(str(path) + ".resolver.json", {
        "body": body, "sha256": hashlib.sha256(canonical_json(body)).hexdigest(),
    })


def load_plan(path, args):
    """Return the exact cached plan, or None for safe ordinary replanning on drift."""
    try:
        envelope = load_json_strict(str(path) + ".resolver.json")
        if type(envelope) is not dict or set(envelope) != {"body", "sha256"}:
            return None
        body = envelope["body"]
        if hashlib.sha256(canonical_json(body)).hexdigest() != envelope["sha256"]:
            return None
        if (type(body) is not dict or set(body) != {"schema_version", "ner_plan_sha256", "identity", "plan"}
                or type(body["schema_version"]) is not int or body["schema_version"] != 1
                or sha256_file(path) != body["ner_plan_sha256"]):
            return None
        value = body["plan"]
        if type(value) is not dict or set(value) != {
            "current", "baseline", "changed", "removed", "line_deltas",
            "engine_fingerprint", "stored_engine_fingerprint", "line_identity_valid",
        }:
            return None
        changed = [BookKey(**book) for book in value["changed"]]
        identity = _identity(args, changed)
        if body["identity"] != identity:
            return None
        raw = validate_plan(
            load_json_strict(path), request_id=args.relink_request_id,
            snapshot_sha256=identity["snapshot_sha256"], engine_fingerprint=args.engine_fingerprint,
        )
        if (raw["changelog_sha256"] != identity["changelog_sha256"]
                or raw["removed"] != value["removed"]
                or raw["current_books"] != [
                    {"source_name": source, "canonical_he_title": title, "hash": digest}
                    for source, title, digest in value["current"]]):
            return None
        deltas = {}
        for entry in value["line_deltas"]:
            key = tuple(entry["book"])
            fields = entry["delta"]
            if key in deltas:
                return None
            deltas[key] = LineDelta(
                reuse=tuple(tuple(item) for item in fields["reuse"]),
                ner_ranges=tuple(tuple(item) for item in fields["ner_ranges"]),
                current_line_count=fields["current_line_count"],
                prior_artifact_sha256=fields["prior_artifact_sha256"],
                context_ranges=None if fields["context_ranges"] is None
                else tuple(tuple(item) for item in fields["context_ranges"]),
            )
        if set(deltas) != {(book.source_name, book.canonical_he_title) for book in changed}:
            return None
        contract_changed = []
        for book in changed:
            delta = deltas[book.source_name, book.canonical_he_title]
            entry = {**book.to_dict(), "ner_ranges": [list(pair) for pair in delta.ner_ranges]}
            if delta.context_ranges is not None:
                entry["context_ranges"] = [list(pair) for pair in delta.context_ranges]
            contract_changed.append(entry)
        if raw["changed"] != contract_changed:
            return None
        return {
            **value,
            "current": {(source, title): digest for source, title, digest in value["current"]},
            "baseline": {(source, title): digest for source, title, digest in value["baseline"]},
            "changed": changed, "removed": [BookKey(**book) for book in value["removed"]],
            "line_deltas": deltas,
        }
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
        return None
