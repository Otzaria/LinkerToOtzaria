"""Quotation-evidence rules through process_batch (v42 B.1, B.2, B.6, B.9, B.16, B.18).

Each rule is exercised on whole lines, with the citations and the ibid history as
process_batch sees them, so the history semantics (what a later "שם" inherits) are
covered as well as the helpers.
"""
import re
import unittest
from unittest import mock

from test_recovery_evidence import lb, citation, NS

BAVLI = ["Talmud", "Bavli", "Seder Moed"]
TEXTS = {
    "Eruvin 14b": [("Eruvin 14b:1", "אמר רבה קורה הבולטת מן המבוי לתוכו ארבעה טפחים")],
    "Sukkah 14b": [("Sukkah 14b:10", "והא תניא נסרים שאין בהן ארבעה כשרין"),
                   ("Sukkah 14b:11", "אתמר הפכן על צידיהן רב הונא אמר פסולה ורב חסדא ורבה בר רב הונא אמרי כשרה")],
    "Eruvin 9": [("Eruvin 9a:1", "מבוי שנפרץ מצדו")],
    "Sukkah 9": [("Sukkah 9b:1", "העושה סוכתו תחת האילן כאילו עשאה בתוך הבית")],
    "Chullin 9": [("Chullin 9a:1", "השוחט צריך שיהא בקי")],
    "Shabbat 118a": [("Shabbat 118a:8", "אמר רבי יוחנן משום רבי יוסי כל המענג את השבת נותנין לו נחלה בלי מצרים")],
    "Shabbat 2a:1-20b:4": [("Shabbat 2a:1", "יציאות השבת שתים שהן ארבע בפנים")],
    "Chullin 67b": [("Chullin 67b:6", "בעי רב יוסף פרשה ומתה מהו מקצתה מהו לאויר העולם מהו תיקו"),
                    ("Chullin 67b:7", "בעי רב אשי לגג תמרה מהו לגג גרעינתה מהו מתמרה לתמרה מהו תיקו"),
                    ("Chullin 67b:8", "אמר רב לא שנו"),
                    ("Chullin 67b:11", "והלכתא קוקיאני אסירי מאי טעמא מינם ניים ועיילי ליה באוסייה תולעים "
                                       "דרני דבשרא אסירי דכוורי שריין")],
    "Berakhot 38a": [("Berakhot 38a:15", "אמר ליה רבי זירא כל המברך על הפת"),
                     ("Berakhot 38a:16", "משתבחין ליה רבנן לרבי זירא בר רב זביד")],
    "Pesachim 2a:1-21a:7": [("Pesachim 2a:1", "אור לארבעה עשר בודקין את החמץ לאור הנר")],
    "Siftei Kohen on Shulchan Arukh, Yoreh De'ah 371": [
        ("Siftei Kohen on Shulchan Arukh, Yoreh De'ah 371:1:1",
         "כתב הרוקח אשת כהן שמעוברת מותרת ליכנס באהל המת דספק ספיקא הוא")],
    "Siftei Kohen on Shulchan Arukh, Choshen Mishpat 371": [
        ("Siftei Kohen on Shulchan Arukh, Choshen Mishpat 371:1:1", "השוכר את הפועל ונמצא שהטעה")],
}
CATEGORIES = {
    "Eruvin": BAVLI, "Sukkah": BAVLI, "Chullin": BAVLI, "Shabbat": BAVLI, "Berakhot": BAVLI,
    "Pesachim": BAVLI, "Megillah": BAVLI, "Sanhedrin": BAVLI,
    "Mishnah Pesachim": ["Mishnah", "Seder Moed"], "Mishnah Megillah": ["Mishnah", "Seder Moed"],
    "Mishnah Sanhedrin": ["Mishnah", "Seder Nezikin"],
    "Siftei Kohen on Shulchan Arukh, Yoreh De'ah": ["Halakhah", "Shulchan Arukh", "Commentary"],
    "Siftei Kohen on Shulchan Arukh, Choshen Mishpat": ["Halakhah", "Shulchan Arukh", "Commentary"],
}
CHAPTERS = {
    "Pesachim": [("Pesachim 2a:1-21a:7", {'פ"ק', 'פרק ראשון', 'אור לארבעה עשר'})],
    "Megillah": [("Megillah 2a:1-17a:8", {'פ"ק', 'מגילה נקראת'}),
                 ("Megillah 17a:9-21a:9", {'פ"ב', 'הקורא את המגילה למפרע'}),
                 ("Megillah 21a:10-25b:21", {'פ"ג', 'פרק שלישי', 'הקורא עומד'}),
                 ("Megillah 25b:22-32a:16", {'פ"ד', 'פרק רביעי', 'בני העיר'})],
    "Sanhedrin": [("Sanhedrin 2a:1-18a:4", {'פ"ק'})] * 9
                 + [("Sanhedrin 84b:1-90a:8", {'פ"י', 'אלו הן הנחנקין'}),
                    ("Sanhedrin 90a:9-113b:12", {'פי"א', 'פרק חלק', 'חלק', 'כל ישראל'})],
}
BOOKS = tuple((title, (he,), ()) for title, he in (
    ("Eruvin", "עירובין"), ("Sukkah", "סוכה"), ("Chullin", "חולין"), ("Shabbat", "שבת"),
    ("Berakhot", "ברכות"), ("Pesachim", "פסחים"), ("Megillah", "מגילה"), ("Sanhedrin", "סנהדרין")))
