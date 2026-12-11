"""Prose and foreign-work readings of resolvable citations (link reports v42).

B.12 "פרשת הדברים שאירעו", B.14 "<b>בגשר החיים</b> (ח"א כט, ה)",
B.15 "וה<b>חזו"א</b> (אה"ע עג)", B.17 "בחבור גור אריה באריכות בפרשת שמות",
B.19 "ובש"ס שם ס"ד דרב קטינא".
"""
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import link_books  # noqa: E402


def entity(*parts):
    return types.SimpleNamespace(raw_entity=types.SimpleNamespace(raw_ref_parts=[
        types.SimpleNamespace(type=types.SimpleNamespace(name=kind), text=text) for kind, text in parts]))


class Index:
    def __init__(self, title, categories, he=None, base_text_titles=None):
        self.title, self.categories, self._he = title, categories, he
        self.base_text_titles = base_text_titles

    def get_title(self, lang):
        return self._he


class Ref:
    def __init__(self, index, sections, normal, is_range=False):
        self.index, self.sections, self._normal, self._range = index, sections, normal, is_range
        self.toSections = sections

    def normal(self):
        return self._normal

    def is_range(self):
        return self._range


TANAKH = ["Tanakh", "Torah"]
DEUTERONOMY = Index("Deuteronomy", TANAKH, "דברים")
EXODUS = Index("Exodus", TANAKH, "שמות")
LEVITICUS = Index("Leviticus", TANAKH, "ויקרא")
SA_EH = Index("Shulchan Arukh, Even HaEzer", ["Halakhah", "Shulchan Arukh"])
SA_CM = Index("Shulchan Arukh, Choshen Mishpat", ["Halakhah", "Shulchan Arukh"])
CHAYEI_ADAM = Index("Chayyei Adam", ["Halakhah"])
TUR = Index("Tur", ["Halakhah", "Tur"])
BAVA_METZIA = Index("Bava Metzia", ["Talmud", "Bavli", "Seder Nezikin"])
YEVAMOT = Index("Yevamot", ["Talmud", "Bavli", "Seder Nashim"])
ZOHAR = Index("Zohar", ["Kabbalah", "Zohar"])
GUR_ARYEH = Index("Gur Aryeh on Shemot", ["Tanakh", "Commentary"], base_text_titles=["Exodus"])


def at(content, anchor):
    start = content.index(anchor)
    return start, start + len(anchor)


class DefiniteParashaTest(unittest.TestCase):
    PARASHA = Ref(DEUTERONOMY, [1, 1], "Deuteronomy 1:1-3:22", is_range=True)

    def misread(self, content, anchor="פרשת הדברים", ref=None):
        return link_books.definite_parasha_misread(
            entity(("NAMED", anchor)), ref or self.PARASHA, content, *at(content, anchor))

    def test_noun_phrase_with_relative_clause_is_not_the_portion(self):
        # B.12 Megillat Sefer 92.
        self.assertTrue(self.misread("פרשת הדברים שאירעו בכל זה ותחבולות וכלים מכלים שונים"))
        self.assertTrue(self.misread("ידוע לכל פרשת המשפטים שאירעו בעיר", "פרשת המשפטים",
                                     Ref(EXODUS, [21, 1], "Exodus 21:1-24:18", is_range=True)))

    def test_definite_form_of_a_portion_named_like_its_book_is_the_plain_noun(self):
        # Chemdat Yamim: "יט. פרשת הדברים, שהכלה ..." explains a song's words.
        self.assertTrue(self.misread('<i><b><big>יט</big></b><big>.</big> <b>פרשת</b> הדברים, שהכלה כשהיא',
                                     "<b>פרשת</b> הדברים"))
        self.assertTrue(self.misread("ויספרו פירושו בכל מקום פרשת הדברים. (שלח עז)"))

    def test_established_definite_names_of_other_portions_stay(self):
        shemini = Ref(LEVITICUS, [9, 1], "Leviticus 9:1-11:47", is_range=True)
        self.assertFalse(self.misread("הדבור האמור בפרשת השמיני יין ושכר אל תשת", "בפרשת השמיני", shemini))
        mishpatim = Ref(EXODUS, [21, 1], "Exodus 21:1-24:18", is_range=True)
        self.assertFalse(self.misread("מה שהתחיל הכתוב פרשת המשפטים במצות עבד עברי", "פרשת המשפטים", mishpatim))

    def test_haazinu_and_undefined_names_are_not_judged(self):
        haazinu = Ref(DEUTERONOMY, [32, 1], "Deuteronomy 32:1-52", is_range=True)
        self.assertFalse(self.misread("פרשת האזינו שאמר משה", "פרשת האזינו", haazinu))
        self.assertFalse(self.misread("פרשת דברים שנאמרה בערבות מואב", "פרשת דברים"))

    def test_a_whole_bold_section_heading_names_its_own_portion(self):
        # Maggid Mesharim 37:1 opens the portion's section with "<b>פרשת הדברים:</b>".
        self.assertFalse(self.misread("<b>פרשת הדברים:</b> אור ליום ז' י\"ב למנחם ישנתי"))

    def test_perturbation_does_not_change_the_decision(self):
        self.assertTrue(self.misread("ובכן נבוא לענין. פרשת הדברים שאירעו בכל זה ותחבולות. ועוד דבר אחר"))
        self.assertFalse(self.misread("ובכן נבוא לענין. הדבור האמור בפרשת השמיני יין ושכר. ועוד דבר",
                                      "בפרשת השמיני", Ref(LEVITICUS, [9, 1], "Leviticus 9:1-11:47", is_range=True)))


