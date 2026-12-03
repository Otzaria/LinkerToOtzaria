"""Otzaria/otzaria#4484: an unqualified 'תרגום' before a Torah citation is Onkelos."""
import re
import unittest
from unittest import mock

from test_recovery_evidence import lb, citation, NS

BIBLE = {'Genesis', 'Exodus', 'Leviticus', 'Numbers', 'Deuteronomy', 'Isaiah', 'Psalms'}
ONKELOS = {'Onkelos ' + title for title in BIBLE if title not in ('Isaiah', 'Psalms')}


class BibleRef:
    def __init__(self, text):
        match = re.fullmatch(r'(.+?) (\d+)(?::(\d+))?(?:-(\d+)(?::(\d+))?)?', text)
        if match is None:
            raise ValueError(text)
        title, chapter, verse, end, end_verse = match.groups()
        if title not in BIBLE | ONKELOS:
            raise ValueError(text)
        self.index = NS(title=title, dependence='Targum' if title in ONKELOS else None,
                        categories=['Tanakh'], base_text_titles=[])
        self.sections = [int(chapter)] + ([int(verse)] if verse else [])
        self.toSections = self.sections[:]
        if end is not None:
            self.toSections = ([int(end), int(end_verse)] if end_verse else
                               [int(chapter), int(end)] if verse else [int(end)])
        self.value = text

    def normal(self):
        return self.value

    def is_talmud(self):
        return False

    def is_empty(self):
        return False

    def is_range(self):
        return self.sections != self.toSections

    def starting_ref(self):
        return BibleRef(self.index.title + ' ' + ':'.join(map(str, self.sections)))

    def ending_ref(self):
        return BibleRef(self.index.title + ' ' + ':'.join(map(str, self.toSections)))


