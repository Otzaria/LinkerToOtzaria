"""v42 report A.1: Tanakh addresses printed with periods, "(במדבר ה. כ.)".

"איזהו מקומן על סוטה" prints its verse citations as "(במדבר ה. כ.)". The NER
keeps the period inside the number ("כ."), the resolver then reads no
chapter/verse number and the whole citation fails, while "(במדבר ה, כ)"
resolves to Numbers 5:20. Sefaria's own failed citation is retried without the
printed periods inside the same bulk call, so the comma form's ibid history and
every later engine guard apply unchanged. These tests use character spans like
Sefaria's NESpan and a resolver stand-in; the real model and resolver are
exercised by the paired live replays in the branch notes.
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'src'))
import link_books as lb

NS = types.SimpleNamespace


class Doc:
    def __init__(self, text):
        self.text = text

    def subspan(self, item):
        return Span(self, item.start, item.stop)


class Span(Doc):
    """Character offsets into ``doc``, like ne_span.NESpan."""

    def __init__(self, doc, start, end):
        self.doc, self.range = doc, (start, end)

    @property
    def text(self):
        return self.doc.text[self.range[0]:self.range[1]]


class Part:
    def __init__(self, kind, span):
        self.type, self.span = NS(name=kind), span

    @property
    def text(self):
        return self.span.text

    def clone(self, span):
        return Part(self.type.name, span)


class Raw:
    def __init__(self, span, lang, parts):
        self.span, self.lang, self.raw_ref_parts = span, lang, parts

    @property
    def text(self):
        return self.span.text


def raw(content, anchor, parts):
    """The NER's citation ``anchor`` in ``content`` with (type, text) parts in order."""
    start = content.index(anchor)
    span = Doc(content).subspan(slice(start, start + len(anchor)))
    found, cursor = [], 0
    for kind, text in parts:
        at = anchor.index(text, cursor)
        found.append(Part(kind, span.subspan(slice(at, at + len(text)))))
        cursor = at + len(text)
    return Raw(span, 'he', found)


