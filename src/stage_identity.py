"""Explicit dependency DAG for reusable stages; the release fingerprint stays strict."""
from __future__ import annotations

import hashlib
import json

SCHEMA = 1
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
