# RSSI changes since January 1, 2026: SURF RTL and Rogue

## Executive summary

**RSSI has gained targeted reliability fixes and repeatable regression coverage in both SURF RTL and Rogue during 2026.** SURF changes concentrate on negotiation, transmit ordering, and flow control. Rogue changes concentrate on ACK validation, thread/object lifetime, Python frame ownership, and startup/shutdown. The existing wire format is preserved; SURF's public RTL interfaces and register layout are unchanged.

**Delivered on each repository's `main`, compared with January 1:**

- **SURF connection and transmit handling:** invalid peer proposals are handled more defensively, retry counters stay within bounds, NULL keepalives wait behind outstanding traffic, and checksum-error injection targets the checksum field accurately.
- **SURF flow control:** small segment buffers use valid FIFO thresholds, receive backpressure is advertised correctly, and a busy receiver continues sending periodic BUSY acknowledgments.
- **Rogue ACK and lifecycle handling:** out-of-window ACKs no longer discard outstanding retransmission entries; endpoint teardown releases objects and worker threads; startup and stop/restart paths are corrected. [Rogue ACK fix #1457](https://github.com/slaclab/rogue/pull/1457), [lifetime fix #1447](https://github.com/slaclab/rogue/pull/1447).
- **Repeatable verification:** new tests exercise protocol boundaries, payload transfer, frame ownership, and cleanup. SURF's wire-peer tests and Rogue's software-loopback tests remain separate from production Rogue-to-RTL qualification. [SURF foundation #1453](https://github.com/slaclab/surf/pull/1453), [Rogue loopback tests](https://github.com/slaclab/rogue/blob/7d472a45f8cbbec1c08d61b2cb34ae2648abacf4/tests/integration/test_rssi_loopback.py).

**Corrections and regressions during the year:**

- **SURF keepalive compatibility:** an August monitor change incorrectly excluded ACK traffic from server liveness. The October correction restored the January baseline's behavior while retaining periodic BUSY ACKs. [SURF #1489](https://github.com/slaclab/surf/pull/1489).
- **Rogue Python interaction:** protecting Python-owned frame destruction fixed interpreter crashes, but unconditional GIL acquisition can stall ACKs and keepalives behind other Python activity. The narrower GIL fix remains pending. [Rogue #1300](https://github.com/slaclab/rogue/pull/1300), [Rogue #1558](https://github.com/slaclab/rogue/pull/1558).

**Work still outside released `main`:**

- **SURF receive correctness:** validation and payload-memory timing fixes remain in open [SURF #1456](https://github.com/slaclab/surf/pull/1456).
- **Full-duplex stability across endpoints:** SURF's stale-ACK fix awaits release, while Rogue's send-ordering fix remains open. These address complementary receive and transmit failure modes. [SURF #1543](https://github.com/slaclab/surf/pull/1543), [SURF release #1551](https://github.com/slaclab/surf/pull/1551), [Rogue #1559](https://github.com/slaclab/rogue/pull/1559).
- **Rogue server handshake:** correcting the server's initial SYN acknowledgment remains pending. [Rogue #1560](https://github.com/slaclab/rogue/pull/1560).
- **Open reliability and verification gaps:** prolonged-BUSY keepalive starvation, malformed receive frames, and automated production Rogue-to-RTL interoperability coverage remain outstanding.

**Evidence limits:** this review establishes source changes and release status. General throughput improvement, lower FPGA resource use, and complete hardware/interoperability qualification have not been established.

## 1. Comparison and scope

Status was checked on **December 8, 2026**. The comparison uses committed snapshots, excluding local edits and unmerged branch work.

| Snapshot | Exact revision | Release / date |
| --- | --- | --- |
| SURF `main` at the start of January 1, 2026 | [`fc56630d4caedd8ecd16bd11ed3287ab5406aca7`](https://github.com/slaclab/surf/commit/fc56630d4caedd8ecd16bd11ed3287ab5406aca7) | v2.66.0; November 18, 2025 |
| SURF current GitHub `main` | [`6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc`](https://github.com/slaclab/surf/commit/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc) | v2.78.0; November 9, 2026 |
| Rogue `main` at the start of January 1, 2026 | [`0e675adc5402334008b1268ed2a55f15650521bd`](https://github.com/slaclab/rogue/commit/0e675adc5402334008b1268ed2a55f15650521bd) | v6.8.0; December 9, 2025 |
| Rogue current GitHub `main` | [`7d472a45f8cbbec1c08d61b2cb34ae2648abacf4`](https://github.com/slaclab/rogue/commit/7d472a45f8cbbec1c08d61b2cb34ae2648abacf4) | v6.17.0; November 10, 2026 |

Each baseline is the last first-parent `main` commit before January 1 at 00:00 Pacific. Both current `main` revisions were verified through GitHub's branch API and match their local `origin/main`. Rogue's `pre-release` also pointed to its current `main` when checked. PR and issue entries retain the revisions observed during their respective December 8 audits.

SURF scope is production RTL under `protocols/rssi/v1/rtl`. Seven of its eleven files changed: four contain functional or implementation changes; three contain comment corrections only. No production RSSI RTL files were added or removed. Simulation wrappers and tests are discussed as evidence, while the shared depacketizer is called out separately because it affects an RSSI application path. [SURF snapshot comparison](https://github.com/slaclab/surf/compare/fc56630d4caedd8ecd16bd11ed3287ab5406aca7...6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc).

Rogue scope is the C++ RSSI implementation and public headers, plus the `UdpRssiPack` Python wrapper. A related SRP backpressure fix is identified separately. The review does not attempt a complete inventory of changes in every shared transport or utility. [Rogue snapshot comparison](https://github.com/slaclab/rogue/compare/0e675adc5402334008b1268ed2a55f15650521bd...7d472a45f8cbbec1c08d61b2cb34ae2648abacf4).

Sections 2–6 cover SURF; section 7 covers Rogue; section 8 connects the endpoint findings; section 9 records release chronology and audit evidence. Unqualified issue/PR numbers within the SURF sections refer to `slaclab/surf`; Rogue references are explicitly labeled.

## 2. SURF component overview: changes already on `main`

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

## 3. Detailed SURF changes already on `main`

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

## 4. What the SURF regression work established

The regression foundation was authored in July, merged into `pre-release` on July 8, and first reached `main` with v2.73.0 on August 24. It added Python wire-format/checksum helpers, nine simulation wrappers, and leaf/core/application-wrapper tests. The initial default run exercised checksum and header encoding; broader characterization was gated while RTL fixes were prepared. The foundation itself did not modify production RSSI RTL. [PR #1453](https://github.com/slaclab/surf/pull/1453), [foundation commit](https://github.com/slaclab/surf/commit/93567d65c).

Subsequent changes added or enabled focused tests for connection boundaries, TX ordering and injection, monitor behavior, ACK-only server keepalive, and application-FIFO BUSY. The keepalive and FIFO/BUSY corrections have recorded comparisons in which the same directed tests fail with the prior RTL and pass with the correction. The server-core tests use an independent Python wire peer and exercise production RSSI logic. [Main-branch regression guide](https://github.com/slaclab/surf/blob/6b787eea6a52ae4f9ff381e7a6562f1e9fc9dffc/tests/protocols/rssi/README.md).

There are three material limits to that evidence:

- Some core, wrapper, and malformed-traffic scenarios remain gated as known issues or extended tests. The existence of a test does not mean it passes or runs in default CI.
- The monitor regression initially encoded the wrong liveness expectation. Leaf-level agreement with an asserted rule did not establish compatibility between endpoints.
- Python-peer and two-RTL-endpoint simulations do not execute production Rogue or qualify UDP/Ethernet, FPGA timing, resource inference, or deployed hardware behavior. Issue #1490 tracks the production-peer regression gap.

No simulations or synthesis were rerun for this report. Validation results cited here are historical results recorded in the linked PRs and repository documentation.

## 5. SURF open PRs and changes awaiting `main`

All 24 open SURF PRs at the original audit were checked by changed-file list. Two contained direct RSSI production RTL changes. The documentation PR carrying this report was created afterward and is outside that RTL inventory.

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

## 6. SURF open issues at the audit snapshot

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

## 7. Rogue software changes

### 7.1 Changes delivered on `main`

| Area | Change from the January baseline | First release |
| --- | --- | --- |
| Startup and negotiated buffers | `UdpRssiPack` defers server UDP receive-buffer programming until RSSI opens, replacing a fixed delay. The server waits in a background helper so startup does not block another endpoint in the same Root. Client startup retains its optional synchronous wait. [Rogue #1135](https://github.com/slaclab/rogue/pull/1135) | v6.8.5 |
| Shared flags and counters | Controller counters, local/remote BUSY flags, and worker-enable flags become atomic. Worker pointers receive safe initial values. These are specific race and initialization fixes, not a complete controller concurrency redesign. [Controller change](https://github.com/slaclab/rogue/commit/b1a669c96), [worker change](https://github.com/slaclab/rogue/commit/ae33ab190) | v6.12.0 |
| Python frame ownership | Retransmission-header and reset-queue cleanup releases Python-owned frames under the GIL. This prevents interpreter aborts when a transport thread destroys frames carrying Python reference-counting callbacks. Headers are moved out of the TX lock before acquiring the GIL. [Rogue #1300](https://github.com/slaclab/rogue/pull/1300) | v6.16.0 |
| Full shutdown | `UdpRssiPack._stop()` stops UDP after RSSI. The associated UDP correction waits for shared ownership before allocating receive frames and uses bounded receive waits so shutdown does not depend on another datagram arriving. [Delivered commit](https://github.com/slaclab/rogue/commit/0abee3078) | v6.16.0 |
| User stop/restart | The exposed `stop` command stops only RSSI, leaving UDP available for a subsequent `start`. Full Root shutdown still closes both layers. This corrects the restart regression caused by routing the command through full shutdown. [Rogue #1397](https://github.com/slaclab/rogue/pull/1397) | v6.17.0 |
| Object and worker lifetime | Weak endpoint-to-controller references break ownership cycles. Client/server destruction explicitly stops the application queue and joins its worker. Orphaned endpoints no longer dereference a released controller. [Rogue #1447](https://github.com/slaclab/rogue/pull/1447) | v6.17.0 |
| ACK-window validation | Incoming ACKs must refer to the outstanding transmit window, using modulo-256 distances under the TX lock. Stale/out-of-window ACKs and ACKs for the next, unsent sequence no longer discard outstanding retransmission entries. [Rogue #1457](https://github.com/slaclab/rogue/pull/1457) | v6.17.0 |

The lifecycle change adds an idempotent `Application::stop()` that performs terminal worker shutdown. This is distinct from the restartable RSSI control exposed by `UdpRssiPack`. Smaller v6.17.0 fixes correct swapped values in the buffer-too-small error and replace the wrapper's constructor `super` call so subclasses do not recurse. [Rogue #1447](https://github.com/slaclab/rogue/pull/1447), [Rogue #1421](https://github.com/slaclab/rogue/pull/1421), [subclass correction](https://github.com/slaclab/rogue/commit/17c7646da).

Documentation and logging were also substantially revised. The wire-header codec implementation, `Header.cpp`, is unchanged between the two snapshots. The delivered changes do not constitute a new RSSI packet format.

### 7.2 Related SRP fix affecting RSSI backpressure

Rogue PR #1302, delivered in v6.16.0, allows earlier SRPv0/SRPv3 responses to complete while a later request is blocked in transmission. Previously, the synchronous send retained a transaction lock that response processing could need. In a PacketizerV2/RSSI stack, the resulting response-worker stall could fill queues, block the RSSI application consumer, assert BUSY, and stop ACK progress. Releasing the transaction lock before sending breaks that dependency. [Rogue #1302](https://github.com/slaclab/rogue/pull/1302).

This is a host-side SRP correction with RSSI consequences. It should not be attributed to an RSSI state-machine change or treated as proof that all full-duplex stalls are resolved.

### 7.3 Open Rogue PRs

These changes were open and unmerged when inspected. They are absent from both the checked Rogue `main` and `pre-release` snapshots.

| PR | Proposed behavior | Significance and evidence limits |
| --- | --- | --- |
| [Rogue #1558 — conditional GIL acquisition](https://github.com/slaclab/rogue/pull/1558) | Acquire the GIL during retransmission-header cleanup only when a header owns a Python-backed frame. | The v6.16.0 safety fix currently waits for the GIL on every transmit and ACK cleanup, including native C++ traffic. Other Python activity can therefore delay ACKs/NULLs until the FPGA times out. The PR reports a regression and KCU105 hardware reproduction/correction. Reset-state queue draining still takes the GIL. |
| [Rogue #1559 — transmit ordering](https://github.com/slaclab/rogue/pull/1559) | Serialize header assignment and transport submission using a separate `txSendMtx_`, including retransmissions. Release `txMtx_` before calling the transport so immediate ACK callbacks and ACK processing remain possible. | Prevents a later-stamped frame from overtaking an earlier one and placing backward ACK numbers on the wire. The patch also avoids waiting for the send lock when a retransmission scan finds nothing due. It has native send-order and immediate-ACK regression coverage; it remains unmerged. |
| [Rogue #1560 — server SYN acknowledgment](https://github.com/slaclab/rogue/pull/1560) | Initialize `ackSeqRx_` from the received client SYN before sending SYN-ACK. | Corrects the initial SYN-ACK and early NULL/ACK frames acknowledging zero until application delivery updates the frontier. Applies when Rogue is the server, rather than the common Rogue-client/FPGA-server pairing. A fake-client native regression is reported. |
| [Rogue #1613 — retry-period units](https://github.com/slaclab/rogue/pull/1613) | Correct `LocTryPeriod` API comments from microseconds to milliseconds. | Documentation only; no timer behavior change. |

The inspected production patches are pinned by PR heads: #1558 `bdd4357d033a596e0f583a78675df23073c1c953`, #1559 `d33e9708cd6a0d0a6a37b5f6bf1b8cbb527bc701`, and #1560 `b1fb95639f6695b56b432c3233b290426962c78c`. The send-ordering description above follows the actual patch, rather than its older title suggesting that `txMtx_` stays held across the send.

### 7.4 Regression evidence and excluded proposals

Delivered tests cover Rogue-to-Rogue UDP handshake and transfer, clean-path retransmission counts, shutdown, object/thread release, Python-owned retransmission frames, ACK-window boundaries, wrapper lifecycle, and error diagnostics. The new ACK tests require outstanding frames to remain retransmittable after a stale or unsent ACK, then accept a valid partial/cumulative acknowledgment. These are software tests; the loopback suite is skipped on macOS because of timing sensitivity. [Loopback suite](https://github.com/slaclab/rogue/blob/7d472a45f8cbbec1c08d61b2cb34ae2648abacf4/tests/integration/test_rssi_loopback.py), [ACK-window suite](https://github.com/slaclab/rogue/blob/7d472a45f8cbbec1c08d61b2cb34ae2648abacf4/tests/cpp/protocols/rssi/test_ack_window.cpp), [Python-frame regression](https://github.com/slaclab/rogue/blob/7d472a45f8cbbec1c08d61b2cb34ae2648abacf4/tests/integration/test_rssi_python_frame_release.py).

Three historical proposals were closed without merging and must not be counted as delivered: [Rogue #1155](https://github.com/slaclab/rogue/pull/1155) on segment sizing, [Rogue #1204](https://github.com/slaclab/rogue/pull/1204) on broader application/controller concurrency and lifecycle, and [Rogue #1246](https://github.com/slaclab/rogue/pull/1246) on peer-parameter clamping. In particular, current Rogue handshake code still adopts peer parameters directly; the SURF connection-validation improvement does not imply equivalent software clamping. Likewise, the limited atomic-field changes do not imply that the broader concurrency proposal was delivered.

No Rogue tests or hardware experiments were rerun for this report. Test and hardware outcomes are attributed to their source PRs. This Rogue review identifies relevant pending PRs, but is not an exhaustive audit of all open Rogue issues.

## 8. How the endpoint changes fit together

| System concern | SURF contribution | Rogue contribution |
| --- | --- | --- |
| Backward or stale ACKs | Pending release of #1543 makes the FPGA TX acknowledgment walk tolerate stale/reordered ACKs safely. | Released #1457 protects Rogue's own outstanding window. Pending #1559 prevents send-side reordering that can produce backward ACKs. These protect different paths. |
| Healthy traffic followed by NULL timeout | Delivered #1489 restores liveness refresh from accepted ACK/BUSY traffic. | Pending #1558 prevents unrelated Python GIL ownership from stalling native RSSI ACK/NULL traffic. Correct RTL liveness rules cannot compensate for traffic that software fails to send. |
| Backpressure and stalled progress | Delivered FIFO/BUSY fixes advertise receiver pressure correctly; prolonged-BUSY issue #1580 remains open for the RTL endpoint pair. | Delivered SRP #1302 removes one host-side lock dependency that can block response consumption and propagate BUSY. It does not establish the behavior of every BUSY/keepalive combination. |
| Verification confidence | Production RTL is exercised with Python wire peers and RTL endpoint pairs. | Production software has loopback and focused native regressions. SURF issue #1490 still tracks automated qualification of the actual Rogue-to-RTL pairing. |

These connections explain why reported full-duplex improvements may depend on several fixes. Combined-system observations should not be assigned wholly to one RTL or software patch. The distinct failure mechanisms and pending release states should remain visible when selecting a firmware/software pairing for acceptance testing. [SURF full-duplex investigation](https://github.com/slaclab/surf/issues/1542), [interoperability follow-up](https://github.com/slaclab/surf/issues/1490).

## 9. Release chronology and source audit

### SURF releases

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

### Rogue releases

| First on `main` | RSSI-relevant content |
| --- | --- |
| v6.8.5 — March 16 | Negotiation-aware server UDP receive-buffer setup. |
| v6.12.0 — May 1 | Atomic counters/BUSY/worker flags and worker initialization. |
| v6.16.0 — October 27 | Python-owned frame-release safety, UDP shutdown integration, and the related SRP backpressure correction. The unconditional GIL-acquisition regression is present. |
| v6.17.0 — November 10 | ACK-window validation, endpoint ownership-cycle cleanup, restartable RSSI stop command, subclass initialization, and buffer-error diagnostics. |
| Pending, not assigned here to a release | Conditional GIL acquisition (#1558), send ordering (#1559), server SYN acknowledgment (#1560), and retry-unit documentation (#1613). |

### Audit method and limits

Release ancestry in both repositories was checked locally against first-parent `main` history and tags. Source changes were inspected both as complete baseline-to-main diffs and as individual commits. Key SURF production commits are [connection `16b6fd127`](https://github.com/slaclab/surf/commit/16b6fd127), [monitor `34f78ff61`](https://github.com/slaclab/surf/commit/34f78ff61), [TX `3e65a780d`](https://github.com/slaclab/surf/commit/3e65a780d), [FIFO threshold `304d5b49a`](https://github.com/slaclab/surf/commit/304d5b49a), [keepalive restoration `6b6771a9f`](https://github.com/slaclab/surf/commit/6b6771a9f), [BUSY source `0450eda88`](https://github.com/slaclab/surf/commit/0450eda88), and [BUSY reset qualification `ec5e882bc`](https://github.com/slaclab/surf/commit/ec5e882bc).

The raw SURF production-RSSI diff is seven files, 238 inserted lines and 204 deleted lines; that includes formatting, comments, and removal of duplicated RAM instantiation code. These figures are an audit aid, not a measure of reliability improvement.

GitHub review included the full open SURF issue search, an RSSI-specific search, changed-file lists for all open SURF PRs at the initial audit, metadata and production RTL patches for #1456/#1551, and the linked issue/PR discussions. The subsequent Rogue review checked RSSI-related PR history, merge status, branch tips, and the actual production patches for #1558/#1559/#1560. Historical draft wording was checked against merge status and source ancestry. Report publication changes documentation only; no RTL or software implementation changes or new test runs were made.
