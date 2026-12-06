"""Otzaria/otzaria#6755: Tanakh citations lost to prefix collisions and relative words.

Ibn Ezra on Exodus 16:25 prints "(דבר' ט א)", "(דבר' כג יא)" and
"(למעלה יב טו)". Sefaria reads "דבר'" both as Deuteronomy and as "ד" +
"בר'" (Genesis) and leaves "למעלה" unresolved, so all three were dropped.
These tests use controlled NER parts and resolver candidates; the real model
and resolver are exercised by the paired complete-book replay in the PR notes.
"""
import types
import unittest
from unittest import mock

from test_recovery_evidence import lb, Part, Raw, Span

NS = types.SimpleNamespace

VERSES = {
    'Exodus 12:14': 'והיה היום הזה לכם לזכרון וחגתם אתו חג ליהוה לדרתיכם חקת עולם תחגהו',
    'Exodus 12:15': 'שבעת ימים מצות תאכלו אך ביום הראשון תשביתו שאר מבתיכם כי כל אכל חמץ '
                    'ונכרתה הנפש ההוא מישראל מיום הראשן עד יום השבעי',
    'Exodus 12:18': 'בראשן בארבעה עשר יום לחדש בערב תאכלו מצת עד יום האחד ועשרים לחדש בערב',
    'Exodus 21:2': 'כי תקנה עבד עברי שש שנים יעבד ובשבעת יצא לחפשי חנם',
    'Exodus 23:24': 'לא תשתחוה לאלהיהם ולא תעבדם ולא תעשה כמעשיהם כי הרס תהרסם ושבר תשבר מצבתיהם',
    'Exodus 22:6': 'כי יתן איש אל רעהו כסף או כלים לשמר וגנב מבית האיש אם ימצא הגנב ישלם שנים',
    'Exodus 22:9': 'כי יתן איש אל רעהו חמור או שור או שה וכל בהמה לשמר ומת או נשבר או נשבה אין ראה',
    'Genesis 1:20': 'ויאמר אלהים ישרצו המים שרץ נפש חיה ועוף יעופף על הארץ על פני רקיע השמים',
    'Genesis 1:24': 'ויאמר אלהים תוצא הארץ נפש חיה למינה בהמה ורמש וחיתו ארץ למינה ויהי כן',
    'Genesis 26:5': 'עקב אשר שמע אברהם בקלי וישמר משמרתי מצותי חקותי ותורתי',
    'Genesis 44:8': 'הן כסף אשר מצאנו בפי אמתחתינו השיבנו אליך מארץ כנען ואיך נגנב מבית אדניך כסף או זהב',
    'Isaiah 10:34': 'ונקף סבכי היער בברזל והלבנון באדיר יפול',
    'Isaiah 17:5': 'והיה כאסף קציר קמה וזרעו שבלים יקצור והיה כמלקט שבלים בעמק רפאים',
    'Isaiah 17:6': 'ונשאר בו עוללת כנקף זית שנים שלשה גרגרים בראש אמיר ארבעה חמשה בסעפיה פריה',
    'Isaiah 17:7': 'ביום ההוא ישעה האדם על עשהו ועיניו אל קדוש ישראל תראינה',
    'Isaiah 10:6': 'בגוי חנף אשלחנו ועל עם עברתי אצונו לשלל שלל ולבז בז',
}
BOOK_CATEGORY = {'Genesis': 'Torah', 'Exodus': 'Torah', 'Deuteronomy': 'Torah', 'Isaiah': 'Prophets',
                 'II Kings': 'Prophets', 'I Samuel': 'Prophets', 'I Kings': 'Prophets'}


def _book(title):
    return NS(title=title, categories=['Tanakh', BOOK_CATEGORY[title]], dependence=None, base_text_titles=[])


