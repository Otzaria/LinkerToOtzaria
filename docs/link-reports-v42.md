# v42 link reports: engine fixes and validation

User reports against seforim.db v42 (wrong, missing and imprecise LINKER
links) were traced to general engine causes. Every fix is a rule in
`src/link_books.py`; no target is hand-edited. Precision comes before
recall: when the evidence is not decisive, a rule keeps the production
target (usually a whole daf/amud/chapter) instead of guessing.

## Rules

### Tanakh addresses (`tests/test_v42_tanakh_dots.py`)
- `dotted_tanakh_addresses`: a dot inside a numbered part (`(במדבר ה. כ.)`)
  broke chapter/verse parsing; the address is retried without the dots.
- `torah_qualifier_strip`: `עה"ת` / `בחומש` / `על התורה` after a Torah
  commentator is removed before resolving, and `_split_torah_commentary`
  joins a split commentator/address pair.
- `_accepts_rewritten` accepts a retried address only when every reading
  keeps the printed order: chapter first, verse second. `פט"ו` (verse 15)
  is never read as a chapter.
- A commentary completed through a stripped qualifier leaves the ibid
  history exactly as production did (reset), so a later `שם` cannot latch
  onto the commentary.

### False-positive guards (`tests/test_v42_fp_guards.py`)
- `definite_parasha_misread`, `is_discourse_abbreviation_daf`,
  `parenthesis_owner_ref` (with the bold list-topic exception) and
  `work_governed_parasha_ref`. Together they drop the reported wrong links
  (e.g. B.12, B.14, B.15, B.19).

### Rashi / Tosafot dibbur hamatchil (`tests/test_v42_commentary_dh.py`)
- `commentary_dh_citation` resolves `תוד"ה`, `ד"ה`, `לתוס'`, `בשמעתין`
  and commentator-earlier-in-sentence forms to the segment whose DH
  matches, through `_with_commentary_dh_retry`. A link is emitted only when
  the DH is found in the cited daf.
- `yam_shel_shelomoh_ref`: `יש"ש [חולין פ"ה ט]` style addresses.

### Quotation evidence (`tests/test_v42_quote_evidence*.py`)
The words the author quotes after (or, for a bold lemma, before) the
address are compared with the target text.
- **Corrections:** a sibling or untitled `שם` is corrected when the
  quotation proves another segment (`quote_sibling_ref`). A chapter-led
  citation is corrected when the chapter contradicts the printed daf
  (`quote_proven_chapter_daf`). A Shulchan Arukh commentator gets the
  proven seif (`quote_code_commentary_ref`).
- **Narrowing** (`quote_narrowed_target`, display only; the daf stays the
  ibid antecedent): a whole daf/amud narrows to the quoted segment, or to
  two segments when the quotation crosses them. It stays whole when any of
  these holds:
  - a rival run in the same amud, or in the neighbouring amudim, is as
    strong as the chosen one;
  - the best run starts on the previous or next amud;
  - the words before the citation (cut at the sentence, the bold heading
    excluded) prove another segment, including a neighbour, when the
    after-text is closed by a following `(שם …)`;
  - the lemma is a verse fragment;
  - a run swallowed a negation in a gap, or has a negation on one side
    only (polarity veto), and is weak (score ≤ 5) or leads every other
    segment by less than 3 (PR #27 review: Eruvin 37b:6 "שחילל" for the
    writer's "לא חילל", 8 against 37b:4's 6).
- **Mishnah chapter as Bavli** (`mishnah_chapter_as_bavli`, display only):
  `בפ"X ד<מסכת>`, read by Sefaria as a Mishnah chapter, links to the Bavli
  chapter, found by its printed name. It keeps the Mishnah when:
  - `תנן` / `דתנן` / `ששנינו` / `משנה שלימה` governs the address;
  - the address belongs to the Rambam or to a self-reference;
  - `ירושלמי` appears in the clause, or the previous list item is
    Yerushalmi;
  - the book is a Mishnah or Yerushalmi commentary, recognised by title
    with ה/ל/ב prefixes.

