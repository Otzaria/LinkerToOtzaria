# Tanakh citations lost to prefix collisions and relative words (issue 6755)

Issue [Otzaria/otzaria#6755](https://github.com/Otzaria/otzaria/issues/6755)
reports unlinked parenthesized verse citations in Ibn Ezra on Exodus 16:25
(line index 1176). In the latest released library four of them are still
missing: `(דבר' ט א)`, `(למעלה יב טו)`, `(דבר' כג יא)` and the following
`(שם שם יח)`. `(ישעי' ז כא)` and `(ויקרא כג לב)` are already linked there.
This changes generated links and requires a **full relink followed by a library
import**.

## Causes, verified with the real NER and resolver

1. **Prefix collision.** Sefaria lists `דבר'` as a Deuteronomy alias, but its
   title trie also strips Hebrew prefixes, so `דבר'` is also `ד` + `בר'`
   (Genesis, Berakhot). `(דבר' כג יא)` resolves to Genesis 23:11 *and*
   Deuteronomy 23:11, and the `drop` ambiguity policy discards it. The same
   collision drops `שמ"א`/`שמ"ב` (`ש` + `מ"א`/`מ"ב`: Kings, Magen Avraham,
   Mishnah Berurah) and `במד'` (`ב` + `מד'`: Middot). There are 36 such
   collisions in the catalog.
2. **Relative verse addresses in Tanakh commentaries.** The NER reads `למעלה`
   and `למטה` as names, so `(למעלה יב טו)` fails. `(להלן כו, ה)` resolves both to
   the base verse and to the commentary itself at the same address, and is
   dropped as ambiguous. The existing relative recovery is Bavli-only.
3. **Ibid chain.** `(שם שם יח)` has no validated antecedent once the preceding
   citation is dropped. It is not recovered by this change: its quotation
   (`מארבעה עשר לחדש בערב`) is not four consecutive words of Exodus 12:18, which
   the existing ibid proof requires. That requirement is unchanged.

## Rule 1: the complete name beats a prefix reading (`exact_alias_ref`)

An ambiguous citation is resolved to one candidate only when all of these hold:

- the citation is exactly one NAMED part followed by NUMBERED parts that are
  each one plain canonical numeral (no ibid, relative, DH or range part, and no
  section marker such as `פ"ג`, `ספ"ג` or `פרק`);
- exactly one candidate's work has the NAMED text, after quote and niqqud
  normalization, as a complete title or match-template alias;
- that candidate is a book of Tanakh, reached without inherited context;
- every other candidate is a different work whose alias is the NAMED text
  minus one Hebrew prefix, as stripped by Sefaria's own `get_prefixless_inds`;
- the citation stands inside a short matched pair of its own, `(...)` or `[...]`
  (Sefat Emet's running `במד' ג' מתנות` is "במדרש, שלש מתנות", not Numbers 3); the
  same pair bounds every quotation and attribution check below;
- the words adjoining the parenthesis do not prove another candidate's verse
  better than the chosen one (at least two words, and more than the chosen one).
  The other candidate is read at the same printed verse, and only up to the end
  of the sentence the parenthesis closes: in `ועיין עוד (שמ"א ט, כ). וזה דבר אחר`,
  I Kings is 9:20, not chapter 9, and `וזה דבר` (I Kings 9:15) opens another
  sentence. A colon right after the parenthesis ends the sentence too, unless the
  word before the parenthesis announces Scripture or a quotation mark follows the
  colon: then it opens the quotation the citation introduces. `כמו שנאמר (שמ"א ט, כ):
  "כל העם הנותר"` quotes I Kings 9:20 and is dropped, as without the colon; Kushiyot's
  `משום דכתיב (שמ"ב כג ה): ערוכה בכל ושמורה` stays II Samuel 23:5. Every comparison
  of this rule (the chosen verse's quotation, the other candidates', the
  contradiction check) reads these same words, so a quotation in the next sentence
  neither proves nor vetoes the citation;
- no quotation beside the parenthesis contradicts the printed address (see
  *Contradicting quotations* below);
- the clause before it does not hand the citation to a writer whose words
  cannot be located (see *Attribution* below);
- every number inside the pair is read. The recognizer reads `(שמ"א ט, כ)` as two
  addresses and Sefaria splits off the lone `כ`, so the candidate is chapter 9:
  a chapter followed only by `, <number>` becomes that verse (it must exist),
  and the link covers the whole printed address; any other numeral left before
  the closing bracket (`ט, כ-כא`) drops the citation. A chapter printed alone
  (`(שמ"א ח')`) stays a chapter. The same holds inside `parenthesized_address`
  (`כמבואר לקמן (שמ"א ט, כ)`). The lone `כ` is part of the linked citation and is
  not read again: Sefaria fails it, and reading it would erase the antecedent of
  a following `(שם שם כא)`, which now reaches I Samuel 9:21.

Two complete readings (`מ"ב`: II Kings and Mishnah Berurah) stay ambiguous and
are dropped. A candidate the prefix rule cannot explain, a candidate of the same
book, a non-Tanakh winner (`מגי'` Megillah/Gittin) and any catalog error all
drop the citation; a database error still fails the book. The rule is applied where a resolved citation is chosen and to
the parenthesized address that `parenthesized_address` resolves alone. The
chosen verse is an ordinary resolved citation, including as an ibid antecedent.

## Rule 2: relative verse addresses (`tanakh_relative_ref`)

Applies only to an unresolved, ambiguous or dropped citation (an existing link
is never replaced) in a Sefaria commentary on Tanakh. The whole parenthesis must
be one relative word (`לעיל`, `לקמן`, `להלן`, `למעלה`, `למטה`, optionally after
`ר'`/`ראה`/`עיין`) and one address; `(למעלה יב טו ע"ש)`, `(אות יב)`, `(ד"ה …)`,
`(פ"ב)` and a parenthesis naming a work are not read.

- **Book.** The commentary's only Tanakh base text, or the Tanakh book its own
  schema node is titled by (Siftei Chakhamim, Mechokekei Yehudah). Sefaria lists
  no base text for Ibn Ezra's short commentary on Exodus (`Ibn Ezra HaKatzar on
  Exodus`) and labels its levels `Integer`, though it names them Chapter, Verse,
  Paragraph: a Tanakh commentary without base texts is on the book of Tanakh its
  English title ends with when its levels carry those names. Of the 33 Tanakh
  commentaries without base texts it is the only one. A schema node titled by
  another Tanakh book than the only base text has no position: Sefaria lists
  Genesis alone for Pardes Yosef, whose Exodus section earlier versions placed in
  Genesis.
- **Source position.** Chapter and verse come from levels Sefaria labels
  `Perek`/`Pasuk`, or from levels it names Chapter and Verse whose numbers fit the
  book (`_verse_numbering_fits`): no chapter of the commentary numbers more verses
  than the book's chapter, and it has no more chapters. Sefaria types the verse
  level `Integer` in 263 schema nodes (110 works) named so, among them Siftei Chakhamim,
  Mizrachi, Divrei David, Ohr Chadash, Radak on Chronicles and Ibn Ezra's short
  commentary on Exodus; earlier versions read the chapter there, or nothing (Ohr
  Chadash's `דכתיב (להלן פסוק כב) "ויודע הדבר למרדכי"` stayed unlinked). A level
  named otherwise is never a verse: Mechokekei Yehudah's second level is `Comment`,
  a note number, and its numbers run past the verses of 46 chapters of Genesis.
  Numbers with no gaps that stop short of the chapters' ends (notes 1, 2, 3) are
  something else: every node of the library that numbers the verses either skips
  more than one number in ten, the verses it is silent on, or reaches 85% of the
  verses of the chapters it comments on. The test is per chapter
  (`_verse_numbering`): a chapter whose numbers run past its verses, or that the
  book lacks, is set aside alone while such chapters are at most one in ten of
  those the node comments on, and the rest is tested without it. Netinah LaGer on
  Genesis files notes past the verses of chapters 13, 34 and 37, and earlier
  versions therefore read no verse anywhere in it; the openings of its other
  chapters that quote a single verse of Genesis quote the verse they are filed at
  (255 of 270), and its `יצחק אמר (לקמן פסוק ל"ז) "ואת כל אחיו נתתי לו לעבדים"` (in
  27:29) is Genesis 27:37 now. Ten nodes of the library have such chapters; the
  same check of their openings agrees with their numbering (Bekhor Shor on Exodus
  504 of 518, Tur HaArokh on Leviticus 252 of 259, Birkat Asher 470 of 484), and
  of them only Netinah LaGer and Bekhor Shor print relative citations. Bekhor
  Shor on Deuteronomy numbers its verses too (625 of 664 openings): earlier
  versions counted its empty chapter 44 as a chapter past the book's end and
  described it as numbering something else. Pardes Yosef, whose numbers run past
  the verses of its only chapter, still has no verse. The writer's own commentary
  on a verse is looked up only in a chapter whose numbers pass the same test.
- **Address.** The recognizer may take words before the parenthesis into the
  citation: Ibn Ezra's `ועוד אפרשנו בפ' לא תבערו אש (למטה לה ג)` is one entity from
  `בפ'`, and Or Chadash's `כמו שנאמר באסתר (להלן ב, טז)` one from `באסתר`. When an
  entity ends inside its only parenthesis and no relative word precedes it, the
  address inside is read, and linked, alone, unless the words before it name
  another work (`names_another_work`): Ramban's `אבל בתורת כהנים (להלן פסוק לז)
  שנינו` cites the Sifra on Leviticus 13:37, and nothing is linked. A run of up to
  four of those words, with or without a prefix letter, names a work when Sefaria
  resolves it to a title outside Tanakh (`תורת כהנים` is the Sifra), or when it is
  one of the corpora no single title resolves (`ספרי`, `מכילתא`, `מדרש`, `גמרא`,
  `ירושלמי`, `תוספתא`, `תרגום`, …).
- **Side.** The target must be strictly on the stated side of the source; the
  same verse is rejected. When only the source chapter is known, the same chapter
  cannot be checked.
- **Evidence.** Printed numbers alone never prove a verse. Unlabeled `יב טו`
  needs at least two words adjoining the parenthesis (before it, or after it as
  in Gur Aryeh) to occur, in order, in that verse; three when the side cannot be
  checked. A lone number or Ibn Ezra's `פ' יד` is a verse of this chapter for some
  writers and a chapter for others (Metzudot): each reading needs three adjoining
  words, a chapter reading must find exactly one such verse, and exactly one
  reading may succeed. Only an explicit `פסוק N` / `פרק N פסוק M` stands alone,
  and only when the source verse proves the side and no writer is named just
  before it.
  A lone number is read on the stated side first: a chapter that lies wholly on
  the other side of the source is never scanned, and a chapter is read only when
  three adjoining words exist, once as a whole before its verses. Metzudat Zion
  prints chapters above 70 with gershayim (`(לקמן ע״ג)`, `(לקמן פ״ט)`): `ע״ג` is
  73, and `פ״ט` is 89 or `פרק ט`; each reading needs the same three-word proof and
  exactly one may succeed.
- **Contradiction.** A quotation that pinpoints another verse rejects the
  address, as in rule 1, and as in rule 1 the words after the parenthesis are
  read only to the end of its sentence (`_sentence_words`; a sentence ends at `.`,
  `:`, `?` or `!`): Hoffmann's `שמשכיר את
  עצמו שנה שנה (עיין לעיל פסוק מ).` followed by a quotation of Genesis 1:1 in the
  next sentence stays Leviticus 25:40, where earlier versions dropped it. Words
  before the parenthesis are not cut: in Hoffmann's `אמר לא מאסתים ולא געלתים".
  (לקמן פסוק מד).` the period closes the quotation the address cites. A quotation
  rejects nothing right after the writer's own first-person
  explanation: in Ramban's `לקראת מקום הכבוד, כמו שפרשתי (לעיל פסוק ג), והזהיר פן
  יהרסו` his explanation is cited, and the words after it open the next clause.
- **Target.** The cited verse. When the writer's own first-person explanation
  (`כמו שפרשתי`, `כבר ביארנו`, `התבאר אצלי`, Ramban's `כאשר אמרנו`) precedes the
  address, followed by nothing but locating words (`אצל`, `במלת`, `למעלה`) and the
  verse's own words, his commentary on that verse is meant: it is the target when
  it has text there, and otherwise nothing is linked. Ibn Ezra's `זהו שהזכרתי
  שתחלת ספר הברית, אתם ראיתם (למעלה כ יט)` cites the verse: his first-person word
  is about an earlier remark. His promise right after the address, closing its
  clause, is the same: Ibn Ezra's short commentary's `הזכיר לא תבשל גדי (למטה כג
  יט) ועוד אבארנהו` and `וענית ואמרת (דבר' כו ה) ובמקומו אפרשנו` (see *Attribution*).
  Aramaic words beside the address that its Targum holds there send the reader to
  the Targum (see *Commentary targets*); they also prove a printed address the
  verse's own words do not (Netinah LaGer's `ות"א בעמא טפשא (לקמן פסוק כ"א)`).
  The verse remains the ibid antecedent. Another writer's explanation is never
  guessed (see *Attribution*).

## Shared guards

### Contradicting quotations (`_quote_contradicts`)

The printed address can itself be a misprint. Mechokekei Yehudah prints `(דבר׳
טו א) שמור את חדש האביב`, a quotation of Deuteronomy 16:1. Words beside the
parenthesis are compared with the complete text of the 39 books (23,206 verses)
in a spelling that ignores inner `ו`/`י` (`הרואה` = `הראה`, `לזבוח` = `לזבח`) and
reads `ה'`/`ד'`/`יי` as the Name and `אלקים` as `אלהים`. The address is contradicted
when all of these hold:

- a run of words beside the parenthesis occurs in Tanakh: from two words when
  it touches the parenthesis, from three when it starts one or two words away
  (Or LaShamayim's `(שמ"א א, יד) בואו ונלכה הגלגל` opens with a word of its own;
  Ibn Ezra's own `רק הוא כמו` is not a quotation);
- the run is not in the cited verse, occurs at most three times in Tanakh (each
  occurrence counted, also two that share a space), and
  occurs whole in a verse of the cited book, or, from four words, of any book.
  Shorter runs of another book are prose or formulas (`גם ידי`, `וכן הוא אומר`, Ibn
  Ezra's `כי יהיה נערה בתולה` beside Deuteronomy's ketiv `נער`). Chemdat Yamim's `אדמוני עם יפה עיניים (שמ"ב
  טז יב)` is I Samuel 16:12 (the same line also prints the correct `(שמ"א טז יב)`),
  `ואלה שמות בני ישראל (שמ"א א א)` is Exodus 1:1 or Genesis 46:8, and `פן יבאו
  הערלים האלה... והתעללו בי (שמ"א טו ד)` is I Chronicles 10:4 (I Samuel 31:4 has
  `ודקרני` in between). The verses holding a run are found by their positions in
  one corpus string, without scanning the verses;
- that verse explains the quotation better than the cited verse: the words of
  the quotation it shares, each weighted by its rarity in Tanakh, outweigh the
  cited verse's. `ויאמר להם פרו ורבו וכבשה (לעיל א, כח)` stays Genesis 1:28,
  although its first four words are 9:1's; `בעלותי ההרה לקחת שני לוחות האבנים
  (דבר' ט ט)` stays 9:9, although `שני לוחות האבנים` is 9:10's;
- the other side of the parenthesis does not quote the cited verse (two words
  or more). Ibn Ezra's `אתה עובר היום (דבר' ט א)` is followed directly by the next
  quotation, of 29:27, which has its own citation;
- the run is not the cited verse's own phrase of three words or more with one
  word of the writer's: Mechokekei Yehudah's `כאשר צוך ד' אלהיך (דבר' ד כג)` (4:23
  has `אשר צוך`), Ibn Ezra's `לא תחמד אשת רעך (דבר' ה יח)` (Exodus's wording of
  Deuteronomy's `ולא תחמד`);
- the same side does not also quote the cited verse apart from the run (three
  words, as rare): one quotation of two verses cited by one of them, as Arvei
  Nachal's `גם ה' העביר חטאתך ואולם ניאצת את אויבי ה' כו' (שמ"ב יב, יג)` (12:13 into
  12:14), or Reshit Chochmah's `(שמ"א יא, ז) ותצלח רוח אלהים אל שאול בשומעו וגו'
  ויקח צמד בקר`, which reaches 11:7 after its `וגו'` (up to twelve words after the
  parenthesis are read for this);
- the run is not after the parenthesis when the quotation before it closed with
  `וגו'`/`וכו'`: in Reshit Chochmah's `שעפר בעפר וכו' (שמ"ב טז, יג), ואמר כי ה' אמר
  לו קלל את דוד` the next clause goes on to 16:10.

Writers also leave out some of the verse's words. Three to six words touching
the parenthesis that occur in order in at most three verses, with at most three
verse words left out between them in all, are read the same way (same book, or
four words of any book; the verse must explain them better; nothing on either
side may quote the cited verse). A quoted word matches the verse's word with or
without a conjunctive `ו`, and a `-ת` verb matches the verse's plene `-תה`. Chemdat
Yamim's `וישכם שמואל בבקר (שמ"א טז יב)` is 15:12's `וישכם שמואל לקראת שאול בבקר`,
and `אמר לשאול: והחרמת את עמלק (שמ"א טז יח)` is 15:18's `והחרמתה את החטאים את
עמלק`; `את עמלק` alone occurs in many verses and proves nothing. Ibn Ezra's
`וככה ההר בוער באש (דבר' ה כ)` stays 5:20 (`וההר בער באש`), although 4:11 and 9:15
also have a plain `ההר` before the same words. The search reads only the verses
holding the rarest of the first three words, and is skipped when even that word
is common or one of the three is not a word of Tanakh.

A single word in quotation marks just before the parenthesis, absent from the
cited verse and found in exactly one verse of Tanakh (once or twice: `ותלחץ` is
Numbers 22:25's alone), of the cited book, contradicts the address too: Karnei Ohr's `"פארות" (יחז' יז ו) "תפאר" (דבר', כז
ד)` is 24:20's `לא תפאר אחריך`. Unquoted, a word is the writer's own.

Without the complete corpus nothing can be ruled out, and the citation is not
accepted. A missing quotation is not a contradiction: an
address with no quotation beside it is accepted on its printed numbers, as every
unambiguous citation already is.

### Attribution (`_citation_attribution`, `attributed_commentary_ref`)

The clause before the parenthesis (from the last bracket or sentence mark), less
the words that quote the cited verse, is read for its last six words. The
citation is another writer's explanation, which the verse does not hold, when
they contain `פירש"י` (also `כדפירש"י`) or a bare third-person `פירש` (a
supercommentary's Rashi), or both a commentator (`רש"י`, `רמב"ן`, `ראב"ע`, `הח'`,
`המפרשים`, `אבן עזרא`, `הרדי"א`, `אונקלוס`, `התרגום`, …) and a verb of explaining
(`פירש`, `פי'`, `כתב` and its abbreviations `וכ"כ`, `דכ'`, `הביא`, `ביאר`, `תרגם`; HaKtav
VeHaKabalah's `וכ"כ רש"י (לקמן כ"ד) טרם אכלה לדבר טרם שאני מכלה` is Rashi's words,
and links nothing), and no `כתיב`/`שנאמר`/`הכתוב` follows
them. `יאמר`/`ישאל` count as such a verb only when no quotation of the verse
adjoins the address: `הכתוב יאמר ואתה פה עמוד עמדי (דבר' ה' כח)` is Scripture
speaking, and `הקשה הרא"ם ... "למה זה שלחתני" (לעיל ה, כב)` asks about the verse. Examples: Mechokekei Yehudah's `וכן פירש"י ז"ל
(דבר' יא ל)`, `וכן ישאל הרדי"א בשאלותיו (דבר' ה יב)` (Abarbanel's question) and `וכן
יאמר הח' ז"ל (דבר' יב יז) "והמכחשים אמרו..."`; Siftei Chakhamim's `כדפירש"י גבי פי
המדבר אליכם (לעיל מה יב)`; Gur Aryeh's `וכמו שפירש רש"י אצל "ועלית אתה ואהרן"
(להלן יט, כד)` and `ומה שתרגם אונקלוס "או בנפש אדם אשר ימות" (ר' להלן יט, יג)`, where
the verse words are the heading of the explanation or translation. A bare
`יאמר`/`ישאל` touching the parenthesis, with no quotation of the verse on either
side, is the supercommentary's commentator speaking (`וכן יאמר (דבר' ה ה) "אל
תשית לב אל המלות..."`). After `וז"ל` the writer named before it is quoted
verbatim, and the verses he cites are verses: `וכן פי' הרמב"ן וז"ל "וכן אמר ויתנו
עליו פתיל תכלת ... (למטה לט לא)` is Exodus 39:31. A name alone is not enough: `והקשה הרא"ם שהרי כתיב ... (ר' לעיל כד,
מט)` cites the verse. Neither is a verb alone: Gur Aryeh's `שכן כתב (לעיל ז, יז)` is
Scripture writing, Ibn Ezra's `ופי'` is "its meaning", and `לפרש` is the writer's own
reading. `באמרו`/`כיוון` also explain (Siftei Chakhamim's `ושמא לזה כיוון רש"י
באמרו (לעיל ו יב)`), and so does the Aramaic `כדפריש'`. Before a locating word
(`גבי`, `אצל`, `על`, `בפסוק`, `בפ'`) followed only by the verse's words, a few of them spelled
the writer's way, the clause before the locator is read: `כמו שכתב רש"י גבי ויולד
את שם ואת חם ואת יפת (לעיל ה לב)`. A verse quoted as an example or as the reason
(`כמו`, `מלשון`, `משום`, `מפני`) is the citation itself: Gur Aryeh's `פירש רש"י דמצוה
לעמוד משום "ועמדו שני האנשים" (לעיל יט, יז)` reports Rashi on Yevamot 106a, who
gives the verse as his reason, and links Deuteronomy 19:17. A Targum named before
the address (`תרגום`, `מתרגם`, `אונקלוס`) hands it to the Targum even without a verb:
Ohr Chadash's `וכך מוכח בתרגום שלנו, שאמר (להלן פסוק טז) "ויאמר ממוכן", "הוא המן"`
discusses the Targum's words, and nothing is linked unless those words are found
in a Targum on the verse (see *Commentary targets*: here they are, and the link is
the Aramaic Targum to Esther 1:16). `ובפסוק` (also `ובפ'`,
`ובפרשת`, `וגבי`, `ואצל`) right after another relative citation, with nothing
between but that citation's quotation, goes on with its writer when the first
citation itself stands right after its locator (`כתב בפסוק (...)`), so that its
clause is read as it was for it: after `משום "..." (...)` or a bare `וכן כתב (...)`
the second is the verse. Gur Aryeh's `דרש"י
כתב בפסוק (לעיל יט, כב) "וגם הכהנים ..." ובפסוק (לעיל כד, ה) "וישלח את נערי בני
ישראל" דהם הבכורות` is Rashi on Exodus 19:22 and on 24:5.

Another writer's explanation is linked only when it is the commentary the
source explains, on that verse, and every writer the clause names is that
commentary's (by the Hebrew names of its collective title): Siftei Chakhamim, a
supercommentary on Rashi, sends `כיוון רש"י באמרו (לעיל ו יב)`, `שכתב רש"י גבי ...
(לעיל ה לב)` and its bare `כדפריש' על רדו שמה (לעיל מב ב) עיי"ש` to Rashi on that
verse (Rashi on Genesis 6:12, 5:32). Gur Aryeh explains Rashi as well (see the table
below), so its `וכמו שפירש רש"י אצל "ועלית אתה ואהרן" (להלן יט, כד)` is Rashi on
Exodus 19:24. Any other writer stays unlinked.

A clause that hands the citation to that commentary without naming its writer
links it only with evidence (see *Evidence* below): a bare `פירש`/`כדפריש'`,
Siftei Chakhamim's `והא דכ' הרב (להלן פסוק יז) ושרצו בארץ מגיד שאף הבהמה וחיה נאסרו
בתשמיש` (`הרב` is the Rashi it explains, `דכ'` "that he wrote"; elsewhere `הרב` is
any rabbi, and the verse stays); where the evidence falls short, a verbatim
quotation of that commentary beside the address still decides, and links its
paragraph (see *Commentary targets*: Yahel Ohr's `וכ"כ הח' ז"ל (דבר' כב ח) וסיים וז"ל
"ומלות רבות לאין מספר נקראו על שם סופן"` passes the evidence and links Ibn Ezra on
Deuteronomy 22:8),
Mechokekei Yehudah's `וכן הזכיר הח' ז"ל דברי הגאון (דבר' לג ב)` (`הח'`, the sage, is
the Ibn Ezra it explains; `הזכיר` is a verb of citing), and Gur Aryeh's `כמו שהוכיח
לקמן בפרשת נח גבי "אחי יפת הגדול" (להלן י, כא)`. `הוכיח` counts only where a locator
and the verse's words place the proof at the verse: elsewhere it is "rebuked",
and Reshit Chochma's `ממה שהוכיח הקב"ה לעלי על בניו (שמ"א ב, כז)` cites the verse.
So does the abbreviated `דפי'`/`שפי'` ("that he explained"): Siftei Chakhamim's `והא
דפי' אצל ארורה האדמה (להלן ג יז) משל ליוצא לתרבות רעה` is Rashi on Genesis 3:17, and
Mechokekei Yehudah's `כדרך שפי' בפ' "איש צדיק תמים" (למעלה ו ט) שמלת תמים תאר` Ibn
Ezra on Genesis 6:9; Ibn Ezra's own `ופי'` stays "its meaning".
Without evidence nothing is linked: Siftei Chakhamim's `כדפריש' על רדו שמה (לעיל מב
ב)` is about `ירידה`, which Rashi on 42:2 does not discuss (Siftei Chakhamim itself
does there, after the Re'em). The commentary a source explains comes from its
Sefaria index; Gur Aryeh's lists only the book of Tanakh, and an explicit table
(`_EXPLAINED_COLLECTIVES`) records that Maharal's Gur Aryeh explains Rashi. Both
the named and the unnamed reading use it. On the source's own book the index may
leave the commentary out: Sefaria lists Ibn Ezra on Genesis, Leviticus, Numbers
and Deuteronomy for Mechokekei Yehudah, not on Exodus, which its Exodus section
explains alike. There the commentaries on that book with the collective title of
one it lists are added (`_explained_titles`).

A first-person verb followed only by locating words and the verse's words is
the writer's own explanation, which targets his commentary on that verse: on
his own book, or his commentary on the cited book (the same Sefaria authors, so
Ibn Ezra's short commentary on Exodus reaches Ibn Ezra on Deuteronomy). His own
book counts only in a section numbered by that book's chapters and verses:
Mechokekei Yehudah's Genesis section numbers chapter and note, and its index
lists Deuteronomy too, so `(דבר' יג ג)` in it is never its "Genesis 13:3". A
section locator may be followed by the section's name (`וזה אפרש בפ' כי תשא
ובפסוק מי יתן והיה לבבם זה (דבר' ה כו)`). When that commentary cannot be located
nothing is linked. The passive `שהתבאר`/`נתבאר` ("it was explained") and `יתבאר` ("it
will be") are the writer's own only in a work that explains no other commentary,
and only at the verse (a passive placed in a section, `שנתבאר בפרשת ...`, is not):
Maharal's `כמו שהתבאר בפסוק (למעלה ג, ז) "הפיל פור הוא הגורל"` in Ohr Chadash is Ohr
Chadash on 3:7. Without his words at that verse it may be Scripture's statement,
and the verse stays (never nothing). `נתפרש` ("it is stated explicitly") is
Scripture's. In a supercommentary the passive may be the commentator's
explanation or Scripture's own statement (Yahel Ohr's `כמו שהתבאר בפ' ראה, לא תוכל
לזבוח את הפסח באחד שעריך (דבר' טז ה)`), and the verse stays. Ibn Ezra's promise of an explanation still to come (`כאשר
אפרש בפסוק כי לא יראני האדם וחי (למטה לג כ)`, `אפרשנה בפ' כי משנה שכר שכיר (דבר' טו
יח)`) targets his commentary only with evidence that it holds the promised
explanation; otherwise the verse stays, where he says he will explain it. A
promise that places the explanation at the verse itself (`בפסוק`) is his
commentary there without evidence, and the verse when he has none there: Ohr
Chadash's `ועוד יתבאר בסוף המגילה בפסוק (להלן ט, ל) "דברי שלום ואמת"` is Ohr
Chadash on 9:30, whose first paragraph opens with those words. `בפ'` may name the
section around the verse, and needs the evidence. His
`כאשר אפרש בפ' ונפלינו אני ועמך (למטה לג טז)`, in a discussion of the stars, is
the verse: his words on 33:16 are a grammatical note (the discussion is at
33:21). A promise may say what it explains in up to three words (`ועוד אפרש
טעמו כי הוא "פן יפגענו" (למטה ה ג)`, which Ibn Ezra on Exodus 5:3 explains).
The promise may also follow the address, as the whole of its clause, when the
clause before it hands the citation to nobody (`_promises_after`): the short
commentary's `הזכיר לא תבשל גדי (למטה כג יט) ועוד אבארנהו` is its own 23:19, its
`וענית ואמרת (דבר' כו ה) ובמקומו אפרשנו` Ibn Ezra on Deuteronomy 26:5 (which explains
`וענית` and returns to `ויען איוב`), and his commentary's `כי שמי בקרבו (למטה כג כא)
ושם אפרשנו` his words on 23:21; each with the same evidence. One placing word may
come first (`ובמקומו`, `ושם`, `ועוד`), or the promise be a comparison (`כאשר אפרש`,
`כמו שאפרש`): Ibn Ezra's `כי כמוהו שלם ישלם (למטה כב ב) כאשר אפרש` is his words on
22:2, which return to `לעם נכרי`. A comma may part the promise from the address,
and `ובגעתי אל מקומו` may place it: his `"לא תקים לך מצבה אשר שנא" (דבר' טז כב),
ובגעתי אל מקומו אפרשנו`, on Jacob's pillar, is his Deuteronomy 16:22, which returns
to Jacob. A promise after the address may also explain the very words quoted
before it: `בהנחל עליון גוים (דבר' לב ח) כאשר אפרש` (also as `ובמקומו אפרשנו` or `ושם
אפרשנו`) shares no word of its subject with his Deuteronomy 32:8 but `אשר`/`כאשר`, which
are no evidence (see *Evidence*), and is his commentary there because it opens with
the heading `בהנחל עליון גוים` (`_opens_with_quotation`: two words of the verse or
more touching the parenthesis, a heading that holds them or that they hold). Without
the quotation (`מספר הקרסים אשר ביריעות המשכן (דבר' לב ח) כאשר אפרש`), or with the
promise before the address (`כאשר אפרש בפ' ונפלינו אני ועמך (למטה לג טז)`, where his
words at the verse are a grammatical note), only the evidence counts. Anything after the verb in the clause
(`ואבארנו בפרשת בהר`, `ואפרש עתה הטעם`) is no promise of his words at the verse,
nor is one after the sentence ends, and another writer named before the address
keeps it (`כמו שפירש רש"י ... (למטה כג יט) ועוד אבארנהו` is not linked).
Followed by other words a past first-person verb is not a reference: Or
LaShamayim's `ובזה פירשנו הפסוק (שמ"א ג, ג) ושמואל שוכב` names the verse it
explained. These targets are sections (the commentary on the verse), not a
guessed paragraph: Ibn Ezra on Exodus 33:20 explains `וחי` in its second
paragraph, although its first opens with the quoted `לא יראני`.

**Evidence** (`_explains`). A commentary on a verse holds what a citation is
about when its own words, without the heading that quotes the verse, share the
words around the citation more than the commentary on all but one in twenty of
the book's other verses does. The words are those of the sentence that
introduces the parenthesis (at most thirty, without other citations' addresses),
of the sentence it opens (at most ten; a colon may open it, as in rule 1) and of
the bold heading the citation stands under, which names what a supercommentary
explains (Gur Aryeh's `<b>והלא יפת הוא הגדול.</b> כמו שהוכיח ...`): the last bold
text closed before the parenthesis that opens the line or follows a sentence's end
(`_citation_heading`), since in a line of several headings (Siftei Chakhamim) an
earlier one is another topic, and bold inside a sentence is emphasis; of three letters or more, less the
verse's words touching the parenthesis. Abbreviations (`הקב"ה`, `עיי"ש`, `פי'`) are
dropped whole, before their marks are read as word breaks. Function words
(`אשר`, `כאשר`, `הוא`, `כמו`, `זה`, …: `_FUNCTION_WORDS`, compared as written, since
their skeletons are also `אשור` and `היום`) and the promise itself
(`אפרשנו`, `ובמקומו`, `ובגעתי`) say nothing of what is explained and are not
evidence: Ibn Ezra's `כאשר` stands in an eighth of his verses on Deuteronomy, and
with `אשר` alone it ranked the wrong subject's verse high. Words are compared in
their base form, without a leading `ו` and article `ה` (`_evidence_form`), on both
sides: the short commentary's `שהוא דבק עם הבשר ... (דבר' יד כא) ובמקומו אפרשנו`
is Ibn Ezra on Deuteronomy 14:21, `כי הוא בשר`. A sentence that moves
on says nothing of the citation: after Siftei Chakhamim's `כדפריש' על רדו שמה (לעיל
מב ב)`, an added `ועתה לענין אחר. ועשר המכות ...` no longer brings in the `ועשר` of
Rashi on 42:2, and the citation stays unlinked. Each shared word weighs the logarithm of the book's
verses over the verses holding it, so `לשון` or `טעם` weigh almost nothing and
`נקריתי` or `הגאון` much. The source's own verse is not a rival. A verse within
three of the cited one in its chapter that scores three times as much is where
the words are, under another numbering, and the cited verse fails: Yahel Ohr's
`וכן פי' הח' ז"ל (דבר' ה טז) שמלת חמד בלשון הקדש מתפרשת לשני טעמים` shares only
`שמלת` with Ibn Ezra on 5:16 (top 1.4% of the book) and is Ibn Ezra on 5:18 word
for word, so nothing is linked. A commentary with an introduction (Ibn Ezra on
Genesis and on Isaiah, Ramban on every book) is read from its default node, its
body: the work's own title opens the whole schema, which has no chapters and
verses, and earlier versions found no verse there at all. A work whose levels
are not chapter and verse (Mechokekei Yehudah's chapter and note) gives no verses. On the cases of
the sixth review, the seven correct commentary targets rank in the top 3% of
their books (294, 424, 1781, 883, 201 of Ibn Ezra on Exodus and its short
commentary, Gur Aryeh 283, Yahel Ohr 6896), 1733 shares no word with Ibn Ezra on
33:16 and 2015 ranks Rashi on 42:2 at 39%; of 43 control verses near those (one
and three verses away, the next chapter), three passed, one of them 33:21, the
same discussion.

### Commentary targets (`labeled_commentary_ref`, `base_commentary_quote_ref`)

A recovered verse citation (rule 1, also inside `parenthesized_address`) can
close another writer's words rather than cite the verse:

- **Under a commentator's heading.** Aspaklaria prints `<h4>רש"י</h4>` and then
  Rashi's words, each line closed by the verse they explain: `פקדו - לשון פקידה,
  כמו ותפקדנו לבקרים. (שמ"א יד יז)`. A heading counts when it recurs in the book
  (three times or more) and is the Hebrew name of a Sefaria commentary or targum
  on exactly the cited book (`רש"י`, `רד"ק`, `מלבי"ם`, `אלשיך`, `תרגום יונתן`, …), and
  the citation closes the line. The target is that commentary's segment on the
  verse holding three consecutive words of the line that the verse does not hold
  (Rashi on I Samuel 14:17:1). When no such segment exists the line is still the
  commentator's, and nothing is linked: Radak's own `זכירה והשגח'` is not the
  line's `זכירה והשגחה`. Structural headings (`פסוק י`, `סעיף א`, `פירוש פה`) name no
  commentary, and a citation inside the line is a verse.
- **The commentary a supercommentary explains.** Mechokekei Yehudah explains Ibn
  Ezra (its Sefaria base texts include `Ibn Ezra on Deuteronomy`): `וכן (דבר' יד כב)
  יאמר "ודע אם תחל ממעל הנה האחד ראש"` quotes Ibn Ezra on Deuteronomy 14:22:2.
  When four consecutive words of the sentence holding the parenthesis, not the
  verse's own, are in such a base commentary on the cited verse, that segment is
  the target. The sentence is the one the evidence reads (`_sentence_prefix`,
  `_sentence_tail`), from the last bracket before it, less a closing `וגו'`: the same quotation in a
  separate sentence, before `כמו שמצינו (דבר' יד כב).` or after it, no longer moves
  the link to Ibn Ezra. Neither the verse's own words, which the commentary quotes
  as its heading (`כי תבנה בית חדש (דבר' כב ח)` stays the verse), nor those of any
  other verse are evidence: Yahel Ohr's `כמו "אמרי לי" (למטה כ יג) ואמר פרעה לבני
  ישראל" (שמות יד ג)` pairs two verses as Ibn Ezra on Genesis 20:13 does, and
  `ואמר פרעה לבני ישראל` is Exodus 14:3, not his words. Nor is a phrase the
  commentary uses on other verses too (`אין מקרא יוצא מידי פשוטו`): the run must
  occur in the whole commentary only on the cited verse. A run holding `וגו'` is
  a heading quoting the verse: Siftei Chakhamim's `ויהי כאשר התעו וגו' (לעיל כ
  יג)` is the verse, not Rashi's heading on 20:13. Without the complete
  Tanakh or the whole commentary to check these, nothing is moved. Scripture
  introduced (`כדכתיב (...)`, `שנאמר (...)`) or three of the verse's words before
  the parenthesis show the verse is cited. Three after it show it too, unless the
  commentary's own words follow them at once: Yahel Ohr's `ואמר בפ' (למטה כג כא)
  כי שמי בקרבו, משל לעגול שהנקודה הוא קרובה אל כל מרחק` quotes Ibn Ezra on Exodus
  23:21:4, who quotes the verse and explains it.
  Words after `ועיין`/`עי'`/`ראה` are another reference: `והוא כנעני (דבר' יא ל)
  ועיין שם בפי' הח' ז"ל שכתב על "אלוני מורה" הוא הנזכר בימי אברהם` cites the verse.
  Rule 2's relative citations are searched the same way (earlier versions searched
  only rule 1's), and so is the source's own book when its index leaves out the
  commentary it explains (see *Attribution*).

- **The Targum quoted beside the address** (`targum_quote_ref`). Netinah LaGer
  explains Onkelos, and Siftei Chakhamim, Mechokekei Yehudah and Ramban quote it:
  `צ"ע על הת"א שת' (לקמן כ"ג י"ד) "וקלי וכרמל, וקלי ופירוכן"`, `ובזה ניחא מה שת' "ולא
  יזח החשן" (לעיל פסוק כ"ח) "דלא יתפרק חושנא"` and `ושפטו השני (להלן פסוק כו) מתרגם
  ודיינין` are Onkelos on Leviticus 23:14, Exodus 28:28 and 18:26, not the Hebrew
  verses earlier versions linked. The words of the citing sentence, ten on each
  side, are read against each Targum Sefaria lists on exactly that book (Onkelos
  and Targum Jonathan on the Torah, Targum Jonathan on the Prophets, the Aramaic
  Targum on the Writings), at the verse. Evidence is a run of two words or more of
  the Targum there that Hebrew Tanakh nowhere holds, with a word the verse lacks
  (`יתפרק חושנא`, `לית בר`), or, quoted (in quotation marks, or right after the
  word naming the Targum), one such word of three letters or more that Hebrew
  Tanakh holds at most three times (`ודיינין`, `"פליתי"`). Without a word naming a
  Targum in the sentence (`ת"א`, `שת'`, `תרגם`, `מתרגם`, `תרגומו`, `אונקלוס`, or a bare
  `ת'` before a quotation or `ע"פ`) single words do not count, and the run must
  touch the parenthesis and hold a word of three letters or more that Hebrew
  Tanakh never has: Minei Targuma's `בגוי נבל (לקמן פסוק כ"א) בעמא טפשא` is Onkelos,
  while Siftei Chakhamim's `כמו ומקצת אחיו (להלן מז ב)`, the verse in its own spelling
  (Hebrew `ומקצה`, Targum Jonathan `ומקצת`), and its abbreviated `והי' אם` (Onkelos's
  `ויהי אם`) are not. A bare `ת'` is also four hundred (`ת' איש`), `בכת"י` a manuscript
  and `יונתן` alone Saul's son. Of several Targumim holding the words Onkelos is
  chosen, unless `ת"י` or `תרגום יונתן` names Targum Jonathan; otherwise exactly one
  must hold them. The Hebrew verse quoted alone (Netinah LaGer's `כמ"ש (לקמן פסוק
  י"ז) "ויסר מעלי רק את המות הזה"`) stays the verse.

  The writer may also name the Targum outright. A Targum's name governing the
  address (`_targum_named_at`: the name, then at most `של`/`על`/`ע"פ` and one
  quotation of the verse) makes the Targum there the work cited, even without its
  words: Gur Aryeh's `שתרגום של "בין קדש ובין שור" (לעיל כ, א) ותרגום של "בין קדש
  ובין ברד" (לעיל טז, יד)` are Onkelos on 20:1 and 16:14, while its `כתיב (ר' לעיל
  כ, א) "ארצה הנגב ..."` that follows stays the verse; Netinah LaGer's `כמו שת' (לקמן
  פסוק י"ח)` is Onkelos's `בניסן`. A bare `ת'` (`היו עמו ת' "איש עמו"`) and a general
  `מתרגמים` or `המתורגם` do not count, and such a name never proves the numbers of
  an address the verse's words do not. A quotation among the three words after a
  Targum's name, in the four words after the address, is the Targum's however
  common the word (Karnei Ohr's `(שמ"ב יז כה) בתרגום "חלף"`, a word Hebrew Tanakh has
  five times, is Targum Jonathan on II Samuel 17:25), and its exact spelling is
  compared first (`(למטה כד נט) תרגם עפ"י הפשוט "ושלחו"` is Onkelos's `ושלחו`, not the
  verse's `וישלחו`, though one skeleton); before the address such a name may govern
  another verse (`ת"א "ואמר" ... כמו "ויאמר אבי" (...)`). One prefix letter added or
  dropped is no difference (`(לעיל ב' י"ד) ת' מדינחא` is Onkelos's `למדינחא`), and the
  word right after `תרגום שלו` is quoted as well (Divrei David's `בלתי היום (לעיל כ"א
  כ"ו) ותרגום שלו אלהין` is Onkelos's `אלהין יומא דין`). Two addresses listed together
  share only what the writer gives to both (`_listed_tail`): the words after the
  second when `בשניהם` stands among their first three (`ת"א בשניהם "..."`), or the
  first of two quotations, parted by a comma or in a row (`"..." ו"..."`), matched in
  order (Netinah LaGer's `"ויכל לדבר אתו" (לעיל י"ז כ"ב) "כאשר כלה לדבר" (שם י"ח ל"ג)
  ח' "ושיצי למללא, כד שיצי למללא"` is Onkelos on 17:22). One quotation is
  the second address's alone: in `במקרא כתוב "בין קדש ובין שור" (לעיל כ, א) ותרגום של
  "בין קדש ובין ברד" (לעיל טז, יד) תרגומו "בין רקם ובין חגרא"` the first is Genesis
  20:1, and nothing is borrowed for an address the writer gives to Scripture
  (`במקרא`, `בקרא`, `בכתוב`). The other way round, what was said of the Targum
  before such a word (`ותרגומו "חגרא", ובמקרא כתוב "בין קדש ובין ברד" (לעיל טז, יד)`),
  or before the last bracket of the sentence, is not this address's, nor is what
  a clause break parts from a following `כתיב`/`כתוב`/`שנאמר`: Gur Aryeh's `תרגומו "בין
  רקם ובין חגרא", ובאחד מהם כתיב (ר' לעיל כ, א)` is the verse, while `ות"א "ונטל מתמן"
  על מה שכתוב (לעיל כ, א)` and `... על מה שקרא לבאר באר (לעיל טז, יד)` are the Targum's
  rendering of the verse and Onkelos, as are `שבמקרא` ("that is in Scripture").
  Names now also include
  `אונקלס`, `מתורגם` and Jonathan's initials in their fused spellings (`תיוב"ע`,
  `ויוב"ע`, `תיב"ע`, `יב"ע`). Which Targum: the name nearest the parenthesis that
  says (`_targum_designated`: `ת"א`/`אונקלוס` Onkelos, Jonathan's initials or `תרגום
  יונתן` Jonathan, `תרגום ירושלמי` none, since the Jerusalem Targum is not linked);
  otherwise, of several Targumim, the one holding more of the words quoted (the
  writer's prose is not compared: `לפני חכמי העיר` is not Jonathan's `חכימי`), and
  Onkelos when they hold as many (Netinah LaGer's `ת' "ואמר אבא"` is both's).
  Esther has two Targumim: Sefaria tags Targum Sheni `targum` in lower case, every
  other Targum `Targum`, and both are read now. `תרגום שני` names Targum Sheni:
  `ויאמר ממוכן (להלן פסוק טז) בתרגום שני "ואמר ממוכן דהוא דניאל"` is Targum Sheni on
  1:16, though `ואמר` is both's, and with the first Targum's words (`"ממוכן הוא המן"`)
  it is the verse. On a book without Targum Sheni `שני` after a Targum word names
  nothing (`ותרגם השני (לעיל כ, א)`, `תרגום שני המקראות`: the second verse, two verses). Unnamed, Targum Sheni is chosen only when it holds more of the
  quotation; on a tie, the Targum printed beside the verse (Ohr Chadash's
  `בתרגום שלנו, שאמר (להלן פסוק טז) "ויאמר ממוכן", "הוא המן"` is the Aramaic Targum).

In all three, the verse stays the antecedent of a following `שם`.

### Ibid after a recovered citation (`continues_recovered_citation`)

Sefaria's private ibid history never saw a recovered citation. Right after a
recovered `(למעלה יב טו)` it can still read `(שם שם יח)` from an older Exodus 21
citation, as Exodus 21:18. When the preceding citation was recovered by these
rules and Sefaria resolves a following `שם` in the same book, every section the
`שם` does not print must be the recovered citation's (after a recovered chapter
`(שמ"א יז)`, `(שם פסוק ו)` is 17:6 and never 14:6; a bare `שם` after a chapter
proves no verse); otherwise Sefaria's reading is discarded and only the existing
quotation proofs may link it. This also holds after an address that rule 1
decided inside `parenthesized_address` (`לקמן (שמ"א יז ג)`, which the NER joins). The recovered
verse is part of the ibid checkpoint state (schema 5), so the result does not
depend on batch boundaries.

A `שם` that this linker itself proved in such a chain, after rejecting
Sefaria's reading (`(שם שם יח)` proved Exodus 12:18 by `תאכלו מצת עד יום האחד
ועשרים`, against Sefaria's 21:18), becomes the recovered citation in its turn: a
following `(שם שם יט)` must continue chapter 12 and is never read as 21:19, in one
batch or across two. So does a `שם` that Sefaria found ambiguous (12:18 or 21:18)
and the preceding citation decided as 12:18.

### Incremental updates (`line_baseline`)

An incremental relink reuses an unchanged line's links. A heading anywhere in
the book can make or unmake the heading label of every line under that heading
(a label needs three occurrences), so each line's label is part of its line
fingerprint: a line whose label changed is resolved again, exactly as a clean
run of the book reads it, in both directions and in books with `שם`. A line
without a label keeps its earlier fingerprint.

Whether a book needs `שם` history is decided before the NER, from its text.
The recognizer reads a pointed `שָׁם` as `שם`, so the gate reads the letters
without niqqud and cantillation (a maqaf separates words). A baseline written by
the older gate records no context for such a book, so its next plan resolves
the whole book, and the new gate decides from then on.

Records carry `context_ref` and `relative_direction`; the consumer's existing
stale-context guard applies. Words adjoining the parenthesis are taken after
HTML tag removal, never from attributes, and not across another parenthesis.

## Validation

### Unit tests

`tests/test_tanakh_citation_6755.py` (157 tests, 231 subtests) uses controlled NER
parts and resolver candidates. It covers the reported line through
`process_batch`, the ambiguous-relative path and `parenthesized_address`, plus
every guard above with its negative case, including each error class the ten
reviews below found, in the books' own wording; each guard's test was confirmed
to fail with the guard disabled (for the eighth version's 40 new guards, the
ninth's 28, the tenth's 69 and the eleventh's 116, each removed in turn). `tests/test_line_baseline.py` checks that a changed heading label sends
the line back to resolution, in both directions and with `שם`, and that a
pointed `שָׁם` makes the book need its `שם` history, from a baseline of either
gate. The complete suite passes locally (1,058 passed, 24 skipped).

### Paired complete-book replay with the real model and resolver

Both the `origin/main` engine and this engine ran `process_book` on complete
books from the October lines snapshot. Each book used one identical recorded NER
response from the pinned gpu-server models and the production-patched Sefaria
resolver (`sefaria_patch=5eeed603b3102c66`, Mongo `sefaria`). Every record of the
two runs was compared by `(line, start, end)`.

Engine identities: baseline `link_books.py` SHA-256 prefix `e355a469c7b298ac`
(`origin/main`), candidate `e399866448a4347a` (this branch's final commit, from
`git archive`), the same in all 78 books. The replay script reuses an earlier
output only when its baseline, candidate and recorded-NER digests all match, so
every book below ran on exactly this code. The first 35 books are the affected
Tanakh commentaries plus non-Tanakh books that use the colliding abbreviations,
and Talmud, Musar and philosophy controls.

| Book | Lines | Before | After | Full name | Relative | Following ibid | Removed/changed |
|---|---:|---:|---:|---:|---:|---:|---:|
| אבן עזרא על בראשית | 2,171 | 768 | 804 | 36 | 0 | 0 | 0 |
| אבן עזרא על שמות | 2,635 | 1,168 | 1,484 | 161 | 148 | 7 | 0 |
| אבן עזרא על ויקרא | 1,641 | 12 | 12 | 0 | 0 | 0 | 0 |
| אבן עזרא על במדבר | 1,811 | 5 | 5 | 0 | 0 | 0 | 0 |
| אבן עזרא על דברים | 1,872 | 3 | 3 | 0 | 0 | 0 | 0 |
| אבן עזרא על שמות; פירוש הקצר | 1,839 | 469 | 585 | 41 | 74 | 1 | 0 |
| גור אריה על בראשית | 2,251 | 1,225 | 1,380 | 0 | 155 | 0 | 0 |
| גור אריה על שמות | 1,548 | 1,348 | 1,421 | 0 | 73 | 0 | 0 |
| גור אריה על ויקרא | 1,360 | 1,064 | 1,118 | 0 | 54 | 0 | 0 |
| גור אריה על במדבר | 1,334 | 811 | 848 | 0 | 37 | 0 | 0 |
| שפתי חכמים | 9,028 | 1,140 | 1,292 | 0 | 152 | 0 | 0 |
| מחוקקי יהודה יהל אור | 28,304 | 2,345 | 2,706 | 141 | 218 | 2 | 0 |
| מחוקקי יהודה קרני אור | 5,439 | 1,791 | 1,958 | 61 | 105 | 1 | 0 |
| אור חדש | 1,131 | 1,174 | 1,300 | 0 | 126 | 0 | 0 |
| מצודת ציון על ישעיהו | 3,957 | 953 | 1,052 | 0 | 99 | 0 | 0 |
| מצודת ציון על איוב | 2,132 | 584 | 647 | 0 | 63 | 0 | 0 |
| רמב"ן על בראשית | 1,316 | 2,058 | 2,062 | 0 | 4 | 0 | 0 |
| רמב"ן על שמות | 960 | 2,214 | 2,224 | 0 | 9 | 1 | 0 |
| רש"י על בראשית | 3,141 | 774 | 774 | 0 | 0 | 0 | 0 |
| אור החיים על בראשית | 2,204 | 1,129 | 1,129 | 0 | 0 | 0 | 0 |
| מלבי"ם על בראשית | 2,301 | 84 | 87 | 0 | 3 | 0 | 0 |
| ראשית חכמה | 5,159 | 6,694 | 6,819 | 125 | 0 | 0 | 0 |
| אור לשמים | 704 | 1,659 | 1,677 | 18 | 0 | 0 | 0 |
| ערבי נחל | 3,539 | 2,236 | 2,248 | 12 | 0 | 0 | 0 |
| כתונת פסים | 1,604 | 2,047 | 2,064 | 17 | 0 | 0 | 0 |
| תולדות יעקב יוסף | 6,880 | 7,143 | 7,152 | 9 | 0 | 0 | 0 |
| מאירי על תהלים | 4,858 | 1,078 | 1,096 | 7 | 11 | 0 | 0 |
| רש"י על ברכות | 3,265 | 290 | 290 | 0 | 0 | 0 | 0 |
| תוספות על ברכות | 616 | 198 | 198 | 0 | 0 | 0 | 0 |
| דרך חיים | 1,814 | 2,083 | 2,084 | 1 | 0 | 0 | 0 |
| נצח ישראל | 1,036 | 1,481 | 1,481 | 0 | 0 | 0 | 0 |
| עקידת יצחק | 1,969 | 8,455 | 8,455 | 0 | 0 | 0 | 0 |
| מצודת ציון על תהילים | 3,490 | 616 | 669 | 0 | 53 | 0 | 0 |
| רמב"ן על דברים | 743 | 1,204 | 1,206 | 0 | 2 | 0 | 0 |
| שפת אמת | 8,941 | 220 | 220 | 0 | 0 | 0 | 0 |
| **Total (35 books)** | 122,993 | 56,523 | 58,550 | 629 | 1,386 | 12 | 0 |

"Following ibid" counts `שם` citations that now have a validated antecedent
(for example `(שם שם ו)` after a recovered `(למטה יז א)`); they pass the existing
ibid rules unchanged. Sixty-seven additions target a commentary rather than the
verse, and twenty-nine a Targum (see *Commentary targets*): the writer's own commentary (first person, or Ohr Chadash's passive
`שהתבאר`/`יתבאר בפסוק`), the Rashi a supercommentary names (Siftei Chakhamim, Gur
Aryeh, including `ובפסוק` continuing `דרש"י כתב בפסוק`), Siftei Chakhamim's `הרב`,
and the Ibn Ezra that Mechokekei Yehudah quotes or names (see *Commentary
targets* and *Attribution*).

**Books outside the replay.** Forty-three more books were run the same way, with
the live model where no NER was recorded: twenty a sample the evidence threshold
was not tuned on (Gur Aryeh on Deuteronomy, Mizrachi, Divrei David, Ibn Ezra on
the Prophets, Writings and Megillot, Ramban on Leviticus and Numbers, Radak on
Genesis, Siftei Chakhamim on Song of Songs; 36,015 lines), and twenty-three
commentaries whose verse level Sefaria types `Integer` and this version reads for
the first time (HaKtav VeHaKabalah, Netinah LaGer, Radak on Chronicles, David Zvi
Hoffmann, Abarbanel, Bekhor Shor, Avi Ezer, Rabbeinu Bahya, Malbim on Job, Chizkuni
and others; 69,285 lines), chosen by scanning every schema node of the library.

| Book | Lines | Before | After | Full name | Relative | Following ibid | Removed/changed |
|---|---:|---:|---:|---:|---:|---:|---:|
| אבן עזרא על איוב | 1,639 | 2 | 2 | 0 | 0 | 0 | 0 |
| אבן עזרא על איכה | 350 | 72 | 74 | 0 | 2 | 0 | 0 |
| אבן עזרא על אסתר | 294 | 0 | 0 | 0 | 0 | 0 | 0 |
| אבן עזרא על דניאל | 759 | 2 | 2 | 0 | 0 | 0 | 0 |
| אבן עזרא על הושע | 593 | 1 | 1 | 0 | 0 | 0 | 0 |
| אבן עזרא על זכריה | 557 | 3 | 3 | 0 | 0 | 0 | 0 |
| אבן עזרא על ישעיהו | 4,242 | 1,156 | 1,160 | 0 | 4 | 0 | 0 |
| אבן עזרא על משלי | 2,122 | 2 | 2 | 0 | 0 | 0 | 0 |
| אבן עזרא על עמוס | 372 | 2 | 2 | 0 | 0 | 0 | 0 |
| אבן עזרא על קהלת | 563 | 11 | 11 | 0 | 0 | 0 | 0 |
| אבן עזרא על רות | 150 | 2 | 2 | 0 | 0 | 0 | 0 |
| אבן עזרא על שיר השירים | 492 | 0 | 0 | 0 | 0 | 0 | 0 |
| אבן עזרא על תהילים | 6,554 | 17 | 17 | 0 | 0 | 0 | 0 |
| גור אריה על דברים | 1,094 | 771 | 809 | 0 | 38 | 0 | 0 |
| דברי דוד על רש״י | 3,025 | 438 | 439 | 0 | 1 | 0 | 0 |
| מזרחי | 8,320 | 734 | 734 | 0 | 0 | 0 | 0 |
| רד"ק על בראשית | 3,666 | 1,577 | 1,577 | 0 | 0 | 0 | 0 |
| רמב"ן על במדבר | 555 | 993 | 995 | 0 | 2 | 0 | 0 |
| רמב"ן על ויקרא | 555 | 1,441 | 1,442 | 0 | 1 | 0 | 0 |
| שפתי חכמים על שיר השירים | 113 | 3 | 3 | 0 | 0 | 0 | 0 |
| הכתב והקבלה | 5,153 | 3,955 | 4,015 | 0 | 60 | 0 | 0 |
| נתינה לגר | 3,336 | 1,028 | 1,084 | 0 | 56 | 0 | 0 |
| רד"ק על דברי הימים א׳ | 782 | 381 | 384 | 0 | 3 | 0 | 0 |
| רד"ק על דברי הימים ב' | 588 | 218 | 220 | 0 | 2 | 0 | 0 |
| פירושי רד"צ הופמן על ויקרא | 4,264 | 3,244 | 3,253 | 0 | 9 | 0 | 0 |
| אברבנאל על ישעיהו | 1,700 | 1,259 | 1,277 | 4 | 14 | 0 | 0 |
| בכור שור | 6,680 | 630 | 665 | 7 | 28 | 0 | 0 |
| אברבנאל על יחזקאל | 1,314 | 540 | 553 | 0 | 13 | 0 | 0 |
| אברבנאל על ירמיהו | 803 | 312 | 312 | 0 | 0 | 0 | 0 |
| אברבנאל על הושע | 397 | 256 | 260 | 0 | 4 | 0 | 0 |
| אבי עזר | 1,484 | 259 | 261 | 0 | 2 | 0 | 0 |
| אברבנאל על שופטים | 620 | 123 | 124 | 0 | 1 | 0 | 0 |
| רבנו בחיי | 8,047 | 6,855 | 6,855 | 0 | 0 | 0 | 0 |
| מלבי"ם על איוב | 2,436 | 26 | 28 | 0 | 2 | 0 | 0 |
| מיני תרגומא על תורה | 670 | 541 | 542 | 0 | 1 | 0 | 0 |
| פני דוד | 3,031 | 249 | 249 | 0 | 0 | 0 | 0 |
| העמק דבר על בראשית | 3,434 | 264 | 265 | 0 | 1 | 0 | 0 |
| אברבנאל על שמואל א | 1,041 | 502 | 502 | 0 | 0 | 0 | 0 |
| פרדס יוסף | 4,908 | 7,905 | 7,905 | 0 | 0 | 0 | 0 |
| חזקוני | 9,374 | 334 | 334 | 0 | 0 | 0 | 0 |
| אדרת אליהו | 4,952 | 701 | 701 | 0 | 0 | 0 | 0 |
| נחל קדומים על תורה | 1,460 | 106 | 106 | 0 | 0 | 0 | 0 |
| צפנת פענח על התורה | 2,811 | 4,280 | 4,280 | 0 | 0 | 0 | 0 |
| **Total (43 books)** | 105,300 | 41,195 | 41,450 | 11 | 244 | 0 | 0 |

No existing link changed in any of the 78 books. Every addition was read
against its target's text: the 2,027 of the 35 books over the eleven reviews, and
the 255 of the other 43 books (one is a commentary target, Gur Aryeh's named
Rashi on Deuteronomy 31:29, and forty a Targum, thirty-seven of them in
Netinah LaGer). Against the tenth version, 3 links moved from the verse to a
Targum or a commentary and 1 was added, none removed; all 4 were read against
the Targum's or commentary's text (see *Review of the tenth version of this PR*).
In the rest of the library, 9,094 lines of Sefaria's books where a rule of this
version could act (a Targum word within 120 characters of a relative or
abbreviated address; in Tanakh books, a first-person explanation or promise, or
a word handing a citation to a writer, within 200 characters before or 80 after
such an address; `תרגום שני` or a Targum word before `שלו` anywhere) were run
through both versions with one recorded NER response each: none changed. They
barely reach the new rules: 97 citations reached the Targum check (3 link a
Targum, as before), 7 a word setting Scripture against it, 49 the check for a
promise after the address (none was one), and none the evidence test, so the
sample shows the output kept, not the rules' accuracy. Pardes Yosef, whose sections fail
`_verse_numbering_fits`, gains nothing. The evidence test decided nothing in the twenty sample books
(Sefaria's Ibn Ezra outside the Torah prints almost no parenthesized addresses:
17 links in 6,554 lines of Psalms); in the 35 books it decides 35 citations (27
pass, against 34 and 25 in the tenth version), all read in the reviews below, so
its reach is these books.

**Writers named beside a verse link.** Every addition in the 78 books whose
target is a verse, with a commentator's name or title within six words before
the parenthesis, was listed by script and read (33 in the eighth version, 15
now: the others name a Targum whose words are quoted, and link it): each
introduces Scripture (`כתיב`, `שנאמר`) or quotes the verse beside the address,
some to discuss its Targum without quoting the Targum's words (Siftei
Chakhamim's `ולא שתפרש לתרעך כתרגום על מזוזות ביתך ובשעריך (לעיל ו ט)`); the one
that cited Rashi's words (HaKtav VeHaKabalah's `וכ"כ רש"י (לקמן כ"ד)`) is no
longer linked.

**A separate sentence never moves a link** (the acceptance test of the eighth
to eleventh reviews). For each of the 2,282 links the branch adds, five lines
were run through the live model and resolver besides the original: a separate
sentence holding the words of the commentary the citation could be handed to
(the explained commentary or the writer's own on the cited verse, else the
verse) inserted before the citing sentence, the same sentence after it, and a
quotation of Genesis 1:1 after it, which tests whether a correct link can be
*rejected* rather than pulled, and the citing sentence ended by `?` or by `!`
instead, before the same separate sentence (the tenth review's case). Of 2,276
links with such words (2,273 linked as in the complete run; the other three are
`שם` whose antecedent lies on an earlier line), none moved to another target in
any variant. All kept their target with the commentary's words after the
citation. One was lost with the sentence before it: Yahel Ohr's whole line `וכן
ושבצת הכתנת שש (למטה פ' לט):` is no longer recognized as a citation by the model
itself. One was lost with Genesis after it: Ibn Ezra's `וכן החלותי (דבר' ב לא)`
ends its line without a period, so the appended quotation joined its sentence and
contradicts the address as designed; with a period before it, the link stays.
Four were lost with `?` and with `!`: in each the citation closes its line before
a colon (Ibn Ezra's `ושאלה אשה משכנתה (למטה ג כב):`, `וידועים (דבר' א יג):`, `כי לא
יראני האדם וחי (למטה לג כ):`, Yahel Ohr's `וקנמן בשם מחציתו (למטה ל כג)":`), and
with that colon turned into `?` the model itself no longer returns the citation
(for two of them, into a period as well), so no rule of the linker is reached.

Timing: ten books were also run a second time on the baseline engine in the
same process, so that noise can be told from cost, and every engine built its
Tanakh indexes before any book was timed. Over those ten books the baseline
took 700.4 s (680.2 s in its second pass) and this engine 706.0 s (+0.8%; +3.8%
against the second pass); six of them moved between −5.7% and +3.0%. Four pay
more, and the two with the most recovered citations per line consistently so:
Ibn Ezra on Exodus (+18.3%; +17.2% in the tenth version) and Metzudat Zion on
Isaiah (+18.6%; +18.0%); Siftei Chakhamim +9.4% and Rashi on Berakhot +10.7%. The
round-to-round difference is noise, the cost against `origin/main` is not. A
profile of Ibn Ezra on Exodus (41.1 s against 39.1 s under the profiler) puts
about 2 s in the recovery itself (`tanakh_relative_ref` 1.0 s, `exact_alias_ref`
0.6 s, the Targum check 0.5 s of these) and the rest in the existing per-citation
work on the 316 citations it gains (1,168 links become 1,484;
`citation_local_attribution` runs 1,500 times against 1,185). The
Targum check reads the Targumim on a verse only when a Targum is named or a word
beside the address is not in Hebrew Tanakh; without that filter Ibn Ezra on
Exodus took +21.9%. The evidence test reads a commentary once
per process (about a second for Ibn Ezra on Deuteronomy) and only for a citation
handed to a writer; the quotation search reads a whole commentary once, only for
a citation in a supercommentary whose own words were not found otherwise.

Memory and build: the Tanakh index keeps 10 MiB after its build (82 MiB in the
first version, which kept a word set per verse and a set of word pairs; pairs
are now a 1 MiB Bloom filter, and verses are found by position in the one corpus
string). The build takes about 2 s once per process, after the corpus the
existing ibid proofs already load; peak RSS during it rose by 40 MiB, against
99 MiB before.

No existing link was removed or retargeted in any book, including the controls.

### Manual review

Every relative addition without an explicit verse label is proved by at least
two adjoining words of the target verse in Sefaria's own text, by construction.
All 23 additions with an explicit `פסוק` label were read: all are correct, and
most are also quoted. About 390 additions were read in total: every addition
whose independent spelling-sensitive check against the library's own verse
text was weak, all following-ibid additions, and stratified samples from every
book. No wrong target remains.

The full-name rule was also checked across the **whole library**. All 4,401
parenthesized citations in the latest released database that start with a
colliding abbreviation (`דבר'`, `שמ"א`, `שמ"ב`, `במד'`, `הו'`, `דהי"א`, …) were run
through the real NER and resolver. Of 940 ambiguous ones, the second version
decided 864: in 727 the words adjoining the parenthesis are in the chosen verse
and in no alternative (564 exactly, 163 after spelling normalization), none
proved an alternative, and a sample of 30 of the other 137 was read and is
correct. The 54 that the first version also decided and the second did not were
all read: 35 misprinted addresses and 16 attributions to another writer, rightly
dropped, and three correct links listed under *Limits*. The third version's rule was run
again on the same recorded parts and resolver candidates: it decided 861 in 39
books (Deuteronomy 440, I Samuel 236, II Samuel 164, Numbers 21). All 13 changed
decisions were read: the 8 it no longer makes are the second review's three
Chemdat Yamim misprints and five references to Ibn Ezra's or Abarbanel's words;
the 5 it now makes are correct links the second version had rejected (see
below). The final rule decides 858: it changes exactly three of those 861, the
third review's Chemdat Yamim `וישכם שמואל בבקר` and `והחרמת את עמלק` and Karnei
Ohr's `"תפאר"`, all now dropped. The fifth version decides the same 858 and changes
exactly three: the fourth review's `(שמ"א ט, כ)`, `(שמ"א ג, כ)` and `(דבר' ה, כ)`, from
the chapter to the printed verse; every chapter it still decides was printed
without a verse. The sixth version decides 857 and changes exactly one: Yahel
Ohr's `וכן הזכיר הח' ז"ל דברי הגאון (דבר' לג ב)`, which this check runs without its
source book, so `הח'` cannot be told to be Ibn Ezra; in the book it is Ibn Ezra
on Deuteronomy 33:2. The seventh version decides the same 857, none changed. The
eighth decides 856, changing one the same way: Yahel Ohr's `וכ"כ הח' ז"ל (דבר' כב ח)`,
now read as `הח'`'s words (in the book, Ibn Ezra on Deuteronomy 22:8). A trial of the sixth version also dropped Reshit Chochma's
`ממה שהוכיח הקב"ה לעלי על בניו (שמ"א ב, כז)` (see *Attribution*); fixed and tested. The fourth version's heading rule was run on the 18 recorded
Aspaklaria decisions, with the headings of the complete books: six lines under
`רש"י`, `רד"ק` and `מלבי"ם` now target that commentary (each checked against its
text), two are dropped (Radak's `פקדו`, Alshich's `לרצים`), and ten stay verses
(addresses inside a line, or under `מדרש רבה`, `שם משמואל` and other headings that
are no commentary on that book).

This review found three error classes, all fixed before the final run:

- `(שמ״א פ״ג)` and `(שמ״א ספ״ג)` after `עיין בע״ח` in Likutei Torah and its notes
  are Etz Chaim, gate 41, chapter 3, not I Samuel (3 cases). The rule now accepts
  plain numerals only. This also drops two correct `פרק`/`פסוק`-labeled addresses.
- Chemdat Yamim prints `(שמ"א ה,י)`, `(שמ"ב ד ט)` and `(שמ"א יא ד)` after quotations
  from I/II Kings: printing errors, against 122 confirmed Samuel uses in that
  book. An adjoining quotation that proves another candidate now vetoes the rule.
- In `ובכל אשר אמרתי אליכם תשמרו (למטה כג יג)` the first-person word belongs to
  the quoted verse. The self upgrade now requires that no verse words adjoin the
  address, and the speech verb `אמרתי` is no longer a self marker.

### Review of the first version of this PR

An independent review of the first version found wrong links among its
additions. All of them are fixed, with a negative test for each class:

- Misprinted addresses whose adjoining quotation is of another verse (Mechokekei
  Yehudah's `(דבר׳ טו א) שמור את חדש האביב`, Karnei Ohr's `(דבר' טו ה)`, Or
  LaShamayim's `(שמ"א א, יד)`, Reshit Chochma's `(שמ"א ט, יח) אנכי הרואה`): the
  contradiction guard.
- Another writer's explanation (`וכן פירש"י ז"ל (דבר' יא ל)`, Gur Aryeh's
  `שפירש רש"י אצל "ועלית אתה ואהרן" (להלן יט, כד)`): the attribution guard.
- Ramban's `כאשר אמרנו (לעיל פסוק י)` now targets his own commentary.
- A lone number checks its side before reading a chapter; Metzudat Zion's
  `ע״ג`/`פ״ט` chapters are read; the alias rule decides only inside a
  parenthesis (Sefat Emet's `במד' ג' מתנות` is "במדרש"); a following ibid keeps
  the recovered verse's sections.

Against the first version, the final run drops 58 additions and gains 97; every
one was read. The gains are all correct: 53 Metzudat Zion on Psalms chapters,
divine-name spellings (`ד'`, `אלקים`) that now match, and the self targets above.
Of the drops, 52 are correct: misprinted addresses, a verse cited for another
writer's explanation, and one wrong self target. Six were correct links and
are listed under *Limits*.

That run also stopped on one line: `(לקמן פ״ט)` in Isaiah named a chapter past
the end of the book and Sefaria raised. A chapter that does not exist is now no
reading, with a test.

### Review of the second version of this PR

A second review of the second version reproduced, with the real models and
resolver candidates, wrong links it still made, and found two leaks. Each case
below has a test in the book's own wording:

- Misprinted addresses whose quotation is of a verse in another book (Chemdat
  Yamim's `אדמוני עם יפה עיניים (שמ"ב טז יב)`, `ואלה שמות בני ישראל (שמ"א א א)`, `פן
  יבאו הערלים האלה... והתעללו בי (שמ"א טו ד)`): the contradiction guard now reads
  every book, from four words; the line's correct `(שמ"א טז יב)` stays.
- References to another writer's words: `ישאל הרדי"א`, `יאמר הח' ז"ל`, a bare `וכן
  יאמר`/`וכן כתב`, `כדפירש"י גבי`, `תרגם אונקלוס`.
- Ibn Ezra on Exodus 23:24 (`זהו שהזכרתי ..., אתם ראיתם (למעלה כ יט)`) targets the
  verse again; Ramban on Exodus 19:20 targets the verse at the first `(לעיל פסוק
  ג)` and his own commentary at the second (`כמו שפרשתי`), which the next clause
  had vetoed.
- Square brackets: `וכן [דבר׳ טו א] שמור את חדש האביב` was accepted because the
  quotation checks only knew parentheses. One matched pair now bounds every check.
- A following `שם` after a recovered chapter (`(שמ"א יז)`, then `(שם פסוק ו)`) or
  after an address decided inside `parenthesized_address` keeps that chapter.

The same round fixed the six correct links the second version rejected (two
quotations of two verses, a quotation closed by `וכו'`, the cited verse's phrase
with one more word, `פירשנו הפסוק`, a verse inside a quoted Ramban). A trial of
these fixes, also run on all 35 books, rejected eight further correct links:
two- and three-word runs of another book (`נערה בתולה`, `גם ידי`, `וכן הוא אומר`,
`ואל תשמע אל`, `מקלל אביו ואמו`) and `יאמר`/`הקשה` before the verse's own words.
Hence the four-word minimum for another book and the narrower speech verbs;
those eight lines are tests too.

Against the second version, the final run gains 8 additions and drops 11; every
one was read and each is one of the cases above. Against the trial, it drops
only Mechokekei Yehudah's `וכן כתב (דבר' ו ג) עה"פ "שמע ישראל"`. The final
complete-book run above uses exactly the committed code.

### Review of the third version of this PR

A third review reproduced nine wrong targets on real lines and one ibid chain
in a controlled test. Each has a test in the book's own wording:

- Aspaklaria's `פקדו - ... (שמ"א יד יז)` under `רש"י` and under `רד"ק`, and `בן איש -
  ... (שמ"ב יז כה)` under `מלבי"ם`, linked the verse: the heading rule (see
  *Commentary targets*) gives Rashi on I Samuel 14:17:1 and Malbim on II Samuel
  17:25:1; Radak's line is not linked.
- Chemdat Yamim's `וישכם שמואל בבקר (שמ"א טז יב)` and `והחרמת את עמלק (שמ"א טז
  יח)` quote chapter 15 with words left out; Karnei Ohr's `"תפאר" (דבר', כז ד)` is
  24:20's. Both now contradict the address.
- Mechokekei Yehudah Yahel Ohr's three quotations of Ibn Ezra (lines 5771,
  10990, 18791) target Ibn Ezra's paragraph; the replay also retargets lines
  3832 and 18636, both `כתב`/`דעת הח' ז"ל` with Ibn Ezra's words.
- `(למעלה יב טו)`, `(שם שם יח)` proved as 12:18, then `(שם שם יט)`: the third
  continues chapter 12.

A trial of these fixes on all 35 books dropped two correct links, fixed before
the final run and now tests: Ibn Ezra's `ההר בוער באש (דבר' ה כ)` (5:20 has
`וההר`; a quoted word now matches with or without one prefix letter) and Gur
Aryeh's `היו שש מאות אלף (להלן יב, לז)` (`היו` is the one-letter skeleton `ה`,
which no longer matches `ויהיו`). It also moved Yahel Ohr's `כאשר צוך ד' אלהיך"
(דבר' ד כג) ושם פי' הח' ז"ל ...` to Ibn Ezra: three words of the verse touching the
address now keep the verse.

Against the third version, the final run drops one addition (`"תפאר"`) and
retargets five from the verse to Ibn Ezra; nothing else changed in the 35 books.

### Review of the fourth version of this PR

A fourth review found five classes of problem, each now with a test in the
books' own wording (or the real planner on two SQLite snapshots):

- An incremental relink reused a line whose heading label a change elsewhere in
  the book had made or unmade: see *Incremental updates*.
- `(שם שם יח)` that Sefaria found ambiguous (12:18 or 21:18) and the preceding
  recovered citation decided as 12:18 did not carry the chain: `(שם שם יט)` went
  to 21:19. It now continues chapter 12.
- Reshit Chochma's `(שמ"א ט, כ)` and `(שמ"א ג, כ)` and Yahel Ohr's `(דבר' ה, כ)`
  linked the chapter: the recognizer splits off `, כ`. The verse is read and the
  link covers it (rule 1).
- Citations of a commentary linked the verse: Siftei Chakhamim's `כיוון רש"י
  באמרו`, `כמו שכתב רש"י גבי ...` and `כדפריש' על ...` now reach Rashi; Ibn Ezra's
  promises `כאשר אפרש בפסוק ...` (also in his short commentary and in another
  book) reach his commentary. Yahel Ohr's `והוא כנעני (דבר' יא ל) ועיין שם בפי' הח'`
  is the verse again.
- Ibn Ezra on Isaiah's `[לעיל י"ג]` and `[להלן י"ט]` were not read: rule 2 now
  takes one matched `[...]` too (Isaiah 51:13 and 60:19, run with the live model).
- Two counts: a quoted word twice in its one verse (`ותלחץ`), and runs that share
  a space, which `str.count` counted once.

A trial of these fixes on all 35 books also sent three Yahel Ohr lines to Ibn
Ezra on Deuteronomy: `וכן פירש"י ז"ל (דבר' יא ל)` (Rashi's) and a bare `וכן כתב`/`וכן
יאמר` beside the address whose words are not Ibn Ezra's there. Fixed before the
final run and tested: `פירש"י` names Rashi, and a bare speech verb names no one.

Against the fourth version, the final run changes 19 records, all read: the
cases above, four further Siftei Chakhamim references to Rashi (`כמו שפירש"י על
והאדם ידע (להלן ד א)`, `שפירש"י גבי ויהי ריב (לעיל יג ז)`, `כדפירש רש"י בפסוק מהרו
ועלו אל אבי (להלן מה ט)`, `כדפירש"י גבי פי המדבר אליכם (לעיל מה יב)`), each checked
against Rashi's text, and Ibn Ezra's `כאשר אפרש בפ' ונפלינו אני ועמך (למטה לג טז)`.
No existing link changed.

### Review of the fifth version of this PR

A sixth review found wrong commentary targets, an incremental gap and three
split-address cases, each now with a test in the books' own wording:

- Ibn Ezra's `כאשר אפרש בפ' ונפלינו אני ועמך (למטה לג טז)`, on the stars, linked
  his grammatical note on 33:16; Siftei Chakhamim's bare `כדפריש' על רדו שמה` linked
  Rashi on 42:2, who does not discuss `ירידה`. A promise, a bare verb and a title
  now need evidence (see *Attribution*): the first is the verse again, the second
  unlinked. The same evidence sends Ibn Ezra's `ועוד אפרש טעמו כי הוא "פן יפגענו"
  (למטה ה ג)` to his commentary on 5:3, Gur Aryeh's `שהוכיח ... גבי "אחי יפת הגדול"`
  to Rashi on 10:21 and Yahel Ohr's `וכן הזכיר הח' ז"ל דברי הגאון` to Ibn Ezra on
  33:2. My check of the fifth version had read the 33:16 target and missed this.
- A pointed `שָׁם` was invisible to the planner's ibid gate (see *Incremental
  updates*).
- `כמבואר לקמן (שמ"א ט, כ)` linked the verse from the chapter only; the lone `כ`
  then erased the history of a following `(שם שם כא)`; and `ועיין עוד (שמ"א ט, כ).
  וזה דבר` was dropped by I Kings 9:15. All three were reproduced and are fixed with
  the live model (rule 1).
- A promise inside Mechokekei Yehudah's Genesis section, `(דבר' יג ג)`, linked its
  note 13:3: the own commentary must be numbered by verses of the cited book.

A trial on all 35 books sent Yahel Ohr's `שמלת חמד ... (דבר' ה טז)` to Ibn Ezra on
5:16, on one shared word, while 5:18 holds the passage: the nearby-verse rule
(see *Evidence*) now leaves it unlinked. Against the fifth version the final
run changes 14 records, all read: the five above, and nine Yahel Ohr and Karnei
Ohr references to `הח'` (`וכן פי' הח' ז"ל (דבר' יג ד) ונסיון השם להראות צדקת
המנוסה`, `(דבר' ז ו) דבר נחמד לא ימצא בכל מקום כמוהו`, …), each of which quotes
Ibn Ezra on that verse, mostly word for word, and was unlinked before. No
existing link changed.

### Review of the sixth version of this PR

A seventh review found two ways to turn a right decision wrong, five missed
commentary targets and a structural gap in the evidence test, each now with a
test in the books' own wording or the review's own controlled lines:

- `כמו שנאמר (שמ"א ט, כ): "כל העם הנותר"` linked I Samuel 9:20, which the same line
  without the colon rejects (the words are I Kings 9:20's): the sentence ended at
  the colon. The colon now opens the quotation (rule 1), and every comparison of
  rule 1 reads the same words.
- After Siftei Chakhamim's `כדפריש' על רדו שמה (לעיל מב ב)`, an added sentence
  `ועתה לענין אחר. ועשר המכות ...` brought back Rashi on 42:2 through `ועשר`; a
  grammar sentence after Ibn Ezra's `(למטה לג טז)` brought back his note on 33:16.
  The evidence now reads only the citing sentence, the one it opens and the
  heading (see *Evidence*); both stay as they were.
- Siftei Chakhamim's `והא דפי' אצל ארורה האדמה (להלן ג יז)` (Rashi on 3:17), Gur
  Aryeh's `וכמו שפירש רש"י אצל "ועלית אתה ואהרן" (להלן יט, כד)` (Rashi on Exodus
  19:24), Yahel Ohr's `כדרך שפי' בפ' "איש צדיק תמים" (למעלה ו ט)` (Ibn Ezra on 6:9)
  and Ibn Ezra's short commentary's promises `כאשר אפרש ... בפ' ואמרו לי מה שמו
  (למטה ג יג)` and `ועוד אפרשנו בפ' לא תבערו אש (למטה לה ג)` (its own 3:13 and 35:3)
  now reach them, the last anchored on `למטה לה ג` alone.
- The evidence test read no verse of Ibn Ezra on Genesis or Isaiah or of Ramban:
  it reopened the commentary by title, which is the schema root above the
  introduction. It now reads the body.

Against the sixth version, the final run on the 35 books adds 94 links and
retargets two (Siftei Chakhamim 58 and Yahel Ohr 5241, from the verse to the
commentary); every one was read, and the next review found four of them to open
the wrong work (see below). Most (70) are relative verse
citations of Ibn Ezra's short commentary, which had no source position before;
each quotes its verse. Of the 15 commentary targets, ten are a named Rashi or
the writer's `פירשתי`; the short commentary's `כבר ביארתי לך ואתה תהיה לו לאלהים
(למעלה ד טז)` reaches its brief note on 4:16 (that Moses spoke to Israel through
Aaron), the existing rule for a first-person reference. Nine verse additions
outside it come from entities that took a word before the parenthesis (`כמו
שנאמר באסתר (להלן ב, טז)`). No existing link changed, and the library-wide alias
decisions are the same 857.

### Review of the seventh version of this PR

An eighth review found six additions that opened the wrong work, a gap in the
source positions, and a separate sentence that could still move a link; each is
now tested in the books' own wording or the review's controlled lines:

- **The work a citation names.** Ramban's `אבל בתורת כהנים (להלן פסוק לז) שנינו`
  was cut to `להלן פסוק לז` and linked Leviticus 13:37; the words before the
  address name the Sifra, and nothing is linked now (`names_another_work`). Ibn
  Ezra's short commentary's `ועוד אפרשנו בפ' לא תבערו אש (למטה לה ג)` still reaches
  its own 35:3. Gur Aryeh's `ובפסוק (לעיל כד, ה)` after `דרש"י כתב בפסוק (לעיל יט,
  כב)` is Rashi on 24:5, as the first is on 19:22. Gur Aryeh's `פירש רש"י דמצוה לעמוד
  משום "ועמדו שני האנשים" (לעיל יט, יז)` reports Rashi on Yevamot, and links the verse
  he gives as his reason, no longer Rashi on Deuteronomy 19:17. Yahel Ohr's `ואמר
  בפ' (למטה כג כא) כי שמי בקרבו, משל לעגול שהנקודה ...` is Ibn Ezra on Exodus 23:21:4:
  Sefaria leaves Ibn Ezra on Exodus out of Mechokekei Yehudah's index, and the
  quotation goes on past the verse's words.
- **Source positions.** Ohr Chadash names its levels Chapter, Verse, Paragraph and
  Sefaria types them `Integer`, so no line had a verse; so do 262 other nodes
  (Siftei Chakhamim, Mizrachi, Divrei David, Radak on Chronicles, …). They are
  read now, when the numbers fit the book (`_verse_numbering_fits`). Ohr Chadash's
  `דכתיב (להלן פסוק כב) "ויודע הדבר למרדכי"` and `במה שאמר הכתוב (להלן פסוק ו)` are
  linked, its `כמו שהתבאר בפסוק (למעלה ג, ז)` and `ועוד יתבאר בסוף המגילה בפסוק (להלן
  ט, ל)` reach its own 3:7 and 9:30, and its `בתרגום שלנו, שאמר (להלן פסוק טז)` (the
  review's control) is not linked. Divrei David's `בלתי היום (לעיל כ"א כ"ו)` is
  Genesis 21:26.
- **A separate sentence.** The quotation search for the commentary a
  supercommentary explains read across a period, and a bold heading earlier in a
  line of several counted as the citation's. Both now read the citing sentence
  and the nearest heading, the same words the evidence reads; the review's
  `כמו שמצינו (דבר' יד כב).` followed or preceded by `ודע אם תחל ממעל הנה האחד ראש.`
  stays Deuteronomy 14:22, and Siftei Chakhamim 2015 under an added earlier heading
  stays unlinked. The acceptance test was run on every link the branch adds (see
  *Paired complete-book replay*).

An independent review of the change, and a reading of every new and changed link
against its target, found further errors before the final run, now fixed and
tested: `וכ"כ רש"י` was not read as naming Rashi's words; a Targum named before a
quoted verse dropped the verse (Gur Aryeh's `שתרגום של "בין קדש ובין שור" (לעיל
כ, א)`); a quotation of another verse beside the address (`כמו "אמרי לי" (למטה כ יג)
ואמר פרעה לבני ישראל" (שמות יד ג)`), a verse heading closed by `וגו'`, or a stock
phrase counted as the commentator's words; the continuing locator inherited a
writer the first citation never had; the passive counted `נתפרש` and passives
placed in a section; and notes numbered 1, 2, 3 would have passed as verses. The
alias rule's library-wide decisions are 856 of 940: the one change is Yahel Ohr's
`וכ"כ הח' ז"ל (דבר' כב ח)`, which the replay without its book cannot place (in the
book it is Ibn Ezra on Deuteronomy 22:8).

### Review of the eighth version of this PR

A ninth review found explicit references to Onkelos that opened the Hebrew
verse, a sentence after the address that could still drop a correct link, two
promises of Ibn Ezra's after the address, and a numbering check that gave up a
whole node for two stray chapters; each is now tested in the books' own wording
or the review's controlled lines:

- **The Targum quoted.** Netinah LaGer's `שת' (לקמן כ"ג י"ד) "וקלי וכרמל, וקלי
  ופירוכן"`, `מה שת' "ולא יזח החשן" (לעיל פסוק כ"ח) "דלא יתפרק חושנא"`, `כאשר ת' ע"פ
  "מי כמכה" (לקמן ט"ו י"א)` (after `"לית בר מני"`) and `וכמו שת' "בערתי הקדש" [לקמן
  כ"ו י"ג] "פליתי"`, Minei Targuma's `בגוי נבל (לקמן פסוק כ״א) בעמא טפשא` and Siftei
  Chakhamim's `ושפטו השני (להלן פסוק כו) מתרגם ודיינין` open Onkelos on the verse
  (`targum_quote_ref`, see *Commentary targets*); the review's control, Netinah
  LaGer's `כמ"ש (לקמן פסוק י"ז) "ויסר מעלי רק את המות הזה"`, stays Exodus 10:17. The
  same evidence links Ohr Chadash's `בתרגום שלנו, שאמר (להלן פסוק טז) "ויאמר
  ממוכן", "הוא המן"`, the eighth review's control, to the Aramaic Targum to Esther
  1:16, which holds those words; it was unlinked.
- **A separate sentence.** Rule 2 read the words after the parenthesis past the
  sentence's end, and Hoffmann's `שנה שנה (עיין לעיל פסוק מ).` followed by a
  quotation of Genesis 1:1 was dropped as contradicted; it now reads the citing
  sentence, as rule 1 does, and the review's control `געלתים". (לקמן פסוק מד).`
  still reads the quotation before it. The acceptance test now adds this second
  kind of sentence as well (see *Paired complete-book replay*).
- **His promise after the address.** The short commentary's `וענית ואמרת (דבר' כו
  ה) ובמקומו אפרשנו` is Ibn Ezra on Deuteronomy 26:5 and its `הזכיר לא תבשל גדי (למטה
  כג יט) ועוד אבארנהו` its own 23:19 (see *Attribution*).
- **Stray chapters.** Netinah LaGer on Genesis had no verse positions because
  three of its chapters file notes past their verses; the check is per chapter
  now (see *Source position*), and its `(לקמן פסוק ל"ז)` in 27:29 is Genesis 27:37.

An independent review of the change found four errors before the final run, now
fixed and tested: `בכת"י` (a manuscript) read as Targum Jonathan; a bare `ת'`
(also four hundred) let one word of the writer's prose count as the Targum's; a
lone `יונתן` (Saul's son) named a Targum; and a promise after the address
overrode another writer named before it, or placed elsewhere (`ואבארנו בפרשת
בהר`). Reading every change of the replay against its target found three more:
Siftei Chakhamim's `כמו ומקצת אחיו (להלן מז ב)`, the verse in the writer's spelling,
matched Targum Jonathan, and its abbreviated `והי' אם` Onkelos's `ויהי אם`; without
a Targum named, evidence now needs a word Hebrew Tanakh never has. The alias
rule's library-wide decisions are unchanged (856 of 940).

### Review of the ninth version of this PR

A tenth review found explicit Targum references that still opened the Hebrew
verse, two addresses listed with their Targumim after them, two more promises of
Ibn Ezra's after the address, and a sentence that ended at `?` or `!` without the
rules seeing it; each is now tested in the books' own wording or the review's
controlled lines:

- **The Targum the writer names** (see *Commentary targets*). Netinah LaGer's
  `(לעיל ב' י"ד) ת' מדינחא` is Onkelos's `למדינחא` (a prefix letter; the old test
  that cited this line ran another verse, and the line itself is tested now),
  Yahel Ohr's `(דבר' כא יט) ותיוב"ע "לתרע בית דינא דבאתריה"` is Targum Jonathan on
  Deuteronomy 21:19, Karnei Ohr's `(שמ"ב יז כה) בתרגום "חלף"` Targum Jonathan on II
  Samuel 17:25, and its `(למטה כד נט) תרגם עפ"י הפשוט "ושלחו"` Onkelos on Genesis
  24:59. The review's control, Netinah LaGer's `(לעיל כ"ז י"ח) ת' "ואמר אבא"`, held
  by both Targumim, is Onkelos, Targum Jonathan when `תרגום יונתן`, `תרגום יוב"ע` or
  `ותיוב"ע` names him, and the verse under `תרגום ירושלמי`.
- **Addresses listed together.** Gur Aryeh on Genesis 24:62's four links are, in
  order, Onkelos on 20:1, Onkelos on 16:14, Genesis 20:1 and Genesis 16:14: `תרגום
  של` names the Targum at the first two, `כתיב` the verse at the others (one test
  reads all four). Netinah LaGer's `"ויכל לדבר אתו" (לעיל י"ז כ"ב) "כאשר כלה לדבר"
  (שם י"ח ל"ג) ... "ושיצי למללא"` is Onkelos on 17:22.
- **His promise as a comparison.** Ibn Ezra's `(למטה כב ב) כאשר אפרש` and `(דבר' לב
  ח) כאשר אפרש` are his commentary on Exodus 22:2 and on Deuteronomy 32:8 (see
  *Attribution*).
- **The sentence's end.** A sentence now ends at `?` and `!` as well: Siftei
  Chakhamim's `כדפריש' על רדו שמה (לעיל מב ב)` followed by `?` or `!` and a sentence
  holding Rashi's `ועשר` stays unlinked, as after a period. The alias rule's
  attribution reads only the citing sentence, as its other checks do: `וכן כתב
  (דבר' ו ג).` stays unlinked with `ושמעת ישראל ושמרת לעשות` in the next sentence,
  and is Deuteronomy 6:3 when that quotation follows in the sentence or after a
  colon.

An independent review of the change found five errors before the final run, now
fixed and tested: the choice between two Targumim counted the writer's prose
(`לפני חכמי העיר` against Jonathan's `חכימי`) and ignored a named Onkelos; a bare
`ת'` (four hundred) or a general `מתרגמים`/`המתורגם` made the Targum the work at
the address; a word quoted as the Targum's before the address was applied to
another verse; any `ירושלמי` near the address cancelled Onkelos; and the alias
attribution's sentence bound dropped a quotation after a colon. Reading the
replay's changes found Karnei Ohr's 2811, which an earlier draft had unlinked
because `תיוב"ע` stood further back than `ת"א`; the name nearest the parenthesis
decides now. Of the 14 changes against the ninth version, besides the review's
lines, Gur Aryeh's `שתרגם אונקלוס "יקריב לי במועדו" (ר' להלן כח, ב)` and Netinah
LaGer's `כמו שתרגם ע"פ "ויקרא שם בשם ה'" (לעיל כ"א ל"ג)`, `כמו שת' (לקמן פסוק י"ח)`,
`ולא ת' "טעון" כמ"ש (לקמן ל"ד ט"ו)` and `לא השמיטן המת' (לקמן פסוק ל')` are Onkelos on
the verse; the last but one reaches Onkelos through its verb `ויטעון`, but the
target, which renders the verse's `אלהיהם` as `טעותהון`, is the one the writer cites.
The alias rule's library-wide decisions are unchanged (856 of 940).

### Review of the tenth version of this PR

An eleventh review found a named Targum the engine did not consider, a Targum
quoted at the second of two addresses that moved the first, and Ibn Ezra's
promises decided by `אשר`/`כאשר`; it also found two of his promises missed. Each is
now tested with the review's controlled lines:

- **Targum Sheni.** `ויאמר ממוכן (להלן פסוק טז) בתרגום שני "ואמר ממוכן דהוא דניאל"`
  opened the first Targum on Esther, which says Memuchan is Haman: Sefaria tags
  Targum Sheni `targum`, and `תרגום שני` named nothing. It is Targum Sheni on 1:16
  now, Ohr Chadash's own line about Haman keeps the first Targum, and on books
  without a Targum Sheni `שני` after a Targum word names nothing.
- **The second address's Targum.** In `במקרא כתוב "בין קדש ובין שור" (לעיל כ, א)
  ותרגום של "בין קדש ובין ברד" (לעיל טז, יד) תרגומו "בין רקם ובין חגרא"` the first
  address is Genesis 20:1 again: words after the second address go to the first
  only under `בשניהם` or as the first of two quotations matched in order, never to
  an address given to Scripture (`במקרא`). The other way round, an Aramaic word
  quoted before `ובמקרא כתוב`, or before the previous address, no longer moves the
  next address to Onkelos. Gur Aryeh 1145 and Netinah LaGer 371 keep their links.
  The review's natural example, Divrei David's `בלתי היום (לעיל כ"א כ"ו) ותרגום שלו
  אלהין`, is Onkelos on Genesis 21:26.
- **What proves a promise.** Function words and the promise's own words no
  longer count (see *Evidence*). Ibn Ezra's `בהנחל עליון גוים (דבר' לב ח) כאשר אפרש`,
  which the review checked as correct, keeps his Deuteronomy 32:8, now because his
  commentary there opens with the words he quotes; so do `ובמקומו אפרשנו` and `ושם
  אפרשנו` in its place, which earlier went to the verse. Another subject with the
  same `אשר` and `כאשר אפרש` and no quotation stays the verse. The two missed
  promises are his: Ibn Ezra on Genesis 28:17's `"לא תקים לך מצבה אשר שנא" (דבר' טז
  כב), ובגעתי אל מקומו אפרשנו` (a comma after the parenthesis, and a placing
  phrase) is his Deuteronomy 16:22, and the short commentary's `דבק עם הבשר, בפ' לא
  תאכלו כל נבלה (דבר' יד כא) ובמקומו אפרשנו` his Deuteronomy 14:21 (`הבשר` read as
  `בשר`); each goes back to the verse when its subject is replaced.

An independent review of the change found five errors before the final run, now
fixed and tested: `שני` after a Targum word ("the second", "two of") made Targum
Sheni the only candidate on every book and dropped Onkelos; a word introducing
Scripture cut the Targum's own words before it (`ות"א "ונטל מתמן" על מה שכתוב (לעיל
כ, א)`, `על מה שקרא`, `שבמקרא`), so it now cuts only across a clause break; two
quotations in a row (`"ושיצי למללא" ו"כד שיצי למללא"`) were not read as a list;
`בשניהם` counted only as the first word (`ת"א בשניהם`); and 1716 had lost its correct
link. Function words are compared as written, since their skeletons are also
`אשור` and `היום`. Of the 4 changes against the tenth version, three are the
review's lines (Ibn Ezra on Genesis 1239, the short commentary's 1094, Divrei
David 829); the fourth, Siftei Chakhamim's `ומה שפירש גם כן ביום הששי (להלן פסוק כד)`,
is Rashi on Genesis 1:24 (`נפש חיה. שיש בה חיות`), the explanation it discusses.
It shared `חיות` and `שאין` with him before; its `וחיתו ארץ` now also meets his `על
הארץ` in the base form, an incidental word that lifts the verse from behind 73 of
Rashi's 1,072 verses on Genesis to behind 16 (the bar is 53).
The alias rule's library-wide decisions are unchanged (856 of 940).

## Limits

- Non-Sefaria books (Rabbeinu Yonah on Mishlei, Yeitev Lev, Chemdat Yamim) have
  no Sefaria context and remain unrecovered. They would need positions from
  their own headings, as `talmud_positions` does for dapim.
- One-word quotations, spelling variants of the quoted verse (`כנוקף`/`כנקף`)
  and divine-name abbreviations do not count as evidence for a verse. Against
  one, only a quoted word found in a single verse of the cited book counts.
- `(שם שם N)` after a recovered citation still needs the existing four-word
  proof; a weaker same-line proof was not added.
- A reference to another writer's explanation (Mechokekei Yehudah: `וכן פי' הח'
  ז"ל (למעלה ד יג)`) is linked to that writer's commentary only when the words
  beside it quote a commentary the source explains (rule 1), the clause names
  that commentary's writer, or a bare verb or `הח'` comes with evidence (see
  *Evidence*); otherwise it stays unlinked. A bare `וכן כתב`/`וכן יאמר` beside the
  address does not show where his words are. The evidence test is a ranking, not
  a proof: on control verses about one in fourteen passed, so a reference to the
  wrong verse of the right commentary can pass when that verse discusses the
  same matter. Siftei Chakhamim's `כדפריש' על רדו שמה` is left unlinked: its
  parallel discussion in Siftei Chakhamim itself, after the Re'em, is not chosen
  over the Re'em.
  The threshold was set on the books it decides in; twenty further books gave
  it nothing to decide (see *Books outside the replay*), so how it fares on
  other supercommentaries is unmeasured.
- A named writer is his commentary on the verse even when the clause places his
  words elsewhere, unless the verse is quoted as his example or reason (Gur
  Aryeh's `פירש רש"י דמצוה לעמוד משום "ועמדו שני האנשים" (לעיל יט, יז)`, Rashi on
  Yevamot, is the verse). The writer's own first-person reference (`פירשתי`,
  `כבר ביארתי`) is his commentary on the verse without evidence.
- A writer may name his commentary otherwise than Sefaria: Yahel Ohr's `וכן פי'
  הח' ז"ל בפי' הקצר (למעלה פ' א) "אל הר האלהים חורבה, ככה כתב משה"` reaches `Ibn Ezra
  on Exodus 3:1`, which holds those words; Sefaria's `Ibn Ezra HaKatzar on Exodus`
  does not.
- Which commentary a supercommentary explains comes from Sefaria's index, and
  for Gur Aryeh from an explicit table. Other supercommentaries whose index lists
  only the book of Tanakh are not known to explain anything.
  A first-person reference whose commentary cannot be located stays unlinked.
- The heading rule applies to the citations this change recovers. Aspaklaria
  lines under a commentator's heading whose citation Sefaria already resolved
  (`(ישעיה לח י)` under `רש"י`) keep their existing verse links: changing them is a
  separate decision about existing output.
- A commentator's line whose wording differs from his Sefaria text (an
  abbreviation such as Radak's `והשגח'`, or a paraphrase) is not linked at all.
- A quotation shorter than four words of another book does not contradict an
  address, and a quotation interrupted by `...` is read only as its runs.
- A verse quoted as the heading of another writer's explanation (`כדפירש"י גבי
  ...` outside a supercommentary on Rashi) is left unlinked with the attribution,
  although the verse itself is quoted; so is a translation the Targum on the verse
  does not hold in the words quoted (Gur Aryeh's `ומה שתרגם אונקלוס "או בנפש אדם
  אשר ימות" (ר' להלן יט, יג) 'בנפשא דאנשא'` is Onkelos on Numbers 19:13 now).
- A Targum is recognized by its words at the cited verse, or by a name governing
  the address (see *Commentary targets*). A translation the
  writer paraphrases, or quotes without quotation marks and without naming it
  (Netinah LaGer's `כמו (לקמן ל"ב ל"ב) ויזרח לו ודנח ליה`), stays the verse, and so
  does a Targum Sefaria lists on several books at once (Targum Neofiti, the
  Fragment Targum). A full address Sefaria itself resolved keeps its existing
  verse link (Netinah LaGer's `(דברים י"ז י"ז) ת' "ולא יטעי לבה"`): changing it is a
  separate decision about existing output; so does a `שם` Sefaria resolved, as in
  Netinah LaGer's `(שם י"ח ל"ג) ח' "ושיצי למללא, כד שיצי למללא"` (`ח'` for `ת'`),
  whose first address is Onkelos now and whose second stays Genesis 18:33. A word
  quoted as the Targum's before the address is read only as a rare word (Karnei
  Ohr's `עד "ויהי כי החל האדם" (למטה ו א) מתורגם "אדם" בר מן ג' דמתורגם "אנשא"` stays
  Genesis 6:1). The words that prove a promise are those of its sentence and
  heading: a promise whose subject is said further back in the paragraph needs a
  word of it there. A promise after the address that quotes the verse is his
  commentary there when it opens with the quoted words, whatever the sentence's
  subject: the promise is read as explaining them.
- Commentary targets for an attribution or a self reference are the commentary
  on the verse as a whole, not one of its paragraphs.
- The heading label of an incremental relink is computed from the whole book;
  the published line baseline gets the labelled fingerprints at the next full
  relink, which this change requires anyway.
- Ketonet Pasim's `מפזז ומכרכר (עי' שמ"ב ו, יד)` is also dropped: the words are
  16's, and 14 is only the same event.

## Fingerprint and rollout

Output-affecting: the registered `engine_src` transition requires a full relink
and library import. It must never be adopted as an output-neutral migration.