class TRef:
    """A Sefaria Ref stand-in for Tanakh books, chapters, verses and commentary lines."""

    def __init__(self, index, sections=(), node=None):
        if isinstance(index, str):  # target_has_text re-parses a schema-backed normal form
            parsed = factory(index)
            index, sections, node = parsed.index, parsed.sections, parsed.index_node
        self.index, self.sections, self.toSections = index, list(sections), list(sections)
        self.index_node = node

    def normal(self):
        return self.index.title + (' ' + ':'.join(map(str, self.sections)) if self.sections else '')

    def is_empty(self):
        return len(self.sections) == 2 and self.normal() not in VERSES

    def is_range(self):
        return False

    def is_talmud(self):
        return False

    def all_segment_refs(self):
        prefix = self.normal() + ':'
        return [factory(key) for key in VERSES if key.startswith(prefix)]


def _node(address_types, title=None, parent=None, full_title=None):
    return NS(addressTypes=address_types, parent=parent,
              get_primary_title=lambda lang: title, full_title=lambda lang: full_title)


_ROOT = NS(addressTypes=[], parent=None, get_primary_title=lambda lang: None)
COMMENTARIES = {
    'Ibn Ezra on Exodus': (NS(title='Ibn Ezra on Exodus', dependence='Commentary', base_text_titles=['Exodus'],
                              categories=['Tanakh', 'Rishonim on Tanakh', 'Ibn Ezra', 'Torah']),
                           _node(['Perek', 'Pasuk', 'Integer'], full_title='Ibn Ezra on Exodus')),
    'Gur Aryeh on Bereishit': (NS(title='Gur Aryeh on Bereishit', dependence='Commentary',
                                  base_text_titles=['Genesis'],
                                  categories=['Tanakh', 'Acharonim on Tanakh', 'Gur Aryeh', 'Torah']),
                               _node(['Perek', 'Pasuk', 'Integer'], full_title='Gur Aryeh on Bereishit')),
    'Metzudat Zion on Isaiah': (NS(title='Metzudat Zion on Isaiah', dependence='Commentary',
                                   base_text_titles=['Isaiah'],
                                   categories=['Tanakh', 'Acharonim on Tanakh', 'Metzudat Zion', 'Prophets']),
                                _node(['Perek', 'Pasuk', 'Integer'])),
    # Second level is a note number, not a verse: Sefaria labels it Integer.
    'Mechokekei Yehudah; Yahel Ohr, Exodus': (
        NS(title='Mechokekei Yehudah; Yahel Ohr', dependence='commentary',
           base_text_titles=['Genesis', 'Exodus', 'Ibn Ezra on Genesis'],
           categories=['Tanakh', 'Acharonim on Tanakh', 'Mechokekei Yehudah']),
        _node(['Perek', 'Integer', 'Integer'], 'Exodus', _ROOT)),
    'Siftei Chakhamim, Genesis': (
        NS(title='Siftei Chakhamim', dependence='Commentary',
           base_text_titles=['Rashi on Genesis', 'Rashi on Exodus'],
           categories=['Tanakh', 'Acharonim on Tanakh', 'Siftei Chakhamim']),
        _node(['Perek', 'Integer', 'Integer'], 'Genesis', _ROOT)),
}


InputError = type('InputError', (Exception,), {'__module__': 'sefaria.system.exceptions'})


def factory(text):
    for title, (index, node) in COMMENTARIES.items():
        if text.startswith(title + ' '):
            return TRef(index, [int(n) for n in text[len(title) + 1:].split(':')], node)
    title, _, numbers = text.rpartition(' ')
    if not title or not numbers[:1].isdigit():
        title, numbers = text, ''
    if title not in BOOK_CATEGORY:
        raise InputError(text)
    return TRef(_book(title), [int(n) for n in numbers.split(':')] if numbers else [])


def citation(content, anchor, parts, *, refs=(), failed=False, occurrence=0):
    start = -1
    for _ in range(occurrence + 1):
        start = content.index(anchor, start + 1)
    found, cursor = [], 0
    for kind, text in parts:
        at = anchor.index(text, cursor)
        found.append(Part(kind, text, at, at + len(text)))
        cursor = at + len(text)
    raw = Raw(Span(content, start, start + len(anchor)), 'he', found)
    resolved = [NS(ref=r, context_type=None) for r in refs]
    return NS(raw_entity=raw, resolution_failed=failed, is_ambiguous=len(refs) > 1,
              ref=refs[0] if len(refs) == 1 else None, context_type=None, resolved_raw_refs=resolved)


