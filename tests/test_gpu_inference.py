"""Routing/cache equivalence tests; these do not claim GPU numerical parity."""
from copy import deepcopy
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "ci"))
from gpu_inference import InferenceRunner, _SpanCache


class Span:
    def __init__(self, text, start, end, label):
        self.source, self.start, self.end, self.label = text, start, end, label

    @property
    def text(self):
        return self.source[self.start:self.end]

    def serialize(self, with_span_text=False):
        value = {"label": self.label, "range": [self.start, self.end]}
        if with_span_text:
            value["text"] = self.text
        return value


class EntityModel:
    def __init__(self):
        self.calls = []

    def bulk_predict(self, texts, batch_size):
        self.calls.append((list(texts), batch_size))
        output = []
        for text in texts:
            if text == "none":
                output.append([])
                continue
            # Deliberately interleave citations/non-citations and include duplicate
            # text at distinct offsets, plus non-BMP and combining Unicode text.
            spans = [Span(text, 0, len(text), "מקור")]
            if "|" in text:
                at = text.index("|")
                spans = [Span(text, 0, at, "מקור"), Span(text, at, at + 1, "other"),
                         Span(text, at + 1, len(text), "Citation")]
            output.append(spans)
        return output


class PartModel:
    def __init__(self):
        self.calls = []

    def bulk_predict_as_tuples(self, inputs, batch_size):
        self.calls.append((list(inputs), batch_size))
        return [([Span(text, 0, len(text), "BOOK")], context) for text, context in inputs]


def runner(**config):
    entities, parts = EntityModel(), PartModel()
    with patch.dict(os.environ, config, clear=True):
        value = InferenceRunner({"named_entity": {"he": entities, "en": entities},
                                 "ref_part": {"he": parts, "en": parts}})
    return value, entities, parts


class InferenceTest(unittest.TestCase):
    def test_default_call_boundaries_and_legacy_entity_order(self):
        value, entities, parts = runner()
        result = value(["אב|אב", "none"], "he", False)
        self.assertEqual(result, {"results": [{"entities": [
            {"label": "other", "range": [2, 3]},
            {"label": "מקור", "range": [0, 2], "parts": [{"label": "BOOK", "range": [0, 2]}]},
            {"label": "Citation", "range": [3, 5], "parts": [{"label": "BOOK", "range": [0, 2]}]},
        ]}, {"entities": []}]})
        self.assertEqual(entities.calls, [(["אב|אב", "none"], 150)])
        self.assertEqual([text for text, _ in parts.calls[0][0]], ["אב", "אב"])
        self.assertEqual(parts.calls[0][1], 150)

    def test_dedup_cache_restores_every_unicode_occurrence_without_aliasing(self):
        baseline, _, _ = runner()
        candidate, _, parts = runner(LINKER_NER_REF_PART_DEDUP="1", LINKER_NER_REF_CACHE_BYTES="10000")
        texts = ["א😀ב|א😀ב", "א😀ב", "בְּרָכוֹת", "none"]
        expected = baseline(texts, "he", True)
        actual = candidate(texts, "he", True)
        self.assertEqual(actual, expected)
        self.assertEqual(sum(len(items) for items, _ in parts.calls), 2)
        actual["results"][0]["entities"][1]["parts"][0]["range"][0] = 999
        self.assertEqual(actual["results"][0]["entities"][2]["parts"][0]["range"], [0, 3])
        self.assertEqual(candidate(texts, "he", True), expected)
        self.assertEqual(sum(len(items) for items, _ in parts.calls), 2)
        # A different language/serialization contract must not hit an old entry.
        candidate(texts, "en", True)
        candidate(texts, "he", False)
        self.assertEqual(sum(len(items) for items, _ in parts.calls), 6)
        metrics = candidate.metrics()
        self.assertGreater(metrics["ref_cache_hits"], 0)
        self.assertLessEqual(metrics["ref_cache_bytes"], metrics["ref_cache_limit_bytes"])

    def test_separate_budgets_preserve_order_and_do_not_truncate_long_text(self):
        texts = ["אב", "ג" * 30, "אב|אב", "none", "דו"]
        baseline, _, _ = runner()
        candidate, entities, parts = runner(LINKER_NER_ENTITY_BATCH_SIZE="2",
            LINKER_NER_REF_PART_BATCH_SIZE="1", LINKER_NER_MODEL_MAX_CHARS="5")
        self.assertEqual(candidate(texts, "he", False), baseline(texts, "he", False))
        self.assertEqual([text for batch, _ in entities.calls for text in batch], texts)
        self.assertIn((["ג" * 30], 2), entities.calls)
        self.assertTrue(all(len(batch) <= 2 for batch, _ in entities.calls))
        self.assertTrue(all(size == 1 for _, size in parts.calls))

    def test_model_count_or_routing_mismatch_fails_closed(self):
        value, entities, parts = runner()
        entities.bulk_predict = lambda texts, size: []
        with self.assertRaisesRegex(RuntimeError, "number of documents"):
            value(["אב"], "he", False)
        value, entities, parts = runner()
        parts.bulk_predict_as_tuples = lambda inputs, size: [([], "wrong-occurrence")]
        with self.assertRaisesRegex(RuntimeError, "occurrence order"):
            value(["אב"], "he", False)

    def test_cache_is_bounded_and_values_do_not_alias(self):
        cache = _SpanCache(1600)
        for number in range(200):
            key = ("he", str(number), False)
            cache.put(key, [{"range": [0, 2], "label": "BOOK"}])
            self.assertLessEqual(cache.bytes, 1600)
        self.assertGreater(cache.evictions, 0)
        key = ("he", "199", False)
        first = cache.get(key)
        first[0]["range"][0] = 99
        self.assertEqual(cache.get(key)[0]["range"], [0, 2])
        cache.put(("he", "very-long" * 1000, False), [])
        self.assertLessEqual(cache.bytes, 1600)

    def test_invalid_config_does_not_silently_fall_back(self):
        for config in ({"LINKER_NER_REF_PART_DEDUP": "yes"},
                       {"LINKER_NER_ENTITY_BATCH_SIZE": "0"},
                       {"LINKER_NER_REF_CACHE_BYTES": "100"},
                       {"LINKER_NER_REF_CACHE_BYTES": "100", "LINKER_NER_REF_PART_DEDUP": "1",
                        "LINKER_NER_LANES": "2"}):
            with self.assertRaises(ValueError):
                runner(**config)


if __name__ == "__main__":
    unittest.main()
