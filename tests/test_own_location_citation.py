"""Otzaria/otzaria#6696: a citation whose target contains its own line is not a link."""
import unittest

from test_bare_targum_onkelos import BibleRef
from test_recovery_evidence import lb, citation, NS


class LocatedRef(BibleRef):
    def contains(self, other):
        if other.index.title != self.index.title:
            return False
        depth = len(self.sections)
        return self.sections <= other.sections[:depth] and other.toSections[:depth] <= self.toSections


class OwnLocationCitationTest(unittest.TestCase):
    def setUp(self):
        lb._TARGET_TEXT_CACHE.clear()
        self.addCleanup(lb._TARGET_TEXT_CACHE.clear)
        self.linker = NS(_ref_resolver=NS(get_ref_part_title_trie=lambda: NS(
            get_continuations=lambda *_a, **_k: (None, None))))

    def targets(self, text, anchor, target, context, *, source='Sefaria', parts=None):
        rr = citation(text, anchor, parts or [('NAMED', anchor)], [LocatedRef(target)])
        self.linker.bulk_link = lambda *_a, **_k: [NS(resolved_refs=[rr])]
        records = lb.process_batch(self.linker, lb.BookKey(source, 'שמות'),
                                   [(889, text, context)], self.fail,
                                   context_ref_factory=LocatedRef)[0]
        return [r.target_ref for r in records]

    def test_the_reported_parasha_name_inside_its_own_verse_is_dropped(self):
        self.assertEqual(self.targets('כי תשא את ראש בני ישראל לפקדיהם', 'כי תשא',
                                      'Exodus 30:11-34:35', 'Exodus 30:12'), [])

    def test_a_bare_name_of_the_line_itself_is_dropped(self):
        self.assertEqual(self.targets('ויקהל משה את כל עדת', 'ויקהל', 'Exodus 35:1-38:20',
                                      'Exodus 35:1'), [])

    def test_a_printed_address_of_its_own_location_is_kept(self):
        # Self-references such as "כמו שכתבתי (דף כ)" are judged by their own rules.
        for target in ('Exodus 30:12', 'Exodus 30'):
            with self.subTest(target=target):
                self.assertEqual(self.targets('ראה שמות ל יב', 'שמות ל יב', target, 'Exodus 30:12',
                                              parts=[('NAMED', 'שמות'), ('NUMBERED', 'ל'),
                                                     ('NUMBERED', 'יב')]), [target])

    def test_the_same_citation_from_elsewhere_is_kept(self):
        for context in ('Exodus 35:1', 'Exodus 30:10', 'Numbers 1:2'):
            with self.subTest(context=context):
                self.assertEqual(self.targets('כי תשא את ראש בני ישראל', 'כי תשא',
                                              'Exodus 30:11-34:35', context),
                                 ['Exodus 30:11-34:35'])

    def test_a_book_without_a_sefaria_location_keeps_its_links(self):
        self.assertEqual(self.targets('כי תשא את ראש', 'כי תשא', 'Exodus 30:11-34:35',
                                      'Exodus 30:12', source='Otzaria'),
                         ['Exodus 30:11-34:35'])


if __name__ == '__main__':
    unittest.main()
