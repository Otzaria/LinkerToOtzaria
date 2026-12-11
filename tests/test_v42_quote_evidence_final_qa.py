"""Final QA (seed 20261211) narrowing regressions: parallel passages, quotation before
the citation, verse lemmas, and a quotation opening one segment early."""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import link_books as lb  # noqa: E402

BM_19A = [
    ("Bava Metzia 19a:2", "גופא: מצא גט אשה בשוק, בזמן שהבעל מודה – יחזיר לאשה. אין הבעל מודה – לא יחזיר לא לזה ולא לזה."),
    ("Bava Metzia 19a:3", "בזמן שהבעל מודה מיהא יחזיר לאשה. וליחוש שמא כתב ליתן בניסן ולא נתן לה עד תשרי, ואזל בעל "
                          "זבין פירי מניסן ועד תשרי, ומפקא לגיטא דכתיב בניסן, ואתיא למטרף לקוחות שלא כדין."),
    ("Bava Metzia 19a:10", "שחרורי עבדים וכו׳. תנו רבנן: מצא שטר שחרור בשוק, בזמן שהרב מודה – יחזיר לעבד, אין הרב "
                           "מודה – לא יחזיר לא לזה ולא לזה."),
    ("Bava Metzia 19a:11", "בזמן שהרב מודה מיהא יחזיר לעבד, ואמאי? ניחוש שמא כתב ליתן לו בניסן ולא נתן לו עד תשרי, "
                           "ואזל עבדא וקנה נכסין מניסן ועד תשרי, ואזיל הרב וזבנינהו ומפיק ליה לשחרור דכתב בניסן, וקא "
                           "טריף לקוחות שלא כדין."),
]
CHULLIN_67B = [
    ("Chullin 67b:6", "בעי רב יוסף: פרשה ומתה, מהו? מקצתה, מהו? לאויר העולם, מהו? תיקו."),
    ("Chullin 67b:7", "בעי רב אשי: לגג תמרה מהו? לגג גרעינתה מהו? מתמרה לתמרה מהו? תיקו."),
    ("Chullin 67b:8", "אמר רב: לא שנו."),
    ("Chullin 67b:11", "והלכתא: קוקיאני אסירי, מאי טעמא? מינם ניים ועיילי ליה באוסייה תולעים. דרני דבשרא – אסירי, "
                       "דכוורי – שריין."),
]
YOMA_39A = [
    ("Yoma 39a:2", "תנא דבי רבי ישמעאל: עבירה מטמטמת לבו של אדם, שנאמר: ״ולא תטמאו בהם ונטמתם בם״, אל תקרי "
                   "״ונטמאתם״, אלא: ״ונטמטם״."),
    ("Yoma 39a:3", "תנו רבנן: ״(אל) תטמאו בהם ונטמתם בם״, אדם מטמא עצמו מעט — מטמאין אותו הרבה. מלמטה — מטמאין "
                   "אותו מלמעלה. בעולם הזה — מטמאין אותו לעולם הבא."),
]
SHABBAT_119B = [
    ("Shabbat 119b:6", "אמר אביי: לא חרבה ירושלים אלא בשביל שחללו בה את השבת, שנאמר: ״ומשבתותי העלימו עיניהם ואחל "
                       "בתוכם״."),
    ("Shabbat 119b:7", "אמר רבי אבהו: לא חרבה ירושלים אלא בשביל שביטלו קריאת שמע שחרית וערבית, שנאמר: ״הוי משכימי "
                       "בבקר שכר ירדפו וגו׳״, וכתיב: ״והיה כנור ונבל תוף וחליל ויין משתיהם ואת פועל ה׳ לא יביטו״."),
    ("Shabbat 119b:8", "אמר רב המנונא: לא חרבה ירושלים אלא בשביל שביטלו בה תינוקות של בית רבן, שנאמר: ״שפוך על "
                       "עולל בחוץ וגו׳״."),
]
ARAKHIN_29B = [
    ("Arakhin 29b:1", "מתני׳ המוכר את שדהו בשעת היובל — אינו מותר לגאול פחות משתי שנים, שנאמר: ״במספר שני תבואת "
                      "ימכר לך״."),
    ("Arakhin 29b:2", "היתה שנת שדפון וירקון, או שנת שביעית — אינו עולה מן המנין. נרה או הובירה — עולה לו מן המנין. "
                      "רבי אליעזר אומר: מכרה לו לפני ראש השנה והיא מליאה פירות — הרי זה אוכל ממנה שלש תבואות בשתי "
                      "שנים."),
    ("Arakhin 29b:3", "גמ׳ המוכר שדהו בשעת היובל וכו׳. ״אינו גואל״ לא קתני, אלא ״אינו מותר לגאול״, אלמא קסבר: "
                      "איסורא נמי איכא, דאפילו קרקושי זוזי נמי אסור."),
    ("Arakhin 29b:4", "ולא מיבעיא מוכר, דקאי בעשה, דכתיב: ״במספר שני תבואת ימכר לך״, אלא אפילו לוקח נמי קאי בעשה, "
                      "דבעינן ״שנים תקנה״, וליכא."),
    ("Arakhin 29b:5", "איתמר: המוכר שדהו בשנת היובל עצמה, רב אמר: מכורה ויוצאה, ושמואל אמר: אינה מכורה כל עיקר."),
]
MENACHOT_99A = [
    ("Menachot 99a:1", "בשלמא למאן דאמר צפון ודרום, שפיר."),
    ("Menachot 99a:2", "אלא למאן דאמר מזרח ומערב, מכדי שלחן כמה משוך מן הכותל? שתי אמות ומחצה, ואמה דידיה, ושתי "
                       "אמות ומחצה דביני ביני."),
    ("Menachot 99a:3", "ואמה, ושתי אמות ומחצה דביני ביני, ואמה דידיה – אישתכח דקאכיל שולחן פלגא דאמתא בדרום."),
    ("Menachot 99a:4", "מי סברת שלחן דמשה בהדייהו הוה יתיב? לא, דמידלי ליה, ומנח ליה, ומיתתי להו לדידהו פורתא."),
    ("Menachot 99a:5", "תנו רבנן: עשרה שלחנות עשה שלמה, ולא היו מסדרין אלא על של משה."),
]
BAVA_BATRA_21B = [
    ("Bava Batra 21b:3", "ואמר רבא: מקרי ינוקא, שתלא, טבחא, ואומנא, וסופר מתא – כולן כמותרין ועומדין נינהו. כללא "
                         "דמילתא: כל פסידא דלא הדר – מותרה ועומד הוא."),
    ("Bava Batra 21b:4", "אמר רב הונא: האי בר מבואה דאוקי ריחיא, ואתא בר מבואה חבריה וקמוקי גביה – דינא הוא "
                         "דמעכב עילויה. דאמר ליה: קא פסקת ליה לחיותי."),
    ("Bava Batra 21b:5", "לימא מסייע ליה: מרחיקים מצודת הדג מן הדג – כמלא ריצת הדג. וכמה? אמר רבה בר רב הונא: "
                         "עד פרסה. שאני דגים, דיהבי סייארא."),
    ("Bava Batra 21b:10", "אמר רב הונא בריה דרב יהושע: פשיטא לי – בר מתא אבר מתא אחריתי, מצי מעכב. ואי שייך "
                          "בכרגא דהכא, לא מצי מעכב. בר מבואה אבר מבואה דנפשיה – לא מצי מעכב."),
    ("Bava Batra 21b:11", "בעי רב הונא בריה דרב יהושע: בר מבואה אבר מבואה אחרינא, מאי? תיקו. אמר רב יוסף: ומודי "
                          "רב הונא במקרי דרדקי – דלא מצי מעכב."),
]
TEMURAH_11B = [
    ("Temurah 11b:12", "בעי רבא: הקדיש אבר לדמיו, מהו דתיחות ליה קדושת הגוף? מי אמר: כיון דנחתא ליה קדושת דמים — "
                       "נחתא ליה נמי קדושת הגוף, ומדאקדשיה לחד אבר — אקדשיה לכולה, או דלמא חד מגו אמר, תרי מגו "
                       "לא אמר?"),
    ("Temurah 11b:13", "תפשוט ליה מדידיה, דהאמר רבא: הקדיש זכר לדמיו — קדוש קדושת הגוף!"),
    ("Temurah 11b:14", "התם — דאקדשיה לכוליה, הכא — דאקדשיה חד אבר, מאי? תיקו."),
    ("Temurah 11b:15", "בעי מיניה [אביי] מרבא: הקדיש חד אבר, מהו בגיזה? תפשוט לך מהא דתניא: ״לא תגוז בכור "
                       "צאנך״, אבל אתה גוזז בשלך ושל אחרים."),
    ("Temurah 11b:16", "התם, לא נחתא ליה קדושה כלל; הכא, נחתא ליה קדושה. לישנא אחרינא: התם, אין בידו להקדישו; "
                       "הכא, בידו להקדישו."),
]
MENACHOT_67A = [
    ("Menachot 67a:7", "או דלמא רבי יוסי ורבי שמעון קתני לה, דקא פטרי, אבל רבי מאיר ורבי יהודה גמרי ״ראשית״ "
                       "״ראשית״ מהתם."),
    ("Menachot 67a:8", "אמר רבא: יהא רעוא דאחזיה בחילמא. הדר אמר רבא: מאן דאמר מירוח הגוי פוטר – גלגול הגוי "
                       "פוטר, מאן דאמר מירוח הגוי אינו פוטר – גלגול הגוי אינו פוטר."),
    ("Menachot 67a:9", "איתיביה רב פפא לרבא: גוי שהפריש פטר חמור וחלה, מודיעים אותו שהוא פטור, וחלתו נאכלת "
                       "לזרים, ופטר חמור גוזז ועובד בו."),
    ("Menachot 67a:10", "הא תרומתו אסורה, והא האי תנא דאמר: מירוח הגוי אינו פוטר, וגלגול גוי פוטר."),
    ("Menachot 67a:12", "והא האי תנא דאמר: מירוח הגוי אינו פוטר, גלגול הגוי פוטר!"),
]
NAZIR_3B = [
    ("Nazir 3b:11", "מאי טעמא דרבי שמעון אמר קרא מכל אשר יעשה מגפן היין מחרצנים ועד זג ורבנן מאי טעמא אמר קרא "
                    "מיין ושכר יזיר"),
    ("Nazir 3b:12", "ורבי שמעון נמי הכתיב מיין ושכר יזיר ההוא מיבעי ליה לאסור יין מצוה כיין הרשות"),
    ("Nazir 3b:13", "מאי היא קדושתא ואבדלתא"),
]
YEVAMOT_30B = [
    ("Yevamot 30b:9", "גמ' ואילו בגרושין ספק קרוב לו ספק קרוב לה לא קתני"),
    ("Yevamot 30b:10", "מאי טעמא אמר רבה אשה זו בחזקת היתר לשוק עומדת ומספק אתה בא לאוסרה אל תאסרנה מספק"),
    ("Yevamot 30b:11", "אמר ליה אביי אי הכי בקדושין נמי נימא אשה זו בחזקת היתר ליבם עומדת ומספק אתה בא לאוסרה "
                       "אל תאסרנה מספק"),
]
MEGILLAH_10B = [
    ("Megillah 10b:28", "רבי אבא בר כהנא פתח לה פיתחא להאי פרשתא מהכא: ״לאדם שטוב לפניו נתן חכמה ודעת ושמחה״ — "
                        "זה מרדכי הצדיק, ״ולחוטא נתן ענין לאסוף ולכנוס״ — זה המן."),
    ("Megillah 10b:29", "רבה בר עופרן פתח לה פיתחא להאי פרשתא מהכא: ״ושמתי כסאי בעילם והאבדתי משם מלך ושרים״."),
    ("Megillah 10b:30", "רב דימי בר יצחק פתח לה פיתחא להאי פרשתא מהכא,"),
]
SUKKAH_39 = [
    ("Sukkah 39a:4", "מתני׳ הלוקח לולב מחבירו בשביעית — נותן לו אתרוג במתנה, לפי שאין רשאי ללוקחו בשביעית."),
    ("Sukkah 39a:5", "גמ׳ לא רצה ליתן לו במתנה, מהו? אמר רב הונא: מבליע ליה דמי אתרוג בלולב. וליתיב ליה בהדיא?"),
    ("Sukkah 39a:6", "לפי שאין מוסרין דמי פירות שביעית לעם הארץ. דתניא: אין מוסרין דמי פירות שביעית לעם הארץ "
                     "יותר ממזון שלש סעודות."),
    ("Sukkah 39b:1", "ובא ואוכלן בקדושת שביעית."),
    ("Sukkah 39b:2", "במה דברים אמורים — בלוקח מן המופקר. אבל בלוקח מן המשומר, אפילו בכחצי איסר — אסור."),
    ("Sukkah 39b:3", "מתיב רב ששת: ומן המופקר שלש סעודות ותו לא? ורמינהי: הפיגם והירבוזין והשיטים — פטורין מן "
                     "המעשר, וניקחין מכל אדם בשביעית, לפי שאין כיוצא בהן נשמר."),
]
PESACHIM_79A = [
    ("Pesachim 79a:14", "גמ׳ תנו רבנן: הרי שהיו ישראל טמאין וכהנים וכלי שרת טהורין יעשו בטומאה."),
    ("Pesachim 79a:15", "אמר רב חסדא: לא שנו אלא שנטמא הסכין בטמא מת, דרחמנא אמר: ״בחלל חרב״, חרב הרי הוא כחלל,"),
    ("Pesachim 79a:16", "וקא מטמא לגברא, דמעיקרא כי מיתעביד — בטומאת הגוף דכרת קא מיתעביד."),
    ("Pesachim 79a:17", "אבל נטמא הסכין בטומאת שרץ, דבשר הוא דמטמיא ליה, לגברא לא מטמיא ליה."),
]

