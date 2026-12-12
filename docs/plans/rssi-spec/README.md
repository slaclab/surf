# RSSI specification recovery and drafting

## Goal and branch

Recover archived RSSI source material and produce a reviewable wire/behavioral
specification with explicit compatibility decisions and regression traceability.
Worktree: `/Users/bareese/surf-rssi-spec`; branch: `rssi-spec`.
Base: refreshed `origin/pre-release`,
`e4f7b2b1438978c041fe5a8e78e56dd2273078ff`.
The initial worktree was briefly created from the RX branch, then corrected
while clean, before any documentation edits, as explicitly requested.

VS Code's add-folder command was issued and its workspace status lists both
`surf` and `surf-rssi-spec`. No other worktree or application settings were
changed by this task.

## Scope and status

The [2026 RSSI change report: SURF RTL and Rogue](../rssi-2026-report/report.md)
compares each repository's January 1 `main` with its December 8 release snapshot.
It includes a management summary, component details, pending fixes, and the
connections between endpoint changes. The SURF issue inventory and Rogue PR
review have the scope stated in the report. This implementation history is
separate from the protocol contract.

The [2026-12-08 source and editorial review](review-2026-12-08.md) is complete.
It confirms the core encoding and identifies behavioral completion blockers,
implementation differences, and suggested prose/pagination improvements.
The review improvements and sentence/punctuation pass are committed as
`53d8095e0` on `docs/rssi-spec`. Revision 0.4 has 39 named rules and nine open
questions. Its HTML/PDF editions passed the checks recorded below. The draft
remains incomplete as a protocol contract until the outstanding decisions are
resolved. Proposed resolutions do not imply implementation agreement.

The active follow-up is the [additional protocol design work](design-followup.md)
requested on 2026-12-08: sequence lifetime, BUSY recovery, and handshake recovery.
That plan records candidate approaches, dependencies, and closure evidence.
The candidates remain proposals. Capturing them does not adopt protocol changes
or start implementation experiments.

The [open-question explorations](open-question-explorations.md) collect the
Q-01 through Q-03 discussions and the subsequent source analysis of Q-04 through
Q-09 in one document. Each question has code/source evidence, a recommendation,
and the evidence needed for resolution. All nine questions remain open.

