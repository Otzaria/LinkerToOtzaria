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
- the words adjoining the parenthesis do not prove another candidate's verse
  better than the chosen one (at least two words, and more than the chosen one).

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
- **Target.** The cited verse. When the writer's own first-person explanation
  (`כמו שפרשתי`, `כבר ביארנו`, `התבאר אצלי`) directly precedes the address, no
  verse words adjoin it, and the commentary has text at that verse, the target is
  that commentary verse. The verse remains the ibid antecedent. Any other writer's
  explanation is not guessed.

Records carry `context_ref` and `relative_direction`; the consumer's existing
stale-context guard applies. Words adjoining the parenthesis are taken after
HTML tag removal, never from attributes, and not across another parenthesis.

## Validation

### Unit tests

`tests/test_tanakh_citation_6755.py` (22 tests, 22 subtests) uses controlled NER
parts and resolver candidates. It covers the reported line through
`process_batch`, the ambiguous-relative path and `parenthesized_address`, plus
every guard above with its negative case, including each error class the review
below found. The complete suite passes locally (921 passed, 24 skipped).

### Paired complete-book replay with the real model and resolver

Both the `origin/main` engine and this engine ran `process_book` on complete
books from the October lines snapshot. Each book used one identical recorded NER
response from the pinned gpu-server models and the production-patched Sefaria
resolver (`sefaria_patch=5eeed603b3102c66`, Mongo `sefaria`). Every record of the
two runs was compared by `(line, start, end)`.

Engine identities: baseline `link_books.py` SHA-256 prefix `e355a469c7b298ac`
(`origin/main`), candidate `4d86c18c0c6d1b66` (this branch). The books are the
affected Tanakh commentaries plus non-Tanakh books that use the colliding
abbreviations, and Talmud, Musar and philosophy controls.

| Book | Lines | Before | After | Full name | Relative | Following ibid | Removed/changed |
|---|---:|---:|---:|---:|---:|---:|---:|
| אבן עזרא על בראשית | 2,171 | 768 | 805 | 37 | 0 | 0 | 0 |
| אבן עזרא על שמות | 2,635 | 1,168 | 1,477 | 164 | 138 | 7 | 0 |
| אבן עזרא על ויקרא | 1,641 | 12 | 12 | 0 | 0 | 0 | 0 |
| אבן עזרא על במדבר | 1,811 | 5 | 5 | 0 | 0 | 0 | 0 |
| אבן עזרא על דברים | 1,872 | 3 | 3 | 0 | 0 | 0 | 0 |
| אבן עזרא על שמות; פירוש הקצר | 1,839 | 469 | 511 | 42 | 0 | 0 | 0 |
| גור אריה על בראשית | 2,251 | 1,225 | 1,371 | 0 | 146 | 0 | 0 |
| גור אריה על שמות | 1,548 | 1,348 | 1,415 | 0 | 67 | 0 | 0 |
| גור אריה על ויקרא | 1,360 | 1,064 | 1,119 | 0 | 55 | 0 | 0 |
| גור אריה על במדבר | 1,334 | 811 | 842 | 0 | 31 | 0 | 0 |
| שפתי חכמים | 9,028 | 1,140 | 1,268 | 0 | 128 | 0 | 0 |
| מחוקקי יהודה יהל אור | 28,304 | 2,345 | 2,713 | 155 | 211 | 2 | 0 |
| מחוקקי יהודה קרני אור | 5,439 | 1,791 | 1,964 | 70 | 102 | 1 | 0 |
| אור חדש | 1,131 | 1,174 | 1,223 | 0 | 49 | 0 | 0 |
| מצודת ציון על ישעיהו | 3,957 | 953 | 1,050 | 0 | 97 | 0 | 0 |
| מצודת ציון על איוב | 2,132 | 584 | 647 | 0 | 63 | 0 | 0 |
| רמב"ן על בראשית | 1,316 | 2,058 | 2,062 | 0 | 4 | 0 | 0 |
| רמב"ן על שמות | 960 | 2,214 | 2,223 | 0 | 8 | 1 | 0 |
| רש"י על בראשית | 3,141 | 774 | 774 | 0 | 0 | 0 | 0 |
| אור החיים על בראשית | 2,204 | 1,129 | 1,129 | 0 | 0 | 0 | 0 |
| מלבי"ם על בראשית | 2,301 | 84 | 87 | 0 | 3 | 0 | 0 |
| ראשית חכמה | 5,159 | 6,694 | 6,821 | 127 | 0 | 0 | 0 |
| אור לשמים | 704 | 1,659 | 1,678 | 19 | 0 | 0 | 0 |
| ערבי נחל | 3,539 | 2,236 | 2,249 | 13 | 0 | 0 | 0 |
| כתונת פסים | 1,604 | 2,047 | 2,065 | 18 | 0 | 0 | 0 |
| תולדות יעקב יוסף | 6,880 | 7,143 | 7,152 | 9 | 0 | 0 | 0 |
| מאירי על תהלים | 4,858 | 1,078 | 1,094 | 7 | 9 | 0 | 0 |
| רש"י על ברכות | 3,265 | 290 | 290 | 0 | 0 | 0 | 0 |
| תוספות על ברכות | 616 | 198 | 198 | 0 | 0 | 0 | 0 |
| דרך חיים | 1,814 | 2,083 | 2,084 | 1 | 0 | 0 | 0 |
| נצח ישראל | 1,036 | 1,481 | 1,481 | 0 | 0 | 0 | 0 |
| עקידת יצחק | 1,969 | 8,455 | 8,455 | 0 | 0 | 0 | 0 |
| **Total (32 books)** | 109,819 | 54,483 | 56,267 | 662 | 1111 | 11 | 0 |

"Following ibid" counts `שם` citations that now have a validated antecedent
(for example `(שם שם ו)` after a recovered `(למטה יז א)`); they pass the existing
ibid rules unchanged. Two relative additions target the writer's own commentary
(Ramban on Exodus 19:3, Malbim on Genesis 1:7).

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
through the real NER and resolver. Of 940 ambiguous ones, the rule decides 909
in 40 books: Deuteronomy 470, I Samuel 249, II Samuel 168, Numbers 22. In 726 of
them the words adjoining the parenthesis are in the chosen verse and in no
alternative (563 exactly, 163 after spelling normalization). None prove an
alternative. The other 183 carry no quotation; a sample of 30 was read and is
correct.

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
- A reference to the base commentator's explanation (Mechokekei Yehudah: `וכן
  פי' הח' ז"ל (למעלה ד יג)`) is not upgraded to that commentator, and without a
  verse quotation it stays unlinked.

## Fingerprint and rollout

Output-affecting: the registered `engine_src` transition requires a full relink
and library import. It must never be adopted as an output-neutral migration.