CHAPTER_VERSE = ['Chapter', 'Verse']
TITLES = {'במדבר': ('Numbers', ['Tanakh', 'Torah'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'בראשית': ('Genesis', ['Tanakh', 'Torah'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'שמות': ('Exodus', ['Tanakh', 'Torah'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'דברים': ('Deuteronomy', ['Tanakh', 'Torah'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'ויקרא': ('Leviticus', ['Tanakh', 'Torah'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'ישעיה': ('Isaiah', ['Tanakh', 'Prophets'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'מלכים א': ('I Kings', ['Tanakh', 'Prophets'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'תהילים': ('Psalms', ['Tanakh', 'Writings'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'במדבר רבה': ('Bamidbar Rabbah', ['Midrash', 'Aggadah'], ['Integer', 'Integer'], ['Chapter', 'Paragraph']),
          'שבת': ('Mishnah Shabbat', ['Mishnah', 'Seder Moed'], ['Perek', 'Mishnah'], ['Chapter', 'Mishnah'])}
COMMENTARIES = {'הרמב"ן': ('Ramban on {}', ['Perek', 'Pasuk', 'Integer']),
                'רש"י': ('Rashi on {}', ['Perek', 'Pasuk', 'Integer']),
                'בהעמק דבר': ('Haamek Davar on {}', ['Perek', 'Integer', 'Integer'])}
NUMERALS = {'א': 1, 'ב': 2, 'ג': 3, 'ה': 5, 'ו': 6, 'ח': 8, 'י': 10, 'כ': 20, 'יא': 11, 'יג': 13,
            'יט': 19, 'כא': 21, 'מ': 40, 'מג': 43, 'י"ט': 19, 'טו': 15, 'פ"א': 1}
# Commentary lines with no text in the stand-in library.
EMPTY = {'Rashi on Numbers 5:20'}


def commentator(name):
    return next((COMMENTARIES[key] for key in (name, name[1:]) if key in COMMENTARIES), None)


def ref(title, categories, address_types, sections, section_names=CHAPTER_VERSE, bases=()):
    index = NS(title=title, categories=categories, dependence='Commentary' if bases else None,
               base_text_titles=list(bases))
    return NS(index=index, index_node=NS(addressTypes=address_types, sectionNames=section_names),
              sections=list(sections), normal=lambda: f"{title} {':'.join(map(str, sections))}")


class Resolver:
    """Resolves titled Hebrew numerals the way Sefaria does: a period fails them.

    ``bulk_resolve`` keeps an ibid history like Sefaria's: a failure resets it.
    """

    def __init__(self, context_type=None, also=None):
        self.calls, self.history = [], []
        self.context_type, self.also = context_type, also

    def resolve_raw_ref(self, book_context_ref, raw_ref):
        self.calls.append(raw_ref.text)
        parts = raw_ref.raw_ref_parts
        named = [p.text for p in parts if p.type.name == 'NAMED']
        numbers = [p.text for p in parts if p.type.name == 'NUMBERED']
        if any(n not in NUMERALS for n in numbers):
            return None  # "כ." is no chapter or verse number
        title = named[-1].strip('(')
        if title not in TITLES or len(named) > 2 or (len(named) == 2 and commentator(named[0]) is None):
            return None  # every printed title must be matched, as in Sefaria
        name, categories, address_types, section_names = TITLES[title]
        bases = ()
        if len(named) == 2:
            bases = (name,)
            name, address_types = commentator(named[0])[0].format(name), commentator(named[0])[1]
        found = NS(raw_entity=raw_ref, resolution_failed=False, is_ambiguous=False,
                   context_type=self.context_type,
                   ref=ref(name, categories, address_types, [NUMERALS[n] for n in numbers], section_names,
                           bases))
        if self.also is None:
            return found
        return NS(raw_entity=raw_ref, resolution_failed=False, is_ambiguous=True,
                  resolved_raw_refs=[found, NS(ref=self.also, context_type=None)])

    def bulk_resolve(self, raw_refs, book_context_ref=None, thoroughness=None, reset_ibids=True):
        self.bulk_calls = getattr(self, 'bulk_calls', []) + [(len(raw_refs), reset_ibids)]
        if reset_ibids:
            self.history = []
        out = []
        for raw_ref in raw_refs:
            resolved = self.resolve_raw_ref(book_context_ref, raw_ref)
            self._update_ibid_history(raw_ref, resolved)
            out.append(resolved if resolved is not None else
                       NS(raw_entity=raw_ref, resolution_failed=True, ref=None, is_ambiguous=False))
        return out

    def _update_ibid_history(self, raw_ref, resolved):
        """Sefaria's: a failure resets the history, every reading joins it."""
        if resolved is None:
            self.history = []
        else:
            readings = resolved.resolved_raw_refs if resolved.is_ambiguous else [resolved]
            self.history += [reading.ref.normal() for reading in readings]


def ref_part_module():
    module = types.ModuleType('sefaria.model.linker.ref_part')
    module.RawRef = Raw
    return mock.patch.dict(sys.modules, {'sefaria': types.ModuleType('sefaria'),
                                         'sefaria.model': types.ModuleType('sefaria.model'),
                                         'sefaria.model.linker': types.ModuleType('sefaria.model.linker'),
                                         'sefaria.model.linker.ref_part': module})


class DottedTrimTest(unittest.TestCase):
    def setUp(self):
        patcher = ref_part_module()
        patcher.start()
        self.addCleanup(patcher.stop)

    def trim(self, content, anchor, parts):
        return lb.dotted_numbered_trim(raw(content, anchor, parts))

    def test_reported_form_drops_both_periods(self):
        content = 'וכתב הרמב"ן (במדבר ה. כ.) ואת כי שטית'
        trimmed = self.trim(content, 'במדבר ה. כ.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')])
        self.assertEqual([p.text for p in trimmed.raw_ref_parts], ['במדבר', 'ה', 'כ'])
        # The anchor ends where the comma form's "(במדבר ה, כ)" does.
        self.assertEqual(trimmed.text, 'במדבר ה. כ')
        self.assertEqual(trimmed.span.range, (content.index('במדבר'), content.index('כ.)') + 1))

    def test_every_dotted_number_and_commentator_title(self):
        content = 'וכתב הרמב"ן (במדבר ה. כ.) ואת'
        trimmed = self.trim(content, 'הרמב"ן (במדבר ה. כ.', [
            ('NAMED', 'הרמב"ן'), ('NAMED', 'במדבר'), ('NUMBERED', 'ה.'), ('NUMBERED', 'כ.')])
        self.assertEqual([p.text for p in trimmed.raw_ref_parts], ['הרמב"ן', 'במדבר', 'ה', 'כ'])
        self.assertEqual(trimmed.text, 'הרמב"ן (במדבר ה. כ')
        # A period only after the chapter keeps the span's end.
        trimmed = self.trim('(ויקרא יט. ב) קדושים', 'ויקרא יט. ב', [
            ('NAMED', 'ויקרא'), ('NUMBERED', 'יט.'), ('NUMBERED', 'ב')])
        self.assertEqual([p.text for p in trimmed.raw_ref_parts], ['ויקרא', 'יט', 'ב'])
        self.assertEqual(trimmed.text, 'ויקרא יט. ב')
        trimmed = self.trim("(ויקרא י\"ט. ב'.)", "ויקרא י\"ט. ב'.", [
            ('NAMED', 'ויקרא'), ('NUMBERED', 'י"ט.'), ('NUMBERED', "ב'.")])
        self.assertEqual([p.text for p in trimmed.raw_ref_parts], ['ויקרא', 'י"ט', "ב'"])

    def test_other_shapes_are_left_alone(self):
        cases = [
            ('(במדבר ה, כ)', 'במדבר ה, כ', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ')]),
            ('(שם ה. כ.)', 'שם ה. כ.', [('IBID', 'שם'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')]),
            ('(ה. כ.)', 'ה. כ.', [('NUMBERED', 'ה'), ('NUMBERED', 'כ.')]),
            # A lone dotted number reads as a folio: Zohar 44a, not Genesis 44.
            ("כמ\"ש בזוהר (עי' בראשית מד.)", 'בראשית מד.', [('NAMED', 'בראשית'), ('NUMBERED', 'מד.')]),
            ('(במדבר ה.)', 'במדבר ה.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה.')]),
            ('(במדבר ה. כ. ג.)', 'במדבר ה. כ. ג.', [
                ('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.'), ('NUMBERED', 'ג.')]),
            ('(במדבר ה. ספרי)', 'במדבר ה. ספרי', [('NAMED', 'במדבר'), ('NUMBERED', 'ה.'), ('NAMED', 'ספרי')]),
            ('(במדבר ה. ד"ה כי)', 'במדבר ה. ד"ה כי', [('NAMED', 'במדבר'), ('NUMBERED', 'ה.'), ('DH', 'ד"ה כי')]),
            ('(במדבר ה.כ.)', 'במדבר ה.כ.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה.כ.')]),
            # A period after the title's last letter makes it a number: Hilkhot
            # Melakhim 1:13 and Samuel 1:11, not I Kings 13 or I Samuel 11.
            ('(סנהדרין יח. ו., מלכים א. יג.)', 'מלכים א. יג.', [('NAMED', 'מלכים א'), ('NUMBERED', 'יג.')]),
            ('הרד"ק (שמואל א. יא.)', 'הרד"ק (שמואל א. יא.', [
                ('NAMED', 'הרד"ק'), ('NAMED', 'שמואל א'), ('NUMBERED', 'יא.')]),
            ('(מלכים א. יג.)', 'מלכים א. יג.', [('NAMED', 'מלכים א.'), ('NUMBERED', 'יג.')]),
            # The NER left the verse "ב." out of the parts: not the comma form's reading.
            ('רש"י בתהילים (ח. ב.), ובדומה', 'רש"י בתהילים (ח. ב.', [
                ('NAMED', 'רש"י'), ('NAMED', 'בתהילים'), ('NUMBERED', 'ח.')]),
        ]
        for content, anchor, parts in cases:
            with self.subTest(content):
                self.assertIsNone(self.trim(content, anchor, parts))


class DottedTanakhResolutionTest(unittest.TestCase):
    def setUp(self):
        patcher = ref_part_module()
        patcher.start()
        self.addCleanup(patcher.stop)

    def linker(self, **kwargs):
        return NS(_ref_resolver=Resolver(**kwargs))

    def resolve(self, linker, content, anchor, parts):
        with lb.dotted_tanakh_addresses(linker):
            return linker._ref_resolver.resolve_raw_ref(None, raw(content, anchor, parts))

    def test_dotted_form_resolves_as_the_comma_form(self):
        linker = self.linker()
        dotted = self.resolve(linker, 'כמו שכתוב (במדבר ה. כ.) ואת', 'במדבר ה. כ.',
                              [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')])
        comma = self.resolve(linker, 'כמו שכתוב (במדבר ה, כ) ואת', 'במדבר ה, כ',
                             [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ')])
        self.assertEqual(dotted.ref.normal(), 'Numbers 5:20')
        self.assertEqual(comma.ref.normal(), 'Numbers 5:20')
        self.assertEqual(dotted.raw_entity.text, 'במדבר ה. כ')
        ramban = self.resolve(linker, 'וכתב הרמב"ן (במדבר ה. כ.) ואת', 'הרמב"ן (במדבר ה. כ.',
                              [('NAMED', 'הרמב"ן'), ('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')])
        self.assertEqual(ramban.ref.normal(), 'Ramban on Numbers 5:20')
        # A commentary numbering its verses as plain integers is still chapter/verse.
        haamek = self.resolve(linker, 'יעוי\' בהעמק דבר (במדבר כ. ה.) שביאר', 'בהעמק דבר (במדבר כ. ה.',
                              [('NAMED', 'בהעמק דבר'), ('NAMED', 'במדבר'), ('NUMBERED', 'כ'), ('NUMBERED', 'ה.')])
        self.assertEqual(haamek.ref.normal(), 'Haamek Davar on Numbers 20:5')

    def test_ibid_history_follows_the_comma_form(self):
        """Sefaria resets its history on a failure; the recovered address is kept instead."""
        linker = self.linker()
        refs = [raw('(ויקרא יט. ב.)', 'ויקרא יט. ב.', [('NAMED', 'ויקרא'), ('NUMBERED', 'יט'), ('NUMBERED', 'ב.')]),
                raw('(במדבר ה. כ.)', 'במדבר ה. כ.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')])]
        self.assertEqual([r.resolution_failed for r in linker._ref_resolver.bulk_resolve(refs)], [True, True])
        self.assertEqual(linker._ref_resolver.history, [])
        with lb.dotted_tanakh_addresses(linker):
            out = linker._ref_resolver.bulk_resolve(refs)
        self.assertEqual([r.ref.normal() for r in out], ['Leviticus 19:2', 'Numbers 5:20'])
        self.assertEqual(linker._ref_resolver.history, ['Leviticus 19:2', 'Numbers 5:20'])

    def test_non_tanakh_and_contextual_readings_stay_failed(self):
        cases = [
            ('(שבת כ. ג.)', 'שבת כ. ג.', [('NAMED', 'שבת'), ('NUMBERED', 'כ.'), ('NUMBERED', 'ג.')], {}),
            ('(במדבר רבה ה. כ.)', 'במדבר רבה ה. כ.',
             [('NAMED', 'במדבר רבה'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')], {}),
            ('(במדבר ה. כ.)', 'במדבר ה. כ.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')],
             {'context_type': NS(name='IBID')}),
            ('(במדבר ה. כ.)', 'במדבר ה. כ.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')],
             {'also': ref('Sotah', ['Talmud', 'Bavli'], ['Talmud', 'Integer'], [39], ['Daf', 'Line'])}),
        ]
        for content, anchor, parts, kwargs in cases:
            with self.subTest(content, **{k: str(v) for k, v in kwargs.items()}):
                self.assertIsNone(self.resolve(self.linker(**kwargs), content, anchor, parts))

    def test_successful_citations_are_not_retried(self):
        linker = self.linker()
        resolved = self.resolve(linker, '(ישעיה מ, ג)', 'ישעיה מ, ג',
                                [('NAMED', 'ישעיה'), ('NUMBERED', 'מ'), ('NUMBERED', 'ג')])
        self.assertEqual(resolved.ref.normal(), 'Isaiah 40:3')
        self.assertEqual(linker._ref_resolver.calls, ['ישעיה מ, ג'])

    def test_resolver_is_restored_even_on_error(self):
        linker = self.linker()
        with self.assertRaises(RuntimeError):
            with lb.dotted_tanakh_addresses(linker):
                self.assertIn('resolve_raw_ref', vars(linker._ref_resolver))
                raise RuntimeError('boom')
        self.assertNotIn('resolve_raw_ref', vars(linker._ref_resolver))
        self.assertIsNone(linker._ref_resolver.resolve_raw_ref(None, raw(
            '(במדבר ה. כ.)', 'במדבר ה. כ.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')])))
        # A linker without the resolver contract is left untouched.
        with lb.dotted_tanakh_addresses(NS()):
            pass

    def test_process_batch_resolves_inside_the_retry(self):
        """Both the live and the precomputed NER paths call bulk_link inside it."""
        linker = self.linker()
        seen = []
        dotted = raw('(במדבר ה. כ.)', 'במדבר ה. כ.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'כ.')])

        def bulk_link(inputs, **_kwargs):
            seen.append(linker._ref_resolver.resolve_raw_ref(None, dotted))
            return [NS(resolved_refs=[]) for _ in inputs]

        linker.bulk_link = bulk_link
        records, _words = lb.process_batch(linker, lb.BookKey('MoreBooks', 'ספר'),
                                           [(0, '(במדבר ה. כ.)', 'ספר 1')], lambda _m: None)
        self.assertEqual(records, [])
        self.assertEqual(seen[0].ref.normal(), 'Numbers 5:20')
        self.assertNotIn('resolve_raw_ref', vars(linker._ref_resolver))


def raws(content, *citations):
    """Several NER citations over one shared document, like a single input line."""
    doc = Doc(content)
    out, cursor = [], 0
    for anchor, parts in citations:
        start = content.index(anchor, cursor)
        span = doc.subspan(slice(start, start + len(anchor)))
        found, at = [], 0
        for kind, text in parts:
            at = anchor.index(text, at)
            found.append(Part(kind, span.subspan(slice(at, at + len(text)))))
            at += len(text)
        out.append(Raw(span, 'he', found))
        cursor = start + len(anchor)
    return out


class TorahQualifierTest(unittest.TestCase):
    """v42 follow-up: "רש"י עה"ת (במדבר ה, יג)" resolves as "רש"י (במדבר ה, יג)"."""

    def setUp(self):
        patcher = ref_part_module()
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(lb, 'target_has_text', lambda r: r.normal() not in EMPTY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def strip(self, content, anchor, parts):
        stripped = lb.torah_qualifier_strip(raw(content, anchor, parts))
        return None if stripped is None else (stripped.text, [p.text for p in stripped.raw_ref_parts])

    def test_the_words_leave_every_part_shape(self):
        n = [('NUMBERED', 'ה'), ('NUMBERED', 'יג')]
        cases = [
            # A part of their own, inside the commentator's, inside the book's, or between both.
            ('ברש"י עה"ת (במדבר ה, יג)', 'ברש"י עה"ת (במדבר ה, יג', [('NAMED', 'ברש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'במדבר')],
             ('ברש"י עה"ת (במדבר ה, יג', ['ברש"י', 'במדבר', 'ה', 'יג'])),
            ('הרמב"ן עה"ת (במדבר ה, יג)', 'הרמב"ן עה"ת (במדבר ה, יג', [('NAMED', 'הרמב"ן עה"ת'), ('NAMED', 'במדבר')],
             ('הרמב"ן עה"ת (במדבר ה, יג', ['הרמב"ן', 'במדבר', 'ה', 'יג'])),
            ('ברש״י עה״ת במדבר ה יג', 'ברש״י עה״ת במדבר ה יג', [('NAMED', 'ברש״י'), ('NAMED', 'עה״ת במדבר')],
             ('ברש״י עה״ת במדבר ה יג', ['ברש״י', 'במדבר', 'ה', 'יג'])),
            ('פי\' הרמב״ן עה״ת במדבר ה יג', 'הרמב״ן עה״ת במדבר ה יג', [('NAMED', 'הרמב״ן עה״ת במדבר')],
             ('הרמב״ן עה״ת במדבר ה יג', ['הרמב״ן', 'במדבר', 'ה', 'יג'])),
            ('רש"י בחומש (במדבר ה, יג)', 'רש"י בחומש (במדבר ה, יג', [('NAMED', 'רש"י'), ('NAMED', 'בחומש'), ('NAMED', 'במדבר')],
             ('רש"י בחומש (במדבר ה, יג', ['רש"י', 'במדבר', 'ה', 'יג'])),
            ('ברש"י בפירושו לתורה (במדבר ה, יג)', 'ברש"י בפירושו לתורה (במדבר ה, יג',
             [('NAMED', 'ברש"י'), ('NAMED', 'לתורה'), ('NAMED', 'במדבר')],
             ('ברש"י בפירושו לתורה (במדבר ה, יג', ['ברש"י', 'במדבר', 'ה', 'יג'])),
            ('רמב"ן על התורה במדבר ה יג', 'רמב"ן על התורה במדבר ה יג', [('NAMED', 'רמב"ן'), ('NAMED', 'התורה במדבר')],
             ('רמב"ן על התורה במדבר ה יג', ['רמב"ן', 'במדבר', 'ה', 'יג'])),
        ]
        for content, anchor, parts, expected in cases:
            with self.subTest(content):
                self.assertEqual(self.strip(content, anchor, parts + n), expected)

    def test_other_shapes_keep_their_words(self):
        n = [('NUMBERED', 'ה'), ('NUMBERED', 'יג')]
        cases = [
            # The words must stand directly before the book.
            # The words alone: the NER left the commentator outside, so the
            # verse is not what the plain "ורש"י (במדבר ה, יג)" would read.
            ('ובתרגום יב״ע עה״ת (במדבר ה יג)', 'עה״ת (במדבר ה יג', [('NAMED', 'עה״ת'), ('NAMED', 'במדבר')] + n),
            ('רש"י עה"ת ורמב"ן (במדבר ה, יג)', 'רש"י עה"ת ורמב"ן (במדבר ה, יג',
             [('NAMED', 'רש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'ורמב"ן'), ('NAMED', 'במדבר')] + n),
            ('עה"ת בחומש (במדבר ה, יג)', 'עה"ת בחומש (במדבר ה, יג',
             [('NAMED', 'עה"ת'), ('NAMED', 'בחומש'), ('NAMED', 'במדבר')] + n),
            ('רש"י עה"ת (במדבר ה)', 'רש"י עה"ת (במדבר ה', [('NAMED', 'רש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'במדבר'),
                                                       ('NUMBERED', 'ה')]),
            ('רש"י (במדבר ה, יג)', 'רש"י (במדבר ה, יג', [('NAMED', 'רש"י'), ('NAMED', 'במדבר')] + n),
            ('תורה תמימה (במדבר ה, יג)', 'תורה תמימה (במדבר ה, יג', [('NAMED', 'תורה תמימה'), ('NAMED', 'במדבר')] + n),
            ('רש"י עה"ת ד"ה (במדבר ה, יג)', 'רש"י עה"ת ד"ה (במדבר ה, יג',
             [('NAMED', 'רש"י'), ('NAMED', 'עה"ת'), ('DH', 'ד"ה'), ('NAMED', 'במדבר')] + n),
        ]
        for content, anchor, parts in cases:
            with self.subTest(content):
                self.assertIsNone(self.strip(content, anchor, parts))

    def resolve(self, content, anchor, parts):
        linker = NS(_ref_resolver=Resolver())
        with lb.dotted_tanakh_addresses(linker):
            resolved = linker._ref_resolver.resolve_raw_ref(None, raw(content, anchor, parts))
        return None if resolved is None else resolved.ref.normal()

    def test_commentator_on_the_torah_resolves_as_the_plain_form(self):
        n = [('NUMBERED', 'ה'), ('NUMBERED', 'יג')]
        self.assertEqual(self.resolve('ברש"י עה"ת (במדבר ה, יג)', 'ברש"י עה"ת (במדבר ה, יג',
                                      [('NAMED', 'ברש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'במדבר')] + n),
                         'Rashi on Numbers 5:13')
        self.assertEqual(self.resolve('ברש"י (במדבר ה, יג)', 'ברש"י (במדבר ה, יג',
                                      [('NAMED', 'ברש"י'), ('NAMED', 'במדבר')] + n), 'Rashi on Numbers 5:13')
        # Periods and the words together.
        self.assertEqual(self.resolve('הרמב"ן עה"ת (במדבר ה. כ.)', 'הרמב"ן עה"ת (במדבר ה. כ.',
                                      [('NAMED', 'הרמב"ן עה"ת'), ('NAMED', 'במדבר'), ('NUMBERED', 'ה'),
                                       ('NUMBERED', 'כ.')]), 'Ramban on Numbers 5:20')
        # The words alone stay a failed citation.
        self.assertIsNone(self.resolve('ורש"י עה"ת (במדבר ה, יג)', 'עה"ת (במדבר ה, יג',
                                       [('NAMED', 'עה"ת'), ('NAMED', 'במדבר')] + n))

    def test_no_commentary_text_or_no_torah_book_stays_failed(self):
        # Rashi has no comment there: no link rather than a wrong one.
        self.assertIsNone(self.resolve('רש"י עה"ת (במדבר ה, כ)', 'רש"י עה"ת (במדבר ה, כ',
                                       [('NAMED', 'רש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'במדבר'),
                                        ('NUMBERED', 'ה'), ('NUMBERED', 'כ')]))
        # "עה"ת" says Torah; Isaiah is not.
        self.assertIsNone(self.resolve('רש"י עה"ת (ישעיה מ, ג)', 'רש"י עה"ת (ישעיה מ, ג',
                                       [('NAMED', 'רש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'ישעיה'),
                                        ('NUMBERED', 'מ'), ('NUMBERED', 'ג')]))
        self.assertIsNone(self.resolve('עה"ת (ישעיה מ, ג)', 'עה"ת (ישעיה מ, ג',
                                       [('NAMED', 'עה"ת'), ('NAMED', 'ישעיה'), ('NUMBERED', 'מ'), ('NUMBERED', 'ג')]))
        # A commentator unknown to the library is not dropped to reach the verse.
        self.assertIsNone(self.resolve('ריב"א עה"ת (במדבר ה, יג)', 'ריב"א עה"ת (במדבר ה, יג',
                                       [('NAMED', 'ריב"א'), ('NAMED', 'עה"ת'), ('NAMED', 'במדבר'),
                                        ('NUMBERED', 'ה'), ('NUMBERED', 'יג')]))

    def bulk(self, content, *citations):
        linker = NS(_ref_resolver=Resolver())
        with lb.dotted_tanakh_addresses(linker):
            out = linker._ref_resolver.bulk_resolve(raws(content, *citations))
        return [(r.raw_entity.text, None if r.resolution_failed else r.ref.normal()) for r in out]

    def test_split_citation_joins_only_for_the_commentary(self):
        address = ('ויקרא יא, מג', [('NAMED', 'ויקרא'), ('NUMBERED', 'יא'), ('NUMBERED', 'מג')])
        self.assertEqual(
            self.bulk('וכתב רש"י בפירושו על התורה [ויקרא יא, מג]: אל תשקצו',
                      ('רש"י בפירושו על התורה', [('NAMED', 'רש"י'), ('NAMED', 'התורה')]), address),
            [('רש"י בפירושו על התורה [ויקרא יא, מג', 'Rashi on Leviticus 11:43')])
        # Unknown commentator or words between: the address keeps its own verse reading.
        self.assertEqual(
            self.bulk('והגר"א בפירושו על התורה (ויקרא יא, מג) כתב',
                      ('הגר"א בפירושו על התורה', [('NAMED', 'הגר"א'), ('NAMED', 'התורה')]), address),
            [('הגר"א בפירושו על התורה', None), ('ויקרא יא, מג', 'Leviticus 11:43')])
        self.assertEqual(
            self.bulk('רש"י בפירושו על התורה כתב (ויקרא יא, מג)',
                      ('רש"י בפירושו על התורה', [('NAMED', 'רש"י'), ('NAMED', 'התורה')]), address),
            [('רש"י בפירושו על התורה', None), ('ויקרא יא, מג', 'Leviticus 11:43')])


class ContextResolver(Resolver):
    """A commentary reading that depends on the book context or the ibid history.

    Under ``book_context_ref`` the commentator's reading counts as taken from
    that context; once the history holds a reference, it is ambiguous with the
    verse. Sefaria's resolver can do both, which a context-free trial misses.
    """

    def __init__(self, by_context=False, by_history=False):
        super().__init__()
        self.by_context, self.by_history = by_context, by_history

    def resolve_raw_ref(self, book_context_ref, raw_ref):
        found = super().resolve_raw_ref(book_context_ref, raw_ref)
        if found is None or ' on ' not in found.ref.normal():
            return found
        if self.by_context and book_context_ref is not None:
            return NS(**dict(vars(found), context_type=NS(name='CURRENT_BOOK')))
        if self.by_history and self.history:
            verse = ref('Leviticus', ['Tanakh', 'Torah'], ['Perek', 'Pasuk'], found.ref.sections)
            return NS(raw_entity=raw_ref, resolution_failed=False, is_ambiguous=True,
                      resolved_raw_refs=[found, NS(ref=verse, context_type=None)])
        return found


class SplitCommentaryContextTest(unittest.TestCase):
    """The joined "רש"י בפירושו על התורה" + "(ויקרא יא, מג)" is decided by the real resolution."""

    SPLIT = ('רש"י בפירושו על התורה', [('NAMED', 'רש"י'), ('NAMED', 'התורה')])
    ADDRESS = ('ויקרא יא, מג', [('NAMED', 'ויקרא'), ('NUMBERED', 'יא'), ('NUMBERED', 'מג')])

    def setUp(self):
        patcher = ref_part_module()
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(lb, 'target_has_text', lambda r: r.normal() not in EMPTY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def bulk(self, resolver, content, *citations, **kwargs):
        linker = NS(_ref_resolver=resolver)
        with lb.dotted_tanakh_addresses(linker):
            out = resolver.bulk_resolve(raws(content, *citations), **kwargs)
        return [(r.raw_entity.text, None if r.resolution_failed else
                 r.ref.normal() if not r.is_ambiguous else 'AMB') for r in out]

    def test_book_context_rejecting_the_commentary_keeps_main_verse(self):
        content = 'וכתב רש"י בפירושו על התורה (ויקרא יא, מג) כתב'
        self.assertEqual(self.bulk(ContextResolver(by_context=True), content, self.SPLIT, self.ADDRESS),
                         [('רש"י בפירושו על התורה [ויקרא יא, מג'.replace('[', '('), 'Rashi on Leviticus 11:43')])
        self.assertEqual(
            self.bulk(ContextResolver(by_context=True), content, self.SPLIT, self.ADDRESS, book_context_ref='ctx'),
            [('רש"י בפירושו על התורה', None), ('ויקרא יא, מג', 'Leviticus 11:43')])

    def test_the_pair_sees_the_history_left_at_its_position(self):
        content = '(במדבר ה, יג) ועוד ריב"א (ויקרא יא, מג) וכתב רש"י בפירושו על התורה (ויקרא יא, מג) כתב'
        verse = ('במדבר ה, יג', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'יג')])
        failed = ('ריב"א (ויקרא יא, מג', [('NAMED', 'ריב"א'), ('NAMED', 'ויקרא'), ('NUMBERED', 'יא'),
                                          ('NUMBERED', 'מג')])
        # A resolved citation before it leaves history: the reading is ambiguous, keep main.
        self.assertEqual(self.bulk(ContextResolver(by_history=True), content, verse, self.SPLIT, self.ADDRESS),
                         [('במדבר ה, יג', 'Numbers 5:13'), ('רש"י בפירושו על התורה', None),
                          ('ויקרא יא, מג', 'Leviticus 11:43')])
        # A failed citation before it resets the history: the commentary is exact.
        resolver = ContextResolver(by_history=True)
        self.assertEqual(self.bulk(resolver, content, verse, failed, self.SPLIT, self.ADDRESS),
                         [('במדבר ה, יג', 'Numbers 5:13'), ('ריב"א (ויקרא יא, מג', None),
                          ('רש"י בפירושו על התורה (ויקרא יא, מג', 'Rashi on Leviticus 11:43')])
        # Only the first of the split calls may reset the history.
        self.assertEqual(resolver.bulk_calls, [(2, True), (1, False), (0, False)])
        resolver = ContextResolver(by_history=True)
        self.bulk(resolver, content, verse, failed, self.SPLIT, self.ADDRESS, reset_ibids=False)
        self.assertEqual([reset for _, reset in resolver.bulk_calls], [False, False, False])


class SwapResolver(Resolver):
    """Sefaria reads "פט"ו" as "פרק ט"ו" and so trades the verse for the chapter."""

    def resolve_raw_ref(self, book_context_ref, raw_ref):
        numbers = [p.text for p in raw_ref.raw_ref_parts if p.type.name == 'NUMBERED']
        if numbers == ['י"ט', 'פט"ו']:
            named = [p.text for p in raw_ref.raw_ref_parts if p.type.name == 'NAMED']
            if len(named) == 2 and commentator(named[0]) and named[1] == 'דברים':
                return NS(raw_entity=raw_ref, resolution_failed=False, is_ambiguous=False, context_type=None,
                          ref=ref('Rashi on Deuteronomy', ['Tanakh', 'Rishonim on Tanakh'],
                                  ['Perek', 'Pasuk', 'Integer'], [15, 19], bases=('Deuteronomy',)))
        return super().resolve_raw_ref(book_context_ref, raw_ref)


class QualifierOrderAndHistoryTest(unittest.TestCase):
    """QA of v42 tanakh-dots: printed order (T_106) and the "שם" history (T_93, T_1)."""

    def setUp(self):
        patcher = ref_part_module()
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(lb, 'target_has_text', lambda r: r.normal() not in EMPTY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def resolve(self, resolver, content, anchor, parts):
        linker = NS(_ref_resolver=resolver)
        with lb.dotted_tanakh_addresses(linker):
            resolved = resolver.resolve_raw_ref(None, raw(content, anchor, parts))
        return None if resolved is None else resolved.ref.normal()

    def test_a_verse_token_is_never_traded_for_the_chapter(self):
        # "פט"ו" is "פסוק ט"ו": Deuteronomy 19:15, which Sefaria reads as 15:19.
        self.assertIsNone(self.resolve(SwapResolver(), 'רש"י עה"ת (דברים י"ט פט"ו)', 'רש"י עה"ת (דברים י"ט פט"ו',
                                       [('NAMED', 'רש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'דברים'),
                                        ('NUMBERED', 'י"ט'), ('NUMBERED', 'פט"ו')]))
        # "פ"א" before the verse is "פרק א": the chapter keeps its place.
        self.assertEqual(self.resolve(Resolver(), 'רש"י עה"ת במדבר פ"א ג', 'רש"י עה"ת במדבר פ"א ג',
                                      [('NAMED', 'רש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'במדבר'),
                                       ('NUMBERED', 'פ"א'), ('NUMBERED', 'ג')]), 'Rashi on Numbers 1:3')

    def test_printed_section_values(self):
        self.assertEqual(lb._printed_section_values('פ"א', True), {81, 1})
        self.assertEqual(lb._printed_section_values('פ"א', False), {81})
        self.assertEqual(lb._printed_section_values('פט"ו', False), set())
        self.assertEqual(lb._printed_section_values('י"ט.', False), {19})
        # Named sections, as in "(שמות פרק כא פסוק ט)" and "דברים י"ב פסוק ח'".
        self.assertEqual(lb._printed_section_values('פרק כא', True), {21})
        self.assertEqual(lb._printed_section_values("פ' כא", True), {21})
        self.assertEqual(lb._printed_section_values('פסוק ט', False), {9})
        self.assertEqual(lb._printed_section_values("פסוק ח'", False), {8})
        self.assertEqual(lb._printed_section_values('פסוק ט', True), set())
        self.assertEqual(lb._printed_section_values('פרק ט', False), set())

    def bulk(self, resolver, content, *citations):
        linker = NS(_ref_resolver=resolver)
        with lb.dotted_tanakh_addresses(linker):
            out = resolver.bulk_resolve(raws(content, *citations))
        return [None if r.resolution_failed else r.ref.normal() for r in out]

    def test_a_completed_commentary_leaves_main_history(self):
        verse = ('בראשית א, א', [('NAMED', 'בראשית'), ('NUMBERED', 'א'), ('NUMBERED', 'א')])
        rashi = ('רש"י עה"ת (במדבר ה, יג', [('NAMED', 'רש"י'), ('NAMED', 'עה"ת'), ('NAMED', 'במדבר'),
                                          ('NUMBERED', 'ה'), ('NUMBERED', 'יג')])
        resolver = Resolver()
        content = '(בראשית א, א) ורש"י עה"ת (במדבר ה, יג)'
        self.assertEqual(self.bulk(resolver, content, verse, rashi), ['Genesis 1:1', 'Rashi on Numbers 5:13'])
        # As main's failed citation: no older reference point survives, and the
        # commentary is not one either.
        self.assertEqual(resolver.history, [])
        # A period-marked citation is not a completed commentary: it is history.
        resolver = Resolver()
        dotted = ('במדבר ה. יג.', [('NAMED', 'במדבר'), ('NUMBERED', 'ה'), ('NUMBERED', 'יג.')])
        self.assertEqual(self.bulk(resolver, '(בראשית א, א) (במדבר ה. יג.)', verse, dotted),
                         ['Genesis 1:1', 'Numbers 5:13'])
        self.assertEqual(resolver.history, ['Genesis 1:1', 'Numbers 5:13'])

    def test_a_joined_pair_leaves_the_address_as_history(self):
        """T_1: main's split address was the "שם" reference point: so it stays."""
        resolver = Resolver()
        content = '(בראשית א, א) רש"י בפירושו על התורה (ויקרא יא, מג)'
        verse = ('בראשית א, א', [('NAMED', 'בראשית'), ('NUMBERED', 'א'), ('NUMBERED', 'א')])
        split = ('רש"י בפירושו על התורה', [('NAMED', 'רש"י'), ('NAMED', 'התורה')])
        address = ('ויקרא יא, מג', [('NAMED', 'ויקרא'), ('NUMBERED', 'יא'), ('NUMBERED', 'מג')])
        self.assertEqual(self.bulk(resolver, content, verse, split, address),
                         ['Genesis 1:1', 'Rashi on Leviticus 11:43'])
        self.assertEqual(resolver.history, ['Leviticus 11:43'])


if __name__ == '__main__':
    unittest.main()
