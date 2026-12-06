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
- the citation stands inside a short parenthesis or bracket of its own (Sefat
  Emet's running `במד' ג' מתנות` is "במדרש, שלש מתנות", not Numbers 3);
- the words adjoining the parenthesis do not prove another candidate's verse
  better than the chosen one (at least two words, and more than the chosen one);
- no quotation beside the parenthesis contradicts the printed address (see
  *Contradicting quotations* below);
- the clause before it does not hand the citation to a writer (see
  *Attribution* below).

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
  schema node is titled by (Siftei Chakhamim, Mechokekei Yehudah).
- **Source position.** Chapter and verse come only from levels Sefaria labels
  `Perek`/`Pasuk`. An `Integer` level is never read as a verse: in Mechokekei
  Yehudah it is a note number.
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
  address, as in rule 1.
- **Target.** The cited verse. When the writer's own first-person explanation
  (`כמו שפרשתי`, `כבר ביארנו`, `התבאר אצלי`, Ramban's `כאשר אמרנו`) precedes the
  address, his commentary on that verse is meant: it is the target when it has
  text there, and otherwise nothing is linked. The verse remains the ibid
  antecedent. Another writer's explanation is never guessed (see *Attribution*).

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
- the run is not in the cited verse, occurs at most three times in Tanakh, and
  occurs in a verse of the cited book;
- that verse explains the quotation better than the cited verse: the words of
  the quotation it shares, each weighted by its rarity in Tanakh, outweigh the
  cited verse's. `ויאמר להם פרו ורבו וכבשה (לעיל א, כח)` stays Genesis 1:28,
  although its first four words are 9:1's; `בעלותי ההרה לקחת שני לוחות האבנים
  (דבר' ט ט)` stays 9:9, although `שני לוחות האבנים` is 9:10's;
- the other side of the parenthesis does not quote the cited verse (two words
  or more). Ibn Ezra's `אתה עובר היום (דבר' ט א)` is followed directly by the next
  quotation, of 29:27, which has its own citation.

A quotation from another book is left to the candidate veto of rule 1; Ibn
Ezra's `ומשה אמר לא תחמד אשת רעך (דבר' ה יח)` quotes Exodus's wording of
Deuteronomy's verse. Without the complete corpus nothing can be ruled out, and
the citation is not accepted. A missing quotation is not a contradiction: an
address with no quotation beside it is accepted on its printed numbers, as every
unambiguous citation already is.

### Attribution (`_citation_attribution`)

The clause before the parenthesis (from the last bracket or sentence mark), less
the words that quote the cited verse, is read for its last six words. The
citation is another writer's explanation, which the verse does not hold, when
they contain `פירש"י` or a bare third-person `פירש` (a supercommentary's Rashi), or
both a commentator (`רש"י`, `רמב"ן`, `ראב"ע`, `הח'`, `המפרשים`, `אבן עזרא`, …) and a verb
of explaining (`פירש`, `פי'`, `כתב`, `הביא`, `ביאר`), and no `כתיב`/`שנאמר`/`הכתוב` follows
them. Examples: Mechokekei Yehudah's `וכן פירש"י ז"ל (דבר' יא ל)`, and Gur Aryeh's
`וכמו שפירש רש"י אצל "ועלית אתה ואהרן" (להלן יט, כד)`, where the verse words are
Rashi's heading. A name alone is not enough: `והקשה הרא"ם שהרי כתיב ... (ר' לעיל כד,
מט)` cites the verse. Neither is a verb alone: Gur Aryeh's `שכן כתב (לעיל ז, יז)` is
Scripture writing, Ibn Ezra's `ופי'` is "its meaning", and `לפרש` is the writer's own
reading. Neither rule links another writer's explanation. A first-person verb
among the last four words is the writer's own explanation: rule 2's target,
and never linked by rule 1.

### Ibid after a recovered citation (`continues_recovered_citation`)

Sefaria's private ibid history never saw a recovered citation. Right after a
recovered `(למעלה יב טו)` it can still read `(שם שם יח)` from an older Exodus 21
citation, as Exodus 21:18. When the preceding citation was recovered by these
rules and Sefaria resolves a following `שם` in the same book, every section the
`שם` does not print must be the recovered verse's; otherwise Sefaria's reading
is discarded and only the existing quotation proofs may link it. The recovered
verse is part of the ibid checkpoint state (schema 5), so the result does not
depend on batch boundaries.

Records carry `context_ref` and `relative_direction`; the consumer's existing
stale-context guard applies. Words adjoining the parenthesis are taken after
HTML tag removal, never from attributes, and not across another parenthesis.

## Validation

### Unit tests

`tests/test_tanakh_citation_6755.py` (47 tests, 61 subtests) uses controlled NER
parts and resolver candidates. It covers the reported line through
`process_batch`, the ambiguous-relative path and `parenthesized_address`, plus
every guard above with its negative case, including each error class the review
below found; each guard's test was confirmed to fail with the guard disabled.
The complete suite passes locally (946 passed, 24 skipped).

### Paired complete-book replay with the real model and resolver

Both the `origin/main` engine and this engine ran `process_book` on complete
books from the October lines snapshot. Each book used one identical recorded NER
response from the pinned gpu-server models and the production-patched Sefaria
resolver (`sefaria_patch=5eeed603b3102c66`, Mongo `sefaria`). Every record of the
two runs was compared by `(line, start, end)`.

Engine identities: baseline `link_books.py` SHA-256 prefix `e355a469c7b298ac`
(`origin/main`), candidate `64b0912e0cc0710e` (this branch). The books are the
affected Tanakh commentaries plus non-Tanakh books that use the colliding
abbreviations, and Talmud, Musar and philosophy controls.

| Book | Lines | Before | After | Full name | Relative | Following ibid | Removed/changed |
|---|---:|---:|---:|---:|---:|---:|---:|
| אבן עזרא על בראשית | 2,171 | 768 | 804 | 36 | 0 | 0 | 0 |
| אבן עזרא על שמות | 2,635 | 1,168 | 1,483 | 161 | 147 | 7 | 0 |
| אבן עזרא על ויקרא | 1,641 | 12 | 12 | 0 | 0 | 0 | 0 |
| אבן עזרא על במדבר | 1,811 | 5 | 5 | 0 | 0 | 0 | 0 |
| אבן עזרא על דברים | 1,872 | 3 | 3 | 0 | 0 | 0 | 0 |
| אבן עזרא על שמות; פירוש הקצר | 1,839 | 469 | 510 | 41 | 0 | 0 | 0 |
| גור אריה על בראשית | 2,251 | 1,225 | 1,372 | 0 | 147 | 0 | 0 |
| גור אריה על שמות | 1,548 | 1,348 | 1,417 | 0 | 69 | 0 | 0 |
| גור אריה על ויקרא | 1,360 | 1,064 | 1,118 | 0 | 54 | 0 | 0 |
| גור אריה על במדבר | 1,334 | 811 | 846 | 0 | 35 | 0 | 0 |
| שפתי חכמים | 9,028 | 1,140 | 1,271 | 0 | 131 | 0 | 0 |
| מחוקקי יהודה יהל אור | 28,304 | 2,345 | 2,696 | 136 | 213 | 2 | 0 |
| מחוקקי יהודה קרני אור | 5,439 | 1,791 | 1,957 | 62 | 103 | 1 | 0 |
| אור חדש | 1,131 | 1,174 | 1,222 | 0 | 48 | 0 | 0 |
| מצודת ציון על ישעיהו | 3,957 | 953 | 1,052 | 0 | 99 | 0 | 0 |
| מצודת ציון על איוב | 2,132 | 584 | 647 | 0 | 63 | 0 | 0 |
| מצודת ציון על תהילים | 3,490 | 616 | 669 | 0 | 53 | 0 | 0 |
| רמב"ן על בראשית | 1,316 | 2,058 | 2,062 | 0 | 4 | 0 | 0 |
| רמב"ן על שמות | 960 | 2,214 | 2,222 | 0 | 7 | 1 | 0 |
| רמב"ן על דברים | 743 | 1,204 | 1,206 | 0 | 2 | 0 | 0 |
| רש"י על בראשית | 3,141 | 774 | 774 | 0 | 0 | 0 | 0 |
| אור החיים על בראשית | 2,204 | 1,129 | 1,129 | 0 | 0 | 0 | 0 |
| מלבי"ם על בראשית | 2,301 | 84 | 87 | 0 | 3 | 0 | 0 |
| ראשית חכמה | 5,159 | 6,694 | 6,817 | 123 | 0 | 0 | 0 |
| אור לשמים | 704 | 1,659 | 1,676 | 17 | 0 | 0 | 0 |
| ערבי נחל | 3,539 | 2,236 | 2,247 | 11 | 0 | 0 | 0 |
| כתונת פסים | 1,604 | 2,047 | 2,064 | 17 | 0 | 0 | 0 |
| תולדות יעקב יוסף | 6,880 | 7,143 | 7,152 | 9 | 0 | 0 | 0 |
| מאירי על תהלים | 4,858 | 1,078 | 1,095 | 7 | 10 | 0 | 0 |
| שפת אמת | 8,941 | 220 | 220 | 0 | 0 | 0 | 0 |
| רש"י על ברכות | 3,265 | 290 | 290 | 0 | 0 | 0 | 0 |
| תוספות על ברכות | 616 | 198 | 198 | 0 | 0 | 0 | 0 |
| דרך חיים | 1,814 | 2,083 | 2,084 | 1 | 0 | 0 | 0 |
| נצח ישראל | 1,036 | 1,481 | 1,481 | 0 | 0 | 0 | 0 |
| עקידת יצחק | 1,969 | 8,455 | 8,455 | 0 | 0 | 0 | 0 |
| **Total (35 books)** | 122,993 | 56,523 | 58,343 | 621 | 1188 | 11 | 0 |

"Following ibid" counts `שם` citations that now have a validated antecedent
(for example `(שם שם ו)` after a recovered `(למטה יז א)`); they pass the existing
ibid rules unchanged. Six relative additions target the writer's own commentary
(Ibn Ezra on Exodus 20:19, Gur Aryeh on Shemot 21:10, Ramban on Genesis 1:4,
Ramban on Deuteronomy 2:10 twice, Malbim on Genesis 1:7).

Timing: ten books were also run a second time on the baseline engine in the
same process, so that noise can be told from cost. Over those ten books the
baseline took 706.8 s and this engine 728.2 s (+3%); single books moved between
−6% and +27% against a baseline whose own two runs differed by up to 24% (Ibn
Ezra on Exodus: 19.8 s and 24.6 s). A profile of Gur Aryeh on Genesis puts the
new code at about 1.5 s of 42 s, plus a one-time build of the Tanakh index
(about 3 s per process); the rest is the resolver.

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
through the real NER and resolver. Of 940 ambiguous ones, the final rule decides
864 in 39 books: Deuteronomy 444, I Samuel 236, II Samuel 163, Numbers 21. In 727
of them the words adjoining the parenthesis are in the chosen verse and in no
alternative (564 exactly, 163 after spelling normalization). None prove an
alternative. The other 137 carry no quotation; a sample of 30 was read and is
correct. The 54 that the first version also decided and the final one does not
were all read: 35 misprinted addresses and 16 attributions to another writer,
rightly dropped, and three correct links listed under *Limits*.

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

The final run also stopped on one line: `(לקמן פ״ט)` in Isaiah named a chapter
past the end of the book and Sefaria raised. A chapter that does not exist is
now no reading, with a test.

The final complete-book run above uses exactly the committed code, after these
fixes.

## Limits

- Non-Sefaria books (Rabbeinu Yonah on Mishlei, Yeitev Lev, Chemdat Yamim) have
  no Sefaria context and remain unrecovered. They would need positions from
  their own headings, as `talmud_positions` does for dapim.
- One-word quotations, spelling variants of the quoted verse (`כנוקף`/`כנקף`)
  and divine-name abbreviations do not count as evidence.
- `(שם שם N)` after a recovered citation still needs the existing four-word
  proof; a weaker same-line proof was not added.
- A reference to another writer's explanation (Mechokekei Yehudah: `וכן פי' הח'
  ז"ל (למעלה ד יג)`) is not linked to that writer's commentary; it stays unlinked.
  A first-person reference whose commentary cannot be located (Or Chadash's
  `כי לעיל בארנו אצל (למעלה ג, ב)`) stays unlinked too.
- The guards reject six correct links of the final run, all previously added by
  the first version; none produces a wrong link:
  - two quotations that run across two verses, cited by the second (Reshit
    Chochma's `(שמ"א יא, ז) ותצלח רוח אלהים ... ויקח צמד בקר`; Arvei Nachal's
    `... ואולם ניאצת את אויבי ה' (שמ"ב יב, יג)`);
  - Reshit Chochma's `ועפר בעפר (שמ"ב טז, יג)`, where the next clause quotes 16:10;
  - Or LaShamayim's `ובזה פירשנו הפסוק (שמ"א ג, ג)`, where the explained verse
    itself is meant;
  - Mechokekei Yehudah's `כאשר צוך ד' אלהיך (דבר' ד כג)`, where the phrase is
    rarer elsewhere than in 4:23;
  - a verse cited inside a quoted Ramban (`וכן פי' הרמב"ן וז"ל "... (למטה לט לא)`),
    read as attribution.
- Ketonet Pasim's `מפזז ומכרכר (עי' שמ"ב ו, יד)` is also dropped: the words are
  16's, and 14 is only the same event.

## Fingerprint and rollout

Output-affecting: the registered `engine_src` transition requires a full relink
and library import. It must never be adopted as an output-neutral migration.