def catalog(**known):
    """A ref factory that knows only the given Hebrew names and normal addresses."""
    def factory(text):
        if text in known:
            return known[text]
        raise ValueError(text)
    return factory


class ParenthesisOwnerTest(unittest.TestCase):
    SA_73 = Ref(SA_EH, [73], "Shulchan Arukh, Even HaEzer 73")
    CA_29 = Ref(CHAYEI_ADAM, [29, 5], "Chayyei Adam 29:5")
    SA_CM_28 = Ref(SA_CM, [28, 11], "Shulchan Arukh, Choshen Mishpat 28:11")

    def owner(self, content, anchor, ref, parts, factory=None):
        with mock.patch.object(link_books, "target_has_text", return_value=True):
            return link_books.parenthesis_owner_ref(
                entity(*parts), ref, content, *at(content, anchor), factory or catalog())

    def test_bold_volume_owner_is_not_chayei_adam(self):
        # B.14: Gesher HaChaim part 1 is not in the library.
        content = 'אולם <b>בגשר החיים</b> <small>(ח"א כט, ה)</small> כ\' כיום נוהגים ללכת לבית קברות בחנוכה.'
        parts = [("NUMBERED", 'ח"א'), ("NUMBERED", "כט"), ("NUMBERED", "ה")]
        self.assertIs(self.owner(content, 'ח"א כט, ה', self.CA_29, parts), False)

    def test_bold_authority_owns_the_code_section(self):
        # B.15: Chazon Ish EH 73 is not Shulchan Arukh EH 73.
        content = 'לדברי הר"ן (הנ"ל) האשה אינה זוכה. וה<b>חזו"א</b> (אה"ע עג) הק\' דא"כ הנותן יוכל לחזור בו'
        parts = [("NUMBERED", 'אה"ע'), ("NUMBERED", "עג")]
        self.assertIs(self.owner(content, 'אה"ע עג', self.SA_73, parts), False)

    def test_writing_predicate_after_the_parenthesis_proves_the_owner(self):
        content = 'וכן הפרי חדש (או"ח תלז, ב) כתב ע"ד הב"י'
        parts = [("NUMBERED", 'או"ח'), ("NUMBERED", "תלז"), ("NUMBERED", "ב")]
        ref = Ref(Index("Shulchan Arukh, Orach Chayim", ["Halakhah"]), [437, 2], "Shulchan Arukh, Orach Chayim 437:2")
        self.assertIs(self.owner(content, 'או"ח תלז, ב', ref, parts), False)

    def test_the_code_and_its_glosses_keep_the_code(self):
        parts = [("NUMBERED", 'אה"ע'), ("NUMBERED", "עג")]
        for content in ['וה<b>מחבר</b> (אה"ע עג) כתב', 'והרמ"א (אה"ע עג) כתב', 'ודהמחבר (אה"ע עג) פסק',
                        'וה<b>פוסקים</b> (אה"ע עג) דנו בזה', 'וכתבו הפוסקים (אה"ע עג) כתבו']:
            with self.subTest(content=content):
                self.assertIsNone(self.owner(content, 'אה"ע עג', self.SA_73, parts))

    def test_tur_gets_its_own_siman(self):
        content = 'ח) וכתב <b>הטור</b> <small>(חו"מ סי\' כ"ח י"א)</small> דס"ל להרמב"ם'
        # The resolver types this designator as NAMED ("חו"מ"), unlike "אה"ע" in B.15.
        parts = [("NAMED", 'חו"מ'), ("NUMBERED", "סי' כ\"ח"), ("NUMBERED", 'י"א')]
        tur_28 = Ref(TUR, [28], "Tur, Choshen Mishpat 28")
        factory = catalog(**{"טור": Ref(TUR, [], "Tur"), "Tur, Choshen Mishpat 28": tur_28})
        self.assertIs(self.owner(content, 'חו"מ סי\' כ"ח י"א', self.SA_CM_28, parts, factory), tur_28)

    def test_unowned_or_prose_parentheses_keep_their_link(self):
        parts = [("NUMBERED", 'חו"מ'), ("NUMBERED", "סי' רז")]
        ref = Ref(SA_CM, [207, 3], "Shulchan Arukh, Choshen Mishpat 207:3")
        for content in ['משום דקיימא לן (חו"מ סי\' רז) אין לו דין בר מצרא',
                        'ואילו גבי לקוחות (חו"מ סי\' רז) פסק דא"י לסלקו',
                        '(חו"מ סי\' רז) אין לו דין בר מצרא']:
            with self.subTest(content=content):
                self.assertIsNone(self.owner(content, 'חו"מ סי\' רז', ref, parts))

    def test_chayei_adam_itself_is_kept(self):
        parts = [("NUMBERED", 'ח"א'), ("NUMBERED", "כט"), ("NUMBERED", "ה")]
        for content in ['וכן כתב (ח"א כט, ה) שנוהגים', 'ועיין (ח"א כט, ה) מה שכתב', '(ח"א כט, ה) נוהגים',
                        'ועיין בחיי אדם (ח"א כט, ה) מה שכתב',
                        # Shiftei Chakhamim (Berakhot) 3709 cites Chayei Adam klal 5 itself.
                        'או גדול ומהולל מאד וכיוצא בו (ח"א כט, ה) עיי"ש מדינים אלו']:
            with self.subTest(content=content):
                self.assertIsNone(self.owner(content, 'ח"א כט, ה', self.CA_29, parts))

    def test_volume_attached_to_a_named_work_is_not_chayei_adam(self):
        parts = [("NUMBERED", 'ח"א'), ("NUMBERED", "כו"), ("NUMBERED", "א")]
        content = 'וזה דכתיב ויפח באפיו נשמת חיים דבזוהר הקדוש (ח"א כ"ו א\') נדרש הפ\''
        self.assertIs(self.owner(content, 'ח"א כ"ו א\'', Ref(CHAYEI_ADAM, [26, 1], "Chayyei Adam 26:1"), parts), False)

    def test_a_named_entity_is_left_to_the_resolver(self):
        content = 'וה<b>שו"ע</b> (אה"ע עג) כתב'
        parts = [("NAMED", 'שו"ע'), ("NUMBERED", 'אה"ע'), ("NUMBERED", "עג")]
        self.assertIsNone(self.owner(content, 'שו"ע</b> (אה"ע עג', self.SA_73, parts))

    def test_perturbation_does_not_change_the_decision(self):
        content = ('הקדמה קצרה בעלמא. אולם <b>בגשר החיים</b> <small>(ח"א כט, ה)</small> כ\' כיום נוהגים. '
                   'ועוד משפט שאינו נוגע לענין.')
        parts = [("NUMBERED", 'ח"א'), ("NUMBERED", "כט"), ("NUMBERED", "ה")]
        self.assertIs(self.owner(content, 'ח"א כט, ה', self.CA_29, parts), False)