## Validation

- **Unit and `process_batch` tests:** 1235 tests. Every guard has
  real-text tests that fail on the code before it.
- **Reported cases:** re-run live (patched resolver + NER).

  | Report | Production target | Now |
  |---|---|---|
  | B.1 | Berakhot 38a | Berakhot 38a:16 |
  | B.2 | no link | Shabbat 118a:8 |
  | B.6 | Offerings for Unintentional Transgressions 6:6 | Forbidden Intercourse 6:6 |
  | B.9 | no link | Tosafot Niddah 18a:7:1 and Siftei Kohen YD 371:1:1 |
  | B.10 | no link | Tosafot Niddah 18a:7:1 |
  | B.11 | no link | Tosafot Ketubot 9a:3:2 and Tosafot Chullin 68a:11:1 |
  | B.16 | Eruvin | Sukkah 14b and Sukkah 9 |
  | B.17 | Exodus 1:1-6:1 | Gur Aryeh on Shemot |
  | B.18 | Mishnah Pesachim 1 | Pesachim 2a:1-21a:7 |
  | B.12, B.14, B.15, B.19 | wrong targets | removed |
  | A.1 (Izehu Mekoman, dotted verses) | 24 of 197 | 156 of 197 |

- **Independent reviews** judged every difference against the Sefaria
  target text and the source sentence. Each used a fresh, seeded,
  stratified random library sample: 120 books, one 60-line window each.
  - *Sample 1* (seed 20261211, 7,061 lines):
    - added 35/35, removed 1/1 (a production error);
    - non-narrowing changes 34/37 correct, the other 3 equal to
      production;
    - narrowing: 199/200 in the random draw.
    - The four wrong narrowings found here were fixed: parallel baraita,
      content-before-citation, verse lemma.
  - *Sample 2* (seed 20261212, 6,871 lines): the delta of the fixes was
    checked. One new wrong narrowing, in the content-then-citation style,
    was fixed by the `(שם …)`-closure guard.
  - *Sample 3* (seed 20261213, 6,680 lines), all 525 differences:
    - added 69/69;
    - changed-other: 6 correct, 4 wrong in both engines;
    - narrowing: 441/444, and 200/200 in the random draw.
    - Production-error removals: 1 production error removed, 1 plausible
      production link lost.
    - The 2 wrong narrowings and 1 borderline one all swallowed a
      negation. The polarity veto now reverts them.
  - *Final guards (monotone):* the negation veto and the Yerushalmi guard
    were checked mechanically on all three samples, the earlier QA sets
    and the reported cases. Every change against the previous head reverts
    a target to production (or widens one to its containing chapter). No
    link is added, removed or moved to another segment. The cost is about
    10 to 14 correct narrowings per sample that revert to the whole page.
  - *Polarity lead (PR #27 review):* on the reviewer's scan of 7,413
    whole-amud citations into five tractates (1,928 narrowings), the lead
    rule reverts 7 narrowings to the amud: the reported wrong one and 6
    correct ones. On the judged samples 1 and 3 it reverts 1 of 771 (correct).
    Vetoing every flipped run would also revert the other 78 flipped
    narrowings of the scan and 22 correct ones in the samples.
- **Performance:** CPU time within +14% of production on the samples
  (the final guards are neutral).

## Not fixed (by design or out of scope)

- **B.8** `רש"י ר"פ הרואה`: the evidence cannot decide the target.
- **B.17b** Derech Chaim: no author metadata.
- **B.3** (no location given) and **B.4** (internal `לקמן`).
- **Missing books:** Gesher HaChaim, Chazon Ish EH. They are absent from
  every source.
- **LINKER targets** are Sefaria-indexed works only, so Penei Meirot
  cannot be a target.
- **Sefaria-file (OTHER) and Meiri coverage issues** belong to
  SeforimLibrary, not to this engine.
- **`יש"ש` addresses** that print a wrong siman are linked as printed.

Output-affecting: full relink and library import required.
