"""Measured, ordered inference for the pinned Sefaria spaCy server.

The model objects belong to the OrderedMicroBatcher's inference threads: one, or
LINKER_NER_LANES of them running separate calls at once.  Cache entries contain
immutable JSON bytes, never shared NESpan/NEDoc instances.  Runtime-changing knobs
are opt-in until a real-model replay qualifies them; defaults preserve the pinned
model call sizes and occurrence order.
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
import json
import os
import sys
import threading
import time


def _integer(name, default, minimum=0):
    value = int(os.environ.get(name, str(default)))
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def _chunks(values, size, chars, text_of):
    """Never split/truncate a text; an over-budget single item travels alone."""
    if not chars:
        # Preserve the original .pipe call and its internal batching by default.
        if values:
            yield values
        return
    batch, used = [], 0
    for value in values:
        length = len(text_of(value))
        if batch and (len(batch) >= size or used + length > chars):
            yield batch
            batch, used = [], 0
        batch.append(value)
        used += length
    if batch:
        yield batch


class _SpanCache:
    """Byte-bounded LRU owned by one immutable model service instance."""

    def __init__(self, limit):
        self.limit = limit
        self.data = OrderedDict()
        self.bytes = self.hits = self.misses = self.evictions = 0

    def get(self, key):
        item = self.data.get(key)
        if item is None:
            self.misses += 1
            return None
        self.hits += 1
        self.data.move_to_end(key)
        # A fresh object graph for every occurrence, including repeated hits.
        return json.loads(item[0])

    def put(self, key, value):
        if not self.limit:
            return
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        # Account for key/value objects and a conservative OrderedDict-node allowance.
        # This is an allocation budget, not a claim to measure process RSS exactly.
        cost = sys.getsizeof(raw) + sys.getsizeof(key) + sum(sys.getsizeof(x) for x in key) + 512
        old = self.data.pop(key, None)
        if old is not None:
            self.bytes -= old[1]
        if cost > self.limit:
            return
        while self.data and self.bytes + cost > self.limit:
            _, (_, previous_cost) = self.data.popitem(last=False)
            self.bytes -= previous_cost
            self.evictions += 1
        self.data[key] = (raw, cost)
        self.bytes += cost


class InferenceRunner:
    def __init__(self, models):
        self.models = {kind: dict(languages) for kind, languages in models.items()}
        self.entity_batch = _integer("LINKER_NER_ENTITY_BATCH_SIZE", 150, 1)
        self.part_batch = _integer("LINKER_NER_REF_PART_BATCH_SIZE", 150, 1)
        self.max_chars = _integer("LINKER_NER_MODEL_MAX_CHARS", 0)
        dedup = os.environ.get("LINKER_NER_REF_PART_DEDUP", "0")
        if dedup not in {"0", "1"}:
            raise ValueError("LINKER_NER_REF_PART_DEDUP must be 0 or 1")
        self.dedup = dedup == "1"
        self.cache = _SpanCache(_integer("LINKER_NER_REF_CACHE_BYTES", 0))
        if self.cache.limit and not self.dedup:
            raise ValueError("reference-part cache requires LINKER_NER_REF_PART_DEDUP=1")
        if self.cache.limit and _integer("LINKER_NER_LANES", 1, 1) > 1:
            raise ValueError("the reference-part cache belongs to a single inference lane")
        self._lock = threading.Lock()
        self._metrics = dict.fromkeys((
            "calls", "texts", "characters", "citations", "ref_part_inferred",
            "ref_part_unique", "named_entity_seconds", "partition_seconds",
            "ref_part_seconds", "serialization_seconds",
        ), 0)
        self.backends = {
            f"{kind}:{lang}": model.runtime_info() if hasattr(model, "runtime_info") else {"backend": "unknown"}
            for kind, languages in self.models.items() for lang, model in languages.items()
        }

    def metrics(self):
        with self._lock:
            return {
                **self._metrics,
                "entity_batch_size": self.entity_batch,
                "ref_part_batch_size": self.part_batch,
                "max_chars": self.max_chars,
                "ref_part_dedup": self.dedup,
                "ref_cache_bytes": self.cache.bytes,
                "ref_cache_limit_bytes": self.cache.limit,
                "ref_cache_entries": len(self.cache.data),
                "ref_cache_hits": self.cache.hits,
                "ref_cache_misses": self.cache.misses,
                "ref_cache_evictions": self.cache.evictions,
                "model_backends": self.backends,
            }

    def __call__(self, texts, lang, with_span_text):
        ner, parts = self.models["named_entity"][lang], self.models["ref_part"][lang]
        started = time.monotonic()
        spans_list = []
        for chunk in _chunks(texts, self.entity_batch, self.max_chars, lambda text: text):
            spans_list.extend(ner.bulk_predict(chunk, self.entity_batch))
        if len(spans_list) != len(texts):
            raise RuntimeError("named-entity model returned the wrong number of documents")
        after_ner = time.monotonic()
        # Keep upstream's ordering: non-citations first, citations in model order.
        citations, others = [], []
        for spans in spans_list:
            citations.append([span for span in spans if span.label in {"מקור", "Citation"}])
            others.append([span for span in spans if span.label not in {"מקור", "Citation"}])
        # Linear flattening instead of reduce(a + [...]), with explicit occurrence IDs.
        occurrences = [(span.text, (index, ordinal)) for index, spans in enumerate(citations)
                       for ordinal, span in enumerate(spans)]
        pending, occurrence_keys, resolved = [], {}, {}
        for text, occurrence in occurrences:
            key = (lang, text, with_span_text)
            if not self.dedup:
                pending.append((text, occurrence))
                continue
            occurrence_keys[occurrence] = key
            if key in resolved:
                continue
            value = self.cache.get(key)
            resolved[key] = value
            if value is None:
                pending.append((text, key))
        after_partition = time.monotonic()
        inferred = []
        for chunk in _chunks(pending, self.part_batch, self.max_chars, lambda item: item[0]):
            result = list(parts.bulk_predict_as_tuples(chunk, self.part_batch))
            if len(result) != len(chunk) or any(item[1] != source[1] for item, source in zip(result, chunk)):
                raise RuntimeError("reference-part model changed occurrence order or count")
            inferred.extend(result)
        after_parts = time.monotonic()
        for spans, key in inferred:
            value = [span.serialize(with_span_text) for span in spans]
            resolved[key] = value
            if self.dedup:
                self.cache.put(key, value)
        output = []
        for index, (cit_spans, other_spans) in enumerate(zip(citations, others)):
            serial = [span.serialize(with_span_text) for span in other_spans]
            for ordinal, span in enumerate(cit_spans):
                occurrence = (index, ordinal)
                key = occurrence_keys[occurrence] if self.dedup else occurrence
                # No mutable aliases across occurrences or across requests.
                ref_parts = deepcopy(resolved[key]) if self.dedup else resolved[key]
                value = span.serialize(with_span_text)
                value["parts"] = ref_parts
                serial.append(value)
            output.append({"entities": serial})
        ended = time.monotonic()
        with self._lock:
            increments = {
                "calls": 1, "texts": len(texts), "characters": sum(map(len, texts)),
                "citations": len(occurrences), "ref_part_inferred": len(pending),
                "ref_part_unique": len({text for text, _ in occurrences}),
                "named_entity_seconds": after_ner - started,
                "partition_seconds": after_partition - after_ner,
                "ref_part_seconds": after_parts - after_partition,
                "serialization_seconds": ended - after_parts,
            }
            for key, value in increments.items():
                self._metrics[key] += value
        return {"results": output}
