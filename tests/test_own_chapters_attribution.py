"""PR25: a printed own-tractate address must not erase its work's owner.

These exercise process_batch with controlled NER/resolver inputs. They do not
claim a live-model or full-corpus replay. The two Zevachim texts are from the
library's Tosafot, 66a and 36a respectively.
"""
import unittest
from unittest import mock

import test_chapter_daf_recovery as helpers
from test_chapter_daf_recovery import Ref, lb


class OwnChaptersAttributionTest(unittest.TestCase):
    records = helpers.ChapterDafRecoveryTest.records

    def setUp(self):
        helpers.ChapterDafRecoveryTest.setUp(self)
        # The fixture does not implement the upstream RawRef cloning API.
        mock.patch.object(lb, 'chapter_led_citation', return_value=None).start()
        trie = self.linker._ref_resolver.get_ref_part_title_trie()
        original = trie.get_continuations
        trie.get_continuations = lambda phrase, **kwargs: (
            ({'leaf': [helpers.NS(ref=lambda: Ref('Gittin'))]}, None)
            if phrase == 'ובגיטין' else original(phrase, **kwargs))
        self.linker._ref_resolver.get_ref_part_title_trie = lambda: trie

    def test_library_postfix_explanation_belongs_to_tosafot(self):
        anchor = 'בסוף פירקין דלעיל (דף סה:'
        text = anchor + ') פירשתי דלא ידעינן מנא ליה עיכובא בעולה:'
        for kind in ('NAMED', 'RELATIVE'):
            for refs in ((), ('Zevachim 65b',), ('Tosafot on Zevachim 65b:2:1',)):
                with self.subTest(kind=kind, refs=refs):
                    rows = self.records(text, anchor, [(kind, 'בסוף פירקין דלעיל'),
                        ('NUMBERED', 'דף סה:')], refs=refs, source='Tosafot on Zevachim 66a:1:1')
                    self.assertEqual([r.target_ref for r in rows],
                        [refs[0] if refs and refs[0].startswith('Tosafot') else 'Tosafot on Zevachim 65b'])

    def test_library_third_person_interpretations_do_not_become_gemara(self):
        anchor = 'בפירקין דלעיל (דף כט.'
        text = "צריך ליישב סוגיא זו לכל הלשונות שפי' " + anchor + ') מקום משולש:'
        for kind in ('NAMED', 'RELATIVE'):
            rows = self.records(text, anchor, [(kind, 'בפירקין דלעיל'), ('NUMBERED', 'דף כט.')],
                source='Tosafot on Zevachim 36a:1:1')
            self.assertEqual(rows, [], kind)

    def test_postfix_self_ownership_preserves_existing_segment_precision(self):
        for locator in ('בפירקין דלעיל', 'ובפרקין דלעיל', 'בסוף פירקין דלעיל'):
            anchor = locator + ' (דף כא.'
            for predicate in ('פרישית לה', 'פירשתי דלא ידעינן', 'ביארנו ענין זה', 'כתבתי בענין זה'):
                for kind in ('NAMED', 'RELATIVE'):
                    for refs in ((), ('Shevuot 21a:3',), ('Rashi on Shevuot 21a:2:1',)):
                        with self.subTest(locator=locator, predicate=predicate, kind=kind, refs=refs):
                            rows = self.records(anchor + ') ' + predicate, anchor,
                                [(kind, locator), ('NUMBERED', 'דף כא.')], refs=refs,
                                source='Rashi on Shevuot 36b:1:1', context_type='CURRENT_BOOK')
                            self.assertEqual([r.target_ref for r in rows],
                                [refs[0] if refs and refs[0].startswith('Rashi') else 'Rashi on Shevuot 21a'])

    def test_subordinate_coordinated_and_new_sentence_writers_do_not_own_the_location(self):
        anchor = 'בפירקין דלעיל (דף כא.'
        for tail in (') ופירשתי בענין אחר', ') כדפירשתי במקום אחר', ') שהבאתי ראיה',
                     ') אפרש להלן', '). פירשתי דלא ידעינן', ') לא פירשתי כן'):
            text = 'כדאמרינן ' + anchor + tail
            self.assertIsNone(lb.citation_local_attribution(text, len('כדאמרינן '),
                                                          len('כדאמרינן ' + anchor)), tail)
            rows = self.records(text, anchor, [('NAMED', 'בפירקין דלעיל'), ('NUMBERED', 'דף כא.')],
                                source='Rashi on Shevuot 36b:1:1')
            self.assertEqual([r.target_ref for r in rows], ['Shevuot 21a'], tail)

    def test_full_prefix_attribution_cannot_disappear_at_any_distance(self):
        anchor = 'ובפרקין דלעיל (דף כא.'
        for owner in ('ברש"י', 'בגיטין', 'בספר פלוני', 'בחידושי פלוני', 'כדפרישנא', "שפי'"):
            for distance in (0, 3, 6, 12, 65):
                before = owner + ' ' + 'באותו ענין ' * distance
                for kind in ('NAMED', 'RELATIVE'):
                    for tail in (')', ') איפליגו בה'):
                        with self.subTest(owner=owner, distance=distance, kind=kind, tail=tail):
                            rows = self.records(before + anchor + tail, anchor,
                                [(kind, 'ובפרקין דלעיל'), ('NUMBERED', 'דף כא.')],
                                source='Tosafot on Shevuot 36b:1:1')
                            self.assertFalse(any(r.target_ref.startswith('Shevuot ') for r in rows))

    def test_completed_gemara_clause_cannot_hide_a_second_work_or_writer(self):
        anchor = 'ובפרקין דלעיל (דף כא.'
        for owner in ('ברש"י', 'בגיטין', 'בספר פלוני', 'בחידושי פלוני', 'כדפרישנא', "שפי'"):
            for location in ('before', 'after'):
                discussion = 'ובגיטין פליגי בה איכא למ"ד אין זיקה '
                before = (owner + ' באותו ענין שם ' + discussion if location == 'before'
                          else discussion + owner + ' באותו ענין שם ')
                rows = self.records(before + anchor + ') איפליגו בה', anchor,
                    [('NAMED', 'ובפרקין דלעיל'), ('NUMBERED', 'דף כא.')],
                    source='Tosafot on Shevuot 36b:1:1')
                self.assertFalse(any(r.target_ref.startswith('Shevuot ') for r in rows), (owner, location))

    def test_completed_discussion_requires_its_own_predicate_and_a_new_quotation(self):
        anchor = 'ובפרקין דלעיל (דף כא.'
        for before, after, targets in (
            ('ובגיטין פליגי בה איכא למ"ד אין זיקה ', ') איפליגו בה', ['Shevuot 21a']),
            ('ובגיטין אמרו כך ', ') אמרינן כן', ['Shevuot 21a']),
            ('ובגיטין באותו ענין שם ', ') איפליגו בה', []),
            ('ובגיטין פליגי בה ', ') באותו ענין', []),
            ('בגיטין פליגי בה ', ') איפליגו בה', []),
            ('ובגיטין דתנן שם ', ') איפליגו בה', []),
        ):
            rows = self.records(before + anchor + after, anchor,
                [('NAMED', 'ובפרקין דלעיל'), ('NUMBERED', 'דף כא.')],
                source='Tosafot on Shevuot 36b:1:1')
            self.assertEqual([r.target_ref for r in rows], targets, (before, after))

    def test_html_niqqud_and_utf16_keep_ownership_and_original_offsets(self):
        anchor = 'בפירקין דלעיל (דף כא.'
        text = '😀 ' + anchor + ') <b>פֵּירַשְׁתִּי</b> דלא ידעינן'
        rows = self.records(text, anchor, [('NAMED', 'בפירקין דלעיל'), ('NUMBERED', 'דף כא.')],
                            source='Rashi on Shevuot 36b:1:1')
        self.assertEqual([r.target_ref for r in rows], ['Rashi on Shevuot 21a'])
        self.assertEqual(rows[0].source_hash, lb.content_hash(text))
        self.assertEqual(text.encode('utf-16-le')[2*rows[0].start:2*rows[0].end].decode('utf-16-le'), anchor)

    def test_unavailable_own_commentary_does_not_create_a_new_gemara_guess(self):
        anchor = 'בפירקין דלעיל (דף כא.'
        original = Ref.is_empty
        with mock.patch.object(Ref, 'is_empty', lambda ref: bool(ref.index.base_text_titles) or original(ref)):
            lb._TARGET_TEXT_CACHE.clear()
            rows = self.records(anchor + ') פרישית לה', anchor,
                [('RELATIVE', 'בפירקין דלעיל'), ('NUMBERED', 'דף כא.')],
                source='Rashi on Shevuot 36b:1:1')
            self.assertEqual(rows, [])

    def test_new_postfix_ownership_cannot_borrow_a_foreign_work_from_a_long_clause(self):
        anchor = 'בפירקין דלעיל (דף כא.'
        for before in ('בגיטין ', 'בגיטין ' + 'באותו ענין ' * 8,
                       'ברש"י ' + 'באותו ענין ' * 8, 'בספר פלוני ' + 'באותו ענין ' * 8):
            rows = self.records(before + anchor + ') פירשתי דלא ידעינן', anchor,
                [('NAMED', 'בפירקין דלעיל'), ('NUMBERED', 'דף כא.')],
                source='Tosafot on Shevuot 36b:1:1')
            self.assertEqual(rows, [], before)

    def test_a_correct_base_segment_is_preserved_after_construct_address_proof(self):
        for locator in ('בפירקין דלעיל', 'ובפרקין דלעיל', 'בסוף פירקין דלעיל'):
            anchor = locator + ' (דף כא.'
            for kind in ('NAMED', 'RELATIVE'):
                rows = self.records('כדאמרינן ' + anchor + ') אמרו כך', anchor,
                    [(kind, locator), ('NUMBERED', 'דף כא.')], refs=['Shevuot 21a:3'],
                    source='Tosafot on Shevuot 36b:1:1')
                self.assertEqual([r.target_ref for r in rows], ['Shevuot 21a:3'], (locator, kind))

    def test_construct_recovery_does_not_replace_an_established_commentary(self):
        anchor = 'בפירקין דלעיל (דף כא.'
        for source, target in (('Rashi on Shevuot 36b:1:1', 'Rashi on Shevuot 21a:2:1'),
                               ('Tosafot on Shevuot 36b:1:1', 'Tosafot on Shevuot 21a:2:1')):
            for before, tail in (('', ')'), ('כדאמרינן ', ')'), ('', ') איפליגו בה')):
                rows = self.records(before + anchor + tail, anchor,
                    [('RELATIVE', 'בפירקין דלעיל'), ('NUMBERED', 'דף כא.')], refs=[target],
                    source=source, context_type='CURRENT_BOOK')
                self.assertEqual([r.target_ref for r in rows], [target], (source, before, tail))

    def test_lamad_discourse_does_not_change_ordinary_relative_ownership(self):
        anchor = 'לעיל (דף כא.'
        rows = self.records('איכא למ"ד אין זיקה ' + anchor + ')', anchor,
            [('RELATIVE', 'לעיל'), ('NUMBERED', 'דף כא.')],
            refs=['Rashi on Shevuot 21a:2:1'], source='Rashi on Shevuot 36b:1:1',
            context_type='CURRENT_BOOK')
        self.assertEqual([r.target_ref for r in rows], ['Rashi on Shevuot 21a:2:1'])


if __name__ == '__main__':
    unittest.main()