[Q-01](open-question-explorations.md#q-01-checksum-disabled-operation) awaits the
user's consultation with the original authors. The revised
[Q-02 recommendation](open-question-explorations.md#q-02-asymmetric-capacity-negotiation)
treats directional receive limits as the inherited baseline pending clarification
of an intentional RSSI departure. Q-03/Q-08 supply the sequence and admission
assumptions needed by the BUSY and handshake designs. No proposed rule has been
adopted by recording these explorations.

Style decisions were accepted on 2026-12-08 and recorded before the specification
revision. Earlier progress entries below retain their checkpoint-specific status.
Protocol-only documents live under `protocols/rssi/spec/`; implementation
comparisons/test mappings live under `protocols/rssi/engineering/`; archived
source material lives under `protocols/rssi/references/`. The module README
links these areas. No RTL, Rogue code, test behavior, manifests, or CI configuration
changes have been made in this task. No simulation or live interoperability
tests have run.

- Recovered 33 original source artifacts byte-for-byte from local `rssi-tests`
  at `b1d43434ec20f5cf1de7095dc8062ac5884daef1`; manifest records hashes and paths.
- Read the archived HTML, extracted Word text, checked the SYN diagram, and
  compared the base SURF implementation and local clean Rogue source at
  `11836b029963054c345b5827f31d962a56890742`.
- Drafted byte/bit layouts, segment grammar, checksum vectors, parameter and
  handshake rules, modular sequencing/ACKs, retries, BUSY, keepalive,
  reset/reconnect, invalid input and adapter obligations, each with stable IDs.
- Recorded compatibility differences and a requirement-to-test
  map. The document is a review draft, not a conformance certificate.

## Decisions

Use the permanent protocol directory for source archives rather than burying
them in disposable task notes again. Preserve historical bytes and label stale
expectations. Reconcile DATA+BUSY and ACK-based keepalive with maintained
contracts. Keep uncertain zero-value policies, retry counting, software codec
differences, and reverse roles explicit instead of inventing agreement.

At the user's direction, the protocol documents contain no implementation
names, source revisions, code symbols, test-framework references or platform
restrictions. Endpoint behavior, byte-based limits, and negotiated timeout
units define the protocol. Engineering notes retain the concrete deployment
test configuration and implementation evidence outside the specification.
Revision 0.4 retains nine implementation-independent protocol questions, with
39 requirement IDs and six byte vectors. The original 36 IDs remain stable.

The baseline lacks PR #1456 RX hardening, so later RX passing results must not
be attributed to this branch. Source-derived Rogue differences include the
one-byte connection-ID codec, a second-fold checksum edge, segment allocation,
ACK range processing, retry counting, and server-role behavior; no software
bug fix or live reproduction is claimed here.

## Validation

Open-question exploration checkpoint (2026-12-08): all nine questions have an
investigation in the consolidated document. All 67 local link uses across that
document, this index, and the design follow-up resolve. Question headings, code
fences, prose punctuation, and whitespace checks pass. The superseded standalone
Q-02 note has been removed and its references updated. This follow-up changes
planning documents only, with no simulation or interoperability tests run.

Initial recovery checkpoint (historical):

- All 33 recovered artifacts match their recorded SHA-256 digests.
- Initial draft: all 58 local links/anchors in seven maintained Markdown files resolved;
  code fences and whitespace checks pass. Historical sources remain verbatim.
- All 36 requirement IDs are unique and appear in the verification map.
- All six checksum vectors match independent arithmetic and the existing SURF
  wire oracle. The Rogue single-fold source expression produces the different
  checksum recorded in C-05 for the boundary vector.
- Git diff/whitespace checks pass. The only modified tracked file is the RSSI
  README; additions are the permanent spec/archive and this task plan.
- HEAD and origin/pre-release both remain
  `e4f7b2b1438978c041fe5a8e78e56dd2273078ff`; no commits were made.

The scratch checker is `/tmp/check-rssi-spec.py`. No simulation was run for
these documentation-only changes. No real Rogue codec, FPGA timing, or
interoperability test has been executed in this task.

## Next steps

Work through [the three design follow-ups](design-followup.md), starting with
sequence lifetime and receive admission because the other mechanisms depend on
them. Use the [consolidated explorations](open-question-explorations.md) for the
evidence and candidate choices. Obtain author input on checksum-disabled intent
and asymmetric capacities, then resolve the remaining common-profile choices
with both implementation owners. For each decision, prepare normative wording,
a distinguishing example, and a focused verification case before closing its
open question.

Then turn the vectors and requirements into permanent tests, add real Rogue/RTL
pairing below RSSI, and perform checked KCU105 stress acceptance. Keep protocol
decisions, implementation fixes, and measured conformance evidence distinguishable.

## Implementation-independent revision

Moved compatibility and test mappings out of `spec/` into `engineering/`,
and the intact source archive into sibling `references/`. Rewrote the protocol
text and index in endpoint terms; removed firmware buffer-size restrictions,
fixed deployment time units, AXI/SSI signals, implementation bugs, and source
history from the specification. Protocol open questions remain in `spec/`.
Revised-layout validation passed: 67 local links/anchors across nine maintained
Markdown files, all 33 archive hashes, all 36 unique/mapped requirement IDs,
and all six byte vectors. A scan of every file under `spec/` found no SURF,
Rogue, AXI, FPGA, test-framework, or implementation-class references. No RTL
or executable test changes were made.

## Formatting evaluation (2026-12-07)

User requested discussion before choosing the RSSI document format, with the
previous PGP4 spec as a preferred example. Inspected local and remote-tracking
`pgp4-spec` at `b863a909a9eb5f22236b582496a6ff9cce7b4f89`; both match.
Relevant files on that branch:

- `protocols/pgp/pgp4/spec/pgp4.md`: final document uses numbered sections,
  narrative normative prose, exact field tables, explanatory SVG figures,
  worked examples, glossary and appendices.
- `docs/protocol-specs/`: shared style guide, template, and screen/print CSS.
- `scripts/render_protocol_spec.sh` and `render_protocol_pdf.sh`: Pandoc
  standalone HTML with embedded assets; browser-based PDF rendering.
- Protocol-local Makefile exposes HTML/PDF outputs under ignored `build/specs`.

The finished PGP4 document and handoff explicitly prefer narrative prose over
RFC keywords; the generic STYLE/TEMPLATE files still mention MUST/SHOULD.
Follow the finished document when evaluating the user's preferred style.
PGP4's implementation-first authority and implementation appendices must not
be transferred to the implementation-independent RSSI specification.

Recommendation for discussion: use the PGP4 presentation and narrative
structure, keep unobtrusive stable rule IDs for test traceability, and add
RSSI-specific state/event/action and timer tables. Keep one normative location
for each rule, with diagrams/examples explicitly explanatory. Alternatives
are RFC-inspired requirement clauses or a requirements catalog. No style
choice has been accepted and no RSSI specification content was changed during
this evaluation.

Rendered the original PGP4 document and two RSSI keepalive style excerpts in
`/tmp/rssi-format-review/pgp4.html` and
`/tmp/rssi-format-review/rssi-style-options.html`. Checked titles, embedded CSS,
all seven original SVG figures, and internal navigation. No renderer or
framework files were imported into this branch; no software was installed.

## Accepted style and constructed editions (2026-12-08)

The user accepted narrative prose with precise named rules, stable IDs, and
explicit state/event/action and timer summaries. Recorded all decisions first
in [the style guide](../../protocol-specs/STYLE.md), then revised
[the specification](../../../protocols/rssi/spec/rssi-v1.md). The earlier
formatting evaluation above is historical; its pending choice is now resolved.

Revision 0.3 adds operational introductions, explicit normative/informative
boundaries, 36 named anchored rules, numbered navigation, exact encoding tables,
three original SVG figures, state/event/action and timer-lifecycle summaries,
worked examples, and a glossary. Preserved all rule identities and six vectors.
Clarified LIVE-03: newly accepted arrivals with repeated header values count;
cached header values without an arrival do not. This resolves an editorial
ambiguity against LIVE-02, without choosing new protocol behavior.

The seven unresolved protocol choices remain open. Summary tables cite rules
and explicitly preserve unknown establishment, retry, and BUSY timing details.
Implementation comparisons and coverage mapping remain outside the protocol
specification. The coverage map now explains the stable anchor convention.

Recovered only the PGP4 shared renderer/CSS foundation, not its protocol or
implementation content. Added protocol-local Makefile and a Pandoc filter for
portable HTML companion links, title/contents handling, and PDF appendices.
The PDF includes the open-question register from its canonical source; editorial
style guidance stays separate. Browser printing uses a disposable profile.
The first render exposed temporary-directory PDF links; those were removed by
using internal appendix links. Generated output remains ignored under
`build/specs/protocols/rssi/`.

Validation completed:

- All 36 unique rule anchors still match the separate verification map; six
  vectors still pass independent checksum arithmetic and the existing oracle.
- All 33 recovered files still match their recorded SHA-256 hashes.
- Maintained Markdown links/anchors, code fences, whitespace, and protocol-only
  vocabulary checks pass; renderer shell syntax checks pass.
- `make html pdf` succeeds with installed Pandoc and Chrome. Three HTML files
  have 123 working local links and three embedded SVG figures. The 18-page PDF
  contains every rule ID and all seven review questions, with no temporary-file
  or external-file annotations. Reviewed rendered title/navigation, diagrams,
  wire vectors, dense tables, and question pages for clipping and readability.
- HEAD still equals the requested origin/pre-release base. No changes are staged
  or committed. Generated editions are ignored. No RTL or simulation tests ran.

Scratch validation helpers: `/tmp/check-rssi-spec.py` and
`/tmp/check-rssi-render.py`. The remaining work is protocol review and resolution
of the seven questions, followed by implementation/interoperability qualification;
formatting does not establish conformance.

## Quieter rule labels (2026-12-08)

At the user's request, tried a heading-first presentation for all 36 rules:
a descriptive heading, then an unbracketed ID in smaller muted type, then the
normal requirement paragraph. Updated the style guide before applying the
layout. Markdown headings follow their enclosing section level; the renderer
marks them unlisted to keep the chapter table of contents focused. Stable ID
anchors and normative prose are unchanged (verified by normalized comparison).

Rebuilt HTML/PDF and visually reviewed the datagram-boundary page. All 36
headings are styled and excluded from the TOC, and each PDF ID remains with its
heading and opening text. The PDF is now 19 pages. Existing checks pass for
157 Markdown links, 123 HTML links, six vectors, 36 mapped IDs, archive hashes,
protocol-only vocabulary, and PDF page bounds/internal question links. No RTL
or simulation tests were needed; no staging or commits.

## Major-section pagination and figure groups (2026-12-08)

The user requested new-page starts for major sections and no separation of
figures from their descriptions. Recorded these conventions in the style guide.
The renderer now marks numbered major sections and appendices for print page
breaks and groups each numbered image with its visible caption and explanatory
paragraph in a figure element. Subsections and rule headings continue to flow.
No protocol wording or identifiers changed.

Also corrected the opening layout discussed immediately before this request:
the canonical status/introduction now appears beneath the title, before an
explicitly labeled Contents section. It is rendered from the same source text,
without duplicating metadata or leaving a short preamble on its own page.

Rebuilt HTML/PDF. The PDF is now 28 pages. Checked all 15 major headings and the
appendix at page starts; all three images, captions, and complete descriptions
share pages (3, 11, and 24). Visually reviewed those pages and the opening page.
All 36 IDs, seven questions, 123 HTML links, embedded figures, and PDF page-bound
checks pass. Scratch pagination check: `/tmp/check-rssi-pagination.py`.
Generated files remain ignored; nothing staged or committed.

## Progress checkpoint (2026-12-08)

The user explicitly requested committing this progress. This checkpoint includes
the recovered source archive, protocol draft and open questions, separate
engineering notes, shared publishing support, accepted style decisions, and
validated pagination. Earlier unstaged/uncommitted statements describe the
state at those earlier checkpoints. Generated HTML/PDF remain ignored. Protocol
review and interoperability qualification remain outstanding as described above.

Staged-content review confirmed all 33 archived blobs match their original
hashes. Git whitespace warnings in those verbatim sources are preserved;
its two conflict-marker warnings are reStructuredText `Logging` heading
underlines, not merge conflicts. Maintained files pass the staged whitespace
check, and no generated build output is staged.

## Review improvements applied (2026-12-08, revision 0.4)

Applied the source/editorial review while preserving the implementation-independent
protocol document. Added an operational overview distinguishing send window,
receive frontier, advertised ACK frontier, and peer ACK frontier. Moved byte
order and header recognition into the wire chapter and qualified the reliability
promise with the sequence-lifetime assumption.

New rules are ACK-04 (bounded repeat ACK after a recognized covered duplicate),
LIVE-04 (keepalive and window constraints during BUSY), and RX-03 (receive-action
matrix). ACK-03 now specifies threshold/deadline behavior and the NULL-response
ceiling; CONN-01 defines ordinary role-local establishment. NULL cannot cross a
DATA gap, and transport binding explicitly owns peer association. The verification
map records these refinements instead of implying unchanged rule semantics.

The question register now contains nine questions with concrete proposals or
review directions. Q-08 isolates control-SEQ/independent-control admission and
Q-09 isolates identifier semantics; established-role completion and nonzero ACK
scheduling are no longer left wholly unspecified. Common capacity minima,
per-unit retry budgets, ACK-only keepalive under blocked NULL, handshake recovery,
and reserved-field policies remain proposals, not claims of deployed agreement.
Examples dependent on them state their assumptions.

Added completed lost-ACK recovery, NULL-behind-gap, asymmetric negotiation,
sustained-BUSY/liveness, and lost-final-ACK examples. Added an original full-duplex
SVG. Engineering notes retain the standards comparison, source differences,
reported #1580 evidence, and specific missing experiments outside the protocol.

The rendering refinement keeps table introductions with their first rows and
allows long tables to continue with repeated column headings. The legal-segment
table and its qualifications remain together; compact wire-table spacing keeps
the wire chapter to two pages without reducing font sizes. Reworked the layering
SVG horizontally so its chapter no longer strands the datagram rule. Preserved
major-section page starts and complete figure/caption/explanation groups.

Validation:

- 39 unique rule IDs (the original 36 plus three) are mapped to verification.
- Six vectors pass independent arithmetic and the existing SURF oracle; all 33
  recovered artifacts retain their hashes.
- Maintained Markdown links/anchors and whitespace pass. Three standalone HTML
  files have 168 working local links, 39 styled rule headings, and four embedded
  figures. The diagram sources parse as SVG.
- `make html pdf` succeeds with the installed toolchain. Chrome first aborted
  in the sandbox; the same renderer completed outside it using its disposable
  profile. No software/environment changes were needed.
- The 30-page PDF contains all 39 IDs and nine questions. All 15 major sections
  and the appendix start new pages. Each of four figures stays with its complete
  caption/explanation (pages 3, 9, 23, 24). No text crosses the checked page
  bounds and there are no temporary-file or external-file annotations.
- Visually inspected the overview, wire chapter, receive matrix continuation,
  and full-duplex page. The BUSY example's arrival gaps and final 800 ms silence
  deadline were checked arithmetically.
- No simulation or live interoperability tests ran. Generated editions remain
  ignored; source and review changes are unstaged and uncommitted.

Scratch checks: `/tmp/check-rssi-spec-v04.py` and
`/tmp/check-rssi-v04-editions.py`. Next work is review/adoption of the remaining
policy proposals, followed by separately scoped implementation and conformance
work; the draft does not certify current endpoints.

## Sentence and punctuation pass (2026-12-08)

Applied the requested preference for one clear assertion per sentence throughout
the spec, question register, reading guide, and figure annotations. Removed the
title's em dash and split or recast clauses that used semicolons. The main spec
now has 29 semicolons, down from 145. Those retained separate references or
labeled timing constraints in compact tables. The question register and reading
guide no longer use semicolons. The handshake figure's text alternative retains
semicolons to separate the exchange's four steps. CSS punctuation is unchanged.

Recorded the convention in the shared style guide without banning either mark.
This is an editorial refinement of revision 0.4, with no protocol decisions or
requirement changes. Compared against a pre-edit snapshot to check headings,
anchors, code, links, and requirement keywords. Reviewed the wording changes
for preserved conditions and obligations. All four SVGs retain their structure
and geometry.

Validation: maintained links, all 39 mapped rule IDs, six wire vectors, archive
hashes, and whitespace checks pass. Rebuilt HTML/PDF and checked all 168 HTML
links. The PDF remains 30 pages, with unchanged major-section starts and figure
placement. Figures stay with their captions and explanations, and text remains
inside the page bounds. Visually reviewed the wire tables and receive matrix.
Shortened one qualification to keep its Q-05 reference on the same line.
No RTL or interoperability tests ran. Nothing staged or committed.

## Revision 0.4 commit checkpoint (2026-12-08)

The user requested committing the reviewed specification improvements and the
sentence/punctuation pass. This checkpoint includes the source review record,
revision 0.4 rules and examples, open questions, engineering mappings, figures,
and publishing/style changes. Validation is recorded above. Earlier statements
about unstaged or uncommitted work describe those earlier checkpoints. Generated
HTML/PDF remain ignored. The remaining protocol decisions are still open.

## Shareable PDF checkpoint (2026-12-08)

Committed the consolidated investigations and design follow-up as `6eff04d69`.
The user then requested a separate commit containing the built specification PDF
to share with colleagues. Rebuilt revision 0.4 with `make -B pdf` using the
existing Pandoc/Chrome renderer and copied the result to
[protocols/rssi/spec/rssi-v1.pdf](../../../protocols/rssi/spec/rssi-v1.pdf).
The tracked PDF is a reviewed snapshot of the maintained Markdown/SVG sources.
Build-directory outputs remain ignored. The module and specification indexes
link the snapshot, and the specification index explains how to refresh it.

The 30-page PDF includes all 39 requirement IDs and the nine open questions in
its appendix. Edition checks passed for chapter starts, figure/caption grouping,
page bounds, embedded figures, and the absence of temporary-file links. All 168
HTML links passed. The cover, glossary, and opening appendix page were visually
reviewed. The tracked PDF matches the rebuilt output byte-for-byte. No protocol
decisions or implementation behavior changed, and no simulation was run.

## Introductory overview (2026-12-08)

Added an informative [protocol overview](../../../protocols/rssi/spec/rssi-v1.md#protocol-overview-informative)
at the beginning of Chapter 1, before the named rules. It follows connection
establishment, full-duplex transfer, cumulative acknowledgment, loss recovery,
BUSY, keepalive, and termination. It explains the application boundary and links
to the detailed sections. The existing layering figure and its explanation move
intact from Chapter 2 to accompany the overview.

This is an editorial expansion of revision 0.4. Existing section numbering,
all 39 requirement IDs, rule text, and the nine open questions are unchanged.
Comparing the source after removing the new overview and restoring the figure
to its old position reproduces the previous specification exactly.

Rebuilt HTML/PDF and refreshed the tracked PDF. The PDF is now 31 pages, with
the complete overview and layering figure together on page 2. Visually reviewed
that page and the following scope/terminology page. All 175 HTML links resolve,
all rules and questions appear in the PDF, chapter starts and figure grouping
pass, and text remains within the page bounds. Maintained Markdown links and
requirement mappings pass. The 33 archived sources retain their recorded hashes.
No simulation or interoperability tests ran. The user approved the overview
and requested committing and pushing the source and refreshed PDF together.