ALIASES = {title: frozenset({he}) for title, (he,), _ in BOOKS}


class Ref:
    """A Sefaria Ref stand-in for Bavli dapim/amudim/segments, Mishnah chapters and Shakh notes."""

    def __init__(self, normal):
        match = re.fullmatch(r"(.+?) ((\d+)([ab]?)(?::(\d+))?(?::(\d+))?(?:-(\d+[ab]):(\d+))?)", normal)
        if match is None or match.group(1) not in CATEGORIES:
            raise ValueError(normal)
        title, _address, num, side, seg, sub, to_amud, to_seg = match.groups()
        self.index = NS(title=title, categories=CATEGORIES[title], dependence=None,
                        base_text_titles=None if CATEGORIES[title] is BAVLI else [])
        self._normal = normal
        first = (2 * int(num) - (side == "a")) if side else int(num)
        self.sections = [first] + [int(n) for n in (seg, sub) if n]
        self.toSections = list(self.sections)
        self._range = bool(to_amud) or (CATEGORIES[title] is BAVLI and not side)
        if to_amud:
            self.toSections = [2 * int(to_amud[:-1]) - (to_amud[-1] == "a"), int(to_seg)]

    def normal(self):
        return self._normal

    def is_range(self):
        return self._range

    def is_talmud(self):
        return self.index.categories is BAVLI

    def is_segment_level(self):
        return len(self.sections) >= 2

    def is_empty(self):
        return False

    def contains(self, other):
        return other.normal().startswith(self._normal.split("-")[0].rsplit(":", 1)[0].split(":")[0])

    def overlaps(self, other):
        return self._normal == other.normal()

    def all_segment_refs(self):
        return [self]

    def __repr__(self):
        return f"Ref({self._normal!r})"


def target_text(ref):
    pieces = TEXTS.get(ref.normal())
    return None if pieces is None else lb._QuoteTarget(
        [(normal, lb.hebrew_quote_words(text)) for normal, text in pieces])


class QuoteEvidenceBatchTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        for name, value in (
                ("_qe_target", target_text),
                ("target_has_text", lambda ref: True),
                ("_bavli_chapter_books", lambda: BOOKS),
                ("_book_chapters", lambda title: tuple((Ref(w), frozenset(n)) for w, n in CHAPTERS.get(title, ()))),
                ("_index_he_aliases", lambda title: ALIASES.get(title, frozenset())),
                ("_prefix_stripped_names", lambda name: [name[1:], name[2:]]),
                ("_quote_sibling_titles", lambda title: tuple(t for t in ("Eruvin", "Sukkah", "Chullin")
                                                              if t != title)),
                ("chapter_led_citation", lambda *a: None),
                ("parenthesized_address", lambda *a: None),
                ("is_implausible_citation_target", lambda *a: False),
                ("_tanakh_quote_occurrences", lambda quote: ("Leviticus",) if "תטמאו" in quote else ())):
            mock.patch.object(lb, name, side_effect=value).start()

    def batch(self, text, citations, source="DictaToOtzaria", context_ref="ספר 1"):
        rows = [citation(text, anchor, parts, refs, failed=not refs) for anchor, parts, refs in citations]
        linker = NS(bulk_link=lambda *_a, **_k: [NS(resolved_refs=rows)],
                    _ref_resolver=NS(get_ref_part_title_trie=lambda: NS(
                        get_continuations=lambda *_a, **_k: (None, None))))
        records, _ = lb.process_batch(linker, lb.BookKey(source, "ספר"), [(0, text, context_ref)],
                                      self.fail, context_ref_factory=Ref)
        return [(text[r.start:r.end], r.target_ref) for r in records]

    # --- R1: the quotation chooses the work of an untitled/"שם" address -------------

    # The writer's gloss holds a number ("ד'") that Eruvin 14b also has ("ארבעה"):
    # a lone number is not a run of the quotation there.
    QUOTED = 'דהא אמרינן בדף י"ד ע"ב איתמר הפכן על צידיהן ר"ל לאותן הנסרים הרחבים ד\' רב הונא אמר פסולה. '
    LATER = 'ולדעת התוס\' בדף ט\' גבי עושה סוכה. '

    def test_b16_quotation_rebases_and_the_next_untitled_daf_follows(self):
        text = self.QUOTED + self.LATER
        self.assertEqual(self.batch(text, [
            ('בדף י"ד ע"ב', [("NUMBERED", 'בדף י"ד ע"ב')], [Ref("Eruvin 14b")]),
            ("בדף ט'", [("NUMBERED", "בדף ט'")], [Ref("Eruvin 9")]),
        ]), [('בדף י"ד ע"ב', "Sukkah 14b:11"), ("בדף ט'", "Sukkah 9")])

    def test_without_the_quotation_the_history_work_stays(self):
        text = 'דהא אמרינן בדף י"ד ע"ב וצ"ע בזה. ' + self.LATER
        self.assertEqual(self.batch(text, [
            ('בדף י"ד ע"ב', [("NUMBERED", 'בדף י"ד ע"ב')], [Ref("Eruvin 14b")]),
            ("בדף ט'", [("NUMBERED", "בדף ט'")], [Ref("Eruvin 9")]),
        ]), [('בדף י"ד ע"ב', "Eruvin 14b"), ("בדף ט'", "Eruvin 9")])

    def test_a_titled_citation_in_between_ends_the_correction(self):
        text = self.QUOTED + 'ובחולין דף ט\' שם. ' + self.LATER
        self.assertEqual(self.batch(text, [
            ('בדף י"ד ע"ב', [("NUMBERED", 'בדף י"ד ע"ב')], [Ref("Eruvin 14b")]),
            ("ובחולין דף ט'", [("NAMED", "ובחולין"), ("NUMBERED", "דף ט'")], [Ref("Chullin 9")]),
            ("בדף ט'", [("NUMBERED", "בדף ט'")], [Ref("Eruvin 9")]),
        ]), [('בדף י"ד ע"ב', "Sukkah 14b:11"), ("ובחולין דף ט'", "Chullin 9"), ("בדף ט'", "Eruvin 9")])

    def test_a_titled_citation_that_is_dropped_still_ends_the_correction(self):
        # A failed titled citation that no path recovers: no record, yet a new work was named.
        text = self.QUOTED + 'ובחולין פ"ב דף ט\' שם. ' + self.LATER
        self.assertEqual(self.batch(text, [
            ('בדף י"ד ע"ב', [("NUMBERED", 'בדף י"ד ע"ב')], [Ref("Eruvin 14b")]),
            ('ובחולין פ"ב דף ט\'', [("NAMED", "ובחולין"), ("NUMBERED", 'פ"ב'), ("NUMBERED", "דף ט'")], []),
            ("בדף ט'", [("NUMBERED", "בדף ט'")], [Ref("Eruvin 9")]),
        ]), [('בדף י"ד ע"ב', "Sukkah 14b:11"), ("בדף ט'", "Eruvin 9")])

    def test_a_titled_citation_recovered_by_another_path_ends_the_correction(self):
        text = self.QUOTED + 'ובחולין (דף ט\') שם. ' + self.LATER
        at = text.index("ובחולין")
        lb.parenthesized_address.side_effect = lambda linker, rr, content, ctx: (
            (Ref("Chullin 9"), (at, at + len("ובחולין (דף ט'")), (), False)
            if content[rr.raw_entity.span.range[0]:].startswith("ובחולין") else None)
        self.assertEqual(self.batch(text, [
            ('בדף י"ד ע"ב', [("NUMBERED", 'בדף י"ד ע"ב')], [Ref("Eruvin 14b")]),
            ("ובחולין (דף ט'", [("NAMED", "ובחולין"), ("NUMBERED", "(דף ט'")], []),
            ("בדף ט'", [("NUMBERED", "בדף ט'")], [Ref("Eruvin 9")]),
        ]), [('בדף י"ד ע"ב', "Sukkah 14b:11"), ("ובחולין (דף ט'", "Chullin 9"), ("בדף ט'", "Eruvin 9")])

    def test_a_rebased_citation_dropped_by_a_later_guard_passes_nothing_on(self):
        lb.is_implausible_citation_target.side_effect = lambda target, anchor: target.startswith("Sukkah 14b")
        text = self.QUOTED + self.LATER
        self.assertEqual(self.batch(text, [
            ('בדף י"ד ע"ב', [("NUMBERED", 'בדף י"ד ע"ב')], [Ref("Eruvin 14b")]),
            ("בדף ט'", [("NUMBERED", "בדף ט'")], [Ref("Eruvin 9")]),
        ]), [("בדף ט'", "Eruvin 9")])

    def test_the_correction_does_not_cross_lines(self):
        rows1 = [citation(self.QUOTED, 'בדף י"ד ע"ב', [("NUMBERED", 'בדף י"ד ע"ב')], [Ref("Eruvin 14b")])]
        rows2 = [citation(self.LATER, "בדף ט'", [("NUMBERED", "בדף ט'")], [Ref("Eruvin 9")])]
        linker = NS(bulk_link=lambda *_a, **_k: [NS(resolved_refs=rows1), NS(resolved_refs=rows2)],
                    _ref_resolver=NS(get_ref_part_title_trie=lambda: NS(
                        get_continuations=lambda *_a, **_k: (None, None))))
        records, _ = lb.process_batch(linker, lb.BookKey("DictaToOtzaria", "ספר"),
                                      [(0, self.QUOTED, "ספר 1"), (1, self.LATER, "ספר 2")],
                                      self.fail, context_ref_factory=Ref)
        self.assertEqual([r.target_ref for r in records], ["Sukkah 14b:11", "Eruvin 9"])

    # --- R2: an explicit daf against a misnumbered chapter -------------------------

    def test_b2_quotation_proves_the_daf_against_its_chapter(self):
        def chapter_led(linker, rr, ctx, contradicted=False):
            return (Ref("Shabbat 118a"), (Ref("Shabbat 2a:1-20b:4"),)) if contradicted else None
        lb.chapter_led_citation.side_effect = chapter_led
        parts = [("NUMBERED", 'בפ"ק'), ("NAMED", "דשבת"), ("NUMBERED", "קיח.")]
        text = 'גרסינן בפ"ק דשבת (קיח.) א"ר יוחנן משום ריב"ל כל המענג את השבת וכו\''
        self.assertEqual(self.batch(text, [('בפ"ק דשבת (קיח.', parts, [])]),
                         [('בפ"ק דשבת (קיח.', "Shabbat 118a:8")])
        text = 'גרסינן בפ"ק דשבת (קיח.) וצ"ע'
        self.assertEqual(self.batch(text, [('בפ"ק דשבת (קיח.', parts, [])]), [])

    # --- R3: a whole amud narrowed by its lemma -----------------------------------

    def test_b1_lemma_narrows_the_amud_and_only_for_the_first_citation(self):
        text = '<b>גמ\' משתבח ליה כו\'.</b> כעין זה ברכות לח ע"א וש"נ:'
        parts = [("NAMED", "ברכות"), ("NUMBERED", 'לח ע"א')]
        self.assertEqual(self.batch(text, [('ברכות לח ע"א', parts, [Ref("Berakhot 38a")])], source="Sefaria"),
                         [('ברכות לח ע"א', "Berakhot 38a:16")])
        text = '<b>גמ\' מאי טעמא כו\'.</b> כעין זה ברכות לח ע"א וש"נ:'
        self.assertEqual(self.batch(text, [('ברכות לח ע"א', parts, [Ref("Berakhot 38a")])], source="Sefaria"),
                         [('ברכות לח ע"א', "Berakhot 38a")])

    def test_words_quoted_before_the_citation_keep_the_amud(self):
        # Final QA SN519 (Be'er Hetev): the content precedes "(חולין ס"ז ב')".
        parts = [("NAMED", "חולין"), ("NUMBERED", 'ס"ז ב\'')]
        text = ('בעי ר"י פירשה ומתה מהו מקצתה מהו לאויר העולם מהו תיקו בעי ר"א לגג תמרה מהו לגג זרעינה מהו '
                'מתמרה לתמרה מהו תיקו (חולין ס"ז ב\') תולעים דרני הגדלין בין עור לבשר דבשרא אסורין')
        self.assertEqual(self.batch(text, [('חולין ס"ז ב\'', parts, [Ref("Chullin 67b")])], source="Sefaria"),
                         [('חולין ס"ז ב\'', "Chullin 67b")])
        text = 'ועיין (חולין ס"ז ב\') תולעים דרני הגדלין בין עור לבשר דבשרא אסורין דכוורי שריין'
        self.assertEqual(self.batch(text, [('חולין ס"ז ב\'', parts, [Ref("Chullin 67b")])], source="Sefaria"),
                         [('חולין ס"ז ב\'', "Chullin 67b:11")])

    def test_a_verse_lemma_does_not_narrow(self):
        parts = [("NAMED", "חולין"), ("NUMBERED", 'ס"ז ב\'')]
        text = '<b>ולא תטמאו גו\'</b> ועיין חולין ס"ז ב\':'
        self.assertEqual(self.batch(text, [('חולין ס"ז ב\'', parts, [Ref("Chullin 67b")])], source="Sefaria"),
                         [('חולין ס"ז ב\'', "Chullin 67b")])

    # --- R4: "בפ"ק דפסחים" shown as the Bavli chapter; history keeps the Mishnah ----

    def test_b18_chapter_is_shown_as_the_bavli_and_a_following_ibid_survives(self):
        text = 'דבהדיא משמע בפ"ק דפסחים דאופין בכל יום. ושם מ"ב'
        self.assertEqual(self.batch(text, [
            ('בפ"ק דפסחים', [("NUMBERED", 'בפ"ק'), ("NAMED", "דפסחים")], [Ref("Mishnah Pesachim 1")]),
            ('ושם מ"ב', [("IBID", "ושם"), ("NUMBERED", 'מ"ב')], [Ref("Mishnah Pesachim 1:2")]),
        ]), [('בפ"ק דפסחים', "Pesachim 2a:1-21a:7"), ('ושם מ"ב', "Mishnah Pesachim 1:2")])

    def test_a_mishnah_word_governing_the_address_keeps_the_mishnah(self):
        parts = [("NUMBERED", 'בפ"ק'), ("NAMED", "דפסחים")]
        for lead in ('וביותר מבואר מדבריו בפי\' המשנה', 'ועיין במשניות', 'ז"ל הרמב"ם בפיה"מ'):
            text = f'{lead} בפ"ק דפסחים דאופין בכל יום'
            self.assertEqual(self.batch(text, [('בפ"ק דפסחים', parts, [Ref("Mishnah Pesachim 1")])]),
                             [('בפ"ק דפסחים', "Mishnah Pesachim 1")])
        # A Gemara word nearer the address gives it back to the Bavli.
        text = 'תנן במשנה כך ובגמרא בפ"ק דפסחים דאופין בכל יום'
        self.assertEqual(self.batch(text, [('בפ"ק דפסחים', parts, [Ref("Mishnah Pesachim 1")])]),
                         [('בפ"ק דפסחים', "Pesachim 2a:1-21a:7")])

    def test_a_cited_mishnah_or_a_named_owner_keeps_the_mishnah(self):
        parts = [("NUMBERED", 'בפ"ק'), ("NAMED", "דפסחים")]
        for text in ('ובהדיא תנן בפ"ק דפסחים דאופין בכל יום',
                     'ומשנה שלימה שנינו בפ"ק דפסחים דאופין',
                     'מדתנן [בפ"ק דפסחים] דאופין',
                     'בפ"ק דפסחים כתב הרמב"ם דאופין',
                     'כמו שכתבנו פ"ק דפסחים לפנים'):
            anchor = 'בפ"ק דפסחים' if 'בפ"ק' in text else 'פ"ק דפסחים'
            own_parts = parts if 'בפ"ק' in text else [("NUMBERED", 'פ"ק'), ("NAMED", "דפסחים")]
            with self.subTest(text=text):
                self.assertEqual(self.batch(text, [(anchor, own_parts, [Ref("Mishnah Pesachim 1")])]),
                                 [(anchor, "Mishnah Pesachim 1")])

    def test_owner_and_gemara_words_around_the_address(self):
        parts = [("NUMBERED", 'פ"ק'), ("NAMED", "דפסחים")]
        # The writer names the Rambam, then cites the Talmud: "והכי איתא" gives it back.
        text = 'כמ"ש רבינו פ"ב והכי איתא פ"ק דפסחים דאופין בכל יום'
        self.assertEqual(self.batch(text, [('פ"ק דפסחים', parts, [Ref("Mishnah Pesachim 1")])]),
                         [('פ"ק דפסחים', "Pesachim 2a:1-21a:7")])
        # "ר"מ" after the address is Rabbi Meir, not the Rambam.
        text = 'והנה בפ"ק דפסחים דרש ר"מ דאופין'
        self.assertEqual(self.batch(text, [('בפ"ק דפסחים', [("NUMBERED", 'בפ"ק'), ("NAMED", "דפסחים")],
                                            [Ref("Mishnah Pesachim 1")])]),
                         [('בפ"ק דפסחים', "Pesachim 2a:1-21a:7")])
        # A Mishnah word before, but the Gemara named right after the address.
        text = 'כוונת המשנה כך דהרי בפ"ק דפסחים משני הש"ס דאופין'
        self.assertEqual(self.batch(text, [('בפ"ק דפסחים', [("NUMBERED", 'בפ"ק'), ("NAMED", "דפסחים")],
                                            [Ref("Mishnah Pesachim 1")])]),
                         [('בפ"ק דפסחים', "Pesachim 2a:1-21a:7")])

    def test_mishnah_book_titles_with_prefixes_and_named_rambam_commentaries(self):
        self.assertTrue(lb._is_mishnah_source(None, "תפארת ישראל על המשנה"))
        self.assertTrue(lb._is_mishnah_source(None, "הערות למשנה"))
        self.assertFalse(lb._is_mishnah_source(None, "מרכבת המשנה (אשכנזי)"))
        self.assertFalse(lb._is_mishnah_source(None, "משנה למלך"))

    def test_bavli_chapter_is_found_by_its_own_designation_not_the_mishnah_number(self):
        # Megillah: the Bavli's third chapter is the Mishnah's fourth.
        text = 'כדאמרינן בפ"ג דמגילה דקורין בתורה'
        self.assertEqual(self.batch(text, [
            ('בפ"ג דמגילה', [("NUMBERED", 'בפ"ג'), ("NAMED", "דמגילה")], [Ref("Mishnah Megillah 3")]),
        ]), [('בפ"ג דמגילה', "Megillah 21a:10-25b:21")])
        # "פרק חלק" is the Bavli's eleventh chapter, the Mishnah's tenth.
        text = 'כדאיתא בפרק חלק דסנהדרין דכל ישראל'
        self.assertEqual(self.batch(text, [
            ('בפרק חלק דסנהדרין', [("NAMED", "בפרק חלק"), ("NAMED", "דסנהדרין")], [Ref("Mishnah Sanhedrin 10")]),
        ]), [('בפרק חלק דסנהדרין', "Sanhedrin 90a:9-113b:12")])

    # --- R6: an unsectioned Shakh siman ---------------------------------------------

    def test_b9_quotation_chooses_the_shakh_section_and_stops_at_the_next_citation(self):
        text = 'וזו הטעם של הרוקח הביאו הש"ך רס"י שע"א אשת כהן שמעוברת מותרת לכנוס באה"מ'
        parts = [("NAMED", 'הש"ך'), ("NUMBERED", 'רס"י')]
        self.assertEqual(self.batch(text, [('הש"ך רס"י', parts, [])]),
                         [('הש"ך רס"י שע"א', "Siftei Kohen on Shulchan Arukh, Yoreh De'ah 371:1:1")])
        # The words after the next citation are its own, not this one's quotation.
        text = 'הביאו הש"ך רס"י שע"א בשבת קיח. אשת כהן שמעוברת מותרת לכנוס באה"מ'
        self.assertEqual(self.batch(text, [('הש"ך רס"י', parts, []),
                                           ('בשבת קיח.', [("NAMED", "בשבת"), ("NUMBERED", "קיח.")], [])]), [])


if __name__ == "__main__":
    unittest.main()
