import gzip
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "ci"))
import ner_shared_model_probe as probe


class ModelProbeTest(unittest.TestCase):
    def test_compressed_golden_corpus_preserves_exact_normalized_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.json.gz"
            raw = gzip.compress(json.dumps({"cases": [
                {"normalized": "אב😀", "ner": {"entities": []}},
                {"normalized": "בּ", "ner": {"entities": []}},
            ]}, ensure_ascii=False).encode())
            path.write_bytes(raw)
            texts, expected, digest = probe.load_corpus(path)
            self.assertEqual(texts, ["אב😀", "בּ"])
            self.assertEqual(expected, [{"entities": []}, {"entities": []}])
            self.assertEqual(digest, __import__("hashlib").sha256(raw).hexdigest())

    def test_partial_or_duplicate_golden_contract_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.json"
            for value in ('{"texts":[],"texts":["x"]}',
                          '[{"normalized":"a","ner":{}},{"normalized":"b"}]',
                          '[{"content":"raw, not normalized"}]'):
                path.write_text(value)
                with self.assertRaises(ValueError):
                    probe.load_corpus(path)

    def test_out_of_order_request_completion_cannot_reorder_corpus(self):
        texts = [str(index) for index in range(7)]
        def post(_base, batch, _lang):
            if batch[0] == "0":
                time.sleep(.03)
            return [{"number": text} for text in batch], .01
        with patch.object(probe, "post", side_effect=post):
            output, durations, count = probe.replay("unused", texts, "he", 2, 3)
        self.assertEqual(output, [{"number": text} for text in texts])
        self.assertEqual((count, len(durations)), (4, 4))


if __name__ == "__main__":
    unittest.main()
