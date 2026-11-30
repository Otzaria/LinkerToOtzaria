"""Shared contract for LinkerToOtzaria artifacts.

An *artifact record* is one clickable citation link, oriented source → target and
kept deliberately unresolved on the target side: it stores the target **ref**
(e.g. `"Psalms 16:8"`), not a resolved line id. Sefaria refs are resolved through
the build's sidecar; versioned local-heading refs use an exact source BookKey and
a unique heading content hash. Both resolve against the current library build.
See `LINKER_DELTA_PLAN.md` and `docs/relative-dicta-targets-4901.md`.

This module is the single source of truth for the artifact format. Both the linker
engine (`link_books.py`, stage 2) and the incremental driver (stage 3) import it —
never re-implement the schema or the filename scheme elsewhere.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Iterable, Iterator, Optional
from urllib.parse import quote, unquote

SCHEMA_VERSION = 1

_HASH_RE = re.compile(r"[0-9a-f]{16}\Z")
LOCAL_HEADING_NAMESPACE = "otzaria-heading:"
_LOCAL_HEADING_PREFIX = LOCAL_HEADING_NAMESPACE + "v1/"


def content_hash(content: str) -> str:
    """Stable digest of a source line's stored content (line.content).

    The linker records it per link so the build can DROP a link whose source line changed
    since the snapshot the offsets were computed against — turning a would-be wrong-offset
    anchor into a safe miss, recovered on the next re-link of that source book. Guards the
    source side the way `resolveRefs` guards the target side. First 16 sha1 hex chars: 64
    bits is ample for a per-line integrity check. Must match the Kotlin importer's digest.
    """
    return hashlib.sha1(content.encode("utf-8")).hexdigest()[:16]

# One JSONL file per source book, under artifacts/<source_name>/<title>.jsonl.
# The authoritative identity is the `book_key` stored inside every record; the
# path is only a stable, filesystem-safe handle. POSIX forbids only "/" and NUL,
# but we also neutralise the Windows-reserved set so the repo checks out anywhere.
_UNSAFE = re.compile(r'[/\\:*?"<>|\x00-\x1f]')


def _sanitize_component(s: str) -> str:
    out = _UNSAFE.sub("_", s).strip()
    if not out:
        raise ValueError(f"book_key component sanitizes to empty: {s!r}")
    return out


@dataclass(frozen=True)
class BookKey:
    """Matches the generator's `BookKey(sourceName, canonicalHeTitle)` exactly.

    Derived from the DB as `(source.name, COALESCE(book.heRef, book.title))` — the
    same identity the Phase-2 importer maps back to a bookId.
    """

    source_name: str
    canonical_he_title: str

    def to_dict(self) -> dict:
        return {"source_name": self.source_name, "canonical_he_title": self.canonical_he_title}

    @staticmethod
    def from_dict(d: dict) -> "BookKey":
        return BookKey(d["source_name"], d["canonical_he_title"])


def local_heading_ref(book: BookKey, heading_hash: str) -> str:
    """Stable own-book target: exact BookKey plus a unique heading's content hash.

    Components use canonical UTF-8 percent encoding, not form encoding. No line
    index/id is exported: the consumer finds the heading in the current book.
    The namespace extends schema v1's target_ref string; old consumers skip it.
    """
    if not book.source_name or not book.canonical_he_title or not _HASH_RE.fullmatch(heading_hash):
        raise ValueError("a local heading needs a complete BookKey and content hash")
    return _LOCAL_HEADING_PREFIX + "/".join((
        quote(book.source_name, safe=""), quote(book.canonical_he_title, safe=""), heading_hash))


def parse_local_heading_ref(target: str) -> Optional[tuple[BookKey, str]]:
    """Accept only the versioned canonical spelling, without guessing a legacy ref."""
    if not target.startswith(_LOCAL_HEADING_PREFIX):
        return None
    parts = target[len(_LOCAL_HEADING_PREFIX):].split("/")
    if len(parts) != 3 or not _HASH_RE.fullmatch(parts[2]):
        return None
    try:
        book = BookKey(*(unquote(part, encoding="utf-8", errors="strict") for part in parts[:2]))
        if local_heading_ref(book, parts[2]) != target:
            return None
    except (UnicodeError, ValueError):
        return None
    return book, parts[2]


@dataclass(frozen=True)
class LinkRecord:
    book_key: BookKey
    line_index: int           # 0-based index into the source book's lines (== line.lineIndex)
    start: int                # offset into the stored line content (line.content), HTML included;
                              # UTF-16 code units (the Kotlin consumer's String indexing) — the
                              # engine converts spaCy's code-point offsets on non-BMP lines
    end: int                  # exclusive; end > start
    target_ref: str           # canonical Sefaria ref or versioned local heading ref — the stable key
    line_index_base: int = 0  # only 0 is supported; explicit for forward-safety
    source_path: Optional[str] = None  # optional, debug only — never authoritative
    source_hash: Optional[str] = None  # content_hash(source line content); build safe-drops on mismatch
    context_ref: Optional[str] = None  # exact snapshot context, only on explicit relative citations
    relative_direction: Optional[str] = None  # "above" or "below" when context_ref is present

    def to_dict(self) -> dict:
        d = {
            "book_key": self.book_key.to_dict(),
            "line_index": self.line_index,
            "line_index_base": self.line_index_base,
            "start": self.start,
            "end": self.end,
            "target_ref": self.target_ref,
        }
        if self.source_path is not None:
            d["source_path"] = self.source_path
        if self.source_hash is not None:
            d["source_hash"] = self.source_hash
        if self.context_ref is not None:
            d["context_ref"] = self.context_ref
        if self.relative_direction is not None:
            d["relative_direction"] = self.relative_direction
        return d

    @staticmethod
    def from_dict(d: dict) -> "LinkRecord":
        validate_record(d)
        return LinkRecord(
            book_key=BookKey.from_dict(d["book_key"]),
            line_index=d["line_index"],
            start=d["start"],
            end=d["end"],
            target_ref=d["target_ref"],
            line_index_base=d.get("line_index_base", 0),
            source_path=d.get("source_path"),
            source_hash=d.get("source_hash"),
            context_ref=d.get("context_ref"),
            relative_direction=d.get("relative_direction"),
        )


_ALLOWED_KEYS = {
    "book_key", "line_index", "line_index_base", "start", "end", "target_ref",
    "source_path", "source_hash", "context_ref", "relative_direction",
}
_ALLOWED_BOOK_KEY_KEYS = {"source_name", "canonical_he_title"}


def validate_record(d: dict) -> None:
    """Raise ValueError if `d` is not a well-formed artifact record. Fails loudly —
    there is no lenient/skip path (see the project's no-heuristics rule). Shape
    rules match schema/artifact.schema.json, including additionalProperties: false;
    local refs additionally require canonical encoding and exact BookKey equality."""
    if not isinstance(d, dict):
        raise ValueError(f"record is not an object: {type(d).__name__}")
    extra = set(d) - _ALLOWED_KEYS
    if extra:
        raise ValueError(f"unknown field(s): {sorted(extra)}")
    bk = d.get("book_key")
    if not isinstance(bk, dict):
        raise ValueError("book_key missing or not an object")
    bk_extra = set(bk) - _ALLOWED_BOOK_KEY_KEYS
    if bk_extra:
        raise ValueError(f"unknown book_key field(s): {sorted(bk_extra)}")
    for f in ("source_name", "canonical_he_title"):
        v = bk.get(f)
        if not isinstance(v, str) or not v:
            raise ValueError(f"book_key.{f} must be a non-empty string")
    li = d.get("line_index")
    if not isinstance(li, int) or isinstance(li, bool) or li < 0:
        raise ValueError("line_index must be a non-negative integer")
    base = d.get("line_index_base", 0)
    if base != 0:
        raise ValueError(f"line_index_base must be 0 (got {base!r})")
    s, e = d.get("start"), d.get("end")
    for name, v in (("start", s), ("end", e)):
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if not (e > s):
        raise ValueError(f"end ({e}) must be greater than start ({s})")
    tr = d.get("target_ref")
    if not isinstance(tr, str) or not tr:
        raise ValueError("target_ref must be a non-empty string")
    sp = d.get("source_path")
    if sp is not None and not isinstance(sp, str):
        raise ValueError("source_path, when present, must be a string")
    sh = d.get("source_hash")
    if sh is not None and (not isinstance(sh, str) or not _HASH_RE.match(sh)):
        raise ValueError("source_hash, when present, must be 16 lowercase hex chars")
    context_ref = d.get("context_ref")
    direction = d.get("relative_direction")
    if (context_ref is None) != (direction is None):
        raise ValueError("context_ref and relative_direction must be present together")
    if context_ref is not None and (not isinstance(context_ref, str) or not context_ref.strip()):
        raise ValueError("context_ref, when present, must be a non-empty string")
    if direction is not None and direction not in {"above", "below"}:
        raise ValueError("relative_direction must be 'above' or 'below'")
    if tr.startswith(LOCAL_HEADING_NAMESPACE):
        target = parse_local_heading_ref(tr)
        if target is None or target[0] != BookKey.from_dict(bk):
            raise ValueError("a local heading target must name the exact source BookKey")
        if sh is None or context_ref is None:
            raise ValueError("a local heading target requires source_hash, context_ref and direction")


def book_key_to_relpath(bk: BookKey) -> str:
    """Deterministic repo-relative path for a book's artifact file."""
    return os.path.join(
        "artifacts",
        _sanitize_component(bk.source_name),
        _sanitize_component(bk.canonical_he_title) + ".jsonl",
    )


def read_artifact(path: str) -> Iterator[LinkRecord]:
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                yield LinkRecord.from_dict(json.loads(line))
            except Exception as exc:
                raise ValueError(f"{path}:{lineno}: {exc}") from exc


def remove_artifact(path: str) -> bool:
    """Retire a book's artifact; True when THIS call removed it.

    EAFP on purpose.  `if os.path.exists(p): os.remove(p)` is two syscalls with a
    window between them, and more than one resolver process could reach the same
    now-empty book: that window killed 36 workers across the two 2026-09-06 relinks
    (`FileNotFoundError` raised at `link_books.py:1620`, `os.remove(out_path)`), each
    death spending one of the two bounded restarts a label is allowed.  Removal is
    idempotent — callers want the post-condition "no artifact at `path`", not the
    syscall — so the loser of a race reports False instead of raising.
    """
    try:
        os.remove(path)
    except FileNotFoundError:
        return False
    return True


def write_artifact(path: str, records: Iterable[LinkRecord]) -> int:
    """Write all records for a single book to `path`. Asserts every record shares the
    same book_key (one file per book). Returns the number of records written."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Atomic: write to a PROCESS-UNIQUE temp then rename, so a crash/steal mid-write never
    # leaves a truncated artifact — readers only ever see a complete file (or the previous
    # one). The pid suffix keeps two workers racing the same book (stale-claim steal) from
    # sharing one temp file and interleaving / breaking each other's os.replace.
    tmp = f"{path}.{os.getpid()}.tmp"
    count = 0
    book_key = None
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            for r in records:
                if book_key is None:
                    book_key = r.book_key
                elif r.book_key != book_key:
                    raise ValueError(
                        f"write_artifact: {path} received records for distinct book_keys; "
                        "expected one book"
                    )
                fh.write(json.dumps(r.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
                count += 1
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        raise
    return count