class Fixtures:
    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(lb, '_hebrew_ref_words', lambda n: lb.hebrew_quote_words(VERSES.get(n, ''))).start()
        lb._chapter_verse_refs.cache_clear()
        self.addCleanup(lb._chapter_verse_refs.cache_clear)
        lb._TARGET_TEXT_CACHE.clear()  # availability is memoized by normal form
        self.addCleanup(lb._TARGET_TEXT_CACHE.clear)
        aliases = {
            'Deuteronomy': {"דבר'", "דברים", "דב'"},
            'Genesis': {"בר'", "בראשית", "ברא'"},
            'Mishnah Berakhot': {"בר'", "ברכות"},
            'Berakhot': {"בר'", "ברכות"},
            'I Samuel': {'שמ"א', 'שמואל א'},
            'I Kings': {'מ"א', 'מלכים א'},
            'Magen Avraham': {'מ"א'},
            'II Kings': {'מ"ב', 'מלכים ב'},
            'Mishnah Berurah': {'מ"ב', 'משנה ברורה'},
            'Megillah': {"מגי'", "מגילה"},
            'Gittin': {"גי'", "גיטין"},
        }
        mock.patch.object(lb, '_index_he_aliases', lambda title: frozenset(aliases.get(title, ()))).start()
        prefixes = ('ד', 'ה', 'ו', 'ב', 'ל', 'מ', 'ש', 'כ')
        mock.patch.object(lb, '_prefix_stripped_names',
                          lambda name: [name[1:]] if name[:1] in prefixes and len(name) > 1 else []).start()


def _other(title, sections, category='Talmud'):
    index = NS(title=title, categories=[category, 'Bavli', 'Seder Zeraim'], dependence=None, base_text_titles=[])
    return TRef(index, sections)


