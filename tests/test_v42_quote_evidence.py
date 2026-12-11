"""Quotation evidence beside a citation (v42 reports B.1, B.2, B.6, B.9, B.16, B.18).

The words a writer quotes right after a citation (or the bold lemma that opens
the line) may choose between concrete candidates the address permits, or narrow
a whole daf/amud to the one segment holding them. Weak evidence changes nothing.
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.modules.setdefault("resource", types.SimpleNamespace(
    getrusage=lambda *_: types.SimpleNamespace(ru_maxrss=0), RUSAGE_SELF=0,
    getrlimit=lambda *_: (0, 0), setrlimit=lambda *_: None, RLIMIT_AS=0, RLIM_INFINITY=-1,
))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import link_books as lb  # noqa: E402

# Target texts (as Sefaria prints them, niqqud included where it matters).
SUKKAH_14B = [
    ("Sukkah 14b:10", "וְהָא תַּנְיָא: נְסָרִים שֶׁאֵין בָּהֶן אַרְבָּעָה – כְּשֵׁרִין."),
    ("Sukkah 14b:11", "אִתְּמַר: הֲפָכָן עַל צִידֵּיהֶן, רַב הוּנָא אָמַר: פְּסוּלָה, "
                      "וְרַב חִסְדָּא וְרַבָּה בַּר רַב הוּנָא אָמְרִי: כְּשֵׁרָה."),
    ("Sukkah 14b:12", "אִיקְּלַע רַב נַחְמָן לְסוּרָא, אָמְרִי לֵיהּ: הֲפָכָן עַל צִידֵּיהֶן, מַהוּ? "
                      "אֲמַר לְהוּ: פְּסוּלָה, נַעֲשׂוּ כְּשַׁפּוּדִין שֶׁל מַתֶּכֶת."),
]
ERUVIN_14B = [
    ("Eruvin 14b:1", "אָמַר רַבָּה: קוֹרָה הַבּוֹלֶטֶת מִן הַמָּבוֹי לְתוֹכוֹ."),
    ("Eruvin 14b:2", "תָּנוּ רַבָּנַן: לֶחִי הָעוֹמֵד מֵאֵלָיו, רַבִּי יוֹסֵי אוֹמֵר: כָּשֵׁר."),
]
ISSUREI_BIAH_6_6 = [
    ("Mishneh Torah, Forbidden Intercourse 6:6",
     "(ו) כָּל יְמֵי הָאִשָּׁה מִיּוֹם שֶׁיִּקָּבַע לָהּ וֶסֶת עַד שֶׁתָּמוּת אוֹ עַד שֶׁיֵּעָקֵר הַוֶּסֶת "
     "לְיוֹם אַחֵר תִּסְפֹּר לְעוֹלָם שִׁבְעָה מִתְּחִלַּת יוֹם הַוֶּסֶת"),
]
SHEGAGOT_6_6 = [
    ("Mishneh Torah, Offerings for Unintentional Transgressions 6:6",
     "(ו) הָעוֹשֶׂה מְלָאכָה בְּיוֹם הַכִּפּוּרִים שֶׁחָל לִהְיוֹת בְּשַׁבָּת חַיָּב שְׁתֵּי חַטָּאוֹת"),
]
BERAKHOT_38A = [
    ("Berakhot 38a:15", "אָמַר לֵיהּ רַבִּי זֵירָא: כׇּל הַמְבָרֵךְ עַל הַפַּת."),
    ("Berakhot 38a:16", "מִשְׁתַּבְּחִין לֵיהּ רַבָּנַן לְרַבִּי זֵירָא בְּרַב בִּנְיָמִין בַּר יֶפֶת."),
]


def target(segments):
    return lb._QuoteTarget([(normal, lb.hebrew_quote_words(text)) for normal, text in segments])


def after(content, citation):
    return lb.quote_after_citation(content, content.index(citation) + len(citation))


class QuoteTokensTest(unittest.TestCase):
    def setUp(self):
        verse = mock.patch.object(lb, "_tanakh_quote_occurrences", side_effect=lambda quote: ())
        verse.start()
        self.addCleanup(verse.stop)

    def test_abbreviations_and_connectors_are_gaps_not_evidence(self):
        tokens = lb.quote_evidence_tokens("ז\"ל כל ימי האשה וכו' גבי פת")
        self.assertIsNone(tokens[0])
        self.assertIsNone(tokens[-3])  # וכו'
        self.assertIsNone(tokens[-2])  # גבי
        self.assertEqual([t[1] for t in tokens if t is not None], [False, False, True, False])

    def test_plene_spelling_and_prefixes_share_a_key(self):
        self.assertTrue(lb._qe_forms("איתמר") & lb._qe_forms("אתמר"))
        self.assertTrue(lb._qe_forms("מתכות") & lb._qe_forms("מתכת"))
        self.assertTrue(lb._qe_forms("והאילן") & lb._qe_forms("אילן"))
        # Short words are compared as spelled: "שונא" is not the Aramaic "שנא".
        self.assertFalse(lb._qe_forms("שונא") & lb._qe_forms("שנא"))
        self.assertFalse(lb._qe_forms("לומר") & lb._qe_forms("למר"))
        # A two-letter remainder is never a prefix-stripped form.
        self.assertFalse(lb._qe_forms("בית") & lb._qe_forms("ית"))

    def test_the_quotation_ends_at_the_sentence_or_the_next_citation(self):
        content = "כדאמרינן בשבת דף קיח. כל המענג את השבת. ועוד שם"
        self.assertEqual(len([t for t in after(content, "דף קיח.") if t]), 4)
        content = "בשבת קיח (ובברכות ה.) כל המענג"
        self.assertEqual(after(content, "בשבת קיח"), [])
        content = "בשבת קיח כל המענג את השבת ובברכות ה."
        stop = content.index("ובברכות")
        self.assertEqual(len(lb.quote_after_citation(content, content.index(" כל"), stop)), 4)

    def test_the_lemma_is_the_opening_bold_heading_without_its_label(self):
        content = "<b>גמ' משתבח ליה כו'.</b> כעין זה ברכות לח ע\"א וש\"נ:"
        lemma = lb.citation_lemma(content, content.index("ברכות"))
        self.assertEqual(len(lemma), 2)
        self.assertEqual(lb.citation_lemma("אבל <b>לא</b> ברכות לח", 10), [])


class QuoteMatchTest(unittest.TestCase):
    QUOTE = ("ולכאורה דהא אמרינן בדף י\"ד ע\"ב איתמר הפכן על צידיהן ר\"ל לאותן הנסרים הרחבים ד' "
             "רב הונא אמר פסולה משום דנעשו כשפודין של מתכות א\"כ סכך פסול")

    def test_a_quotation_with_an_inserted_gloss_is_one_run(self):
        match = lb.quote_match(after(self.QUOTE, "ע\"ב"), target(SUKKAH_14B))
        self.assertTrue(match.proves)
        self.assertGreaterEqual(match.score, 4)
        self.assertEqual((match.first, match.last), ("Sukkah 14b:11", "Sukkah 14b:11"))

    def test_the_wrong_tractate_holds_no_run(self):
        self.assertLessEqual(lb.quote_match(after(self.QUOTE, "ע\"ב"), target(ERUVIN_14B)).score, 1)

    def test_a_run_must_begin_where_the_quotation_begins(self):
        # The same words late in an unrelated sentence prove nothing.
        content = "בדף י\"ד ע\"ב עיין שם היטב בדברי הפוסקים כי הפכן על צידיהן"
        self.assertFalse(lb.quote_match(after(content, "ע\"ב"), target(SUKKAH_14B)).proves)

    def test_formulas_pronouns_and_short_skeleton_collisions_never_prove(self):
        # "מצות עשה שנאמר" is a Mishneh Torah formula; "שנאמר" introduces, it is not quoted.
        target_mt = target([("Mishneh Torah, Daily Offerings 2:10",
                              "(י) הרמת הדשן מעל המזבח בכל יום מצות עשה שנאמר והרים את הדשן")])
        content = "רמב\"ם שם ב י). וידיעת דבר זה מצות עשה, שנאמר: ה' אלהינו ה' אחד"
        self.assertFalse(lb.quote_match(after(content, "ב י)."), target_mt).proves)
        # "אתה מאכיל את ישראל" is two content words, not three.
        target_pes = target([("Pesachim 53a:14", "שלחו לו: אלמלא תודוס אתה גזרנו עליך נדוי, "
                                                 "שאתה מאכיל את ישראל קדשים בחוץ")])
        content = "בגמרא שם [נ\"ג ע\"א] וקאמר עד מתי אתה מאכיל את ישראל טריפות"
        self.assertFalse(lb.quote_match(after(content, "ע\"א]"), target_pes).proves)
        # "שונא ... לומר דדוקא" is not the Aramaic "שנא למר דקא".
        target_san = target([("Sanhedrin 5a:12", "מאי שנא למר דקא קרי בן אחי ומאי שנא למר דקא קרי בן אחותי")])
        content = "בפ\"ק דסנהדרין וקשה הלא שונא כשר לעדות, ודוחק לומר דדוקא אליבא דר' יהודה"
        self.assertFalse(lb.quote_match(after(content, "דסנהדרין"), target_san).proves)

    def test_function_words_alone_never_prove(self):
        content = "בדף י\"ד ע\"ב אמר רב הונא אמר"
        self.assertFalse(lb.quote_match(after(content, "ע\"ב"), target(SUKKAH_14B)).proves)


def _fake_ref(normal, index_title, sections, *, segment=False, contains=()):
    ref = mock.Mock()
    ref.normal.return_value = normal
    ref.index = types.SimpleNamespace(title=index_title, categories=["Talmud", "Bavli", "Seder Moed"],
                                      dependence=None, base_text_titles=None)
    ref.sections = sections
    ref.toSections = sections
    ref.is_range.return_value = False
    ref.is_segment_level.return_value = segment
    ref.contains.side_effect = lambda other: other.normal() in contains
    ref.all_segment_refs.return_value = [object()]
    return ref


class QuoteChoiceTest(unittest.TestCase):
    """quote_chooses: a sibling only when it alone proves the words and the original holds none."""

    def setUp(self):
        texts = {"Eruvin 14b": ERUVIN_14B, "Sukkah 14b": SUKKAH_14B,
                 "Shegagot 6:6": SHEGAGOT_6_6, "Issurei Biah 6:6": ISSUREI_BIAH_6_6}
        patcher = mock.patch.object(lb, "_qe_target", side_effect=lambda ref: target(texts[ref.normal()]))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.refs = {name: _fake_ref(name, name.split()[0], [1]) for name in texts}

    def test_ibid_halakhot_is_chosen_by_the_quoted_halakhah(self):
        content = ("דהנה ברמב\"ם פ\"ו שם ה\"ו ז\"ל כל ימי האשה מיום שיקבע לה וסת עד שתמות "
                   "או עד שיעקר הוסת ליום אחר")
        tokens = after(content, "ה\"ו")
        chosen = lb.quote_chooses(tokens, self.refs["Shegagot 6:6"], [self.refs["Issurei Biah 6:6"]])
        self.assertIs(chosen[1], self.refs["Issurei Biah 6:6"])

    def test_the_original_keeps_its_target_when_it_holds_the_words(self):
        content = "שם ה\"ו העושה מלאכה ביום הכפורים שחל להיות בשבת"
        tokens = after(content, "ה\"ו")
        self.assertIsNone(lb.quote_chooses(tokens, self.refs["Shegagot 6:6"], [self.refs["Issurei Biah 6:6"]]))

    def test_a_quotation_without_three_content_words_never_rebases(self):
        tokens = after("בדף י\"ד ע\"ב הפכן", "ע\"ב")
        self.assertIsNone(lb.quote_chooses(tokens, self.refs["Eruvin 14b"], [self.refs["Sukkah 14b"]]))

    def test_two_proving_alternatives_are_ambiguous(self):
        tokens = after(QuoteMatchTest.QUOTE, "ע\"ב")
        twin = _fake_ref("Sukkah 14b", "Sukkah", [1])
        self.assertIsNone(lb.quote_chooses(tokens, self.refs["Eruvin 14b"], [self.refs["Sukkah 14b"], twin]))

    def test_perturbation_unrelated_sentences_change_nothing(self):
        base = after(QuoteMatchTest.QUOTE, "ע\"ב")
        before = after("ועוד כתב הרב בתשובה אחרת דבר נאה מאד. " + QuoteMatchTest.QUOTE, "ע\"ב")
        self.assertEqual(before, base)
        chosen = lb.quote_chooses(before, self.refs["Eruvin 14b"], [self.refs["Sukkah 14b"]])
        self.assertIs(chosen[1], self.refs["Sukkah 14b"])
        # A following, unrelated sentence is cut off at its period.
        tail = after(QuoteMatchTest.QUOTE + ". והנה בשבת מצינו דבר אחר", "ע\"ב")
        self.assertEqual(tail[:len(base) - 2], base[:len(base) - 2])
        # Without the quotation, nothing is chosen.
        bare = after("דהא אמרינן בדף י\"ד ע\"ב וצ\"ע בזה מאד לדינא", "ע\"ב")
        self.assertIsNone(lb.quote_chooses(bare, self.refs["Eruvin 14b"], [self.refs["Sukkah 14b"]]))


class QuoteInheritsWorkTest(unittest.TestCase):
    @staticmethod
    def rr(*parts):
        return types.SimpleNamespace(raw_entity=types.SimpleNamespace(raw_ref_parts=[
            types.SimpleNamespace(type=types.SimpleNamespace(name=kind), text=text) for kind, text in parts]))

    def test_untitled_addresses(self):
        self.assertTrue(lb.quote_untitled_address(self.rr(("NUMBERED", "בדף י\"ד ע\"ב"))))
        self.assertTrue(lb.quote_untitled_address(self.rr(
            ("NAMED", "ברמב\"ם"), ("NUMBERED", "פ\"ו"), ("IBID", "שם"), ("NUMBERED", "ה\"ו"))))
        self.assertFalse(lb.quote_untitled_address(self.rr(("NAMED", "בעירובין"), ("NUMBERED", "דף ט'"))))
        self.assertFalse(lb.quote_untitled_address(self.rr(("IBID", "שם"))))

    def test_a_named_work_is_not_inherited(self):
        ref = _fake_ref("Eruvin 9", "Eruvin", [17])
        rr = self.rr(("NAMED", "בעירובין"), ("IBID", "שם"), ("NUMBERED", "דף ט'"))
        with mock.patch.object(lb, "_index_he_aliases", return_value=frozenset({"עירובין"})), \
                mock.patch.object(lb, "_prefix_stripped_names", side_effect=lambda name: [name[1:]]), \
                mock.patch.object(lb, "named_chapters", return_value=()):
            self.assertFalse(lb.quote_inherits_work(rr, ref))
        rr = self.rr(("IBID", "שם"), ("NUMBERED", "דף ט'"))
        with mock.patch.object(lb, "_index_he_aliases", return_value=frozenset({"עירובין"})), \
                mock.patch.object(lb, "_prefix_stripped_names", side_effect=lambda name: [name[1:]]):
            self.assertTrue(lb.quote_inherits_work(rr, ref))

    def test_only_tractates_and_mishneh_torah_have_siblings(self):
        self.assertTrue(lb._quote_family(types.SimpleNamespace(
            title="Mishneh Torah, Forbidden Intercourse", categories=["Halakhah", "Mishneh Torah", "x"])))
        self.assertFalse(lb._quote_family(types.SimpleNamespace(
            title="Shulchan Arukh, Yoreh De'ah", categories=["Halakhah", "Shulchan Arukh"])))


class LemmaNarrowingTest(unittest.TestCase):
    def setUp(self):
        verse = mock.patch.object(lb, "_tanakh_quote_occurrences", side_effect=lambda quote: ())
        verse.start()
        self.addCleanup(verse.stop)
        patcher = mock.patch.object(lb, "_qe_target", side_effect=lambda ref: target(BERAKHOT_38A))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.amud = _fake_ref("Berakhot 38a", "Berakhot", [75], contains={"Berakhot 38a:16"})
        self.factory = lambda normal: types.SimpleNamespace(normal=lambda: normal)

    def test_gilyon_hashas_lemma_points_at_its_segment(self):
        content = "<b>גמ' משתבח ליה כו'.</b> כעין זה ברכות לח ע\"א וש\"נ:"
        lemma = lb.citation_lemma(content, content.index("ברכות"))
        self.assertEqual(lb.quote_lemma_narrowed_ref(lemma, self.amud, self.factory).normal(), "Berakhot 38a:16")

    def test_a_lemma_of_function_words_or_one_word_narrows_nothing(self):
        for heading in ("<b>אמר ליה.</b>", "<b>משתבח.</b>"):
            content = heading + " עיין ברכות לח ע\"א"
            lemma = lb.citation_lemma(content, content.index("ברכות"))
            self.assertIsNone(lb.quote_lemma_narrowed_ref(lemma, self.amud, self.factory))

    def test_a_lemma_found_twice_narrows_nothing(self):
        twice = BERAKHOT_38A + [("Berakhot 38a:17", "וְהָא מִשְׁתַּבְּחִין לֵיהּ רַבָּנַן.")]
        with mock.patch.object(lb, "_qe_target", side_effect=lambda ref: target(twice)):
            content = "<b>משתבח ליה.</b> ברכות לח ע\"א"
            lemma = lb.citation_lemma(content, content.index("ברכות"))
            self.assertIsNone(lb.quote_lemma_narrowed_ref(lemma, self.amud, self.factory))


class SegmentNarrowingTest(unittest.TestCase):
    def test_a_unique_quotation_narrows_and_a_repeated_one_does_not(self):
        factory = lambda normal: types.SimpleNamespace(normal=lambda: normal, all_segment_refs=lambda: [1])
        amud = _fake_ref("Sukkah 14b", "Sukkah", [28], contains={"Sukkah 14b:11", "Sukkah 14b:11-14b:12"})
        content = "בדף י\"ד ע\"ב איתמר הפכן על צידיהן רב הונא אמר פסולה ורב חסדא אמרי כשרה"
        match = lb.quote_match(after(content, "ע\"ב"), target(SUKKAH_14B[:2]))
        self.assertEqual(lb.quote_narrowed_ref(match, amud, factory).normal(), "Sukkah 14b:11")
        # The same words quoted in 14b:12 too ("הפכן על צידיהן ... פסולה"), wherever
        # in the quotation they start: no single segment holds it.
        match = lb.quote_match(after(QuoteMatchTest.QUOTE, "ע\"ב"), target(SUKKAH_14B))
        self.assertIsNone(lb.quote_narrowed_ref(match, amud, factory))
        content = "בדף י\"ד ע\"ב הפכן על צידיהן פסולה"
        match = lb.quote_match(after(content, "ע\"ב"), target(SUKKAH_14B))
        self.assertIsNone(lb.quote_narrowed_ref(match, amud, factory))

    def test_a_quoted_number_meets_its_spelled_out_form_and_its_neighbour_abstains(self):
        # Chagigah 12b: R. Yose's "על העמודים" (12b:2) and the Sages' "על שנים עשר
        # עמודים" (12b:3). The writer's "הארץ עומדת על י"ב עמודים" is not proven in 12b:2.
        chagigah = target([("Chagigah 12b:2", "רבי יוסי אומר הארץ על מה עומדת על העמודים שנאמר המרגיז ארץ"),
                           ("Chagigah 12b:3", "וחכמים אומרים על שנים עשר עמודים עומדת שנאמר יצב גבולות")])
        self.assertTrue(lb._qe_target_forms("שני") & {"#2"})
        self.assertFalse(lb._qe_forms("אחת") & {"#1"})  # the quotation keeps its spelling
        self.assertEqual(lb._qe_merge_numerals("על שנים עשר עמודים".split()), ["על", "#12", "עמודים"])
        content = "וחכמים אומרים על י\"ב עמודים (חגיגה יב:). ביאור זה כי הארץ עומדת על י\"ב עמודים"
        match = lb.quote_match(after(content, "יב:"), chagigah)
        factory = lambda normal: types.SimpleNamespace(normal=lambda: normal, all_segment_refs=lambda: [1])
        amud = _fake_ref("Chagigah 12b", "Chagigah", [24], contains={"Chagigah 12b:2", "Chagigah 12b:3"})
        self.assertIsNone(lb.quote_narrowed_ref(match, amud, factory))
        content = "(חגיגה יב:) וחכמים אומרים על י\"ב עמודים עומדת"
        match = lb.quote_match(after(content, "יב:"), chagigah)
        self.assertEqual(lb.quote_narrowed_ref(match, amud, factory).normal(), "Chagigah 12b:3")

    def test_the_aramaic_future_with_nun_meets_the_one_with_lamed(self):
        # "ליחוש" in the writer's quotation, "ניחוש" in the Vilna text (Bava Metzia 19a:11).
        self.assertTrue(lb._qe_forms("ליחוש") & lb._qe_target_forms("ניחוש"))
        self.assertTrue(lb._qe_forms("לימא") & lb._qe_target_forms("נימא"))

    def test_a_quotation_continuing_into_the_next_segment_spans_both(self):
        gittin = target([("Gittin 64a:4", "מתיב רבי אבא הודאת בעל דין כמאה עדים דמי ושליש נאמן משניהם"),
                         ("Gittin 64a:5", "שאני ממון דאיתיהיב למחילה")])
        content = "בגיטין דף ס\"ד מתיב ר' אבא הודאת בע\"ד כמאה עדים דמי וכו' שאני ממון דאיתיהיב למחילה"
        match = lb.quote_match(after(content, "ס\"ד"), gittin)
        self.assertEqual((match.first, match.last), ("Gittin 64a:4", "Gittin 64a:5"))


class NeighbourAmudTest(unittest.TestCase):
    """A narrowing gives way when the amud before or after holds the quotation too."""

    PAGES = {
        "Avodah Zarah 26b": [("Avodah Zarah 26b:11", "אמר רב יהודה אמר רב"),
                             ("Avodah Zarah 26b:12", "רבי יהודה אומר מנין למילה בגוי שהיא פסולה שנאמר ואתה את בריתי תשמר")],
        "Avodah Zarah 27a": [("Avodah Zarah 27a:8", "איתמר מנין למילה בכותי שהיא פסולה דרו בר פפא משמיה דרב אמר "
                                                    "ואתה את בריתי תשמור ורבי יוחנן אמר המול ימול"),
                             ("Avodah Zarah 27a:9", "מאי בינייהו ערבי מהול איכא בינייהו")],
        "Avodah Zarah 26a": [("Avodah Zarah 26a:1", "אין מילדין")],
    }

    def ref(self, normal, prev=None, nxt=None):
        ref = mock.Mock()
        ref.normal.return_value = normal
        ref.is_range.return_value = False
        ref.prev_section_ref.return_value = prev
        ref.next_section_ref.return_value = nxt
        return ref

    def test_quote_on_the_next_amud_cancels_the_narrowing(self):
        previous, following = self.ref("Avodah Zarah 26a"), self.ref("Avodah Zarah 27a")
        amud = self.ref("Avodah Zarah 26b", previous, following)
        with mock.patch.object(lb, "quote_target_segments",
                               side_effect=lambda ref: [(n, lb.hebrew_quote_words(t)) for n, t in self.PAGES[ref.normal()]]), \
                mock.patch.object(lb, "_qe_target", side_effect=lambda ref: target(self.PAGES[ref.normal()])):
            content = 'בע"ז (דף כ"ו) אתמר מנין למילה בכותי שהיא פסולה דרו בר פפא משמיה דרב'
            tokens = after(content, 'כ"ו)')
            match = lb.quote_evidence(tokens, amud)
            self.assertEqual(match.first, "Avodah Zarah 26b:12")
            self.assertTrue(lb._qe_neighbours_compete(tokens, match, amud))
            amud_alone = self.ref("Avodah Zarah 26b", previous, None)
            content = 'בע"ז (דף כ"ו) רבי יהודה אומר מנין למילה בגוי שהיא פסולה'
            tokens = after(content, 'כ"ו)')
            self.assertFalse(lb._qe_neighbours_compete(tokens, lb.quote_evidence(tokens, amud_alone), amud_alone))


class ChapterContradictedDafTest(unittest.TestCase):
    """B.2: "בפ"ק דשבת (קיח.)" — the daf stands only when the quotation proves it."""

    def setUp(self):
        self.daf = _fake_ref("Shabbat 118a", "Shabbat", [235])
        self.chapter = _fake_ref("Shabbat 2a:1-20b:9", "Shabbat", [3])
        texts = {"Shabbat 118a": [("Shabbat 118a:8", "אָמַר רַבִּי יוֹחָנָן מִשּׁוּם רַבִּי יוֹסֵי: "
                                   "כׇּל הַמְעַנֵּג אֶת הַשַּׁבָּת נוֹתְנִין לוֹ נַחֲלָה בְּלִי מְצָרִים")],
                 "Shabbat 2a:1-20b:9": [("Shabbat 2a:1", "יְצִיאוֹת הַשַּׁבָּת שְׁתַּיִם")]}
        patcher = mock.patch.object(lb, "_qe_target", side_effect=lambda ref: target(texts[ref.normal()]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def rr(self, content):
        return types.SimpleNamespace(raw_entity=types.SimpleNamespace(span=_Span(7, content.index(")"))))

    def test_quoted_words_prove_the_daf(self):
        content = "גרסינן בפ\"ק דשבת (קיח.) א\"ר יוחנן משום ריב\"ל כל המענג את השבת וכו'"
        self.assertIs(lb.quote_proven_chapter_daf((self.daf, (self.chapter,)), self.rr(content), content), self.daf)

    def test_without_the_quotation_the_contradiction_stays_dropped(self):
        content = "גרסינן בפ\"ק דשבת (קיח.) וצריך עיון גדול בזה"
        self.assertIsNone(lb.quote_proven_chapter_daf((self.daf, (self.chapter,)), self.rr(content), content))
        self.assertIsNone(lb.quote_proven_chapter_daf(None, self.rr(content), content))


class _Span:
    def __init__(self, start, end):
        self.range = (start, end)


class MishnahChapterAsBavliTest(unittest.TestCase):
    """B.18 policy: "בפ"ק דפסחים" names the Bavli chapter, not Sefaria's Mishnah chapter."""

    def setUp(self):
        chapter = types.SimpleNamespace(normal=lambda: "Pesachim 2a:1-21a:7")
        names = frozenset({'פ"ק', 'פרק ראשון', "אור לארבעה עשר"})
        for target_name, value in (("_bavli_chapter_books", lambda: (("Pesachim", ("פסחים",), ()),)),
                                   ("_book_chapters", lambda title: ((chapter, names),)),
                                   ("target_has_text", lambda ref: True)):
            patcher = mock.patch.object(lb, target_name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ref = types.SimpleNamespace(index=types.SimpleNamespace(title="Mishnah Pesachim",
                                                                     categories=["Mishnah", "Seder Moed"]),
                                         sections=[1], toSections=[1])
        self.factory = lambda normal: types.SimpleNamespace(normal=lambda: normal)

    def run_rule(self, content, citation, *, source=None, book="מהרי\"ל"):
        start = content.index(citation)
        return lb.mishnah_chapter_as_bavli(self.ref, content, start, start + len(citation), source, book,
                                           self.factory)

    def test_the_talmudic_idiom_moves_to_the_bavli_chapter(self):
        content = "דבהדיא משמע בפ\"ק דפסחים דאופין בכל יום"
        self.assertEqual(self.run_rule(content, "בפ\"ק דפסחים").normal(), "Pesachim 2a:1-21a:7")

    def test_explicit_mishnah_marks_keep_the_mishnah(self):
        self.assertIsNone(self.run_rule("בפ\"ק דפסחים (מ\"ג) תנן", "בפ\"ק דפסחים"))
        self.assertIsNone(self.run_rule("בפ\"ק דפסחים מתני' אור", "בפ\"ק דפסחים"))
        self.assertIsNone(self.run_rule("בפ\"ק דפסחים דאופין", "בפ\"ק דפסחים", book="מלאכת שלמה על משנה פסחים"))
        self.assertIsNone(self.run_rule("בפ\"ק דפסחים דאופין", "בפ\"ק דפסחים", book="מראה הפנים על תלמוד ירושלמי פסחים"))
        mishnah_source = types.SimpleNamespace(index=types.SimpleNamespace(categories=["Mishnah", "Commentary"],
                                                                           base_text_titles=[]))
        self.assertIsNone(self.run_rule("בפ\"ק דפסחים דאופין", "בפ\"ק דפסחים", source=mishnah_source))

    def test_a_parenthesized_chapter_after_a_named_work_is_that_works(self):
        self.ref.index.title = "Mishnah Pesachim"
        self.assertIsNone(self.run_rule("וציין שגם השיירי קרבן (פ\"ק דפסחים) נקט", "פ\"ק דפסחים"))
        self.assertEqual(self.run_rule("כדאיתא (פ\"ק דפסחים) אור", "פ\"ק דפסחים").normal(), "Pesachim 2a:1-21a:7")
        self.assertIsNone(self.run_rule("כדתנן (פ\"ק דפסחים) אור", "פ\"ק דפסחים"))

    def test_a_chapter_in_a_yerushalmi_clause_is_the_yerushalmis(self):
        # Final QA 3 #179, #261: "בירושלמי פ"ב דפיאה ופ"א דחגיגה", "בירושלמי (פ"ק דפאה ופ"ק דחגיגה)".
        self.assertIsNone(self.run_rule("וכן איתא בירושלמי פ\"ב דפיאה ופ\"ק דפסחים אר\"ז", "ופ\"ק דפסחים"))
        self.assertIsNone(self.run_rule("בירוש' פ\"ק דפסחים דאופין", "פ\"ק דפסחים"))
        start = len("ופ\"ק דפאה ")
        content = "ופ\"ק דפאה ופ\"ק דפסחים דאופין"
        self.assertIsNone(lb.mishnah_chapter_as_bavli(self.ref, content, start, len(content) - len(" דאופין"),
                                                      None, "מהרי\"ל", self.factory, after_yerushalmi=True))
        # A sentence before ends the Yerushalmi's clause.
        self.assertEqual(self.run_rule("כמבואר בירושלמי שם. ומשמע בפ\"ק דפסחים דאופין", "בפ\"ק דפסחים").normal(),
                         "Pesachim 2a:1-21a:7")

    def test_a_tractate_first_or_numbered_mishnah_is_not_this_idiom(self):
        self.assertIsNone(self.run_rule("בפסחים פ\"ק", "בפסחים פ\"ק"))
        self.ref.sections = self.ref.toSections = [1]
        self.ref.toSections = [2]
        self.assertIsNone(self.run_rule("בפ\"ק דפסחים", "בפ\"ק דפסחים"))


class UnsectionedCodeNoteTest(unittest.TestCase):
    """B.9: "הש"ך רס"י שע"א אשת כהן שמעוברת ..." — the quotation picks Yoreh De'ah."""

    TEXTS = {
        "Siftei Kohen on Shulchan Arukh, Yoreh De'ah 371": [
            ("Siftei Kohen on Shulchan Arukh, Yoreh De'ah 371:1:1",
             "ואשת כהן שמעוברת מותרת ליכנס באהל המת דספק הוא שמא נקבה היא")],
        "Siftei Kohen on Shulchan Arukh, Choshen Mishpat 371": [
            ("Siftei Kohen on Shulchan Arukh, Choshen Mishpat 371:1:1", "השוכר את הפועל ונמצא שהטעה")],
    }

    def setUp(self):
        def factory(normal):
            if normal not in self.TEXTS and not normal.endswith(":1:1"):
                raise ValueError(normal)
            return types.SimpleNamespace(normal=lambda: normal, sections=[371],
                                         all_segment_refs=lambda: [1],
                                         is_segment_level=lambda: False,
                                         contains=lambda other: True)
        self.factory = factory
        for target_name, value in (("_qe_target", lambda ref: target(self.TEXTS[ref.normal()])),
                                   ("target_has_text", lambda ref: True)):
            patcher = mock.patch.object(lb, target_name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_quotation_chooses_the_section(self):
        content = "וזו הטעם של הרוקח הביאו הש\"ך רס\"י שע\"א אשת כהן שמעוברת מותרת לכנוס באה\"מ"
        found = lb.quote_code_commentary_ref(content, content.index("הש\"ך"), self.factory)
        self.assertEqual(found[0].normal(), "Siftei Kohen on Shulchan Arukh, Yoreh De'ah 371:1:1")
        self.assertEqual(content[found[1] - 4:found[1]], "שע\"א")

    def test_no_quotation_no_section(self):
        content = "הביאו הש\"ך רס\"י שע\"א ע\"ש"
        self.assertIsNone(lb.quote_code_commentary_ref(content, content.index("הש\"ך"), self.factory))

    def test_a_printed_section_is_left_to_the_existing_rule(self):
        content = "הש\"ך יו\"ד סי' שע\"א ס\"ק א אשת כהן שמעוברת מותרת"
        self.assertIsNone(lb.quote_code_commentary_ref(content, content.index("הש\"ך"), self.factory))


if __name__ == "__main__":
    unittest.main()
