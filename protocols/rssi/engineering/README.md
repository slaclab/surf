# RSSI implementation engineering notes

These notes compare implementations with the independent
[RSSI specification](../spec/rssi-v1.md). They are not protocol requirements.

- [Compatibility observations](compatibility.md): pinned source revisions,
  historical contradictions, implementation differences, and adapter details.
- [Verification map](verification.md): requirements mapped to existing tests
  and proposed interoperability/hardware acceptance.
- [Source archive](../references/README.md): recovered historical references
  preserved with provenance and an integrity manifest.

For the inspected Rogue-client/SURF-server deployment, start interoperability
qualification with version 1, CHK=1, retransmission enabled, millisecond timeout
units, nonzero retry/ACK counts, and bounded window/segment sizes. Configure
SURF TIMEOUT_UNIT_G=1.0E-3 to match the inspected Rogue client's exponent 3.
That setup is an implementation test configuration, not a restriction of the
RSSI protocol's timeout-unit field.

The baseline is SURF e4f7b2b1438978c041fe5a8e78e56dd2273078ff. Rogue source
observations are pinned in the compatibility notes. No source comparison or
software-only test certifies interoperability of the deployed endpoints.