class BareTargumOnkelosTest(unittest.TestCase):
    def setUp(self):
        lb._TARGET_TEXT_CACHE.clear()
        self.addCleanup(lb._TARGET_TEXT_CACHE.clear)
        self.linker = NS(_ref_resolver=NS(get_ref_part_title_trie=lambda: NS(
            get_continuations=lambda *_a, **_k: (None, None))))

    def records(self, text, anchor, target, *, factory=BibleRef, parts=None, skipped_log=None):
        if parts is None:
            title, numbers = anchor.split(' ', 1)
            parts = [('NAMED', title)] + [('NUMBERED', n) for n in numbers.split()]
        rr = citation(text, anchor, parts, [BibleRef(target)])
        self.linker.bulk_link = lambda *_a, **_k: [NS(resolved_refs=[rr])]
        return lb.process_batch(self.linker, lb.BookKey('Sefaria', 'Ran on Gittin 1a:3'),
                                [(5, text, 'Ran on Gittin 1a:3')], skipped_log or self.fail,
                                context_ref_factory=factory)[0]

    def targets(self, text, anchor, target, **kwargs):
        return [(r.start, r.end, r.target_ref) for r in self.records(text, anchor, target, **kwargs)]

    def test_the_reported_ran_citation_opens_onkelos_on_the_same_anchor(self):
        text = 'רקם וחגר. תרגום (בראשית טז) קדש וברד'
        start = text.index('בראשית')
        self.assertEqual(self.targets(text, 'בראשית טז', 'Genesis 16'),
                         [(start, start + len('בראשית טז'), 'Onkelos Genesis 16')])

    def test_prefixes_brackets_markup_and_verses_keep_the_cited_address(self):
        for text, anchor, target in (
                ('ותרגום בראשית טז יד בין רקם', 'בראשית טז יד', 'Genesis 16:14'),
                ('כדמתרגם בתרגום [שמות יב ג] והכי', 'שמות יב ג', 'Exodus 12:3'),
                ('<b>תַּרְגּוּם</b> (<small>דברים א</small>)', 'דברים א', 'Deuteronomy 1'),
                ('תרגום אונקלוס (במדבר ה)', 'במדבר ה', 'Numbers 5')):
            with self.subTest(text=text):
                self.assertEqual([t for *_, t in self.targets(text, anchor, target)],
                                 ['Onkelos ' + target])

    def test_a_plain_torah_citation_stays_in_the_bible(self):
        for text in ('רקם וחגר. כדכתיב (בראשית טז) קדש וברד',
                     'רקם וחגר (בראשית טז)',
                     'זה לשון תרגום. (בראשית טז) קדש',
                     'תרגום של רקם חגרא (בראשית טז)',
                     'תרגומו (בראשית טז)'):
            with self.subTest(text=text):
                self.assertEqual([t for *_, t in self.targets(text, 'בראשית טז', 'Genesis 16')],
                                 ['Genesis 16'])

    def test_a_named_other_targum_is_not_onkelos(self):
        for text in ('תרגום ירושלמי (בראשית טז)', 'תרגום יונתן (בראשית טז)',
                     'ת"י (בראשית טז)', 'תרגום (בראשית טז) ירושלמי',
                     'תרגום (בראשית טז) יונתן בן עוזיאל'):
            with self.subTest(text=text):
                self.assertEqual([t for *_, t in self.targets(text, 'בראשית טז', 'Genesis 16')],
                                 ['Genesis 16'])

    def test_prophets_and_writings_keep_their_bible_target(self):
        for text, anchor, target in (('תרגום (ישעיה ה)', 'ישעיה ה', 'Isaiah 5'),
                                     ('ותרגום תהלים קד יח', 'תהלים קד יח', 'Psalms 104:18')):
            with self.subTest(text=text):
                self.assertEqual([t for *_, t in self.targets(text, anchor, target)], [target])

    def test_named_other_targum_after_punctuation_markup_and_niqqud(self):
        for name in ('ירושלמי', 'יונתן', 'ת״י', 'יב״ע', 'ירוש׳', 'הירושלמי',
                     'המיוחס ליונתן', 'יְרוּשַׁלְמִי', '"יונתן"'):
            for gap in (') ', '), ', '.) ', ':) ', ') ( ', ') \t) ',
                        ') " ', '</small>), <b title="other > text">'):
                text = 'תרגום (בראשית טז' + gap + name
                with self.subTest(text=text):
                    self.assertEqual([r.target_ref for r in self.records(
                        text, 'בראשית טז', 'Genesis 16')], ['Genesis 16'])

    def test_named_other_targum_inside_or_outside_the_ner_entity(self):
        for name in ('ירושלמי', 'ת״י'):
            text = 'תרגום (בראשית טז), ' + name
            for anchor in ('בראשית טז', 'בראשית טז), ' + name):
                with self.subTest(anchor=anchor):
                    self.assertEqual([r.target_ref for r in self.records(
                        text, anchor, 'Genesis 16',
                        parts=[('NAMED', 'בראשית'), ('NUMBERED', 'טז')])], ['Genesis 16'])

    def test_a_later_sentence_or_intervening_word_does_not_supply_a_targum_name(self):
        for tail in ('). ירושלמי אומר', '); יונתן אומר', ') אמר ירושלמי',
                     ') <span title="ירושלמי > יונתן">קדש וברד</span>'):
            text = 'תרגום (בראשית טז' + tail
            with self.subTest(text=text):
                self.assertEqual([r.target_ref for r in self.records(
                    text, 'בראשית טז', 'Genesis 16')], ['Onkelos Genesis 16'])

    def test_lead_words_in_attributes_or_other_words_are_not_evidence(self):
        for lead in ('<span title="תרגום > ">ביאור</span> (',
                     '<span title="תרגום (">ביאור</span> (',
                     'כתרגומו (', 'תרגום. (', 'תרגום; (', 'תרגום יונתן (',
                     'תרגום אונקלוסא (', 'תרגום (ביאור) ('):
            text = lead + 'בראשית טז)'
            with self.subTest(text=text):
                self.assertEqual([r.target_ref for r in self.records(
                    text, 'בראשית טז', 'Genesis 16')], ['Genesis 16'])

    def test_multiple_citations_share_the_line_without_sharing_an_attribution(self):
        text = 'תרגום (בראשית טז) קדש וברד; ראה (שמות יב); ותרגום (דברים א) ירושלמי'
        specs = [('בראשית טז', 'Genesis 16'), ('שמות יב', 'Exodus 12'), ('דברים א', 'Deuteronomy 1')]
        refs = [citation(text, anchor, [('NAMED', anchor.split()[0]),
                    ('NUMBERED', anchor.split()[1])], [BibleRef(target)]) for anchor, target in specs]
        self.linker.bulk_link = lambda *_a, **_k: [NS(resolved_refs=refs)]
        rows, _ = lb.process_batch(self.linker, lb.BookKey('Sefaria', 'Ran on Gittin 1a:3'),
            [(5, text, 'Ran on Gittin 1a:3')], self.fail, context_ref_factory=BibleRef)
        self.assertEqual([r.target_ref for r in rows],
                         ['Onkelos Genesis 16', 'Exodus 12', 'Deuteronomy 1'])

    def test_ranges_keep_both_endpoints(self):
        for anchor, target in (('בראשית טז א-ג', 'Genesis 16:1-3'),
                               ('בראשית טז יד-יז ב', 'Genesis 16:14-17:2')):
            text = 'תרגום (' + anchor + ')'
            with self.subTest(target=target):
                self.assertEqual([r.target_ref for r in self.records(text, anchor, target)],
                                 ['Onkelos ' + target])

    def test_offsets_remain_utf16_positions_in_the_original_html(self):
        text = '😀 <b>תַּרְגּוּם</b> (<small>בראשית טז</small>)'
        start = text.index('בראשית') + 1  # one astral character adds one UTF-16 unit
        self.assertEqual(self.targets(text, 'בראשית טז', 'Genesis 16'),
                         [(start, start + len('בראשית טז'), 'Onkelos Genesis 16')])

    def test_a_following_ibid_keeps_the_torah_target_across_batches(self):
        context = NS(resolve=lambda _linker, invoke: invoke(),
                     last_emitted_ref=None, previous_citation=None)
        for line, text, anchor, parts, expected in (
                (5, 'תרגום (בראשית טז)', 'בראשית טז',
                 [('NAMED', 'בראשית'), ('NUMBERED', 'טז')], 'Onkelos Genesis 16'),
                (6, 'וכן (שם)', 'שם', [('IBID', 'שם')], 'Genesis 16')):
            rr = citation(text, anchor, parts, [BibleRef('Genesis 16')])
            self.linker.bulk_link = lambda *_a, **_k: [NS(resolved_refs=[rr])]
            rows, _ = lb.process_batch(self.linker, lb.BookKey('Sefaria', 'Ran on Gittin 1a:3'),
                [(line, text, 'Ran on Gittin 1a:3')], self.fail,
                context_ref_factory=BibleRef, ibid_context=context)
            self.assertEqual([r.target_ref for r in rows], [expected])

    def test_unexpected_target_factory_errors_fail_the_book(self):
        def disconnected(text):
            if text.startswith('Onkelos '):
                raise OSError('database disconnected')
            return BibleRef(text)
        with self.assertRaisesRegex(RuntimeError, 'database disconnected'):
            self.records('תרגום (בראשית טז)', 'בראשית טז', 'Genesis 16',
                         factory=disconnected, skipped_log=mock.Mock())

    def test_a_mismatched_onkelos_work_or_address_keeps_the_bible(self):
        for field in ('title', 'sections', 'toSections'):
            def factory(text):
                result = BibleRef(text)
                if text.startswith('Onkelos '):
                    if field == 'title':
                        result.index.title = 'Onkelos Exodus'
                    else:
                        setattr(result, field, [17])
                return result
            with self.subTest(field=field):
                self.assertEqual([r.target_ref for r in self.records(
                    'תרגום (בראשית טז)', 'בראשית טז', 'Genesis 16', factory=factory)], ['Genesis 16'])

    def test_an_unavailable_onkelos_target_keeps_the_bible_target(self):
        def no_onkelos(text):
            if text.startswith('Onkelos '):
                raise ValueError(text)
            return BibleRef(text)
        self.assertEqual([t for *_, t in self.targets('תרגום (בראשית טז)', 'בראשית טז', 'Genesis 16',
                                                      factory=no_onkelos)], ['Genesis 16'])
        with mock.patch.object(lb, 'target_has_text', lambda ref: not ref.normal().startswith('Onkelos')):
            self.assertEqual([t for *_, t in self.targets('תרגום (בראשית טז)', 'בראשית טז',
                                                          'Genesis 16')], ['Genesis 16'])

    def test_a_repeated_run_replaces_the_anchor_without_duplicates(self):
        text = 'רקם וחגר. תרגום (בראשית טז) קדש וברד'
        first = self.records(text, 'בראשית טז', 'Genesis 16')
        second = self.records(text, 'בראשית טז', 'Genesis 16')
        self.assertEqual(first, second)
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0].target_ref, 'Onkelos Genesis 16')

    def test_the_torah_verse_remains_the_ibid_antecedent(self):
        text = 'תרגום (בראשית טז)'
        rr = citation(text, 'בראשית טז', [('NAMED', 'בראשית'), ('NUMBERED', 'טז')], [BibleRef('Genesis 16')])
        self.linker.bulk_link = lambda *_a, **_k: [NS(resolved_refs=[rr])]
        context = NS(resolve=lambda _linker, invoke: invoke(),
                     last_emitted_ref=None, previous_citation=None)
        lb.process_batch(self.linker, lb.BookKey('Sefaria', 'Ran on Gittin 1a:3'),
                         [(5, text, 'Ran on Gittin 1a:3')], self.fail,
                         context_ref_factory=BibleRef, ibid_context=context)
        self.assertEqual(context.last_emitted_ref.normal(), 'Genesis 16')


if __name__ == '__main__':
    unittest.main()
