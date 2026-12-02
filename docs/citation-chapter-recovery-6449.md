# Bounded chapter and address recovery for issue 6449

The producer now emits the three missing citations in the reported Tosafot on
Yevamot 16b:2:1 paragraph. This changes generated links and requires a **full
relink followed by a library import**. This PR does not change released v41 data.

## Recovery boundaries

The existing citation recovery path accepts an immediately adjacent parenthesis
only when it contains one complete, uniquely identified tractate alias and amud.
The extension is bounded to 16 spaces, 120 inner characters and one physical
line; another recognized citation owns any overlapping address. An adjoining
`ושם` remains a separate entity and is not included in the new anchor.

A shortened chapter name is usable only when it identifies one chapter inside
an independently known work and that chapter contains the printed address.
An opening locator such as `בריש שבועות` uses the work's actual first chapter.
Direction, source position, full address and chapter bounds remain necessary.

If the chapter lead and the adjacent parenthesis both print a tractate, their
canonical identities must agree before chapter lookup. For example,
`בריש שבועות (קידושין ד.)` is contradictory and is not reconstructed as either
tractate. Different aliases of the same tractate remain accepted. This check
applies whether NER absorbed the parenthesis or ended before it.

The complete nominal quotation suffix `דאיכא סתמא אחרינא` can bound the governing
clause only after chapter/address proof. Nearby named or partial work aliases,
governing writers, explicit self/author attribution, negation and following
commentary/DH qualifiers retain their vetoes. The existing discourse abbreviation
set is used only after the title trie supplies no match; no known alias is removed.
Already successful unambiguous, non-rebuilt references keep their exact segment
when both ends belong to that same proven amud and work. An incomplete address
returns before the new catalog lookup, preserving legacy parser behavior.

## Exact reported-line replay

The saved input is the public Sefaria source row at zero-based line index 200.
The original captured NER response was supplied to the unchanged recognizer
normalization/deserialization boundary; the real pinned resolver ran against the
retained private database. Raw resolver documents were unchanged from the
baseline diagnostic. Only producer recovery changed the emitted records.

| Target | Raw anchor | UTF-16 interval | Result |
|---|---|---:|---|
| `Kiddushin 66b` | `קדושין דף סו:` | 283–296 | preserved |
| `Kiddushin 75b` | `בפרק עשרה יוחסין (קידושין עה:` | 400–429 | recovered |
| `Yevamot 69b` | `לקמן בפרק אלמנה (דף סט:` | 865–888 | recovered |
| `Shevuot 4a` | `בריש שבועות (דף ד.` | 967–985 | recovered |
| `Bava Kamma 69b` | `ובמרובה (ב"ק סט:` | 987–1003 | preserved |

All five records have the same source hash, `ed93c5764f7a28dd`. The two previous
records were retained byte-for-byte. Canonical targets, stored-source offsets
and source hashes passed the real artifact validator. Yevamot 69b retains its
`below` direction and source context. There was one captured bulk request, no
single request, no live HTTP/NER or health request, and no unknown captured input.

The portable result is [the captured replay](validation/issue6449-captured-replay.json),
SHA-256 `fa2506018af269492a38d1a0125ca44e73195c366c2782c286091dc889a13228`. The compact
[validation proof](validation/issue6449-proof.json) binds the source, test inventory,
previous baseline witnesses, replay and cleanup hashes.

## Validation and limits

The baseline gate retained three exact missing-target failures and seven controls.
The final candidate gate passed all **266** focused/regression tests with zero
failures, errors or skips, including **20** new fixture methods. These unit cases
use explicit test doubles. The separate retained-database gate passed on the one
reported line; it did not reinstall dependencies, restore the database, rerun a
model or relink a complete book. The private database client and owned Mongo
process were closed, the temporary source/settings changes were restored and no
cleanup signals were needed.

Earlier diagnostic failures remain recorded separately. In particular, a positive
synthetic case with a nearby foreign work was corrected into a rejection control;
it did not prove the reported positive behavior. Explicit Rashi attribution keeps
its established commentary upgrade. The final positive oracle uses the original
reported context and preserves the existing attribution rules.

## Fingerprint and rollout

The source fingerprint is `engine_src=73870084481f2a3a` and the unchanged resolver patch
is `sefaria_patch=5eeed603b3102c66`. The semantic transition is registered in
`baseline/output_affecting_fingerprint_changes.json`. The output-neutral registry,
`baseline/snapshot_hashes.json` and `meta.json` are unchanged. The committed-blob
workflow contract must pass on the final commit before publication.

CI is `.github/workflows/ci.yml`, workflow **CI · Python test suite (not a build
stage)**, job **tests**, hosted Ubuntu with Python 3.12 and a 15-minute timeout.
It prepares the pinned CPU differential source and runs the full Python suite.
The local 266-case scope is not a claim that the full CI suite already passed.

## Open PR 20 integration

PR 20 (`46e4e482e1242661522f8d3dfbc41f9e59cf2de1`) changes Dicta/local-heading
ownership and overlaps `relative_clause_is_clear`. A future integration must retain
both keyword-only options, `allow_self=False` and `chapter_proof=()`, and keep the
local-self exception limited to its independently proved heading. Preserve its
BookKey/hash namespace, canonical artifact contract and exclusion of local-heading
targets from Bavli ibid history, together with this PR's chapter/address, writer,
entity-ownership and precision guards.

Union documentation and semantic registry entries, then compute a new combined
fingerprint. Neither separate fingerprint approves the combined source. Run both
feature suites on an actual integration. This is a static integration plan, not
a merge or a joint-runtime result.
