import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'src'))
from linker_artifact import (BookKey, local_heading_ref, parse_local_heading_ref, validate_record)


class LocalHeadingContractTest(unittest.TestCase):
    def setUp(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/issue-4901-relative-targets.json').read_text())
        self.record = fixture['records'][0]
        self.book = BookKey.from_dict(self.record['book_key'])
        self.digest = fixture['local_target_hash']

    def test_shared_fixture_and_reserved_utf8_components_round_trip(self):
        self.assertEqual(local_heading_ref(self.book, self.digest), self.record['target_ref'])
        for book in (self.book, BookKey('מקור /+?%~*', 'ספר /+?%~* 😀')):
            encoded = local_heading_ref(book, self.digest)
            self.assertEqual(parse_local_heading_ref(encoded), (book, self.digest))
            self.assertNotIn('+', encoded)
            self.assertNotIn(' ', encoded)

    def test_unknown_versions_noncanonical_encoding_and_malformed_refs_are_not_guessed(self):
        valid = self.record['target_ref']
        for target in (
            'Yevamot 8b', valid.replace(':v1/', ':v2/'), valid + '/extra',
            valid.replace('%D7', '%d7'), valid.replace('%20', '+'),
            valid.replace('DictaToOtzaria', ''), valid.replace('DictaToOtzaria', '%FF'),
            valid.replace('DictaToOtzaria', '%Q0'), valid[:-1], valid[:-1] + 'G',
        ):
            with self.subTest(target=target):
                self.assertIsNone(parse_local_heading_ref(target))

    def test_local_artifacts_require_the_exact_source_identity_and_all_drift_guards(self):
        validate_record(self.record)
        invalid = [dict(self.record, target_ref=self.record['target_ref'].replace('v1/', 'v2/'))]
        for key in ('source_hash', 'context_ref', 'relative_direction'):
            changed = dict(self.record)
            changed.pop(key)
            invalid.append(changed)
        invalid.append(dict(self.record, book_key=dict(self.record['book_key'], source_name='OtherSource')))
        for record in invalid:
            with self.subTest(record=record), self.assertRaises(ValueError):
                validate_record(record)
        # The legacy ref contract is unchanged, including optional source hashes.
        legacy = dict(self.record, target_ref='Yevamot 8b')
        legacy.pop('source_hash')
        validate_record(legacy)


if __name__ == '__main__':
    unittest.main()
