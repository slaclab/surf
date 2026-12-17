# Protocol specification publishing

[Style decisions](STYLE.md) define narrative structure, normative rule IDs,
source formats, and review conventions. The shared
[stylesheet](protocol-spec.css) provides screen and print presentation.

The [RSSI specification](../../protocols/rssi/spec/README.md) is the first
consumer on this branch and documents its local HTML/PDF build commands.
The shared [HTML renderer](../../scripts/render_protocol_spec.sh),
[PDF renderer](../../scripts/render_protocol_pdf.sh), and
[Pandoc filter](../../scripts/protocol_spec.lua) produce those editions.
PDF appendices are selected by the source document's `pdf-appendices` metadata;
HTML companions are explicit build targets. Markdown remains authoritative.