ERUVIN_37B = [
    ('Eruvin 37b:3', 'וַחֲכָמִים אוֹמְרִים: צָרִיךְ לְעַשֵּׂר. אֵיפוֹךְ.'),
    ('Eruvin 37b:4', 'תָּא שְׁמַע, הָאוֹמֵר: ״מַעֲשֵׂר שֶׁיֵּשׁ לִי בְּבֵיתִי מְחוּלָּל עַל סֶלַע שֶׁתַּעֲלֶה בְּיָדִי מִן הַכִּיס״. רַבִּי יוֹסֵי אוֹמֵר: מְחוּלָּל!'),
    ('Eruvin 37b:5', 'אֵיפוֹךְ, אֵימָא: רַבִּי יוֹסֵי אוֹמֵר: לֹא חִילֵּל. וּמַאי חֲזֵית דְּאָפְכַתְּ תַּרְתֵּי מִקַּמֵּי חֲדָא, אֵיפוֹךְ חֲדָא מִקַּמֵּי תַּרְתֵּי!'),
    ('Eruvin 37b:6', 'הָא וַדַּאי אִיפְּכָא תַּנְיָא, דְּקָתָנֵי סֵיפָא: וּמוֹדֶה רַבִּי יוֹסֵי בְּאוֹמֵר ״מַעֲשֵׂר שֶׁיֵּשׁ לִי בְּתוֹךְ בֵּיתִי יְהֵא מְחוּלָּל עַל סֶלַע חֲדָשָׁה שֶׁתַּעֲלֶה בְּיָדִי מִן הַכִּיס״ — שֶׁחִילֵּל. מִדְּקָאָמַר הָכָא שֶׁחִילֵּל, מִכְּלָל דְּהָתָם — לֹא חִילֵּל.'),
    ('Eruvin 37b:7', 'הַאי סֶלַע חֲדָשָׁה הֵיכִי דָּמֵי? אִי דְּאִיכָּא תַּרְתֵּי תְּלָת, דְּיֵשׁ בְּרֵירָה — הַיְינוּ קַמַּיְיתָא? אֶלָּא דְּלֵיכָּא אֶלָּא חֲדָא — מַאי ״תַּעֲלֶה״?'),
]