class DiscourseAbbreviationTest(unittest.TestCase):
    BM_64 = Ref(BAVA_METZIA, [127], "Bava Metzia 64")

    def misread(self, content, anchor, ref=None):
        return link_books.is_discourse_abbreviation_daf(ref or self.BM_64, content, *at(content, anchor))

    def test_gemara_assumption_is_not_a_daf(self):
        # B.19 Divrei Malkiel III 1581.
        self.assertTrue(self.misread('ובש"ס שם ס"ד דרב קטינא ס"ל שנזקקין בתחילה לפמש"פ', 'ובש"ס שם ס"ד'))
        self.assertTrue(self.misread('ורבי יוסי פוטר ובגמרא מ"ט אמר קרא צאנך', 'ובגמרא מ"ט'))
        self.assertTrue(self.misread('גמ\' ס"ד אמינא הואיל ואמר עולא', 'גמ\' ס"ד'))

    def test_a_named_tractate_or_bare_ibid_is_a_daf(self):
        yevamot = Ref(YEVAMOT, [127], "Yevamot 64")
        self.assertFalse(self.misread('וכ"מ ביבמות ס"ד דפריך ונילף מיצחק', 'ביבמות ס"ד', yevamot))
        self.assertFalse(self.misread('יבמות ס"א: ושם ס"ד נשא אשה ושהה עמה', 'ושם ס"ד', yevamot))

    def test_marked_or_closing_addresses_are_dafim(self):
        self.assertFalse(self.misread('ובגמרא מ"ט ע"א אמר קרא', 'ובגמרא מ"ט'))
        self.assertFalse(self.misread('(ד) שם בגמרא מ"ד', 'בגמרא מ"ד'))
        self.assertFalse(self.misread('ובגמרא מ"ט. אמר קרא', 'ובגמרא מ"ט'))

    def test_only_bavli_targets_are_judged(self):
        psalms = Ref(Index("Psalms", ["Tanakh", "Writings"]), [106], "Psalms 106")
        self.assertFalse(self.misread('ואומר בגמ\' ק"ו ומה', 'בגמ\' ק"ו', psalms))

    def test_perturbation_does_not_change_the_decision(self):
        self.assertTrue(self.misread('הקדמה. ובש"ס שם ס"ד דרב קטינא ס"ל שנזקקין. ועוד', 'ובש"ס שם ס"ד'))