class ExactAliasTest(Fixtures, unittest.TestCase):
    def pick(self, name, refs, parts=None):
        text = f'אתה עובר היום ({name} ט א) אל'
        rr = citation(text, f'{name} ט א', parts or [('NAMED', name), ('NUMBERED', 'ט'), ('NUMBERED', 'א')],
                      refs=refs)
        found = lb.exact_alias_ref(rr)
        return None if found is None else found.normal()

    def test_the_reported_prefix_collisions_choose_the_complete_name(self):
        self.assertEqual(self.pick("דבר'", [factory('Genesis 23:11'), factory('Deuteronomy 23:11')]),
                         'Deuteronomy 23:11')
        self.assertEqual(self.pick("דבר'", [factory('Genesis 9:1'), factory('Deuteronomy 9:1'),
                                            _other('Mishnah Berakhot', [9, 1], 'Mishnah'),
                                            _other('Berakhot', [17])]), 'Deuteronomy 9:1')
        # The gershayim spelling is the same name.
        self.assertEqual(self.pick("דבר׳", [factory('Genesis 23:11'), factory('Deuteronomy 23:11')]),
                         'Deuteronomy 23:11')
        self.assertEqual(self.pick('שמ"א', [factory('I Samuel 2:6'), factory('I Kings 2:6')]), 'I Samuel 2:6')

    def test_two_complete_names_or_an_unexplained_candidate_stay_dropped(self):
        both = [factory('II Kings 4:25'), _other('Mishnah Berurah', [4, 25], 'Halakhah')]
        self.assertIsNone(self.pick('מ"ב', both))
        # Isaiah is not reached by stripping a prefix from "דבר'".
        BOOK_CATEGORY['Isaiah'] = 'Prophets'
        self.assertIsNone(self.pick("דבר'", [factory('Deuteronomy 9:1'), factory('Isaiah 10:6')]))
        # The same book twice is an address question, not a name collision.
        self.assertIsNone(self.pick("דבר'", [factory('Deuteronomy 9:1'), factory('Deuteronomy 9:2')]))

    def test_only_a_tanakh_book_with_printed_numbers_is_chosen(self):
        megillah = _other('Megillah', [5])
        self.assertIsNone(self.pick("מגי'", [megillah, _other('Gittin', [5])]))
        self.assertIsNone(self.pick("דבר'", [factory('Genesis 9:1'), factory('Deuteronomy 9:1')],
                                    parts=[('NAMED', "דבר'"), ('IBID', 'ט'), ('NUMBERED', 'א')]))
        text = 'אתה עובר היום (דבר\' ט א) אל'
        rr = citation(text, "דבר' ט א", [('NAMED', "דבר'"), ('NUMBERED', 'ט'), ('NUMBERED', 'א')],
                      refs=[factory('Genesis 9:1'), factory('Deuteronomy 9:1')])
        rr.resolved_raw_refs[1].context_type = NS(name='IBID')
        self.assertIsNone(lb.exact_alias_ref(rr))
        rr.resolved_raw_refs[1].context_type = None
        rr.resolution_failed = True
        self.assertIsNone(lb.exact_alias_ref(rr))

    def test_section_markers_are_not_verse_numbers(self):
        # Likutei Torah: "עיין בע״ח (שמ״א פ״ג)" is Etz Chaim, gate 41, chapter 3.
        refs = [factory('I Samuel 3'), factory('I Kings 3')]
        for number in ('פ"ג', 'ספ"ג', 'פרק ג', "פ' ג"):
            with self.subTest(number=number):
                text = f'עיין בע"ח (שמ"א {number})'
                rr = citation(text, f'שמ"א {number}', [('NAMED', 'שמ"א'), ('NUMBERED', number)], refs=refs)
                self.assertIsNone(lb.exact_alias_ref(rr, text))
        rr = citation('מלחמת דוד וגלית (שמ"א יז)', 'שמ"א יז', [('NAMED', 'שמ"א'), ('NUMBERED', 'יז')],
                      refs=[factory('I Samuel 17'), factory('I Kings 17')])
        self.assertEqual(lb.exact_alias_ref(rr).normal(), 'I Samuel 17')

    def test_a_quotation_of_another_candidate_vetoes_the_complete_name(self):
        # Chemdat Yamim prints "(שמ"א ה,י)" after a quotation of I Kings 5:10.
        verses = {'I Kings 5:10': 'ותרב חכמת שלמה מחכמת כל בני קדם ומכל חכמת מצרים',
                  'I Samuel 5:10': 'וישלחו את ארון האלהים עקרון ויהי כבוא ארון האלהים עקרון'}
        refs = [factory('I Samuel 5:10'), factory('I Kings 5:10')]
        with mock.patch.dict(VERSES, verses):
            for text, expected in [
                    ('ד"א ותרב חכמת שלמה מחכמת בני קדם (שמ"א ה,י).', None),
                    ('ד"א <b>ותרב חכמת שלמה</b> (שמ"א ה,י).', None),
                    ('שנאמר וישלחו את ארון האלהים עקרון (שמ"א ה,י).', 'I Samuel 5:10'),
                    # No quotation either way: the complete name stands.
                    ('ועיין שם (שמ"א ה,י).', 'I Samuel 5:10')]:
                with self.subTest(text=text):
                    rr = citation(text, 'שמ"א ה,י', [('NAMED', 'שמ"א'), ('NUMBERED', 'ה'), ('NUMBERED', 'י')],
                                  refs=refs)
                    found = lb.exact_alias_ref(rr, text)
                    self.assertEqual(None if found is None else found.normal(), expected)

    def test_catalog_errors_fail_closed_and_database_errors_fail_loudly(self):
        refs = [factory('Genesis 9:1'), factory('Deuteronomy 9:1')]
        missing = type('BookNameError', (Exception,), {'__module__': 'sefaria.system.exceptions'})
        with mock.patch.object(lb, '_index_he_aliases', side_effect=missing):
            self.assertIsNone(self.pick("דבר'", refs))
        with mock.patch.object(lb, '_index_he_aliases', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.pick("דבר'", refs)


class ParenthesizedAliasTest(Fixtures, unittest.TestCase):
    """A lead joined to the parenthesis by the NER: the address alone hits the same collision."""

    def resolve(self, refs):
        import sys
        text = "וכן לקמן (דבר' ט א) אל"
        rr = citation(text, "לקמן (דבר' ט א", [('RELATIVE', 'לקמן'), ('NAMED', "דבר'"),
                                                 ('NUMBERED', 'ט'), ('NUMBERED', 'א')], failed=True)

        def resolve_raw_ref(_context, raw):
            return NS(is_ambiguous=len(refs) > 1, ref=refs[0] if len(refs) == 1 else None, context_type=None,
                      raw_entity=raw, resolved_raw_refs=[NS(ref=r, context_type=None) for r in refs])
        linker = NS(_ref_resolver=NS(resolve_raw_ref=resolve_raw_ref))
        ref_part = types.ModuleType('sefaria.model.linker.ref_part')
        ref_part.RawRef = lambda span, lang, parts: NS(span=span, lang=lang, raw_ref_parts=parts)
        with mock.patch.dict(sys.modules, {'sefaria.model.linker.ref_part': ref_part}), \
                mock.patch.object(lb, '_book_chapters', return_value=()):
            found = lb.parenthesized_address(linker, rr, text, None)
        return None if found is None else (found[0].normal(), text[slice(*found[1])])

    def test_the_address_chooses_its_complete_name(self):
        self.assertEqual(self.resolve([factory('Genesis 9:1'), factory('Deuteronomy 9:1')]),
                         ('Deuteronomy 9:1', "דבר' ט א"))
        self.assertIsNone(self.resolve([factory('II Kings 4:25'), _other('Mishnah Berurah', [4, 25], 'Halakhah')]))


def _source(context):
    return factory(context)


class TanakhRelativeTest(Fixtures, unittest.TestCase):
    ISSUE = ('והנה מצינו שאמר שבעת ימים מצות תאכלו (למעלה יב טו) ופירש כי זה המספר '
             'מארבעה עשר לחדש בערב (שם שם יח), וכתוב')

    def recover(self, text, anchor, context, parts=None, occurrence=0):
        rr = citation(text, anchor, parts or [('NAMED', anchor.split()[0])], failed=True, occurrence=occurrence)
        found = lb.tanakh_relative_ref(rr, text, *rr.raw_entity.span.range, _source(context), factory)
        return None if found is None else (found[0].normal(), found[1])

    def test_the_reported_ibn_ezra_citation(self):
        self.assertEqual(self.recover(self.ISSUE, 'למעלה יב טו', 'Ibn Ezra on Exodus 16:25:1'),
                         ('Exodus 12:15', 'above'))

    def test_printed_numbers_without_the_verse_words_are_not_enough(self):
        text = 'וזה הוא כאשר אמרתי (למעלה יב טו) ופירש'
        self.assertIsNone(self.recover(text, 'למעלה יב טו', 'Ibn Ezra on Exodus 16:25:1'))
        # One shared word is not a quotation either.
        self.assertIsNone(self.recover('והנה ימים (למעלה יב טו) ופירש', 'למעלה יב טו',
                                       'Ibn Ezra on Exodus 16:25:1'))

    def test_two_adjoining_words_after_the_parenthesis_also_prove_the_verse(self):
        text = 'וכן כתוב (למעלה כג כד) לא תשתחוה לאלהיהם, והטעם'
        self.assertEqual(self.recover(text, 'למעלה כג כד', 'Ibn Ezra on Exodus 34:12:1'),
                         ('Exodus 23:24', 'above'))

    def test_the_stated_side_must_hold(self):
        for context in ('Ibn Ezra on Exodus 10:1:1', 'Ibn Ezra on Exodus 12:15:1'):
            with self.subTest(context=context):
                self.assertIsNone(self.recover(self.ISSUE, 'למעלה יב טו', context))
        below = self.ISSUE.replace('למעלה', 'למטה')
        self.assertIsNone(self.recover(below, 'למטה יב טו', 'Ibn Ezra on Exodus 16:25:1'))
        self.assertEqual(self.recover(below, 'למטה יב טו', 'Ibn Ezra on Exodus 3:2:1'),
                         ('Exodus 12:15', 'below'))

    def test_the_whole_parenthesis_must_be_one_relative_address(self):
        for text, anchor in [
                ('שבעת ימים מצות תאכלו (למעלה יב טו ע"ש)', 'למעלה יב טו'),
                ('שבעת ימים מצות תאכלו (אות יב טו)', 'אות יב טו'),
                ('שבעת ימים מצות תאכלו (למעלה ד"ה יב)', 'למעלה ד"ה יב'),
                ('שבעת ימים מצות תאכלו (למעלה פ"ב)', 'למעלה פ"ב'),
                ('שבעת ימים מצות תאכלו (ברש"י למעלה יב טו)', 'למעלה יב טו'),
                ('שבעת ימים מצות תאכלו למעלה יב טו', 'למעלה יב טו')]:
            with self.subTest(text=text):
                self.assertIsNone(self.recover(text, anchor, 'Ibn Ezra on Exodus 16:25:1'))

    def test_ibid_and_dh_parts_are_left_to_their_own_rules(self):
        rr = citation(self.ISSUE, 'למעלה יב טו', [('IBID', 'למעלה'), ('NUMBERED', 'יב')], failed=True)
        self.assertIsNone(lb.tanakh_relative_ref(rr, self.ISSUE, *rr.raw_entity.span.range,
                                                 _source('Ibn Ezra on Exodus 16:25:1'), factory))

    def test_html_attributes_are_not_quotation_evidence(self):
        text = '<span title="שבעת ימים מצות תאכלו">אחר</span> (למעלה יב טו) ופירש'
        self.assertIsNone(self.recover(text, 'למעלה יב טו', 'Ibn Ezra on Exodus 16:25:1'))
        text = '<b>שבעת ימים מצות תאכלו</b> (למעלה יב טו) ופירש'
        self.assertEqual(self.recover(text, 'למעלה יב טו', 'Ibn Ezra on Exodus 16:25:1'),
                         ('Exodus 12:15', 'above'))

    def test_explicit_verse_label_with_a_verse_level_source(self):
        text = 'והלא החיות אחר כך נבראו מן האדמה (להלן פסוק כד) לכך'
        self.assertEqual(self.recover(text, 'להלן פסוק כד', 'Gur Aryeh on Bereishit 1:20:1'),
                         ('Genesis 1:24', 'below'))
        self.assertIsNone(self.recover(text.replace('להלן', 'לעיל'), 'לעיל פסוק כד',
                                       'Gur Aryeh on Bereishit 1:20:1'))
        # A named writer may own the address; without the verse words it stays out.
        named = 'וכן פירש רש"י (להלן פסוק כד) לכך'
        self.assertIsNone(self.recover(named, 'להלן פסוק כד', 'Gur Aryeh on Bereishit 1:20:1'))
        # Siftei Chakhamim's second level is not labeled Pasuk: the side is unknown.
        self.assertIsNone(self.recover(text, 'להלן פסוק כד', 'Siftei Chakhamim, Genesis 1:20:1'))

    def test_the_writers_own_explanation_of_the_verse(self):
        for lead in ('כמו שפירשתי', 'כְּמוֹ שֶׁפֵּרַשְׁתִּי', 'וכבר ביארנו'):
            text = f'וזה {lead} (לעיל פסוק כ) ועוד'
            with self.subTest(lead=lead), mock.patch.dict(VERSES, {'Gur Aryeh on Bereishit 1:20': 'פירוש'}):
                rr = citation(text, 'לעיל פסוק כ', [('RELATIVE', 'לעיל')], failed=True)
                found = lb.tanakh_relative_ref(rr, text, *rr.raw_entity.span.range,
                                               _source('Gur Aryeh on Bereishit 1:24:1'), factory)
                self.assertEqual([found[0].normal(), found[1], found[2].normal()],
                                 ['Gur Aryeh on Bereishit 1:20', 'above', 'Genesis 1:20'])
        # Without the commentary's own text there, the printed verse stays the target.
        lb._TARGET_TEXT_CACHE.clear()
        text = 'וזה כמו שפירשתי (לעיל פסוק כ) ועוד'
        self.assertEqual(self.recover(text, 'לעיל פסוק כ', 'Gur Aryeh on Bereishit 1:24:1'),
                         ('Genesis 1:20', 'above'))
        # A first-person word of the quoted verse is the verse speaking, not the writer.
        with mock.patch.dict(VERSES, {'Exodus 23:13': 'ובכל אשר אמרתי אליכם תשמרו ושם אלהים אחרים לא תזכירו',
                                      'Ibn Ezra on Exodus 23:13': 'פירוש'}):
            text = 'עד ובכל אשר אמרתי אליכם תשמרו (למטה כג יג) מצאנו'
            self.assertEqual(self.recover(text, 'למטה כג יג', 'Ibn Ezra on Exodus 20:1:1'),
                             ('Exodus 23:13', 'below'))
            # A self reference proves no address: unlabeled numbers still need the verse words.
            text = 'והוא כאשר פירשתי (למטה כג יג) מצאנו'
            self.assertIsNone(self.recover(text, 'למטה כג יג', 'Ibn Ezra on Exodus 20:1:1'))
        # Another writer's explanation is not guessed, vocalized or not.
        for lead in ('וכן פירש רש"י', 'וְכֵן פֵּרֵשׁ', 'כמו שכתבו'):
            with self.subTest(lead=lead):
                self.assertIsNone(self.recover(f'וזה {lead} (לעיל פסוק כ) ועוד', 'לעיל פסוק כ',
                                               'Gur Aryeh on Bereishit 1:24:1'))

    def test_a_note_number_is_never_a_source_verse(self):
        # Mechokekei Yehudah 17:103 is chapter 17, note 103.
        text = 'כאשר אפרש בפסוק כי תקנה עבד עברי (למטה כא ב) וכן'
        self.assertEqual(self.recover(text, 'למטה כא ב', 'Mechokekei Yehudah; Yahel Ohr, Exodus 17:103:1'),
                         ('Exodus 21:2', 'below'))
        self.assertIsNone(self.recover(text, 'למטה כא ב', 'Mechokekei Yehudah; Yahel Ohr, Exodus 25:3:1'))
        # Within the same chapter the side cannot be checked: two words are not enough.
        short = 'ועיין עבד עברי (למטה כא ב) וכן'
        self.assertIsNone(self.recover(short, 'למטה כא ב', 'Mechokekei Yehudah; Yahel Ohr, Exodus 21:3:1'))
        self.assertEqual(self.recover(short, 'למטה כא ב', 'Mechokekei Yehudah; Yahel Ohr, Exodus 17:3:1'),
                         ('Exodus 21:2', 'below'))

    def test_a_single_number_needs_exactly_one_proven_reading(self):
        # Verse 6 of this chapter: "כסף או כלים" in Exodus 22:6, cited from 22:9.
        text = 'וכי ישמור או כלים (לעיל ו) זה שומר חנם'
        self.assertIsNone(self.recover(text, 'לעיל ו', 'Ibn Ezra on Exodus 22:9:1'))  # two words only
        text = 'רעהו כסף או כלים (לעיל ו) זה שומר חנם'
        self.assertEqual(self.recover(text, 'לעיל ו', 'Ibn Ezra on Exodus 22:9:1'), ('Exodus 22:6', 'above'))
        # A chapter for Metzudot: a unique three-word quotation inside chapter 17.
        text = 'ענין כריתה כמו עוללת כנקף זית (לקמן יז):'
        self.assertEqual(self.recover(text, 'לקמן יז', 'Metzudat Zion on Isaiah 10:34:1'),
                         ('Isaiah 17:6', 'below'))
        # The Ibn Ezra "פ'" is the same open question.
        self.assertEqual(self.recover('עוללת כנקף זית (לקמן פ\' יז)', "לקמן פ' יז",
                                      'Metzudat Zion on Isaiah 10:34:1'), ('Isaiah 17:6', 'below'))
        # Two quoted verses in the chapter: no reading is chosen.
        with mock.patch.dict(VERSES, {'Isaiah 17:8': 'ונשאר בו עוללת כנקף זית אחר'}):
            lb._chapter_verse_refs.cache_clear()
            self.assertIsNone(self.recover(text, 'לקמן יז', 'Metzudat Zion on Isaiah 10:34:1'))

    def test_the_verse_must_exist(self):
        text = 'שבעת ימים מצות תאכלו (למעלה יב צט) ופירש'
        self.assertIsNone(self.recover(text, 'למעלה יב צט', 'Ibn Ezra on Exodus 16:25:1'))

    def test_only_a_commentary_on_tanakh_has_a_position(self):
        index = NS(title='Shulchan Arukh', dependence=None, base_text_titles=[], categories=['Halakhah'])
        rr = citation(self.ISSUE, 'למעלה יב טו', [('NAMED', 'למעלה')], failed=True)
        self.assertIsNone(lb.tanakh_relative_ref(rr, self.ISSUE, *rr.raw_entity.span.range,
                                                 TRef(index, [1, 1], _node(['Siman'])), factory))
        self.assertIsNone(lb.tanakh_relative_ref(rr, self.ISSUE, *rr.raw_entity.span.range, None, factory))


class ProcessBatchTest(Fixtures, unittest.TestCase):
    """The reported line through the real record path, with its resolver outcomes."""

    def run_line(self, text, citations, context='Ibn Ezra on Exodus 16:25:1'):
        linker = NS(bulk_link=lambda *_a, **_k: [NS(resolved_refs=citations)])
        records, _ = lb.process_batch(linker, lb.BookKey('Sefaria', 'אבן עזרא על שמות'),
                                      [(1176, text, context)], lambda _m: None, context_ref_factory=factory)
        return [(text[r.start:r.end], r.target_ref, r.context_ref, r.relative_direction) for r in records]

    def test_the_reported_line(self):
        text = ('אתה עובר היום (דבר\' ט א) אל ארץ. והנה מצינו שאמר שבעת ימים מצות תאכלו (למעלה יב טו) '
                'ופירש, וכתוב מקרה לילה (דבר\' כג יא) ועוד')
        citations = [
            citation(text, "דבר' ט א", [('NAMED', "דבר'"), ('NUMBERED', 'ט'), ('NUMBERED', 'א')],
                     refs=[factory('Genesis 9:1'), factory('Deuteronomy 9:1')]),
            citation(text, 'למעלה יב טו', [('NAMED', 'למעלה'), ('NUMBERED', 'יב'), ('NUMBERED', 'טו')],
                     failed=True),
            citation(text, "דבר' כג יא", [('NAMED', "דבר'"), ('NUMBERED', 'כג'), ('NUMBERED', 'יא')],
                     refs=[factory('Genesis 23:11'), factory('Deuteronomy 23:11')]),
        ]
        with mock.patch.dict(VERSES, {'Deuteronomy 9:1': 'שמע ישראל אתה עבר היום את הירדן',
                                      'Deuteronomy 23:11': 'כי יהיה בך איש אשר לא יהיה טהור מקרה לילה'}):
            self.assertEqual(self.run_line(text, citations), [
                ("דבר' ט א", 'Deuteronomy 9:1', None, None),
                ('למעלה יב טו', 'Exodus 12:15', 'Ibn Ezra on Exodus 16:25:1', 'above'),
                ("דבר' כג יא", 'Deuteronomy 23:11', None, None),
            ])

    def test_an_ambiguous_relative_citation_is_recovered_too(self):
        text = 'כמו "הן כסף אשר מצאנו" (להלן מד, ח) וכן הרבה'
        commentary = factory('Gur Aryeh on Bereishit 44:8')
        rr = citation(text, 'להלן מד, ח', [('RELATIVE', 'להלן'), ('NUMBERED', 'מד'), ('NUMBERED', 'ח')],
                      refs=[factory('Genesis 44:8'), commentary])
        rr.context_type = NS(name='CURRENT_BOOK')
        self.assertEqual(self.run_line(text, [rr], 'Gur Aryeh on Bereishit 15:3:1'),
                         [('להלן מד, ח', 'Genesis 44:8', 'Gur Aryeh on Bereishit 15:3:1', 'below')])
        # Without the adjoining verse words the ambiguity still drops it.
        text = 'כמו שכתבתי (להלן מד, ח) וכן הרבה'
        rr = citation(text, 'להלן מד, ח', [('RELATIVE', 'להלן'), ('NUMBERED', 'מד'), ('NUMBERED', 'ח')],
                      refs=[factory('Genesis 44:8'), commentary])
        self.assertEqual(self.run_line(text, [rr], 'Gur Aryeh on Bereishit 15:3:1'), [])


if __name__ == '__main__':
    unittest.main()
