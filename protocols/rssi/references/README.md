# RSSI source archive and provenance

These files preserve the material collected for the original RSSI regression
effort. They are historical sources for the [current draft](../spec/rssi-v1.md),
not a claim that the archived prose is internally consistent or describes
every deployed implementation.

Recovered 2026-12-07 from local branch `rssi-tests`, exact commit
`b1d43434ec20f5cf1de7095dc8062ac5884daef1`, originally beneath
`docs/plans/rssi-regression/`. [manifest.json](manifest.json) records the source
path and SHA-256 digest of every recovered file. The recovered bytes are
unchanged; only their destination paths differ. `history/reference-index.md`
is the original index, whose relative paths describe the old layout.

The bundle was first added in
[`459f91e7f`](https://github.com/slaclab/surf/commit/459f91e7fa0f4ad08c552219349d0e2abc70a561)
on May 22, 2026, and the task directory was deleted by
[`6796e13a7`](https://github.com/slaclab/surf/commit/6796e13a708316bcd29dc42649acf18a3f0fbacc)
on August 25 while publishing shared regression methodology. Its absence from
the previous checkout did not mean no specification had been captured.

| Source | Purpose and limitations |
| --- | --- |
| [Archived protocol page](confluence/reliable-slac-streaming-protocol-rssi.html) | Captured SLAC RSSI wire/connection/flow-control description. Read alongside the reconciliations in the [implementation compatibility notes](../engineering/compatibility.md). |
| [RssiDoc.docx](confluence/attachments/RssiDoc.docx) | Original Word attachment; retained as source, not regenerated or edited. |
| [SYN diagram](confluence/attachments/rssi-syn-segment.png), [general header](confluence/attachments/rssi-header-format.png) | Original byte/bit layout drawings; the draft supplies accessible tables. Seven other diagrams preserve connection and traffic examples. |
| [RFC 908](rfc/rfc908.txt), [RFC 1151](rfc/rfc1151.txt), [RUDP draft](rfc/draft-ietf-sigtran-reliable-udp-00.txt) | Background lineage. They do not override the RSSI subset or enable unsupported EACK. |
| [Rogue protocol overview](rogue/built_in_protocols_rssi_index.rst), [network overview](rogue/built_in_protocols_network.rst) and accompanying API files | Captured documentation snapshots. The original capture did not pin a Rogue commit; current source observations are pinned in [implementation compatibility notes](../engineering/compatibility.md). |
| [Historical RTL/spec review](history/rtl-spec-review.md), [regression plan](history/plan.md) | Planning evidence, including expectations later corrected. Source paths and line numbers are historical; these are not current bug reports or executable acceptance results. |

`confluence/rssi-discussions.html` and `rssi-discussions-viewpage.html` contain
unsuccessful SSO redirects; `rssi-discussions-rest.json` records a failed/rate
limited retrieval. They are retained for provenance and MUST NOT be cited as
the contents of the RSSI Discussions page. No authenticated discussion export
or fresh Confluence revision was obtained for this draft.

The original publisher is
[SLAC's RSSI protocol page](https://confluence.slac.stanford.edu/spaces/ppareg/pages/211782868/Reliable+SLAC+Streaming+Protocol+RSSI).
The archived HTML may reference remote styles or navigation assets; it is a
source snapshot, not a self-contained website. Locally stored diagrams and
Word content can be read without those assets. Keep imported source/license
text intact and put corrections in the maintained documents above it.

## Source-to-requirement trail

| Draft area | Primary evidence |
| --- | --- |
| Wire fields and flags | Archived diagrams/page; SURF RssiHeaderReg/RssiPkg; Rogue Header.cpp |
| Checksums and vectors | Archived one's-complement definition; SURF checksum oracle; Rogue carry discrepancy recorded as C-05 |
| Parameters and handshake | Archived connection description; RssiConnFsm; Rogue Controller setup; differing behaviors retained in C-02/03/06/09 |
| Sequence, ACK, retransmission | Archived traffic examples; RX/TX/controller code; independent regression expectations |
| DATA+BUSY and receive liveness | Maintained module README, monitor/core tests, both transmitters; historical contradictions explicitly superseded |
| Invalid input and lifecycle | Protocol integrity intent, existing regressions, and tracked RX failures; requirements are not baseline pass claims |
| Adapter and acceptance | SURF interface conventions, existing test methodology and deployment topology; no hardware qualification claimed |