class WorkGovernedParashaTest(unittest.TestCase):
    SHEMOT = Ref(EXODUS, [1, 1], "Exodus 1:1-6:1", is_range=True)

    def owner(self, content, anchor, factory, ref=None):
        with mock.patch.object(link_books, "target_has_text", return_value=True):
            return link_books.work_governed_parasha_ref(
                entity(("NAMED", anchor)), ref or self.SHEMOT, content, *at(content, anchor), factory)

    def test_named_work_commentary_takes_the_portion(self):
        # B.17(a) Chiddushei Aggadot Bekhorot 5.
        gur_aryeh = Ref(GUR_ARYEH, [1, 1], "Gur Aryeh on Shemot 1:1-6:1", is_range=True)
        factory = catalog(**{"גור אריה על שמות": Ref(GUR_ARYEH, [], "Gur Aryeh on Shemot"),
                             "Gur Aryeh on Shemot 1:1-6:1": gur_aryeh})
        content = "וכבר בארנו זה בחבור גור אריה באריכות בפרשת שמות. ומפני כך"
        self.assertIs(self.owner(content, "בפרשת שמות", factory), gur_aryeh)

    def test_commentary_without_the_last_verses_takes_the_portion_chapters(self):
        genesis = Index("Genesis", TANAKH, "בראשית")
        gur_aryeh_genesis = Index("Gur Aryeh on Bereishit", ["Tanakh", "Commentary"], base_text_titles=["Genesis"])
        vayechi = Ref(genesis, [47, 28], "Genesis 47:28-50:26", is_range=True)
        vayechi.toSections = [50, 26]
        verses = Ref(gur_aryeh_genesis, [47, 28], "Gur Aryeh on Bereishit 47:28-50:26", is_range=True)
        chapters = Ref(gur_aryeh_genesis, [47], "Gur Aryeh on Bereishit 47-50", is_range=True)
        factory = catalog(**{"גור אריה על בראשית": Ref(gur_aryeh_genesis, [], "Gur Aryeh on Bereishit"),
                             "Gur Aryeh on Bereishit 47:28-50:26": verses, "Gur Aryeh on Bereishit 47-50": chapters})
        content = "ודבר זה בארנו בחבור גור אריה בפרשת ויחי"
        with mock.patch.object(link_books, "target_has_text", side_effect=lambda r: r is chapters):
            self.assertIs(link_books.work_governed_parasha_ref(
                entity(("NAMED", "בפרשת ויחי")), vayechi, content, *at(content, "בפרשת ויחי"), factory), chapters)

    def test_named_work_without_a_commentary_drops_the_portion(self):
        factory = catalog(**{"זוהר": Ref(ZOHAR, [], "Zohar")})
        self.assertIs(self.owner("כנזכר בספר הזוהר פרשת שמות ויש בידו", "פרשת שמות", factory), False)
        self.assertIs(self.owner("ובספר דברי שמואל פרשת שמות ביאר פירוש נחמד", "פרשת שמות", catalog()), False)

    def test_scripture_itself_keeps_the_portion(self):
        factory = catalog(**{"שמות": Ref(EXODUS, [], "Exodus")})
        for content, anchor in [("ובספר שמות בפרשת שמות כתיב", "בפרשת שמות"),
                                ("וקורין בספר השני בפרשת שמות", "בפרשת שמות"),
                                ("כמו שכתוב בספר התורה בפרשת שמות", "בפרשת שמות"),
                                ("וכבר בארנו זה באריכות בפרשת שמות", "בפרשת שמות"),
                                ("ואין לומר דקאי על מספר של מעלה דבפרשת שמות", "דבפרשת שמות"),
                                ("שלא כתב שמו בספר ך' שהוא פרשת שמות", "פרשת שמות"),
                                ("ממסורת אחרת שמצאתי בספר א' כתיבת יד פרשת שמות", "פרשת שמות"),
                                ("וחזר וכתב ספר המפרש ומרחיב את פרשת שמות", "פרשת שמות"),
                                ("צריך חיבור מיוחד וע\"ל בפרשת שמות", "בפרשת שמות")]:
            with self.subTest(content=content):
                self.assertIsNone(self.owner(content, anchor, factory))

    def test_perturbation_does_not_change_the_decision(self):
        factory = catalog(**{"זוהר": Ref(ZOHAR, [], "Zohar")})
        self.assertIs(self.owner("משפט ראשון. כנזכר בספר הזוהר פרשת שמות ויש בידו. ועוד", "פרשת שמות", factory), False)