def target(segments):
    return lb._QuoteTarget([(normal, lb.hebrew_quote_words(text)) for normal, text in segments])


class _Ref:
    def __init__(self, normal):
        self._normal = normal

    def normal(self):
        return self._normal

    def contains(self, other):
        return True

    def all_segment_refs(self):
        return [self]


def narrow(content, citation, segments, page, next_citation=None):
    start = content.index(citation)
    end = start + len(citation)
    stop = content.index(next_citation, end) if next_citation else None
    with mock.patch.object(lb, "_qe_target", side_effect=lambda ref: target(segments)), \
            mock.patch.object(lb, "_quote_narrowable", return_value=True), \
            mock.patch.object(lb, "_qe_neighbours_compete", return_value=False), \
            mock.patch.object(lb, "_tanakh_quote_occurrences",
                              side_effect=lambda quote: ("Leviticus",) if quote.strip() in (
                                  "ולא תטמאו", "אשה כי תזריע") else ()):
        lemma = lb.citation_lemma(content, start)
        found = lb.quote_narrowed_target(lb.quote_after_citation(content, end, stop), lemma, _Ref(page),
                                         _Ref, lb.quote_before_citation(content, start),
                                         lb.quote_after_closed(content, end, stop))
    return None if found is None else found.normal()


class FinalQaNarrowingTest(unittest.TestCase):
    def test_a_parallel_baraita_on_the_same_amud_leaves_the_amud(self):
        # DN376: the writer quotes the slave's deed (19a:10-11); the get's parallel (19a:3)
        # shares most of the wording.
        content = ('ב"מ דף י"ט ת"ר מצא שטר שחרור בזמן שהרב מודה יחזיר לעבד וכו\' ואמאי ליחוש דלמ\' כתב ליתן '
                   'בניסן ולא נתן עד תשרי ואזיל הרב וזבנינהו ומפיק לי\' לשחרור')
        self.assertIsNone(narrow(content, 'ב"מ דף י"ט', BM_19A, "Bava Metzia 19a"))

    def test_words_quoted_before_the_citation_prove_where_it_points(self):
        # SN519: Be'er Hetev quotes, then cites: "... תיקו (חולין ס"ז ב') תולעים דרני ..."
        content = ('בעי ר"י פירשה ומתה פי\' שלא ריחשה לאחר פרישה מהו מקצתה מהו לאויר העולם מהו תיקו בעי ר"א '
                   'לגג תמרה מהו לגג זרעינה מהו מתמרה לתמרה מהו תיקו (חולין ס"ז ב\') תולעים דרני פירש"י '
                   'הגדלין בין עור לבשר דבשרא אסורין')
        self.assertIsNone(narrow(content, 'חולין ס"ז ב\'', CHULLIN_67B, "Chullin 67b"))
        # Without those words the following ones still narrow.
        content = '(חולין ס"ז ב\') תולעים דרני פירש"י הגדלין בין עור לבשר דבשרא אסורין דכוורי שריין'
        self.assertEqual(narrow(content, 'חולין ס"ז ב\'', CHULLIN_67B, "Chullin 67b"), "Chullin 67b:11")

    def test_a_verse_lemma_narrows_nothing(self):
        # SN521: "<b>ולא תטמאו גו'</b> ... (יומא ל"ט א'):" — the verse is quoted in 39a:2,
        # the writer's point in 39a:3.
        content = ('<b>ולא תטמאו גו\'</b> אדם מטמא עצמו מעט מטמאין אותו הרבה מלמטה מטמאין אותו מלמעלה '
                   '(יומא ל"ט א\'):')
        self.assertEqual(lb.citation_lemma(content, content.index('יומא')), [])
        self.assertIsNone(narrow(content, 'יומא ל"ט א\'', YOMA_39A, "Yoma 39a"))

    def test_a_verse_heading_narrows_by_the_words_after_the_citation(self):
        # Izehu Mekoman on Sotah: the verse is the heading; "לא חרבה ירושלים אלא בשביל
        # שבטלו ק"ש שחרית וערבית" after the citation is 119b:7 (6 and 8 share the opening).
        content = ('<b><big>שנאמר</big> הוי משכימי בבקר שכר ירדפו וגו\' -</b> בשבת קיט: דרשו מהאי קרא דלא '
                   'חרבה ירושלים אלא בשביל שבטלו ק"ש שחרית וערבית, ועי\' מהרש"א ח"א כאן.')
        self.assertEqual(lb.citation_lemma(content, content.index("בשבת")), [])
        self.assertEqual(narrow(content, "בשבת קיט:", SHABBAT_119B, "Shabbat 119b"), "Shabbat 119b:7")

    def test_a_quotation_opening_on_the_previous_segment_starts_there(self):
        # SN126: "אר"ח ל"ש אלא שנטמא הסכין בטמא מת כו' דמעיקרא כי מתעביד בטומאת הגוף דכרת"
        content = ('ועיין ג"כ פסחים (דף ע"ט ע"א) אר"ח ל"ש אלא שנטמא הסכין בטמא מת כו\' דמעיקרא כי מתעביד '
                   'בטומאת הגוף דכרת קא מיתעביד אבל כו\'')
        self.assertEqual(narrow(content, 'פסחים (דף ע"ט ע"א', PESACHIM_79A, "Pesachim 79a"),
                         "Pesachim 79a:15-79a:16")

    def test_words_before_the_citation_held_by_the_chosen_segment_keep_it(self):
        # qa-vol S_38 (Or Chadash): the opening formula recurs in 10b:28-30; the rabbi's name
        # is 10b:30's (the verse he opens with is on 11a).
        content = ('<b>רב דימי בר יצחק</b> פתח לה פתחא להאי פרשתא מהכא (מגילה י:), "כי עבדים אנחנו ובעבודתינו '
                   'לא עזבנו אלהינו ויט עלינו חסד לפני מלכי פרס"')
        self.assertEqual(narrow(content, 'מגילה י:', MEGILLAH_10B, "Megillah 10b"), "Megillah 10b:30")

    def test_a_sentence_ended_before_the_citation_is_not_its_quotation(self):
        # qa-vol M_79 (Ramban): "... ונלקחין מכל אדם בשביעית שאין כיוצא בהן נשמר. ואמרו במסכת
        # סוכה (סוכה ל"ט), שאין מוסרים דמי פירות שביעית ..." — 39a:6.
        content = ('זהו ששנינו (שביעית פ"ט מ"א), ונלקחין מכל אדם בשביעית שאין כיוצא בהן נשמר. ואמרו במסכת '
                   'סוכה (סוכה ל"ט), שאין מוסרים דמי פירות שביעית לעם הארץ יותר ממזון שלש סעודות.')
        self.assertEqual(narrow(content, 'סוכה ל"ט', SUKKAH_39, "Sukkah 39"), "Sukkah 39a:6")

    def test_opening_words_the_chosen_segment_repeats_do_not_move_it(self):
        # final QA DN385: "מיין ושכר יזיר" closes 3b:11 and is repeated in 3b:12.
        content = ('הש"ס בנזיר דף ג\' מיין ושכר יזיר לאסור יין מצוה כיין הרשות מאי ניהו קידושא ואבדלתא ופריך '
                   'עלה והא מושבע ועומד מהר סיני')
        self.assertEqual(narrow(content, 'נזיר דף ג\'', NAZIR_3B, "Nazir 3b"), "Nazir 3b:12-3b:13")

    def test_opening_words_weaker_than_the_words_quoted_on_do_not_move_it(self):
        # final QA SN128: "ואילו בגירושין כו'" (30b:9) opens a quotation of Rabba (30b:10) and
        # Abaye's answer (30b:11).
        content = ('יבמות (דף ל\' ע"ב) ואילו בגירושין כו\' אמר רבה אשה זו בחזקת היתר לשוק עומדת וכו\' א"ל אביי '
                   'א"ה בקידושין נמי נימא אשה זו בחזקת היתר ליבם עומדת וכו\'')
        self.assertEqual(narrow(content, 'יבמות (דף ל\' ע"ב', YEVAMOT_30B, "Yevamot 30b"),
                         "Yevamot 30b:10-30b:11")

    # Final QA 2 (seed 20261212), Be'er Hetev on the Torah: it cites after its words.
    _ARAKHIN = ('<b>וחשב את שני ממכרו גו\' ושב לאחוזתו</b> אינו מותר לגאול בפחות משתי שנים שנאמר במספר שני '
                'תבואות ימכר לך היתה שנת שדפון וירקון או שנת שביעית אינה עולה לו מן המנין רא"א מכרה לו לפני ר"ה '
                'והיא מלאה פירות ה"ז אוכל ממנה שלש תבואות בשתי שנים (ערכין כ"ט ב\') במשנה אינו גואל לא קתני '
                'פי\' דלהוי משמע דא"י לגאול בע"כ של לוקח אלא אינו מותר לגאול אלמא קסבר איסורא נמי איכא אלא '
                'אפילו קרקושי זוזי נמי אסור ולא מבעי\' מוכר דקאי בעשה דכתיב במספר שני תבואות גו\' אלא אפילו '
                'לוקח קאי בעשה דבעינן שנים תקנה וליכא (שם בגמ\') רא"א מכרה לו לפני ר"ה כו\'')

    def test_words_before_the_citation_in_the_next_segment_keep_the_amud(self):
        # The Mishnah (29b:1-2) is quoted before "(ערכין כ"ט ב')"; the Gemara after it (29b:3)
        # is "(שם בגמ')"'s. 29b:2, next to 29b:3, is another segment.
        end = self._ARAKHIN.index("ב')") + 2
        self.assertTrue(lb.quote_after_closed(self._ARAKHIN, end))
        self.assertIsNone(narrow(self._ARAKHIN, 'ערכין כ"ט ב\'', ARAKHIN_29B, "Arakhin 29b"))
        # Most writers tell the passage before the one they cite: without the ibid, the
        # Mishnah before the citation (29b:2, the Gemara's neighbour) is no rival.
        content = self._ARAKHIN.replace(" (שם בגמ')", ".")
        self.assertFalse(lb.quote_after_closed(content, end))
        self.assertEqual(narrow(content, 'ערכין כ"ט ב\'', ARAKHIN_29B, "Arakhin 29b"), "Arakhin 29b:3")

    def test_words_running_into_a_citation_of_another_work_are_still_its_quotation(self):
        # Final QA 2 borderline: "כיצד עורכין ..." (the Mishnah, on 99b) before "(מנחות צ"ט א')";
        # the words after it (99a:2) end at "יומא ל"ג)". Only an ibid ("(שם") closes them:
        # words followed by a citation of another work are, mostly, the first one's.
        content = ('<b>ביום השבת גו\' יערכנו גו\'</b> כיצד עורכין אותן ארבעה כהנים נכנסין שנים בידיהם שני '
                   'הסדרים ושנים בידיהם שני בזיכין וארבעה מקדימין לפניהם שנים ליטול שני הסדרים הישנים ושנים '
                   'ליטול שני הבזיכין הישנים (מנחות צ"ט א\') המכניסים עומדים בצפון בין השולחן לכותל ההיכל לפי '
                   'שהשולחן משוך מהכותל שתי אמות ומחצה יומא ל"ג) ועי\' תוס\' (מנחות צ"ט א\') ד"ה כמה משוך')
        citation = 'מנחות צ"ט א\''
        end = content.index(citation) + len(citation)
        self.assertFalse(lb.quote_after_closed(content, end, content.index('יומא ל"ג')))
        self.assertFalse(lb.quote_after_closed('(מנחות צ"ט א\') המכניסים עומדים (עיין תוס\')', 13))
        self.assertTrue(lb.quote_after_closed('(מנחות צ"ט א\') המכניסים עומדים (שם ע"ב)', 13))
        self.assertEqual(narrow(content, citation, MENACHOT_99A, "Menachot 99a", next_citation='יומא ל"ג'),
                         "Menachot 99a:2")
    # Final QA 3 (seed 20261213): a weak run that leaves a negation out narrows nothing.
    def test_a_run_skipping_the_targets_negation_keeps_the_amud(self):
        # #356: Rav Huna's "מצי מעכב" (21b:4); 21b:10 says "... דנפשיה – לא מצי מעכב".
        content = ('אי כרב הונא דאמר [ב"ב כ"א:] דבר מבואה אבר מבואה דנפשיה מצי מעכב וכל שכן אבר מבואה '
                   'אחריתי, וסוגיא דשמעתא כוותיה אזלא')
        self.assertIsNone(narrow(content, 'ב"ב כ"א:', BAVA_BATRA_21B, "Bava Batra 21b"))

    def test_a_run_skipping_the_writers_negation_keeps_the_amud(self):
        # #390: "... דנהי דקדוש מ"מ אין בו קדושת הגוף" against 11b:13's "קדוש קדושת הגוף".
        content = ('כמבואר בבכורות דף ט\' ע"ב ותמורה דף י"א ע"ב גבי בכור לר"י בשותפות עכו"ם דנהי דקדוש מ"מ '
                   'אין בו קדושת הגוף וה"נ כן')
        self.assertIsNone(narrow(content, 'ותמורה דף י"א ע"ב', TEMURAH_11B, "Temurah 11b"))

    def test_a_run_across_the_writers_negation_keeps_the_daf(self):
        # #410: "... דגלגול עכו"ם פוטר ולכך אין חלתו חלה ומירוח אינו פוטר" against 67a:8.
        content = ('והנה רבינו מפרש הך דמנחות דף ס"ז דמקשה שם דמוכח מברייתא דגלגול עכו"ם פוטר ולכך אין חלתו '
                   'חלה ומירוח אינו פוטר ולכך תרומתו תרומה ומתרץ כך')
        self.assertIsNone(narrow(content, 'דמנחות דף ס"ז', MENACHOT_67A, "Menachot 67"))
        self.assertTrue(lb.quote_match(lb.quote_after_citation(content, content.index("ס\"ז") + 3),
                                       target(MENACHOT_67A)).flipped)

    # PR #27 review: a run across the writer's negation needs a clear lead at any strength.
    _ERUVIN = ('משמע דרבי יוסי לית ליה ברירה וכן בפרק בכל מערבין (עירובין דף לז:) גבי מעשר שני שיש לי '
               'בביתי יהא מחולל על סלע שתעלה בידי מן הכיס דא"ר יוסי לא חילל וקשה דתנן במי שאחזו')

    def test_a_run_across_the_writers_negation_with_a_close_rival_keeps_the_amud(self):
        # 37b:6 is the "סלע חדשה" case that did take effect ("שחילל"); the writer's "לא חילל"
        # is Rabbi Yosi's in 37b:4-5, which holds 6 of the run's 8 words.
        end = self._ERUVIN.index("לז:)") + 3
        match = lb.quote_match(lb.quote_after_citation(self._ERUVIN, end), target(ERUVIN_37B))
        self.assertEqual((match.first, match.score, match.rival, match.flipped), ("Eruvin 37b:6", 8, 6, True))
        self.assertIsNone(narrow(self._ERUVIN, "עירובין דף לז:", ERUVIN_37B, "Eruvin 37b"))

    def test_a_run_across_the_writers_negation_with_a_clear_lead_still_narrows(self):
        # Without the parallel in 37b:4 the run leads every other segment by more than two.
        page = [segment for segment in ERUVIN_37B if segment[0] != "Eruvin 37b:4"]
        end = self._ERUVIN.index("לז:)") + 3
        match = lb.quote_match(lb.quote_after_citation(self._ERUVIN, end), target(page))
        self.assertTrue(match.flipped and match.score > lb._QE_FLIP_SCORE
                        and match.rival <= match.score - lb._QE_FLIP_LEAD)
        self.assertEqual(narrow(self._ERUVIN, "עירובין דף לז:", page, "Eruvin 37b"), "Eruvin 37b:6")


if __name__ == "__main__":
    unittest.main()
