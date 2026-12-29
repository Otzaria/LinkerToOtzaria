"""Explicit dependency DAG for reusable stages; the release fingerprint stays strict."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

SCHEMA = 1
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
# These files store, key and describe raw model output; none of them computes it.
# The envelope is versioned by raw_ner_cache.SCHEMA (part of every key), and what
# the writers bind is compared value by value below, never by their own bytes.
CACHE_BOOKKEEPING_SOURCES = frozenset({
    "src/raw_ner_cache.py", "src/stage_identity.py", "ci/write_stage_fingerprints.py",
})
NORMALIZER_STEPS = ("unidecode", "fn-marker", "html", "double-space", "maqaf", "cantillation")


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_stage_identities(*, normalization, ner, resolution, artifact):
    """Construct a DAG, keeping upstream identities inside every downstream key.

    Callers supply content digests, exact runtime and output settings, never mutable
    release labels alone. Resolver/dump changes invalidate resolved links while raw
    model output stays reusable. Unknown or missing identity must disable reuse.
    """
    documents = {}
    ids = {}
    for stage, inputs, parents in (
        ("normalization", normalization, ()),
        ("ner", ner, ("normalization",)),
        ("resolution", resolution, ("ner",)),
        ("artifact", artifact, ("resolution",)),
    ):
        if type(inputs) is not dict or not inputs:
            raise ValueError(f"{stage} requires nonempty immutable inputs")
        document = {
            "schema_version": SCHEMA, "stage": stage, "inputs": inputs,
            "parents": {parent: ids[parent] for parent in parents},
        }
        documents[stage] = document
        ids[stage] = fingerprint(document)
    return {"schema_version": SCHEMA, "fingerprints": ids, "stages": documents}


def raw_ner_content_document(ner_inputs, python_runtime):
    """Everything besides the texts themselves that decides a raw NER result.

    The strict ``ner`` stage also names its parent, the normalizer. A cache entry is
    keyed by the exact *normalized* strings, so a normalizer that writes one character
    differently already asks for another key, and one that writes the same strings asks
    the models the same question. Naming its source here would only discard answers.

    ``python_runtime`` is the digest of the installed environments' full freeze. The
    parent carried it, and it must stay: ``runtime`` lists only names and versions, and
    a package installed from a commit can change under the same version.
    """
    if type(ner_inputs) is not dict or type(ner_inputs.get("sources")) is not dict:
        raise ValueError("raw NER content identity requires the NER stage inputs")
    missing = {"models", "runtime", "settings", "upstream", "language", "input_contract"} - set(ner_inputs)
    if missing:
        raise ValueError(f"raw NER content identity lacks {sorted(missing)}")
    if type(python_runtime) is not str or not python_runtime:
        raise ValueError("raw NER content identity requires the Python runtime digest")
    return {
        "schema_version": SCHEMA, "stage": "raw-ner-content",
        "inputs": {**ner_inputs, "python_runtime": python_runtime, "sources": {
            name: digest for name, digest in ner_inputs["sources"].items()
            if name not in CACHE_BOOKKEEPING_SOURCES
        }},
    }


def _identity_name(identity):
    """The directory an identity describes: the hash of the document that named it."""
    return fingerprint(identity["ner"] if "ner" in identity else identity)


def _content_inputs(identity):
    """Inputs of a content identity, or of the strict stages that named older directories."""
    if type(identity) is not dict:
        raise ValueError("not a raw NER cache identity")
    if set(identity) == {"ner", "normalization"}:
        ner, parent = identity["ner"], identity["normalization"]
        if (type(ner) is not dict or type(parent) is not dict or ner.get("stage") != "ner"
                or ner.get("schema_version") != SCHEMA
                or ner.get("parents") != {"normalization": fingerprint(parent)}):
            raise ValueError("NER stage and its normalization parent do not match")
        return raw_ner_content_document(
            ner.get("inputs"), (parent.get("inputs") or {}).get("producer_runtime"))["inputs"]
    if (set(identity) != {"schema_version", "stage", "inputs"}
            or identity["schema_version"] != SCHEMA or identity["stage"] != "raw-ner-content"
            or type(identity["inputs"]) is not dict):
        raise ValueError("not a raw NER cache identity")
    return raw_ner_content_document(
        identity["inputs"], identity["inputs"].get("python_runtime"))["inputs"]


_ABSENT = object()


def _value(flat, path):
    # A setting or source that is not there is reviewed as null. Anywhere else a field
    # one side does not know is a difference, also when the other side holds null.
    return flat.get(path, None if path[0] in {"sources", "settings"} else _ABSENT)


def _flatten(value, path=()):
    if type(value) is dict:
        flat = {}
        for key, item in value.items():
            flat.update(_flatten(item, path + (key,)))
        return flat or {path: {}}
    return {path: value}


def load_lineage(path):
    """The reviewed registry: identities of older cache directories and equivalences."""
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if (type(value) is not dict or set(value) != {"schema_version", "identities", "equivalences"}
            or value["schema_version"] != 1 or type(value["identities"]) is not list
            or type(value["equivalences"]) is not list):
        raise ValueError("invalid raw NER cache lineage registry")
    for index, document in enumerate(value["identities"]):
        try:
            _content_inputs(document)
        except ValueError as error:
            raise ValueError(f"invalid identity {index} in the raw NER cache lineage: {error}") from error
    for index, item in enumerate(value["equivalences"]):
        if (type(item) is not dict or set(item) != {"path", "from", "to", "review"}
                or type(item["path"]) is not list or not item["path"]
                or any(type(part) is not str or not part for part in item["path"])
                or item["from"] == item["to"]
                or type(item["review"]) is not str or not item["review"].strip()):
            raise ValueError(f"invalid equivalence {index} in the raw NER cache lineage")
        # A different model, package, device or upstream checkout is a different answer,
        # whatever a review says; it has to be computed again.
        if item["path"][0] not in {"sources", "settings"}:
            raise ValueError(f"equivalence {index} may only name a source or a setting")
    return value


def _equivalent(path, old, new, equivalences):
    """Follow reviewed steps old -> ... -> new for one source or setting."""
    reached, pending = [old], [old]
    while pending:
        value = pending.pop()
        if type(value) is type(new) and value == new:
            return True
        for item in equivalences:
            if tuple(item["path"]) == path and item["from"] == value and item["to"] not in reached:
                reached.append(item["to"])
                pending.append(item["to"])
    return False


def compatible_cache_stages(current, lineage, cache_dir=None):
    """Cache directories whose answers the current producer would accept as its own.

    A directory is named by the hash of its identity document, so a document proves
    which directory it describes. Any difference that no review covers excludes it.
    """
    wanted = _flatten(_content_inputs(current))
    own = fingerprint(current)
    documents = []
    root = Path(cache_dir) if cache_dir else None
    if root is not None:
        found = []
        try:
            directories = list(root.iterdir()) if root.is_dir() else []
        except OSError as error:
            print(f"raw NER cache directories are unreadable: {error}", file=sys.stderr)
            directories = []
        for directory in directories:
            path = directory / "identity.json"
            if not _HEX64.fullmatch(directory.name) or directory.is_symlink() or path.is_symlink():
                continue
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
                if fingerprint(document) != directory.name:
                    raise ValueError("identity does not hash to its directory")
                _content_inputs(document)
                found.append((path.stat().st_mtime, directory.name, document))
            except FileNotFoundError:
                continue
            except (OSError, ValueError, TypeError) as error:
                print(f"ignoring raw NER cache {directory.name[:12]}: {error}", file=sys.stderr)
        documents = [(name, document) for _, name, document in sorted(found, key=lambda x: x[:2], reverse=True)]
    # Newest first; the registry holds the directories that predate identity.json.
    documents += [(_identity_name(document), document) for document in lineage["identities"]]
    accepted = []
    for name, document in documents:
        if name == own or name in accepted:
            continue
        offered = _flatten(_content_inputs(document))
        if all(_equivalent(path, _value(offered, path), _value(wanted, path), lineage["equivalences"])
               for path in sorted(set(offered) | set(wanted))):
            accepted.append(name)
    return accepted


def main():
    parser = argparse.ArgumentParser(description="Resolve which raw NER cache directories a producer may read.")
    parser.add_argument("--identity", required=True, type=Path, help="stage_fingerprints.json of this stack")
    parser.add_argument("--lineage", required=True, type=Path)
    parser.add_argument("--cache-dir", required=True, type=Path)
    args = parser.parse_args()
    current = json.loads(args.identity.read_text(encoding="utf-8"))["raw_ner_content"]
    name = fingerprint(current)
    accepted = compatible_cache_stages(current, load_lineage(args.lineage), args.cache_dir)
    # Leave the document beside its entries: the next change can then be compared
    # with this directory without anyone committing its identity.
    destination = args.cache_dir / name / "identity.json"
    try:
        if not destination.exists():
            from ner_handoff import write_json_atomic
            write_json_atomic(destination, current)
    except OSError as error:
        print(f"raw NER cache identity was not saved: {error}", file=sys.stderr)
    for stage in accepted:
        print(f"raw NER cache: also reading {stage}", file=sys.stderr)
    # Own stage, then the compatible ones; the first comma is always there.
    print(name + "," + ",".join(accepted))


if __name__ == "__main__":
    main()