class SectionlessTargetTest(unittest.TestCase):
    """A portion name resolved to a whole book has no scope to transfer (review of v42/fp-guards)."""

    EXODUS_BOOK = Ref(EXODUS, [], "Exodus")

    def factory(self):
        return catalog(**{"גור אריה על שמות": Ref(GUR_ARYEH, [], "Gur Aryeh on Shemot")})

    def test_whole_book_keeps_the_resolver_link(self):
        content = "וכבר בארנו זה בחבור גור אריה באריכות בפרשת שמות. ומפני כך"
        with mock.patch.object(link_books, "target_has_text", return_value=True):
            self.assertIsNone(link_books.work_governed_parasha_ref(
                entity(("NAMED", "בפרשת שמות")), self.EXODUS_BOOK, content, *at(content, "בפרשת שמות"),
                self.factory()))

    def test_other_guards_tolerate_a_sectionless_ref(self):
        content = 'וה<b>חזו"א</b> (אה"ע) הק\' דא"כ'
        whole_code = Ref(SA_EH, [], "Shulchan Arukh, Even HaEzer")
        # No siman to map or judge: the resolver's link stays, as before these guards.
        self.assertIsNone(link_books.parenthesis_owner_ref(
            entity(("NUMBERED", 'אה"ע')), whole_code, content, *at(content, 'אה"ע'), catalog()))
        self.assertFalse(link_books.definite_parasha_misread(
            entity(("NAMED", "פרשת הדברים")), types.SimpleNamespace(index=DEUTERONOMY),
            "פרשת הדברים שאירעו", 0, len("פרשת הדברים")))
        self.assertFalse(link_books.is_discourse_abbreviation_daf(
            types.SimpleNamespace(index=None), 'ובגמרא מ"ט אמר', 0, len('ובגמרא מ"ט')))

    def test_process_batch_links_a_whole_book_portion_instead_of_failing_the_book(self):
        content = "וכבר בארנו זה בחבור גור אריה באריכות בפרשת שמות. ומפני כך"
        start, end = at(content, "בפרשת שמות")
        rr = types.SimpleNamespace(
            is_ambiguous=False, ref=self.EXODUS_BOOK, resolution_failed=False, context_type=None,
            resolved_raw_refs=[], raw_entity=types.SimpleNamespace(
                span=types.SimpleNamespace(range=(start, end)),
                raw_ref_parts=[types.SimpleNamespace(type=types.SimpleNamespace(name="NAMED"), text="בפרשת שמות")]))
        linker = types.SimpleNamespace(bulk_link=lambda *_a, **_k: [types.SimpleNamespace(resolved_refs=[rr])])
        with mock.patch.object(link_books, "target_has_text", return_value=True), \
                mock.patch.object(link_books, "_chapter_alias_works", lambda *_a: {}), \
                mock.patch.object(link_books, "_bavli_chapter_books", lambda: ()):
            records, _ = link_books.process_batch(
                linker, link_books.BookKey("MoreBooks", "חידושי אגדות"), [(4, content, "חידושי אגדות 5")],
                lambda _line: None, context_ref_factory=self.factory())
        self.assertEqual([(r.line_index, r.target_ref, content[r.start:r.end]) for r in records],
                         [(4, "Exodus", "בפרשת שמות")])


