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
          'ויקרא': ('Leviticus', ['Tanakh', 'Torah'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'ישעיה': ('Isaiah', ['Tanakh', 'Prophets'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'מלכים א': ('I Kings', ['Tanakh', 'Prophets'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'תהילים': ('Psalms', ['Tanakh', 'Writings'], ['Perek', 'Pasuk'], CHAPTER_VERSE),
          'במדבר רבה': ('Bamidbar Rabbah', ['Midrash', 'Aggadah'], ['Integer', 'Integer'], ['Chapter', 'Paragraph']),
          'שבת': ('Mishnah Shabbat', ['Mishnah', 'Seder Moed'], ['Perek', 'Mishnah'], ['Chapter', 'Mishnah'])}
COMMENTARIES = {'הרמב"ן': ('Ramban on {}', ['Perek', 'Pasuk', 'Integer']),
                'בהעמק דבר': ('Haamek Davar on {}', ['Perek', 'Integer', 'Integer'])}
NUMERALS = {'א': 1, 'ב': 2, 'ג': 3, 'ה': 5, 'ח': 8, 'כ': 20, 'יג': 13, 'יט': 19, 'מ': 40}


def ref(title, categories, address_types, sections, section_names=CHAPTER_VERSE):
    index = NS(title=title, categories=categories)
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
        if title not in TITLES:
            return None
        name, categories, address_types, section_names = TITLES[title]
        if named[0] in COMMENTARIES:
            name, address_types = COMMENTARIES[named[0]][0].format(name), COMMENTARIES[named[0]][1]
        found = NS(raw_entity=raw_ref, resolution_failed=False, is_ambiguous=False,
                   context_type=self.context_type,
                   ref=ref(name, categories, address_types, [NUMERALS[n] for n in numbers], section_names))
        if self.also is None:
            return found
        return NS(raw_entity=raw_ref, resolution_failed=False, is_ambiguous=True,
                  resolved_raw_refs=[found, NS(ref=self.also, context_type=None)])

    def bulk_resolve(self, raw_refs):
        out = []
        for raw_ref in raw_refs:
            resolved = self.resolve_raw_ref(None, raw_ref)
            if resolved is None:
                self.history = []
                out.append(NS(raw_entity=raw_ref, resolution_failed=True, ref=None, is_ambiguous=False))
            else:
                self.history.append(resolved.ref.normal())
                out.append(resolved)
        return out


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


if __name__ == '__main__':
    unittest.main()
