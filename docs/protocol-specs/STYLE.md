# Protocol specification style

These decisions govern the RSSI specification and its rendered editions.
They were accepted on 2026-12-08. The presentation follows the established
PGP4 document style. Protocol authority and scope are defined here independently.

## Narrative and authority

Write a readable narrative organized around how the protocol works. Introduce
why a mechanism exists before describing its exact behavior. Use numbered
chapters, descriptive subheadings, a table of contents, a glossary, and worked
examples. Explain interactions between mechanisms, especially reliability,
flow control, and liveness.

Prefer one clear assertion per sentence, with conditions and consequences stated
explicitly. Usually replace em dashes with a separate sentence, or use parentheses
for incidental information. Keep semicolons only when they clarify a close
relationship or separate compact table entries. Use separate sentences for
independent requirements and explicit connecting words when they explain the
relationship better. Neither mark is forbidden. Edit the sentence structure
rather than mechanically replacing punctuation, and preserve the scope and force
of each requirement.

Use direct statements for requirements rather than pervasive uppercase RFC
keywords. A named rule and its associated tables are normative. State what an
endpoint does, what it does not do, and which conditions apply. Mark optional
behavior with “may” and recommendations with “recommended”. An exception to
a recommendation needs a documented reason. Explanatory introductions,
figures, rationale, and worked examples are informative. Wire-format tables
explicitly identified as normative define exact encodings.

Each behavioral rule has a descriptive name and a stable identifier such as
`RSSI-LIVE-02`. Keep an explicit HTML anchor matching that identifier so tests
and reviews can cite it independently of heading numbers or wording. Preserve
identifiers through editorial moves. Do not silently change their meaning or
reuse retired identifiers. If a requirement is split or changed materially,
record the relationship and update its verification mapping.

Present the rule name as a heading on its own line. Place the identifier on a
separate line beneath it, in smaller, muted type without brackets. Begin the
requirement in a normal paragraph below that label. Keep the heading, identifier,
and beginning of the requirement together in print. Rule headings follow the
surrounding section hierarchy but stay out of the document's table of contents.
This presentation refinement is a review layout requested on 2026-12-08. The
identifiers and normative text remain unchanged.

Define each obligation in one authoritative location. Explanations and tables
that summarize rules cite those rules and do not introduce additional
obligations. Do not create a second requirements catalog containing copied
normative text. A separate verification map associates tests with rule IDs.

## Precision for readers and test authors

Use consistent endpoint terminology and define received, accepted,
acknowledged, and delivered separately. Distinguish client/server roles from
transmit/receive directions. Identify a rule's preconditions, triggering event,
observable result, prohibited side effects, and timing bounds where those are
known. A new arrival is different from a change in its header values.

Use exact field tables for offsets, widths, units, byte order, reserved values,
flags, and legal segment forms. Use state/event/action tables to explain
interactions and timer tables to expose start, refresh, stop, and expiry
semantics. Label tables normative or informative. Summaries link to their
normative rules. Make unresolved transitions or timer details explicit instead
of supplying an attractive but unverified state machine.

Include examples for normal operation, wraparound, losses, and flow control,
plus independently checkable wire vectors. Examples illustrate requirements.
They do not replace general rules. Explain which events exercise multiple
rules and distinguish safety properties from eventual progress.

LLM readers benefit from the same explicit definitions, stable references,
local context, and consistent vocabulary as test authors. Do not sacrifice
human readability or repeat requirements merely to optimize for automated
readers.

## Scope and unresolved decisions

Describe the protocol independently of implementations, internal interfaces,
platforms, test frameworks, source revisions, or deployment defaults. Keep
implementation comparisons, compatibility evidence, and test mappings outside
the specification directory. Application protocols and transport bindings are
included only to define their boundaries with RSSI.

Label the document as a review draft until the open decisions are resolved.
Keep unresolved choices in a linked, protocol-only register. Reference a
question where it constrains a rule, table, or example. Never infer consensus
from matching implementations or turn an implementation limitation into a
protocol requirement. Preserve recovered historical sources separately and
identify their provenance. Archived material is not automatically normative.

When a review exposes a missing rule, distinguish the draft's chosen obligation
from a proposed resolution still under discussion. Put concrete alternatives
and their consequences in the question register. Examples that depend on a
proposal state that assumption explicitly. A partial receive matrix may mark
cells open, but must still show the safety constraints that apply there.

## Source and presentation

Canonical source is repository Markdown. Maintain original vector figures as
SVG alongside it, with descriptive captions and text alternatives. Use figures
for layering and exchanges. Use tables for exact wire definitions. Avoid
renderer-specific diagrams that disappear in standalone editions.

Generate standalone HTML with Pandoc, embedded CSS and figures, a navigable
table of contents, and working rule links. Generate PDF from that HTML with a
browser print engine. Include the open-question register from its canonical
source as a PDF appendix, so review questions and their links travel with the
reading edition. Keep editorial style guidance in a separate document. Use the PGP4 screen and print styling: restrained navy
headings, readable serif screen text, compact sans-serif print text, light table
headers, repeated table headings, and restrained page-break rules. Keep wide
wire vectors readable in print. Generated HTML/PDF belong under ignored build
output, not among maintained sources. Expose protocol-local build commands.

In print, start each numbered major section and each appendix on a new page.
Subsections and individual rules flow within their major section. Keep each
figure, its visible caption, and its following explanatory paragraph together
on one page. Move the complete group when it does not fit. Check rendered
pages, since a no-split rule alone cannot fit a figure group taller than a page.
Place the source status and introduction below the title, ahead of the explicitly
labeled contents. Do not strand this short preamble on a separate page.

Keep a table's subsection heading and introductory text with its first rows.
Long reference tables may continue onto another page with repeated column
headings. Do not force the entire table into one indivisible block. Short
encoding tables and their immediate qualifications may be grouped when they
fit comfortably. Rebalance content before reducing the reading font size.

## Review and validation

Check links and anchors, unique rule identifiers and their verification
mapping, code fences, vector arithmetic, archive integrity, and exclusion of
implementation-specific content. Render both HTML and PDF. Inspect navigation,
embedded figures, tables, line wrapping, and pagination. Document unresolved
protocol questions and validation limits. Documentation work does not by itself
establish endpoint conformance or justify running hardware regressions.
