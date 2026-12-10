# Construct own-chapter citations: PR #25 / issue #6778

`בפירקין דלעיל (דף כא.)` supplies a printed address in the source's
tractate, but does not by itself identify the cited work. Direction,
availability, candidate work and attribution still constrain recovery.

The independent review corrections are deliberately local to this construct
locator; `בפירקין לעיל` and ordinary relative addresses retain their rules.

- An immediately attached retrospective self-explanation, including
  `פירשתי דלא ...` and `פרישית לה`, identifies the commentary. The new
  ownership proof checks the entire visible clause against foreign works
  before upgrading the target. Coordinated, comparative, subordinate,
  prospective and sentence-separated predicates do not supply this proof.
- The library's Tosafot Zevachim 66a text, `בסוף פירקין דלעיל (דף סה:)
  פירשתי דלא ידעינן מנא ליה עיכובא בעולה`, targets Tosafot 65b under
  controlled NER inputs. The 36a `לכל הלשונות שפי' בפירקין דלעיל
  (דף כט.)` does not invent a Gemara target, regardless of whether the
  locator was tagged NAMED or RELATIVE.
- Coordination alone cannot erase an earlier author or tractate. A reset
  requires a new discussion predicate after the locator and validates the
  complete prefix (bounded to 64 words). Only a coordinated, known tractate
  immediately governing a completed discussion can be left behind, as in
  `ובגיטין פליגי ... ובפרקין דלעיל (...) איפליגו`. A second work, an
  unknown book or a writing predicate still vetoes the new recovery.
- The `למ"ד` discourse exception is local to this construct, with known
  commentary aliases still authoritative. Existing ordinary relative
  citations do not acquire this exception.
- A correct existing Gemara segment or own-commentary segment retains its
  precision. The printed daf never supplies a commentary segment number.
  Without independent self-ownership proof, an existing commentary at the
  printed address follows its legacy validation; the new address recovery
  cannot replace its work with Gemara.

`tests/test_own_chapters_attribution.py` exercises process_batch using the
repository's controlled NER/Ref fixtures: library examples, existing and
failed candidates, alternative NER classifications, long scope, availability,
HTML, niqqud, UTF-16 offsets and boundaries. The fixture disables the upstream
chapter-led retry because it does not implement RawRef cloning. Existing
chapter/relative/attribution suites cover those paths separately. CI's pinned
Sefaria CPU differential tests are also required in local qualification.

The local differential matrix compared 2,800 controlled cases per engine
against main `dc0c2ba`: two commentary sources, five locator forms, seven
prefixes, four suffixes, five candidate states and two NER classifications.
All existing emitted targets were retained, and both nonconstruct forms had
identical output. The 420 changes were additions on construct locators.
This is a bounded synthetic scope check, not a corpus recall measurement.

These checks are not a full-corpus replay or live-model qualification. They
do not re-establish the original PR's corpus counts. No published link payload
is changed by merging source code: a **full relink and library import** remain
required. The fingerprint review records the combined engine after PR #24;
the published baseline must not be adopted as output-neutral.
