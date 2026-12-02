# Relative Dicta targets: issue 4901

Issue [Otzaria/otzaria#4901](https://github.com/Otzaria/otzaria/issues/4901)
contains three different owners for relative daf citations in one source line:
the author’s own commentary, Gemara, and explicitly named Tosafot. The Dicta
context is a line-count reference, so it cannot be passed to Sefaria as a known
commentary identity. A daf inferred from the printed headings establishes the
address; it does not establish which work owns that address.

## Ownership and target contract

The recovery path retains its context, printed-address, direction, candidate-work
and foreign-writer checks. An explicit self attribution additionally requires one
actual daf heading for that address in the source book. The heading must have a
unique content hash across that book and lie in the stated direction. Missing,
duplicate or contradictory evidence drops the citation. An explicit supported
commentary attribution resolves to its named Sefaria work. A neutral Gemara
quotation retains the base-work target. A local heading never seeds a Gemara ibid
antecedent.

Named commentary ownership does not prove the tractate. Before recovering a
non-Sefaria relative citation, the producer also checks the governing clause for
foreign tractates, foreign commentaries and explicitly governed unknown writers.
For example, `בגיטין כתבו התוספ' לעיל (ח:)` in a Yevamot commentary must not become
`Tosafot on Yevamot 8b`. A new punctuation-delimited clause ends that scope.

Schema version 1 keeps its existing fields and adds a versioned `target_ref`
namespace:

```
otzaria-heading:v1/<source_name>/<canonical_he_title>/<content_hash>
```

Both BookKey components use canonical UTF-8 percent encoding: only ASCII letters,
digits and `-._~` are unescaped, hex digits are uppercase, and spaces use `%20`.
This is not form encoding; a literal `+` is `%2B`. `content_hash` is the first 16
lowercase hexadecimal characters of SHA-1 over the exact UTF-8 heading content,
the existing artifact hash convention. There is no authoritative target line
index or database ID in this ref.

A local target must name exactly the record’s source BookKey and carry
`source_hash`, `context_ref` and `relative_direction`. The consumer resolves only
one matching actual heading in that exact current book, checks direction against
the source line, and retains the existing source-hash, context and anchor guards.
A heading in another book or another source is not evidence for this target.
Unknown versions and malformed encodings are not interpreted as Sefaria refs.

Opening the link starts at the heading. The consumer also writes a target-side
`link_range` through the last line before the next heading at the same or a higher
level, or through the book's last line. Nested subheadings stay inside the preview.
This range is derived from the current book, not serialized into the target ref.
An empty section needs no range row. A one-book heading cache bounds retained
content metadata; it does not materialize all corpus line content.

The shared 16-hex digest is a content identity within one exact book, with explicit
duplicate rejection; it is not a global identifier or an authenticity signature.

## Shared fixture and validation boundary

`tests/fixtures/issue-4901-relative-targets.json` is byte-identical to the consumer
fixture `generator/sefariasqlite/src/jvmTest/resources/linker/issue-4901-relative-targets.json`.
It contains the complete reported source line, all 245 heading lines, and all 13
lines of the target section (220–232; the next peer heading is 233) from:

- Repository: `Otzaria/otzaria-library`.
- Commit: `b51a108cbb20148e8b824c8295e89baa5dd19a8c`.
- Book: `DictaToOtzaria`, `ערוך לנר על יבמות`.
- Source line index: 352; source content hash: `1e471459fc25b582`.
- Source file SHA-256: `5f902a740f6c7616703f78fb389d2726502884dd7bf43fd67ed390a4d62e7dfb`.
- Local target heading: `<h2>דף ח:</h2>` at index 220, hash `d3547c64d6f3c753`.

The fixture’s `context_ref` is explicitly a constructed line-count context for
the miniature consumer database. It is not presented as a recovered production
snapshot value. The producer tests supply controlled NER spans and resolver
candidates and execute the real recovery and artifact code. They prove the
ownership/contract regression and negative cases, not model recall or a complete
production relink. With the reported candidates, the old producer emitted one of
the four expected records; the corrected path emits all four with separate
owners. Failed-candidate recovery is checked independently.

The consumer integration test imports these records into real miniature SQLite
databases in both content layouts. It checks source/target identity, visible
anchor coordinates, heading relocation, duplicate/changed/missing headings,
foreign source keys, stale source/context, wrong direction and stable link IDs.
It also verifies preview boundaries for real, nested, peer, parent and final-book
sections, and rejects duplicate source BookKeys.
The legacy Sefaria resolver and mixed-artifact import tests establish that an
older consumer omits an unrecognized namespace while still importing ordinary
Sefaria records. No production database is generated by these tests.

## Rollout

1. Deploy the SeforimLibrary consumer that recognizes `otzaria-heading:v1`.
2. Deploy this producer. Older producer artifacts remain accepted by the new
   consumer. An old consumer safely omits new local refs, so it does not provide
   the complete fix even though the rest of the import continues.
3. Perform a **full relink** and the library’s LINKER import in the normal release
   pipeline. Unchanged source text can now produce different targets, so this is
   an output-affecting fingerprint change; it must never use an output-neutral
   baseline migration. The approved change entry records the exact fingerprint.

Merging the code alone does not regenerate the published library. This change
does not run a production relink, publish a library, or claim a corpus-wide recall
measurement.
