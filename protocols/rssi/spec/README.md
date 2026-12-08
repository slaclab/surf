# RSSI specification

The [RSSI v1 specification](rssi-v1.md) defines the protocol's wire format
and endpoint behavior: framing, headers, negotiation, sequencing,
acknowledgment, reliability, flow control, keepalive, and connection lifecycle.
Revision 0.4 is a review draft with stable requirement identifiers, a receive-action
matrix, explicit ACK repair, and examples of loss, negotiation, and flow control.

[Open protocol questions](open-questions.md) identify the decisions that must
be resolved before the draft can be considered complete. The register includes
concrete proposals, clearly distinguished from the draft's normative rules.
The specification
applies independently of implementation language, platform, internal
architecture, or application framework.

RSSI operates over a transport that preserves segment boundaries. Optional
application protocols above RSSI may provide routing, application-frame
segmentation/reassembly, or transaction semantics. RSSI does not encode
those upper-layer formats.

## Reading and editing

Read the [style decisions](../../../docs/protocol-specs/STYLE.md) before editing.
The specification combines narrative chapters with named normative rules,
stable `RSSI-…` anchors, and exact wire tables. Figures, worked examples, and
state/timer summaries explain those rules. The glossary defines shared terms.
Markdown and the SVG files under `assets/` are the maintained sources.

## Rendered editions

From this directory, with Pandoc in `PATH`:

```sh
make html
make pdf
```

The HTML target creates the specification, open-question register, and style
guide under `build/specs/protocols/rssi/` at the repository root. CSS and SVG
figures are embedded, so those HTML files can be distributed together without
additional assets. The PDF target prints the specification with a compatible
browser (Google Chrome, Chromium, or Edge). Set `CHROME_BIN` to select it explicitly.
The browser uses a disposable profile. Both formats use the shared screen/print
stylesheet. Generated editions are ignored build products.

The PDF is a reading edition. Follow named rule IDs in the Markdown or HTML
edition for test citations. The PDF includes the open-question register as an appendix generated from the
same companion source. Its question links stay within the PDF. The separate
editorial style guide is available in the source and HTML editions.
