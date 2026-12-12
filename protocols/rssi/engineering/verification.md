# RSSI requirement-to-test map

These implementation engineering notes map the
[review draft](../spec/rssi-v1.md) to tests and missing acceptance. This map is
not part of the protocol specification. "Existing" means source exists at the
branch baseline, not that it was run in this documentation task or that every
scenario passes. See the
[RSSI test guide](../../../tests/protocols/rssi/README.md) for gate semantics.

Each ID is an explicit anchor in the specification, for example
[RSSI-LIVE-02](../spec/rssi-v1.md#RSSI-LIVE-02). Compact ranges below retain the
full IDs (`RSSI-LIVE-01/02/03` means three distinct rules). Narrative examples
and state/timer summaries are explanatory and do not add requirements.

| Requirement IDs | Existing SURF source | Additional evidence needed |
| --- | --- | --- |
| RSSI-SCOPE-01/02, RSSI-WIRE-01/02/03/04/05/06 | [HeaderReg](../../../tests/protocols/rssi/test_RssiHeaderReg.py), [wire oracle](../../../tests/protocols/rssi/rssi_test_utils.py), [RX](../../../tests/protocols/rssi/test_RssiRxFsm.py) | Golden byte vectors independently encoded/decoded by real Rogue; complete flag grammar and field offsets |
| RSSI-CHK-01/02 | [Checksum](../../../tests/protocols/rssi/test_RssiChksum.py), HeaderReg, RX | SYN second-fold carry vector, checksum-disabled compatibility, invalid header side-effect checks |
| RSSI-NEG-01/02/03/04/05, RSSI-CONN-01/02 | [Connection FSM](../../../tests/protocols/rssi/test_RssiConnFsm.py), [core](../../../tests/protocols/rssi/test_RssiCore.py) | Real peers, mismatched parameters, asymmetric capacities, role reversal, exact payload boundaries, loss of each handshake message |
| RSSI-SEQ-01/02, RSSI-ACK-01/02 | [TX](../../../tests/protocols/rssi/test_RssiTxFsm.py), RX, [stale ACK](../../../tests/protocols/rssi/test_RssiCoreStaleAck.py) | Real peer wrap, stale/future ACK classification, duplicate reverse ACK, full-window and delayed-packet checks |
| RSSI-ACK-03/04, RSSI-RTX-01/02 | [Monitor](../../../tests/protocols/rssi/test_RssiMonitor.py), TX, core | Seeded DATA/ACK loss; repeat ACK after covered duplicates; prove original sender slot release; oldest response deadline under repeated arrivals; retransmitted payload equality; retry-budget traces; NULL with outstanding DATA |
| RSSI-BUSY-01/02/03 | [Core BUSY](../../../tests/protocols/rssi/test_RssiCoreBusy.py), Monitor, core/wrapper | Both consumers stalled, lost release, renewed progress, realistic timeout budgets, real FIFO/XPM behavior |
| RSSI-LIVE-01/02/03/04 | Monitor, [core keepalive](../../../tests/protocols/rssi/test_RssiCoreKeepalive.py) | Real Rogue ACK-only replies; full-window/remote-BUSY keepalive for multiple NULL periods; no NULL slot overrun; silence after BUSY; Rogue server-role qualification; distinguish the reported #1580 result from baseline coverage |
| RSSI-CLOSE-01/02 | core, [multi-stream wrapper](../../../tests/protocols/rssi/test_RssiCoreWrapperMultiStream.py) | Peer process death, mid-frame reconnect, no old local payload replay, first SRP transaction after reconnect |
| RSSI-RX-01/02/03 | RX; later hardening belongs to PR #1456, not this baseline | #1578/#1579; SYN boundary and payload overruns; no malformed-input ACK/BUSY/liveness effects; pure ACK SEQ after lost DATA; NULL beyond a gap; RST after loss; classify Q-08 outcomes before claiming conformance |
| RSSI-ADAPT-01/02 | [Wrapper](../../../tests/protocols/rssi/test_RssiCoreWrapper.py), multi-stream wrapper | Real packetizer versions/options, partial final bytes, routing, hardware resource/timing and complete deployed stack |

Broad core, wrapper, multi-stream and AXI-Lite nodes are gated in this baseline.
Do not count them as passing default coverage. Independent wire-peer tests
remain necessary even after real-Rogue pairing: normal software will not
generate all malformed framing and invalid ACK scenarios.

## Revision 0.4 requirement changes

The original 36 IDs remain; three new IDs make previously missing obligations
explicit. No existing test is newly certified by this documentation change.

| Rules | Change from revision 0.3 | Verification consequence |
| --- | --- | --- |
| RSSI-ACK-04, new | Bounded repeat ACK for a recognized duplicate already covered by the advertised frontier | Observe sender-buffer release, not only duplicate-free application output |
| RSSI-LIVE-04, new | Keepalive obligation survives remote BUSY; NULL still consumes the ordinary window | Hold pressure across multiple NULL intervals and preserve true silence detection; Q-06 mechanism remains proposed |
| RSSI-RX-03, new | Receive-action matrix and atomic control qualification; explicit open SEQ policies | Independently check payload, reverse ACK, BUSY, and liveness effects; Q-08 remains open |
| RSSI-ACK-03, refined | Define nonzero threshold, earliest pending deadline, and NULL response ceiling | Threshold-minus/at/plus, timeout, repeated arrivals, pending application pressure, and NULL behind DATA |
| RSSI-CONN-01/02, refined | Ordinary client/server local completion events; narrow Q-05 to recovery | Assert exact role-local readiness and no early application delivery; test recovery separately |
| RSSI-SEQ-02, clarified | NULL cannot acknowledge across a DATA gap | Lost DATA followed by NULL must preserve the cumulative frontier |
| RSSI-ADAPT-01, extended | Explicit peer association and documented sequence-lifetime assumptions | Unrelated-peer datagrams cannot mutate a connection; identify reuse assumptions in each result |
| Scope and terminology | Put the lifetime qualification beside the reliability promise; distinguish receive, advertised, and peer ACK frontiers | No unqualified claim of arbitrary-delay protection |

Q-02 through Q-09 now include concrete review directions or proposed resolutions.
They are not additional normative rules. Tests using a proposal must record
that interpretation until the corresponding decision is adopted.

## Required interoperability fixture

Use an actual Rogue RSSI client against the production SURF server core at
the transport boundary, then include `RssiCoreWrapper` and the matching Rogue
packetizer. Place the simulation bridge **below RSSI**, preserving datagrams;
a TCP bridge attached to the application or register interface bypasses RSSI
and cannot qualify it. Existing SURF [SimLink clients](../../../simlink/docs/rogue-clients.md)
provide reusable connection infrastructure, not an existing RSSI test.

Add a deterministic impairment layer with a recorded seed for loss, duplicate,
reorder, delay, and header corruption. Use operation deadlines, bounded
process shutdown, and payload/sequence scoreboards in both directions. Treat
unexpected skipped tests or zero matched scenarios as failures in required CI.
Account explicitly for wall-clock software timers and simulator time without
disabling the timer behavior being tested.

## Hardware acceptance profile

Extend [Simple-10GbE-RUDP-KCU105-Example](https://github.com/slaclab/Simple-10GbE-RUDP-KCU105-Example)
with checked traffic sources/sinks in both directions and configurable receive
backpressure. Its existing hardware paths use RSSI and Rogue; its direct-TCP
simulation mode bypasses RSSI. The existing RoCEv2 PRBS runner is a runner
pattern, not RSSI payload-integrity evidence.

| Scenario | Required observation |
| --- | --- |
| Bidirectional and one-way streaming | Exact payload/length/order, no duplicates, sustained progress |
| ACK-only reverse traffic | No periodic reconnect; silence subsequently causes server liveness closure |
| Small, exact-limit, and segmented frames | Correct boundaries and upper-layer reassembly at standard and jumbo MTU |
| Long runs and full windows | Repeated sequence wrap without corruption or unexplained link resets |
| Slow consumers and repeated BUSY | BUSY asserted, refreshed, released, then progress without loss |
| Controlled loss and reordering | Expected retries; eventual intact delivery or explicit bounded failure |
| Peer restart, local reset, reconnect | Old buffered data canceled; first new SRP operation completes |
| Baseline/candidate pairing matrix | Deployed and candidate Rogue/firmware combinations qualify separately |

Every result should record exact SURF/Rogue commits, image hash, FPGA target,
Vivado version, clock, MTU, packetizer options, negotiated fields, duration,
seed, payload/sequence errors, reconnects, retry/drop counters, throughput,
and latency. A short smoke run and a soak report have different scopes.
Zero retransmissions is not the pass criterion during deliberate loss.
Preserve bounded logs/captures on failure. Check synthesis, RAM inference,
resources and routed timing separately from behavioral acceptance.
