# RSSI specification recovery and drafting

## Goal and branch

Recover archived RSSI source material and produce a reviewable wire/behavioral
specification with explicit compatibility decisions and regression traceability.
Worktree: `/Users/bareese/surf-rssi-spec`; branch: `docs/rssi-spec`.
Base: refreshed `origin/pre-release`,
`e4f7b2b1438978c041fe5a8e78e56dd2273078ff`.
The initial worktree was briefly created from the RX branch, then corrected
while clean, before any documentation edits, as explicitly requested.

VS Code's add-folder command was issued and its workspace status lists both
`surf` and `surf-rssi-spec`. No other worktree or application settings were
changed by this task.

## Scope and status

Narrative review draft revision 0.3 complete; protocol review and interoperability
qualification remain. Style decisions were accepted on 2026-12-08 and recorded
before the specification revision.
Protocol-only documents live under `protocols/rssi/spec/`; implementation
comparisons/test mappings live under `protocols/rssi/engineering/`; archived
source material lives under `protocols/rssi/references/`. The module README
links these areas. No RTL, Rogue code, test behavior, manifests, or CI configuration changes.
Nothing staged, committed, or pushed.

- Recovered 33 original source artifacts byte-for-byte from local `rssi-tests`
  at `b1d43434ec20f5cf1de7095dc8062ac5884daef1`; manifest records hashes and paths.
- Read the archived HTML, extracted Word text, checked the SYN diagram, and
  compared the base SURF implementation and local clean Rogue source at
  `11836b029963054c345b5827f31d962a56890742`.
- Drafted byte/bit layouts, segment grammar, checksum vectors, parameter and
  handshake rules, modular sequencing/ACKs, retries, BUSY, keepalive,
  reset/reconnect, invalid input and adapter obligations, each with stable IDs.
- Recorded eleven compatibility/open-decision areas and a requirement-to-test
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
Seven implementation-independent protocol questions retain unresolved decisions;
all 36 requirement IDs and six byte vectors are preserved.

The baseline lacks PR #1456 RX hardening, so later RX passing results must not
be attributed to this branch. Source-derived Rogue differences include the
one-byte connection-ID codec, a second-fold checksum edge, segment allocation,
ACK range processing, retry counting, and server-role behavior; no software
bug fix or live reproduction is claimed here.

## Validation

Completed documentation checks:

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

Review the draft and open decisions with both implementation owners. Resolve
the common profile and exact retry/negotiation policy, then turn the vectors
and requirements into permanent tests. Add real Rogue/RTL pairing below RSSI,
followed by checked KCU105 stress acceptance. Keep specification approval,
implementation fixes, and conformance evidence distinguishable.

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
