"""Own-work, named-commentary and Gemara targets on the pinned #4901 source."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from test_recovery_evidence import lb, citation, NS
from test_citation_plausibility import TalmudRef


class Ref(TalmudRef):
    HEBREW = dict(TalmudRef.HEBREW, **{
        'Yevamot': 'יבמות',
        'Tosafot on Yevamot': 'תוספות על יבמות',
        'Rosh on Yevamot': 'רא"ש על יבמות',
    })
    LAST = dict(TalmudRef.LAST, **{'Yevamot': 122, 'Tosafot on Yevamot': 122})


class DictaRelativeTargetsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads((Path(__file__).parent / 'fixtures/issue-4901-relative-targets.json').read_text())
        self.book = lb.BookKey.from_dict(self.fixture['book_key'])
        self.content = self.fixture['source_content']
        self.context = self.fixture['context_ref']
        self.headings = [(h['line_index'], h['content'], f'{self.book.canonical_he_title} {h["line_index"] + 1}')
                         for h in self.fixture['headings']]
        self.leaf = object()
        self.named_titles = {'הרא"ש': Ref('Rosh on Yevamot'), 'בגיטין': Ref('Gittin')}

        def continuation(phrase, **_):
            ref = self.named_titles.get(phrase)
            return ({self.leaf: [NS(ref=lambda: ref)]}, None) if ref else (None, None)

        self.linker = NS(_ref_resolver=NS(get_ref_part_title_trie=lambda: NS(get_continuations=continuation)))
        module = types.ModuleType('sefaria.model.linker.ref_part')
        module.LEAF_TRIE_ENTRY = self.leaf
        self.modules = mock.patch.dict(sys.modules, {'sefaria.model.linker.ref_part': module})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.books = mock.patch.object(lb, '_bavli_chapter_books', return_value=(
            ('Yevamot', ('יבמות',), ()), ('Gittin', ('גיטין',), ()),
        ))
        self.books.start()
        self.addCleanup(self.books.stop)
        lb._TARGET_TEXT_CACHE.clear()

    def run_line(self, content=None, anchors=None, refs=None, headings=None, context=None,
                 failed=False, history=None, artifact_path=None):
        content = self.content if content is None else content
        anchors = [c['text'] for c in self.fixture['citations']] if anchors is None else anchors
        refs = ['Yevamot 8b', 'Yevamot 39a', 'Yevamot 78a', 'Tosafot on Yevamot 8b'] if refs is None else refs
        contexts = []
        citations = [citation(content, anchor, [('RELATIVE', anchor.split()[0]),
            ('NUMBERED', anchor.split('(', 1)[1].rstrip(')'))],
            refs=[] if failed else [Ref(ref)], failed=failed) for anchor, ref in zip(anchors, refs)]

        def bulk_link(_texts, book_context_refs=None, **_):
            contexts.append(book_context_refs)
            return [NS(resolved_refs=citations)]

        self.linker.bulk_link = bulk_link
        context = self.context if context is None else context
        source = (352, content, context)
        all_lines = sorted((self.headings if headings is None else headings) + [source])
        positions = lb.talmud_positions(self.book, all_lines, Ref)
        rows, _ = lb.process_batch(self.linker, self.book, [source], self.fail,
            context_ref_factory=Ref, talmud_positions=positions, ibid_context=history)
        self.assertEqual(contexts, [[None]], 'a line-count context must not become a Sefaria work')
        if artifact_path is not None:
            self.assertEqual(lb.write_artifact(str(artifact_path), rows), len(rows))
        return [row.to_dict() for row in rows]

    def test_real_source_exports_the_shared_consumer_fixture(self):
        self.assertEqual(lb.content_hash(self.content), self.fixture['provenance']['line_hash'])
        with tempfile.TemporaryDirectory() as temporary:
            artifact = Path(temporary) / 'source.jsonl'
            self.assertEqual(self.run_line(artifact_path=artifact), self.fixture['records'])
            self.assertEqual([json.loads(line) for line in artifact.read_text().splitlines()],
                             self.fixture['records'])

    def test_failed_candidates_receive_the_same_independent_work_proof(self):
        self.assertEqual(self.run_line(failed=True), self.fixture['records'])

    def test_duplicate_or_missing_local_headings_never_fall_back_to_gemara(self):
        target = next(row for row in self.headings if row[0] == 220)
        for headings in (
            [row for row in self.headings if row[0] != 220],
            self.headings + [(3500, target[1], 'duplicate')],
        ):
            with self.subTest(headings=len(headings)):
                self.assertEqual(self.run_line(headings=headings), self.fixture['records'][1:])

    def test_heading_relocation_keeps_the_stable_target_ref(self):
        headings = [(221 if index == 220 else index, content, context)
                    for index, content, context in self.headings]
        self.assertEqual(self.run_line(headings=headings), self.fixture['records'])

    def test_different_heading_text_for_the_same_amud_is_still_ambiguous(self):
        headings = self.headings + [(3500, '<h2>דף ח ע"ב</h2>', 'duplicate address')]
        self.assertEqual(self.run_line(headings=headings), self.fixture['records'][1:])

    def test_the_same_daf_has_three_distinct_owners(self):
        for prefix, expected in (
            ('כתבתי ', self.fixture['records'][0]['target_ref']),
            ('כדאמרינן ', 'Yevamot 8b'),
            ("כמו שכתבו התוספ' ", 'Tosafot on Yevamot 8b'),
        ):
            with self.subTest(prefix=prefix):
                rows = self.run_line(prefix + 'לעיל (ח:)', ['לעיל (ח:)'], ['Yevamot 8b'])
                self.assertEqual([row['target_ref'] for row in rows], [expected])

    def test_a_position_map_from_another_source_does_not_supply_our_heading(self):
        positions = lb.talmud_positions(self.book, sorted(self.headings + [(352, self.content, self.context)]), Ref)
        foreign = lb.BookKey('OtherSource', self.book.canonical_he_title)
        self.assertIsNone(lb.local_relative_heading_ref(foreign, positions, 352, Ref('Yevamot 8b'), 'above'))

    def test_context_direction_foreign_tractate_and_foreign_writer_remain_guards(self):
        cases = [
            ('כתבתי לקמן (ח:)', 'לקמן (ח:)', 'Yevamot 8b'),
            ('כתבתי לעיל (ח:)', 'לעיל (ח:)', 'Gittin 8b'),
            ('כתב הרא"ש לעיל (ח:)', 'לעיל (ח:)', 'Yevamot 8b'),
            ('עיין בחזו"ז לקמן (ל"ט.)', 'לקמן (ל"ט.)', 'Yevamot 39a'),
            ('בספר לענ"ד לקמן (ל"ט.)', 'לקמן (ל"ט.)', 'Yevamot 39a'),
            ('כתבו בתוספות ישנים לעיל (ח:)', 'לעיל (ח:)', 'Yevamot 8b'),
        ]
        for text, anchor, ref in cases:
            with self.subTest(text=text):
                self.assertEqual(self.run_line(text, [anchor], [ref]), [])
        self.assertEqual(self.run_line(context=''), [])

    def test_a_known_work_alias_is_not_reclassified_as_an_ordinary_abbreviation(self):
        self.named_titles['לענ"ד'] = Ref('Rosh on Yevamot')
        self.assertEqual(self.run_line('לענ"ד כתבתי לעיל (ח:)', ['לעיל (ח:)'], ['Yevamot 8b']), [])

    def test_named_commentary_cannot_erase_a_foreign_work_in_the_clause(self):
        for prefix in ('בגיטין כתבו התוספ\' ', 'כתב הרא"ש כמו שכתבו התוספ\' ',
                       'בספר אב"ג כתבו התוספ\' ', 'הרב אב"ג כתבו התוספ\' '):
            for failed in (False, True):
                with self.subTest(prefix=prefix, failed=failed):
                    self.assertEqual(self.run_line(prefix + 'לעיל (ח:)', ['לעיל (ח:)'],
                                                   ['Yevamot 8b'], failed=failed), [])

    def test_named_commentary_accepts_its_own_tractate_and_stops_at_a_clause_boundary(self):
        self.named_titles['ביבמות'] = Ref('Yevamot')
        for prefix in ('ביבמות כתבו התוספ\' ', 'בגיטין אמרו כך; כתבו התוספ\' '):
            with self.subTest(prefix=prefix):
                rows = self.run_line(prefix + 'לעיל (ח:)', ['לעיל (ח:)'], ['Yevamot 8b'])
                self.assertEqual([row['target_ref'] for row in rows], ['Tosafot on Yevamot 8b'])

    def test_a_local_self_reference_does_not_seed_a_gemara_ibid_antecedent(self):
        history = lb.IbidContext()
        history.resolve = lambda _linker, invoke: invoke()
        rows = self.run_line('כתבתי לעיל (ח:)', ['לעיל (ח:)'], ['Yevamot 8b'], history=history)
        self.assertEqual([row['target_ref'] for row in rows], [self.fixture['records'][0]['target_ref']])
        self.assertIsNone(history.last_emitted_ref)
        self.assertIsNone(history.previous_citation[4])


if __name__ == '__main__':
    unittest.main()