class BoldListTopicTest(unittest.TestCase):
    """Dor HaMelaktim's "N. <b>topic</b> (location) – sources" heads a source list with a topic."""

    PARTS = [("NAMED", 'או"ח'), ("NUMBERED", "סי' רכ\"ט"), ("NUMBERED", "סעי' א'")]
    SA_OC = Ref(Index("Shulchan Arukh, Orach Chayim", ["Halakhah"]), [229, 1], "Shulchan Arukh, Orach Chayim 229:1")

    def owner(self, content):
        anchor = 'או"ח סי\' רכ"ט סעי\' א\''
        return link_books.parenthesis_owner_ref(
            entity(*self.PARTS), self.SA_OC, content, *at(content, anchor), catalog())

    def test_bold_topic_heading_of_a_source_list_keeps_the_code(self):
        self.assertIsNone(self.owner('2. <b>הרואה קשת</b> (או"ח סי\' רכ"ט סעי\' א\') – <u>ערוך</u> (ערך קשת)'))
        self.assertIsNone(self.owner('<i>ג)</i> <b>אדם רשע</b> (או"ח סי\' רכ"ט סעי\' א\') — <u>מג"א</u>'))
        # The linker's input line (lines_snapshot) starts at the bold heading itself.
        self.assertIsNone(self.owner('<b>הרואה קשת</b> (או"ח סי\' רכ"ט סעי\' א\') – <u>ערוך</u> (ערך קשת)'))

    def test_bold_names_in_prose_or_with_a_predicate_still_own_the_address(self):
        for content in ['עז) <b>ובבאר הגולה</b> <small>(או"ח סי\' רכ"ט סעי\' א\')</small> תירץ דכיון',
                        'ונראה. 2. <b>הרואה קשת</b> (או"ח סי\' רכ"ט סעי\' א\') – <u>ערוך</u>',
                        '2. <b>הרואה קשת</b> (או"ח סי\' רכ"ט סעי\' א\') כתב שאסור',
                        '<b>ובמרחשת</b> <small>(או"ח סי\' רכ"ט סעי\' א\')</small> כ\' אף שהכותל']:
            with self.subTest(content=content):
                self.assertIs(self.owner(content), False)


if __name__ == "__main__":
    unittest.main()
