# RSSI RTL changes since January 1, 2026

## Executive summary

**RSSI has gained targeted reliability fixes and a repeatable regression foundation during 2026.** The existing RSSI wire format, public RTL interfaces, and register layout are preserved.

**Delivered on current `main`, compared with January 1:**

- **Safer connection setup:** invalid peer proposals are handled more defensively, and retry counters stay within their bounds.
- **More reliable transmit behavior:** keepalives preserve ordering around outstanding data, and checksum-error injection targets the checksum field accurately.
- **Improved flow control:** small segment buffers use valid FIFO thresholds, receive backpressure is advertised correctly, and a busy receiver continues sending periodic BUSY acknowledgments.
- **Repeatable verification:** new regression infrastructure makes previously difficult corner cases reproducible. [Regression foundation #1453](https://github.com/slaclab/surf/pull/1453).

**An important correction during the year:**

- An August monitor change incorrectly stopped treating valid ACK traffic as proof that the peer was alive, potentially disconnecting healthy server-to-client streams.
- The correction reached `main` in October, restoring the January baseline's ACK/BUSY keepalive compatibility while retaining periodic BUSY acknowledgments. This demonstrated why leaf-level tests need integration and interoperability checks. [Keepalive correction #1489](https://github.com/slaclab/surf/pull/1489).

**Work still outside released `main`:**

- **Receive correctness:** validation and payload-memory timing fixes remain in open [RX PR #1456](https://github.com/slaclab/surf/pull/1456).
- **Full-duplex stability:** the stale-ACK fix has merged into `pre-release` and awaits the v2.79.0 release PR before reaching `main`. [Fix #1543](https://github.com/slaclab/surf/pull/1543), [release PR #1551](https://github.com/slaclab/surf/pull/1551).
- **Open reliability and verification gaps:** prolonged-BUSY keepalive starvation, malformed receive frames, and automated production Rogue-to-RTL interoperability coverage remain outstanding.

**Evidence limits:** this review establishes source changes and release status. General throughput improvement, lower FPGA resource use, and complete hardware/interoperability qualification have not been established.

## 1. Comparison and scope

Status was checked on **December 8, 2026**. The comparison uses committed snapshots, excluding local edits and unmerged branch work.

| Snapshot | Exact revision | Release / date |
| --- | --- | --- |
| `main` at the start of January 1, 2026 | [`fc56630d4caedd8ecd16bd11ed3287ab5406aca7`](https://github.com/slaclab/surf/commit/fc56630d4caedd8ecd16bd11ed3287ab5406aca7) | v2.66.0; November 18, 2025 |
| Current GitHub `main` | [`6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc`](https://github.com/slaclab/surf/commit/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc) | v2.78.0; November 9, 2026 |

The baseline is the last first-parent `main` commit before January 1 at 00:00 Pacific. Current `main` was verified through GitHub's branch API and matches local `origin/main`.

Primary scope is production RTL under `protocols/rssi/v1/rtl`. Seven of its eleven files changed: four contain functional or implementation changes; three contain comment corrections only. No production RSSI RTL files were added or removed. Simulation wrappers and tests are discussed as evidence, while the shared depacketizer is called out separately because it affects an RSSI application path. [Complete snapshot comparison](https://github.com/slaclab/surf/compare/fc56630d4caedd8ecd16bd11ed3287ab5406aca7...6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc).

## 2. Component overview: changes already on `main`

| Component | Change from January baseline | Operational significance |
| --- | --- | --- |
| Connection: `RssiConnFsm` | Validate peer parameters, bound internal window/buffer sizes, saturate retry counters. | Malformed proposals and timeout boundaries follow controlled negotiation/retry paths. |
| Transmit: `RssiTxFsm` | Wait for an empty transmit window before NULL; correct checksum injection; explicitly initialize byte-valid masks in affected paths. | Protect sequencing during recovery and make diagnostic corruption more precise. |
| Monitor: `RssiMonitor` | Periodically request BUSY ACKs even without a newly received sequence number. | A stalled receiver continues advertising flow control. ACK/BUSY liveness refresh is restored to baseline behavior. |
| Core: `RssiCore` | Correct small-buffer FIFO thresholds; derive BUSY from FIFO pause and qualify it through reset recovery; consolidate RAM instances. | Avoid invalid small configurations and missing or spurious BUSY indications; simplify memory-backend integration. |
| Receive: `RssiRxFsm` | Comment corrections only. | The substantive receive fixes discussed below are still pending. |
| Registers and header encoder | Comment corrections in `RssiAxiLiteRegItf` and `RssiHeaderReg`. | No new registers, capability fields, or register-write clamping in this comparison. |
| Other production RSSI files | `RssiCoreWrapper`, `RssiChksum`, `RssiParamSync`, and `RssiPkg` are unchanged. | No direct wrapper, checksum-engine, parameter-crossing, or package redesign. |

The sections below provide the implementation details and source references for this overview.

## 3. Detailed changes already on `main`

### 3.1 Connection setup and negotiation

Previously, peer-provided window and segment sizes could be converted into constrained internal state without sufficient validation. Zero window counts, segment sizes below one 64-bit word, and zero timeout fields could cause illegal state or simulation range errors.

`RssiConnFsm` now checks for a nonzero outstanding-segment count, a segment size of at least eight bytes, and nonzero retransmission, cumulative-ACK, and NULL timeouts. Existing version, checksum-enable, and timeout-unit compatibility checks remain. The server responds to an invalid or incompatible proposal using its local parameter set; the client follows its rejection/reset path. Internal negotiated sizes are bounded to at least one entry/word and at most the implemented window or segment RAM capacity. The two handshake retry wait states stop incrementing at the timeout boundary, preventing a constrained-counter overflow. [PR #1457](https://github.com/slaclab/surf/pull/1457), [validation and clamp functions](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/v1/rtl/RssiConnFsm.vhd#L168).

These are connection-FSM protections. They do not add the separate AXI-Lite write-clamping or hardware-capability registers proposed in the closed, unmerged PR #1458. Local configuration must still be valid. [PR #1458](https://github.com/slaclab/surf/pull/1458).

### 3.2 Transmit ordering, byte validity, and diagnostics

**NULL ordering.** The old transmitter could allocate a keepalive NULL whenever the transmit window was not full. It now requires the window to be empty and application ingestion to be idle. NULL consumes a sequence number and retransmission-window storage; this restriction prevents it from advancing sequencing around older outstanding traffic. It also creates an important interaction with prolonged BUSY, discussed under issue #1580. [PR #1455](https://github.com/slaclab/surf/pull/1455), [current NULL admission condition](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/v1/rtl/RssiTxFsm.vhd#L897).

**Checksum injection.** The prior debug path inverted an entire 64-bit header, changing flags and sequence/ACK fields as well as the checksum. The new path flips only the 16-bit checksum field. It also supports ACK and NULL headers in addition to DATA and retransmission headers, consuming the pending injection when used. The normal checksum engine is unchanged. [Checksum mask](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/v1/rtl/RssiTxFsm.vhd#L372), [ACK emission](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/v1/rtl/RssiTxFsm.vhd#L971).

**Byte validity.** The same TX change explicitly sets `TKEEP` for the SYN checksum beat and affected DATA/retransmission header and payload paths. Full words are marked fully valid; existing final-word handling supplies the saved payload mask. This is a sideband correction, separate from checksum contents. [TX change commit](https://github.com/slaclab/surf/commit/3e65a780d).

The ACK-window retirement algorithm on `main` is still the older implementation. Its stale-ACK correction is awaiting release, as described in section 5.

### 3.3 Monitor: BUSY signaling and keepalive compatibility

**Persistent BUSY advertisement is new.** Previously, the ACK timer reset whenever there was no new receive sequence number to acknowledge. That prevented repeated BUSY ACKs after the initial notification. The monitor now allows its timer to run while locally busy and requests periodic BUSY ACKs at half the negotiated retransmission timeout when no new sequence acknowledgment is pending. Ordinary cumulative-ACK timeout requests require pending receive progress. [PR #1454](https://github.com/slaclab/surf/pull/1454), [current monitor logic](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/v1/rtl/RssiMonitor.vhd#L360).

**ACK/BUSY receive liveness is restored behavior.** The initial monitor PR also removed valid ACK/BUSY traffic from the server's liveness-refresh condition. That was incompatible with Rogue and the RTL client postponing NULL generation while sending ACKs: a server sending useful DATA could time out despite receiving regular acknowledgments. The removal shipped in v2.74.0 and remained in v2.75.0. PR #1489 restored the previous acceptance of valid DATA, NULL, ACK, and BUSY-bearing traffic; the restoration reached `main` in v2.76.0. Invalid receive indications and silence still do not refresh liveness. [Correction #1489](https://github.com/slaclab/surf/pull/1489), [current liveness logic](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/v1/rtl/RssiMonitor.vhd#L311).

The distinction matters when describing progress: the net monitor improvement over January is periodic BUSY acknowledgment, while the year also included a compatibility regression and its correction. The repository now documents the deployed keepalive contract and the conflict with older protocol prose. [Compatibility documentation](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/README.md#keepalive-compatibility-contract).

### 3.4 Core FIFOs, BUSY qualification, and memory integration

**Small segment buffers.** Both application-output and transport-output FIFO pause thresholds formerly used `2**SEGMENT_ADDR_SIZE_G - 16`. This becomes zero or negative for small buffers. The new expression caps the padding at half a segment:

```text
pause threshold = segment words - min(16, segment words / 2)
```

This keeps the threshold positive and proportional for small configurations, including the wrapper's 64-byte and 128-byte segment cases, while preserving the old threshold for segments of at least 32 words. [PR #1461](https://github.com/slaclab/surf/pull/1461), [threshold implementation](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/v1/rtl/RssiCore.vhd#L130).

**BUSY matches actual receive pressure.** The old application FIFO occupancy bit could require more queued data than the FIFO pause threshold allowed RX to deliver. For example, RX paused at 16 words while BUSY required 32. `RssiCore` now derives BUSY from the same FIFO pause signal that stops receive delivery. A qualification bit suppresses reset-generated pause from being advertised as BUSY: it clears while disconnected and arms after pause is observed low following connection. Real pressure is then advertised directly. This avoids false startup BUSY and sticky LocalBusy history. [PR #1496](https://github.com/slaclab/surf/pull/1496), [reset-recovery correction](https://github.com/slaclab/surf/commit/ec5e882bc), [current qualification logic](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/protocols/rssi/v1/rtl/RssiCore.vhd#L820).

An immediate notification on BUSY's falling edge was not added; a subsequent outgoing header communicates BUSY=0. The focused regression probes release with a peer NULL, so it does not establish recovery for every possible peer policy. [BUSY coverage and limits](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/tests/protocols/rssi/README.md#fifo-pausebusy-regression).

**RAM integration.** Separate inferred, XPM, and Altera RAM generate branches in the TX and RX buffers were replaced by shared `SimpleDualPortRam` selector instances. Existing `SYNTH_MODE_G` and memory-type choices pass through the shared abstraction. This is an implementation consolidation associated with the library-wide RAM work; it is not evidence of reduced memory consumption or improved timing. [RAM selector PR #1443](https://github.com/slaclab/surf/pull/1443), [RSSI migration commit](https://github.com/slaclab/surf/commit/b69f41d7b).

### 3.5 Related application-path fix outside the RSSI directory

PR #1492 corrected `AxiStreamDepacketizer2` cleanup of unfinished application frames after link loss. It fixes destination-state clearing, duplicate forwarding, retention of pending error endings under backpressure, and the initial RAM-read timing during cleanup. This matters to `RssiCoreWrapper` with interleaving enabled and chunking active: missing error endings could cause the downstream SRP layer to discard the first request after RSSI reconnect even though RSSI acknowledged its delivery. The fix reached `main` in v2.76.0. RSSI's packet format and ACK/retry logic were not changed by this PR. [PR #1492](https://github.com/slaclab/surf/pull/1492).

The PR records focused simulation and limited hardware evidence, with the complete RSSI-to-SRP reconnect path and later cleanup refinements not fully hardware-qualified. Two additional depacketizer issues remain open below.

## 4. What the regression work established

The regression foundation was authored in July, merged into `pre-release` on July 8, and first reached `main` with v2.73.0 on August 24. It added Python wire-format/checksum helpers, nine simulation wrappers, and leaf/core/application-wrapper tests. The initial default run exercised checksum and header encoding; broader characterization was gated while RTL fixes were prepared. The foundation itself did not modify production RSSI RTL. [PR #1453](https://github.com/slaclab/surf/pull/1453), [foundation commit](https://github.com/slaclab/surf/commit/93567d65c).

Subsequent changes added or enabled focused tests for connection boundaries, TX ordering and injection, monitor behavior, ACK-only server keepalive, and application-FIFO BUSY. The keepalive and FIFO/BUSY corrections have recorded comparisons in which the same directed tests fail with the prior RTL and pass with the correction. The server-core tests use an independent Python wire peer and exercise production RSSI logic. [Main-branch regression guide](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/tests/protocols/rssi/README.md).

There are three material limits to that evidence:

- Some core, wrapper, and malformed-traffic scenarios remain gated as known issues or extended tests. The existence of a test does not mean it passes or runs in default CI.
- The monitor regression initially encoded the wrong liveness expectation. Leaf-level agreement with an asserted rule did not establish compatibility between endpoints.
- Python-peer and two-RTL-endpoint simulations do not execute production Rogue or qualify UDP/Ethernet, FPGA timing, resource inference, or deployed hardware behavior. Issue #1490 tracks the production-peer regression gap.

No simulations or synthesis were rerun for this report. Validation results cited here are historical results recorded in the linked PRs and repository documentation.

## 5. Open PRs and changes awaiting `main`

All 24 currently open SURF PRs were checked by changed-file list. Two contain direct RSSI production RTL changes.

### PR #1456 — receive filtering and payload timing

**Status:** open, not draft; targets `pre-release`. Remote head checked: `0ffae9708029e6f08a0a180ed467f8fc740bef17`. It is absent from current `main` and from the current release-candidate diff. [PR #1456](https://github.com/slaclab/surf/pull/1456).

The actual pushed RX patch would:

- Stage SYN parameters until all three words pass checksum and framing checks; preserve a following frame when a SYN is truncated.
- Require ACK on DATA, explicitly reject unsupported EACK and invalid combinations, and preserve legal DATA+BUSY traffic.
- Drain duplicate DATA without writing or delivering its payload again, while allowing its validated ACK to acknowledge reverse traffic.
- Check payload bounds before writes and before accepting oversized new or duplicate DATA.
- Align payload write data with RAM write controls, correct stored final-word indexing, and add a synchronous-RAM read state before application delivery.
- Preserve byte enables, honor application pause at the first and final beats, and cancel pending application delivery when the connection closes.

These are the main receive correctness improvements still outstanding relative to January. They do not fix the separate missing-EOF, error-marked standalone ACK, or prolonged-BUSY issues listed below. [Pushed RX source](https://github.com/slaclab/surf/blob/0ffae9708029e6f08a0a180ed467f8fc740bef17/protocols/rssi/v1/rtl/RssiRxFsm.vhd).

**Remote versus local work:** the PR description also reports a local follow-up restoring three-clock starts for queued two-word frames, plus a stronger default wrapper BUSY test checking exact delivery of 40 frames. It explicitly says these are pending push. The reported **18 passed / 14 skipped** result includes that local work; it must not be presented as validation of the remote PR head alone. The description also records remaining gated failures and unverified synthesis/hardware interoperability. [PR status and validation notes](https://github.com/slaclab/surf/pull/1456).

### PR #1551 — v2.79.0 release candidate, carrying stale-ACK handling

**Status:** open draft, `pre-release` into `main`. Head checked: `e4f7b2b1438978c041fe5a8e78e56dd2273078ff`. Its RSSI production change is the `RssiTxFsm` fix from PR #1543, which merged into `pre-release` on November 17. PR #1543 itself is already merged; release PR #1551 is the remaining step to `main`. [Release PR #1551](https://github.com/slaclab/surf/pull/1551), [fix PR #1543](https://github.com/slaclab/surf/pull/1543).

The patch latches the ACK target while retiring transmit-window entries, ignores duplicate/recent stale ACKs under its window checks, extends a walk for a newer outstanding ACK, and preserves errors for ACKs referring to unsent segments. This prevents a later header from changing the live ACK target mid-walk and causing an erroneous connection reset. It adds focused TX tests and a production-server stale-ACK regression that varies ACK spacing.

Issue #1542 reports hardware improvement with the SURF fix and associated Rogue changes, but those combined-system observations are not a benchmark of current `main` or proof that this RTL patch alone accounts for all throughput improvement. [Hardware follow-up](https://github.com/slaclab/surf/issues/1542#issuecomment-6946489004).

### Closed proposals that must not be counted as delivered changes

PR #1458, proposing AXI-Lite parameter clamping and capability readback, is closed **without merging**. The earlier combined regression/fix PR #1427 is also closed without merging. Their descriptions include proposals that differ from the final split fixes, including the superseded DATA/NULL-only liveness interpretation. This report uses the actual snapshot diff and current PR patches instead of treating those descriptions as delivered scope. [PR #1458](https://github.com/slaclab/surf/pull/1458), [PR #1427](https://github.com/slaclab/surf/pull/1427).

## 6. Current open issues

### RSSI-specific issues

| Issue | Problem and impact | Current disposition |
| --- | --- | --- |
| [#1542 — full-duplex resets](https://github.com/slaclab/surf/issues/1542) | Reordered/stale ACKs can cause the TX acknowledgment walk to raise `ackErr`, resetting an active link. Reported with Rogue and FPGA hardware. | Still open. RTL fix #1543 is merged into `pre-release` and awaits release #1551. Discussion also identifies separate Rogue GIL/send-ordering behavior. |
| [#1580 — prolonged BUSY starves keepalive](https://github.com/slaclab/surf/issues/1580) | An RTL client with outstanding DATA cannot send NULL because the TX window is nonempty; remote BUSY suppresses retransmission. Its server peer can time out despite continuing to send BUSY ACKs. | Open; separate from #1456. Reproduced on the local RX-fix integration with unchanged TX/monitor logic relative to that PR's base. A complete historical-baseline reproduction is not established. Longer timeouts postpone the failure rather than resolve it. |
| [#1578 — DATA missing EOF consumes the next frame](https://github.com/slaclab/surf/issues/1578) | RX ignores a new SOF while receiving DATA, allowing the next header to become application payload and losing that following control frame. | Open; reproduced with both the RX PR head and its base RX substituted into the same harness. Inherited by #1456; no permanent CI regression/fix yet. |
| [#1579 — error-marked ACK accepted](https://github.com/slaclab/surf/issues/1579) | A checksum-valid standalone ACK carrying transport EOFE can still be declared valid, allowing an error-marked control frame into ACK processing. | Open; reproduced at the RX boundary on the PR head and base. TX-retirement impact is traced through core logic, not a separate end-to-end experiment. |
| [#1490 — production Rogue/RTL regression](https://github.com/slaclab/surf/issues/1490) | Existing Python-peer/RTL tests do not establish behavior of the deployed Rogue client against the production SURF server. | Open verification work. Proposed SimLink-based tests must address wall-clock versus simulation-time behavior and cover ACK-only streaming, loss, BUSY, silence, and recovery. |

### Related shared-component issues affecting RSSI applications

| Issue | RSSI relevance | Current disposition |
| --- | --- | --- |
| [#1493 — wrong depacketizer destination on link loss](https://github.com/slaclab/surf/issues/1493) | A header or EOF tail accepted as `linkGood` falls can update the wrong destination's frame state, causing an incorrect or duplicate error ending. Relevant to the packetizer2/depacketizer2 wrapper path. | Open follow-up to #1492; its merge did not address this simultaneous-event case. |
| [#1494 — depacketizer loses error ending under stall](https://github.com/slaclab/surf/issues/1494) | Header handling can erase a queued `TLAST + EOFE`, leaving the downstream application's old frame unterminated. Relevant when the RSSI application's depacketizer output can be backpressured. | Open follow-up to #1492; distinct from the cleanup-sweep retention fix already on `main`. |

These tables cover RSSI-specific findings and the directly related depacketizer follow-ups. They are not an audit of every open Ethernet, FIFO, or shared-library issue that could affect an RSSI-based system.

## 7. Release chronology and source audit

Dates below identify when changes reached `main`, which can be later than their development commit or merge into `pre-release`.

| First on `main` | RSSI-relevant content |
| --- | --- |
| v2.72.0 — June 15 | Comment/typo corrections in production RSSI files. |
| v2.73.0 — August 24 | RAM selector consolidation; regression foundation and simulation wrappers. |
| v2.74.0 — August 27 | Connection validation/retry bounds; TX NULL/injection/byte-mask fixes; periodic BUSY ACKs; small-buffer FIFO thresholds. Also introduced the ACK/BUSY liveness regression. |
| v2.75.0 — September 16 | Still contains that liveness regression. |
| v2.76.0 — October 14 | Restored ACK/BUSY liveness; corrected FIFO-derived BUSY and reset qualification. Shared depacketizer reconnect cleanup also delivered. |
| v2.77.0 / v2.78.0 — November 2 / November 9 | No further changes to production RSSI RTL under `protocols/rssi/v1/rtl`. |
| v2.79.0 — pending | Current release PR would deliver the stale-ACK TX fix. The open RX PR is not yet included. |

Release ancestry was checked locally against the first-parent `main` history and tags. Source changes were inspected both as the complete baseline-to-main diff and as individual commits. Key production commits are [connection `16b6fd127`](https://github.com/slaclab/surf/commit/16b6fd127), [monitor `34f78ff61`](https://github.com/slaclab/surf/commit/34f78ff61), [TX `3e65a780d`](https://github.com/slaclab/surf/commit/3e65a780d), [FIFO threshold `304d5b49a`](https://github.com/slaclab/surf/commit/304d5b49a), [keepalive restoration `6b6771a9f`](https://github.com/slaclab/surf/commit/6b6771a9f), [BUSY source `0450eda88`](https://github.com/slaclab/surf/commit/0450eda88), and [BUSY reset qualification `ec5e882bc`](https://github.com/slaclab/surf/commit/ec5e882bc).

The raw production-RSSI diff is seven files, 238 inserted lines and 204 deleted lines; that includes formatting, comments, and removal of duplicated RAM instantiation code. These figures are an audit aid, not a measure of reliability improvement.

GitHub review included the full open SURF issue search, an RSSI-specific search, changed-file lists for all open SURF PRs, current metadata and production RTL patches for #1456/#1551, and the linked issue/PR discussions. Historical draft wording was checked against current merge status and source ancestry. No source files were changed, staged, or committed to prepare this report.
