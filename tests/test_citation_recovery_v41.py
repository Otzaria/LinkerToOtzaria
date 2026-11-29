"""General grammars behind otzaria#5548/#4899/#4900; precision controls."""
import sys
import types
import unittest
from unittest import mock

from test_recovery_evidence import lb, citation, Raw, NS, Verse
from test_citation_plausibility import TalmudRef
import test_relative_discourse as discourse
import test_chapter_daf_recovery as chapter_tests


class SageArgumentTest(unittest.TestCase):
    scope = discourse.RelativeDiscourseTest.scope
    def test_sages_in_a_talmud_argument_are_not_unknown_writers(self):
        for before in ('מאי טעמא דב"ש ', 'מוקמי לצרור לכדר"ש ',
                       'מאי טעמא דב"ש ומוקמי לצרור לכדר"ש '):
            with self.subTest(before=before):
                self.assertTrue(self.scope(before))

    def test_the_same_letters_cannot_erase_a_writer_or_work_locator(self):
        for before in ('עיין דב"ש ', 'כתב לכדר"ש ', 'הגאון לכדר"ש ',
                       'פירשתי לכדר"ש ', 'בגיטין לכדר"ש '):
            with self.subTest(before=before):
                self.assertFalse(self.scope(before, named='בגיטין'))


class NativeDisputeTest(unittest.TestCase):
    def test_a_complete_subordinate_dispute_has_its_own_named_subjects(self):
        before = 'וקשה לר"ת '
        for dispute in ('דעד כאן לא פליגי ר"מ ור\' יהודה',
                        'דלא פליגי ר\' יוסי ור\' שמעון',
                        'דפליגי ר"ע ור"י'):
            self.assertEqual(lb.chapter_quotation_clause(None, (before+dispute).split(), None),
                             dispute.split())

    def test_a_writer_predicate_or_incomplete_subject_is_not_a_new_dispute(self):
        for text in ('רש"י דפליגי רבנן', 'וקשה לר"ת דפליגי ר"מ',
                     'כתבתי דפליגי ר"מ ור\' יהודה בספר אחר'):
            self.assertEqual(lb.chapter_quotation_clause(None, text.split(), None), text.split())


class RifRef(TalmudRef):
    def __init__(self, text):
        super().__init__(text)
        self.index.collective_title = 'Rif' if self.index.title == 'Rif Gittin' else None


class RifDafTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        lb._TARGET_TEXT_CACHE.clear()
        mod=types.ModuleType('sefaria.model.linker.ref_part');mod.LEAF_TRIE_ENTRY='leaf'
        mock.patch.dict(sys.modules, {'sefaria.model.linker.ref_part':mod}).start()
        mock.patch.object(lb, '_bavli_chapter_books', return_value=()).start()
        mock.patch.object(lb, '_bavli_citation_owners', return_value=(
            frozenset({'רש"י','תוספות','רי"ף'}),1)).start()
        self.linker=NS(_ref_resolver=NS(get_ref_part_title_trie=lambda:NS(
            get_continuations=lambda *_a,**_k:(None,None))))

    def recover(self, text, anchor='דף ה.', *, source='Rif Gittin 3a:1', foreign=False):
        refs=[RifRef('Gittin 5b' if ':' in anchor else 'Gittin 5a'),
              RifRef('Rif Gittin 5b' if ':' in anchor else 'Rif Gittin 5a')]
        if foreign:refs.append(RifRef('Shabbat 5a'))
        rr=citation(text, anchor, [('NUMBERED',anchor)],refs=refs)
        found=lb.parenthesized_rif_daf(self.linker,rr,text,RifRef(source),RifRef)
        return None if found is None else found.normal()

    def test_editorial_absolute_daf_uses_the_declared_base_and_printed_side(self):
        self.assertEqual(self.recover('ולרב (דף ה.) ששת'), 'Gittin 5a')
        self.assertEqual(self.recover('ולרב <small>(דף ה:)</small> ששת', 'דף ה:'), 'Gittin 5b')

    def test_relative_own_writer_foreign_and_unparenthesized_addresses_stay_out(self):
        for text,anchor in [('לקמן (דף ה.)', 'דף ה.'), ('כתבתי (דף ה.)', 'דף ה.'),
                            ('כתב רש"י (דף ה.)', 'דף ה.'), ('עיין דף ה.', 'דף ה.'),
                            ('(לעיל דף ה.)', 'לעיל דף ה.')]:
            with self.subTest(text=text):
                self.assertIsNone(self.recover(text,anchor))
        self.assertIsNone(self.recover('(דף ה.)',foreign=True))
        self.assertIsNone(self.recover('(דף ה.)',source='Hagahot HaBach on Rif Gittin 3a:1'))

    def test_an_existing_resolved_reference_keeps_its_target_and_ibid_history(self):
        text='(דף ה.)'
        rr=citation(text,'דף ה.',[('NUMBERED','דף ה.')],refs=[RifRef('Rif Gittin 5a')])
        self.linker.bulk_link=lambda *_a,**_k:[NS(resolved_refs=[rr])]
        history=NS(last_emitted_ref=None,previous_citation=None,resolve=lambda _linker,invoke:invoke())
        records,_=lb.process_batch(self.linker,lb.BookKey('Sefaria','רי"ף גיטין'),
                                  [(0,text,'Rif Gittin 3a:1')],self.fail,
                                  context_ref_factory=RifRef,ibid_context=history)
        self.assertEqual([r.target_ref for r in records],['Rif Gittin 5a'])
        self.assertEqual(history.last_emitted_ref.normal(),'Rif Gittin 5a')

    def test_an_existing_resolved_citation_can_use_an_attached_parenthesis(self):
        text='בפרק א (ו)מכאן'
        rr=citation(text,'בפרק א (ו',[('NAMED','בפרק א'),('NUMBERED','ו')],
                    refs=[RifRef('Gittin 6a')])
        self.linker.bulk_link=lambda *_a,**_k:[NS(resolved_refs=[rr])]
        records,_=lb.process_batch(self.linker,lb.BookKey('Sefaria','גיטין'),
                                  [(0,text,'Gittin 3a')],self.fail,
                                  context_ref_factory=RifRef)
        self.assertEqual([r.target_ref for r in records],['Gittin 6a'])

    def test_relative_pagination_rules_are_unchanged(self):
        self.assertIsNone(lb.untitled_relative_ref('לקמן דף ה.',RifRef('Rif Gittin 3a:1'),RifRef))

    def test_an_absolute_editorial_daf_does_not_inherit_a_foreign_ibid_title(self):
        text='ולרב (דף ה.) ששת'
        rr=citation(text,'דף ה.',[('NUMBERED','דף ה.')],
                    refs=[RifRef('Rif Gittin 5a'),RifRef('Shabbat 5a')])
        rr.resolved_raw_refs[1].context_type=NS(name='IBID')
        result=lb.parenthesized_rif_daf(self.linker,rr,text,RifRef('Rif Gittin 3a:1'),RifRef)
        self.assertEqual(result.normal(),'Gittin 5a')

    def test_a_printed_foreign_tractate_survives_parenthesized_addresses(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(
                ('Shabbat',('שבת',),()),('Gittin',('גיטין',),()))):
            for prefix in ('ובשבת (דף ג.) איתא כך ובהמשך ',
                           'ובשבת <small>(דף ג:)</small> איתא כך ובהמשך ',
                           'ובשבת (דף ג.) איתא כך. ובהמשך '):
                with self.subTest(prefix=prefix):
                    self.assertIsNone(self.recover(prefix+'(דף ה.) אמרו כן.'))

    def test_an_explicit_return_to_the_base_tractate_is_not_foreign(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(
                ('Shabbat',('שבת',),()),('Gittin',('גיטין',),()))):
            for text in ('ובשבת (דף ג.) ואילו בגיטין (דף ד.) ובהמשך (דף ה.)',
                         'ובשבת (דף ג.) ואילו בגיטין (דף ה.)'):
                with self.subTest(text=text):
                    self.assertEqual(self.recover(text),'Gittin 5a')

    def test_a_tractate_inside_either_bracket_style_is_still_printed_evidence(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(
                ('Shabbat',('שבת',),()),('Gittin',('גיטין',),()))):
            for printed in ('(שבת דף ג.)', '[שבת דף ג.]', 'ובשבת [דף ג.]',
                            '(<b>שבת</b> דף ג.)', '(במסכת שבת דף ג.)',
                            '(שבת (דף ג.))', '[שבת [דף ג.]]',
                            '(עיין בשבת דף ג.)', '[ראה שבת דף ג.]',
                            '(ראה (כדלעיל) שבת דף ג.)', '(שבת, דף ג.)',
                            'ובשבת, (דף ג.)'):
                with self.subTest(printed=printed):
                    prefix='וכדאיתא '+printed+' איתא כך ובהמשך '
                    self.assertIsNone(self.recover(prefix+'(דף ה.) אמרו כן.'))
                    for returned in ('(גיטין דף ד.)', '[גיטין דף ד.]'):
                        self.assertEqual(self.recover(prefix+returned+' (דף ה.)'),'Gittin 5a')

    def test_a_title_without_an_attached_daf_does_not_supply_printed_evidence(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(('Shabbat',('שבת',),()),)):
            for text in ('(שבת דבר אחר) (דף ה.)', '[שבת] ובהמשך (דף ה.)',
                         '(<span title="שבת דף ג.">אמרו</span>) (דף ה.)'):
                with self.subTest(text=text):
                    self.assertFalse(lb.preceding_printed_tractates(
                        text,len(text),include_direct_addresses=True))

    def test_a_direct_unparenthesized_daf_preserves_the_printed_work(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(
                ('Shabbat',('שבת',),()),('Gittin',('גיטין',),()))):
            for printed in ('ובשבת דף ג.', 'ובשבת דף ג', 'בשבת ג:',
                            'ובמסכת שבת דף ג ע״א', 'ובשבת, דף ג.',
                            '<b>ובשבת</b> <small>דף ג:</small>'):
                with self.subTest(printed=printed):
                    prefix=printed+' איתא כך ובהמשך '
                    self.assertIsNone(self.recover(prefix+'(דף ה.) אמרו כן.'))
                    self.assertEqual(self.recover(
                        prefix+'ובגיטין דף ד. ובהמשך (דף ה.)'),'Gittin 5a')

    def test_a_bare_word_after_a_tractate_is_not_an_unparenthesized_daf(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(('Shabbat',('שבת',),()),)):
            for text in ('ובשבת רב פלוני אמר כן (דף ה.)',
                         'ובשבת אין עושים כן (דף ה.)'):
                with self.subTest(text=text):
                    self.assertFalse(lb.preceding_printed_tractates(
                        text,len(text),include_direct_addresses=True))

    def test_a_completed_footnote_does_not_change_the_main_texts_tractate(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(
                ('Shabbat',('שבת',),()),('Gittin',('גיטין',),()))):
            for opening,closing in [("<i class='footnote'>",'</i>'),
                                    ('<span class="other footnote">','</span>')]:
                with self.subTest(opening=opening):
                    foreign=opening+'<b>וכן</b> בשבת דף ג. <i>נוסח</i>'+closing
                    self.assertIsNone(self.recover('😀\n'+foreign+' ובהמשך (דף ה.)'))
                    own=opening+'עיין בגיטין דף ד.'+closing
                    self.assertIsNone(self.recover('ובשבת (דף ג.) '+own+' ובהמשך (דף ה.)'))

    def test_the_current_footnotes_printed_work_is_retained(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(
                ('Shabbat',('שבת',),()),('Gittin',('גיטין',),()))):
            for close in ('</i>',''):
                with self.subTest(close=close):
                    self.assertIsNone(self.recover('<i class="footnote">בשבת דף ג. (דף ה.)'+close))
                    self.assertEqual(self.recover('ובשבת (דף ג.) <i class="footnote">'
                        'בגיטין דף ד. ובהמשך (דף ה.)'+close),'Gittin 5a')

    def test_an_attributed_tractate_is_not_a_return_to_the_bare_gemara(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(
                ('Shabbat',('שבת',),()),('Gittin',('גיטין',),()))):
            for work in ('וברש״י על גיטין דף ד.', 'ובתוספות בגיטין דף ד.',
                         'וברי״ף גיטין דף ד.'):
                with self.subTest(work=work):
                    self.assertIsNone(self.recover(
                        'ובשבת (דף ג.) איתא כך '+work+' איתא כך ובהמשך (דף ה.)'))
            self.assertEqual(self.recover('ובשבת (דף ג.) ואמר ר״י וברש״י דברים '
                'ואילו בגיטין דף ד. ובהמשך (דף ה.)'),'Gittin 5a')

    def test_postfixed_ownership_is_retained_across_a_later_sentence(self):
        with mock.patch.object(lb,'_bavli_chapter_books',return_value=(
                ('Shabbat',('שבת',),()),('Gittin',('גיטין',),()))):
            for suffix in ('בפירוש רש״י.', 'בתרגום רבנו חננאל.'):
                with self.subTest(suffix=suffix):
                    self.assertIsNone(self.recover('ובשבת (דף ג.) וכן בגיטין דף ד. '
                        +suffix+' ובהמשך (דף ה.)'))

    def test_a_postfixed_interpretation_does_not_become_the_base_gemara(self):
        for suffix in (' בפירוש רש"י.', ' <b>בביאור</b> רבנו חננאל.'):
            with self.subTest(suffix=suffix):
                self.assertIsNone(self.recover('(דף ה.)'+suffix))


class SharedVerseListTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        lb._TARGET_TEXT_CACHE.clear()
        mod=types.ModuleType('sefaria.model.linker.ref_part');mod.RawRef=Raw;mod.LEAF_TRIE_ENTRY='leaf'
        mock.patch.dict(sys.modules, {'sefaria.model.linker.ref_part':mod}).start()
        mock.patch.object(lb,'_bavli_chapter_books',return_value=()).start()
        def resolve(*_):
            ref=Verse('Genesis 48:8')
            ref.index.nodes=NS(lengths=[50],all_node_titles=lambda _lang:['בראשית'])
            return NS(ref=ref,is_ambiguous=False,context_type=None)
        self.linker=NS(_ref_resolver=NS(get_ref_part_title_trie=lambda:NS(
            get_continuations=lambda *_a,**_k:(None,None)),resolve_raw_ref=resolve))

    def recover(self, anchor, *, prefix='', suffix=''):
        text=prefix+'('+anchor+')'+suffix
        tokens=anchor.split()
        rr=citation(text,anchor,[('NAMED',tokens[0])]+[('NUMBERED',t) for t in tokens[1:]],failed=True)
        return text,rr,lb.split_shared_chapter_verses(self.linker,rr,text,Verse)

    def test_each_verse_gets_its_own_original_anchor(self):
        text,rr,rows=self.recover('בראשית מח ח יב יג יז',prefix='😀 <small>')
        self.assertEqual([(r.raw_entity.span.text,r.ref.normal()) for r in rows],
                         [('בראשית מח ח','Genesis 48:8'),('יב','Genesis 48:12'),
                          ('יג','Genesis 48:13'),('יז','Genesis 48:17')])
        self.linker.bulk_link=lambda *_a,**_k:[NS(resolved_refs=[rr])]
        records,_=lb.process_batch(self.linker,lb.BookKey('Sefaria','ספר'),[(1,text,None)],self.fail,
                                   context_ref_factory=Verse)
        self.assertEqual(len(records),4)
        for record in records:
            self.assertEqual(record.source_hash,lb.content_hash(text))
            self.assertTrue(text.encode('utf-16-le')[record.start*2:record.end*2].decode('utf-16-le'))
        self.assertEqual(records[0].start,len('😀 <small>('.encode('utf-16-le'))//2)

    def test_a_bad_member_rejects_the_entire_list(self):
        for anchor in ('בראשית מח ח יז יב', 'בראשית מח ח ח יב',
                       'בראשית מח ח יב ל', 'בראשית מח ח אב יב',
                       'בראשית מח ח-יב יג', 'בראשית מח ח שם יב'):
            with self.subTest(anchor=anchor):
                self.assertFalse(self.recover(anchor)[2])

    def test_a_writer_and_contextual_or_ambiguous_title_are_not_discarded(self):
        for prefix in ('כתב רש"י ', 'תרגום ', 'ותרגם ', 'בתרגומו ',
                       'וכן תרגמה יונתן בתפלת חבקוק ', 'עיין באורי רבינו '):
            self.assertFalse(self.recover('בראשית מח ח יב יג',prefix=prefix)[2])
        for options in ({'context_type':NS(name='CURRENT_BOOK')}, {'is_ambiguous':True}):
            self.linker._ref_resolver.resolve_raw_ref=lambda *_:NS(
                **dict(ref=Verse('Genesis 48:8'),**({'is_ambiguous':False} if 'is_ambiguous' not in options else {}),
                       **({'context_type':None} if 'context_type' not in options else {}),**options))
            self.assertFalse(self.recover('בראשית מח ח יב יג')[2])


    def test_a_chapter_list_or_one_chapter_book_is_ambiguous(self):
        for prefix in ('בפרקים ', 'בִּפְרָקִים '):
            self.assertFalse(self.recover('בראשית מח ח יב יג',prefix=prefix)[2])
        def one_chapter(normal):
            numbers=[int(n) for n in normal.rsplit(' ',1)[1].split(':')]
            return NS(index=NS(title='Obadiah',categories=['Tanakh'],dependence=None,
                              nodes=NS(lengths=[1,21],all_node_titles=lambda _lang:['עובדיה'])),sections=numbers,toSections=numbers[:],
                      normal=lambda:normal,is_empty=lambda:False,is_range=lambda:False)
        self.linker._ref_resolver.resolve_raw_ref=lambda *_:NS(
            ref=one_chapter('Obadiah 1:2'),is_ambiguous=False,context_type=None)
        text='(עובדיה א ב ג ד)'
        rr=citation(text,text[1:-1],[('NAMED','עובדיה'),('NUMBERED','א'),('NUMBERED','ב'),('NUMBERED','ג'),('NUMBERED','ד')],failed=True)
        self.assertFalse(lb.split_shared_chapter_verses(self.linker,rr,text,one_chapter))

    def test_short_lists_abbreviated_books_and_split_chapter_numbers_stay_out(self):
        self.assertFalse(self.recover('בראשית מח ח יב')[2])
        self.assertFalse(self.recover("ברא' מח ח יב יג")[2])
        def resolve(*_):
            ref=Verse('Genesis 20:4')
            ref.index.nodes=NS(lengths=[50],all_node_titles=lambda _lang:['בראשית'])
            return NS(ref=ref,is_ambiguous=False,context_type=None)
        self.linker._ref_resolver.resolve_raw_ref=resolve
        self.assertFalse(self.recover('בראשית כ ד י יב')[2])

    def test_a_postfixed_commentary_or_translation_owns_the_whole_list(self):
        for suffix in (' בפירוש רש"י.', ' בתרגום אונקלוס.',
                       ' <b>בביאור</b> הגר"א.', ' שם בפירוש רש"י.',
                       ' בְּפֵרוּשׁ רש"י.', ' בתרגומו של אונקלוס.'):
            with self.subTest(suffix=suffix):
                self.assertFalse(self.recover('בראשית מח ח יב יג',suffix=suffix)[2])

    def test_a_comma_keeps_postfixed_attribution_in_the_same_sentence(self):
        for suffix in (', בפירוש רש״י.', ', בתרגום אונקלוס.',
                       ', <b>בביאור</b> הגר״א.', ', בְּפֵרוּשׁ רש״י.'):
            with self.subTest(suffix=suffix):
                self.assertFalse(self.recover('בראשית מח ח יב יג',suffix=suffix)[2])

    def test_a_new_sentence_or_an_html_attribute_does_not_own_the_list(self):
        for suffix in ('. בפירוש רש"י נאמר אחרת.', ',. בפירוש רש"י נאמר אחרת.',
                       ', ויש לדון בדבר.', ' ויש לדון בדבר.',
                       ' <span title="בתרגום אונקלוס">נאמר כך</span>.'):
            with self.subTest(suffix=suffix):
                self.assertEqual(len(self.recover('בראשית מח ח יב יג',suffix=suffix)[2]),3)


class NamedChapterTest(unittest.TestCase):
    setUp = chapter_tests.ChapterDafRecoveryTest.setUp
    records = chapter_tests.ChapterDafRecoveryTest.records

    def test_an_absorbed_writer_retains_the_commentary_and_original_span(self):
        for spelling in ("פ'", 'פ׳', 'פרק'):
            anchor = f'בקונטרס ב{spelling} קמא דשבועות <small>(דף ח.'
            rows = self.records("פי' " + anchor + ')</small>', anchor, [
                ('NAMED','בקונטרס'), ('NAMED',f'ב{spelling} קמא'),
                ('NAMED','דשבועות'), ('NUMBERED','דף ח.')])
            self.assertEqual([(r.target_ref,r.start,r.end) for r in rows],
                             [('Rashi on Shevuot 8a',4,4+len(anchor))])

    def test_the_chapter_must_contain_the_daf_and_the_commentary_must_exist(self):
        for anchor in ("בקונטרס בפ' קמא דשבועות (דף נא.",
                       "בקונטרס בפ' קמא דגיטין (דף ח.",
                       "ברמב\"ם בפ' קמא דשבועות (דף ח."):
            rr=citation(anchor+')',anchor,[('NAMED',anchor.split(' (')[0]),
                         ('NUMBERED',anchor[anchor.index('דף'):])],failed=True)
            self.assertEqual(lb.explicit_chapter_dapim(self.linker,rr,anchor+')',
                             chapter_tests.Ref('Tosafot on Shevuot 3a:1:1'),chapter_tests.Ref),())

    def test_a_whole_daf_does_not_invent_a_commentary_amud(self):
        anchor="בקונטרס בפ' קמא דשבועות (דף ח"
        rr=citation(anchor+')',anchor,[('NAMED',"בקונטרס בפ' קמא דשבועות"),
                                      ('NUMBERED','דף ח')],failed=True)
        self.assertEqual(lb.explicit_chapter_dapim(self.linker,rr,anchor+')',
                         chapter_tests.Ref('Tosafot on Shevuot 3a:1:1'),chapter_tests.Ref),())

    def test_both_spellings_of_the_chapter_edge_keep_the_unique_work(self):
        for edge in ('בשלהי','בשילהי'):
            anchor=f'{edge} שבועת העדות (דף לג.'
            rows=self.records(anchor+')',anchor,[('NAMED',f'{edge} שבועת העדות'),('NUMBERED','דף לג.')])
            self.assertEqual([r.target_ref for r in rows],['Shevuot 33a'])
        self.assertFalse(lb._chapter_marker('בשילהים'))
        self.assertIn('כלל גדול',lb.chapter_lead_names('דשילהי כלל גדול'))

    def test_an_attached_editorial_note_letter_is_not_a_daf(self):
        anchor='בשילהי שבועת העדות (ל'
        rows=self.records(anchor+')גבי',anchor,[('NAMED','בשילהי שבועת העדות'),('NUMBERED','ל')])
        self.assertEqual(rows,[])

    def test_a_postfixed_interpretation_blocks_only_new_chapter_recovery(self):
        anchor='בשילהי שבועת העדות (דף לג.'
        parts=[('NAMED','בשילהי שבועת העדות'),('NUMBERED','דף לג.')]
        for suffix in (' בפירוש רש״י.', ', בפירוש רש״י.',
                       ' בתרגום אונקלוס.', ' <b>בביאור</b> רבנו חננאל.'):
            with self.subTest(suffix=suffix):
                text=anchor+')'+suffix
                self.assertEqual(self.records(text,anchor,parts),[])
                self.assertEqual([r.target_ref for r in self.records(
                    text,anchor,parts,refs=['Shevuot 33a'])],['Shevuot 33a'])
        for suffix in ('. בפירוש רש״י נאמר אחרת.', ', ויש לדון בדבר.'):
            with self.subTest(suffix=suffix):
                self.assertEqual([r.target_ref for r in self.records(
                    anchor+')'+suffix,anchor,parts)],['Shevuot 33a'])


if __name__=='__main__':unittest.main()
