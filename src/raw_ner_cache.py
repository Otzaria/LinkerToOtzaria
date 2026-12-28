"""Verified, request-independent raw NER reuse.

Only normalized model inputs and raw outputs live here. Book/line coordinates,
request identity, resolver state and resolved links never do. A hit is materialized
into the ordinary request-bound handoff by precompute_ner, then replay-validated
again by NerBundle. Entries are immutable; a corrupt entry is a miss, never output.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from ner_handoff import canonical_json, validate_ner_result

_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
SCHEMA = 1
# A disk-cache budget is not an allocation budget. Entries larger than this are
# still resolved normally; only their optional reuse is bypassed.
DEFAULT_MAX_ENTRY_BYTES = 32 * 1024**2


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate cache key {key!r}")
        result[key] = value
    return result


class RawNerCache:
    """An optional bounded disk cache; filesystem failures safely fall back to NER.

    Whole transport batches are keyed rather than independently rebatching texts.
    This preserves the original grouping, including its numerical runtime contract.
    The stage fingerprint includes both models, implementation, runtime, accelerator
    and output-affecting settings; the normalizer is represented by the exact texts it
    produced. No CPU-only source enters it.

    ``compatible`` names older directories that stage_identity proved equivalent. They
    are read only, under their own keys and with the same checks, and a hit is written
    into the current directory so that later runs no longer need the old one.
    """

    def __init__(self, root, stage_fingerprint, max_bytes=20 * 1024**3,
                 max_entry_bytes=DEFAULT_MAX_ENTRY_BYTES, compatible=()):
        compatible = tuple(compatible)
        for value in (stage_fingerprint, *compatible):
            if not isinstance(value, str) or not _HEX64.fullmatch(value):
                raise ValueError("raw NER cache requires a full stage fingerprint")
        if len({stage_fingerprint, *compatible}) != len(compatible) + 1:
            raise ValueError("raw NER cache stages must be distinct")
        if type(max_bytes) is not int or max_bytes < 0:
            raise ValueError("raw NER cache budget must be a nonnegative integer")
        if type(max_entry_bytes) is not int or max_entry_bytes <= 0:
            raise ValueError("raw NER cache entry limit must be a positive integer")
        self.root = Path(root)
        self.stage = stage_fingerprint
        self.compatible = compatible
        self.max_bytes = max_bytes
        self.max_entry_bytes = max_entry_bytes
        self.stats = dict(hits=0, misses=0, corrupt=0, writes=0, errors=0, hit_texts=0,
                          migrated=0, migrated_texts=0)

    def _key(self, texts, lang, stage=None):
        if type(texts) is not list or any(type(text) is not str for text in texts):
            raise ValueError("cache inputs must be an exact list of normalized strings")
        if type(lang) is not str or not lang:
            raise ValueError("cache language is required")
        return hashlib.sha256(canonical_json({
            "schema_version": SCHEMA, "stage": stage or self.stage, "lang": lang, "texts": texts,
        })).hexdigest()

    def _path(self, key, stage=None):
        return self.root / (stage or self.stage) / key[:2] / f"{key}.json"

    @staticmethod
    def _validate(results, texts):
        if type(results) is not list or len(results) != len(texts):
            raise ValueError("cache result cardinality differs from inputs")
        for index, (result, text) in enumerate(zip(results, texts)):
            validate_ner_result(result, text, f"raw-cache[{index}]")

    def get(self, texts, lang="he"):
        results = self._read(self.stage, texts, lang) if self.max_bytes else None
        if results is None and self.max_bytes:
            for stage in self.compatible:
                results = self._read(stage, texts, lang)
                if results is not None:
                    self.stats["migrated"] += 1
                    self.stats["migrated_texts"] += len(texts)
                    # Best effort, like every write here: the answer is already verified.
                    self.put(texts, results, lang)
                    break
        if results is None:
            self.stats["misses"] += 1
            return None
        self.stats["hits"] += 1
        self.stats["hit_texts"] += len(texts)
        return results

    def _read(self, stage, texts, lang):
        """One verified entry of one directory, or None."""
        key = self._key(texts, lang, stage)
        path = self._path(key, stage)
        try:
            # One open/read supplies both the digest and parsed bytes: no hash/read
            # TOCTOU. Reject symlinks rather than following an unexpected cache path.
            if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
                raise ValueError("cache entry must not be a symlink")
            with path.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                if size <= 0 or size > min(self.max_bytes, self.max_entry_bytes):
                    raise ValueError("cache entry exceeds its allocation limit")
                # BufferedReader allocates the requested length even for a tiny
                # file. Read its checked size, never the multi-GB disk budget.
                # Size, digest and parsing all refer to this one open descriptor.
                raw = stream.read(size + 1)
            if len(raw) != size:
                raise ValueError("cache entry changed during read")
            value = json.loads(raw, object_pairs_hook=_unique)
            if type(value) is not dict or set(value) != {
                "schema_version", "stage", "input_sha256", "results", "results_sha256",
            }:
                raise ValueError("invalid cache envelope")
            if (type(value["schema_version"]) is not int or value["schema_version"] != SCHEMA
                    or value["stage"] != stage or value["input_sha256"] != key):
                raise ValueError("cache identity mismatch")
            payload = canonical_json(value["results"])
            if hashlib.sha256(payload).hexdigest() != value["results_sha256"]:
                raise ValueError("cache result digest mismatch")
            self._validate(value["results"], texts)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RuntimeError, UnicodeDecodeError, TypeError):
            self.stats["corrupt"] += 1
            return None
        return value["results"]

    def put(self, texts, results, lang="he"):
        key = self._key(texts, lang)
        self._validate(results, texts)  # Invalid model output is a fatal contract error.
        payload = canonical_json(results)
        raw = canonical_json({
            "schema_version": SCHEMA, "stage": self.stage, "input_sha256": key,
            "results_sha256": hashlib.sha256(payload).hexdigest(), "results": results,
        })
        if not self.max_bytes or len(raw) > min(self.max_bytes, self.max_entry_bytes):
            return False
        destination = self._path(key)
        temporary = None
        try:
            if (destination.is_symlink() or destination.parent.is_symlink()
                    or destination.parent.parent.is_symlink()):
                raise OSError("cache entry must not be a symlink")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if (destination.is_symlink() or destination.parent.is_symlink()
                    or destination.parent.parent.is_symlink()):
                raise OSError("cache entry must not be a symlink")
            with tempfile.NamedTemporaryFile(prefix=".ner-", dir=destination.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
            # Persist directory entry before acknowledging a reusable object.
            fd = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            self.stats["writes"] += 1
            return True
        except OSError:
            self.stats["errors"] += 1
            return False
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    self.stats["errors"] += 1

    def prune(self):
        """Sweep once in the driver, never for each batch; readers tolerate eviction.

        A grace period protects concurrently written entries; this is a soft byte
        ceiling during a run and a bounded cache between runs. No active handoff or
        CPU checkpoint is ever inside this separate root.
        """
        try:
            entries = []
            for stage in self.root.iterdir() if self.root.exists() else ():
                if not _HEX64.fullmatch(stage.name) or stage.is_symlink() or not stage.is_dir():
                    continue
                for path in stage.glob("*/*.json"):
                    if (path.is_symlink() or path.parent.is_symlink()
                            or not _HEX64.fullmatch(path.stem)):
                        continue
                    try:
                        info = path.stat()
                    except FileNotFoundError:
                        continue
                    entries.append((info.st_mtime, info.st_size, path))
            total = sum(size for _, size, _ in entries)
            removed = 0
            for modified, size, path in sorted(entries):
                if total <= self.max_bytes:
                    break
                if modified > time.time() - 600:
                    continue
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                total -= size
                removed += 1
            return {"bytes": total, "removed": removed, "budget_bytes": self.max_bytes}
        except OSError:
            self.stats["errors"] += 1
            return {"bytes": None, "removed": 0, "budget_bytes": self.max_bytes}
