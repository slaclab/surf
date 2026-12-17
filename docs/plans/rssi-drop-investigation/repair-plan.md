# RSSI repair sequence

Restore reliable progress under a full window, ACK loss and BUSY, while
preserving ordered, exactly-once delivery. Keep the wire format, negotiated
defaults, core interfaces and register map stable. The
[investigation](README.md) records the baseline failures and existing tests.

## First milestone: full-window BUSY recovery

The receiver guard is already on `rssi-drop-investigation`. Twelve focused
pytest cases pass, including both formerly failing window tests. The next
implementation is the Rogue sender's shared credit enforcement, together with
the keepalive behavior needed when no sequence credit is available.

A timer-only capacity check is insufficient: application and timer threads
can race between checking capacity and inserting a segment. Reserve sequence
credit atomically with the send-list update. Both DATA and NULL must use the
same rule. Pure ACK consumes no credit. Keep allocation, callbacks, waiting,
shutdown and Python frame ownership consistent with Rogue's locking rules.

Suppressing an excess NULL also removes the traffic that may have kept the
server alive during BUSY. The recommended fallback is an ACK-only keepalive
using the next-send SEQ without consuming it. Qualify that against the real
RTL before adopting it: current RX can reject pure ACKs whose SEQ is ahead of
current-or-next after lost forward DATA. Draft Q-06/Q-08 identify this unresolved
interaction. Recommended policy for review is to admit an established pure ACK
using validated framing, checksum and reverse-ACK rules independently of forward
DATA sequencing. Record the decision and its tests explicitly; do not silently
relax DATA, NULL or RST admission along with it.

## Reviewable changes and acceptance

Keep each repair independently reproducible and reviewable. These are logical
change boundaries, not authorization to stage, commit or publish them.

| Order | Change | Required evidence |
| --- | --- | --- |
| 1 — present | Reject a new NULL targeting an occupied RX slot. | Baseline fails; guard passes full-window replay, ACK monotonicity and wrap, while ACK/duplicate/excess-DATA controls remain passing. Existing 127-word and four-word tests run by default. Hardware pending. |
| 2 — next | Enforce Rogue sequence credit atomically and preserve full-window keepalive. Resolve the required pure-ACK admission behavior as its own focused change if needed. | Three outstanding DATA permit the fourth-slot NULL; four never permit a fifth. Race application sends with timer expiry and ACK release. Hold BUSY across several NULL periods, release it, lose a release update, and verify recovery with and without lost forward DATA. Close/reset while a sender waits must terminate cleanly. |
| 3 | Fix RTL ACK snapshot accounting. | The monitor retires only the ACK value captured for the actual outbound header. Preserve later progress while a header is being built or stalled. Pass the 0–15-clock gap sweep, wrap, standalone/piggybacked ACKs and transport backpressure. |
| 4 | Repair duplicate-triggered ACK scheduling in RTL and Rogue. | A recognized, fully validated duplicate already covered by an advertised ACK requests that ACK again. Verify sender-window release with no fresh application DATA, loss of the final ACK, repeated duplicates, wrap and exactly-once delivery. A duplicate still waiting behind application pressure must not advance the ACK prematurely. |
| 5 | Retain remote BUSY only from fully accepted segments. | Bad-checksum BUSY assertion and release have no retry effect. Extend to framing/length errors and rejected admission. Valid BUSY persists between packets and clears on connection reset. Include retry continuity and status/history checks. |
| 6 | Qualify the combined implementation. | Full default regressions, promoted defect cases, real Rogue against RTL, then the fixed hardware matrix with pinned binaries/images and packet traces. |

ACK snapshot accounting precedes duplicate scheduling because both affect
which ACK obligations remain pending. Edge-detecting the existing header strobe
alone is not proof of correctness: the monitor must use the same snapshot as
the encoded header. A duplicate-response request arriving during transmission
must survive unless that transmission actually satisfies it. Additional
duplicates must not postpone its first response deadline.

BUSY needs retained accepted state, rather than a one-cycle `valid AND busy`
pulse. A valid DATA header with an invalid/truncated payload must not commit
BUSY or its reverse ACK. Retaining BUSY does not by itself settle freshness of
reordered valid BUSY updates; keep lost-release recovery in the integration
matrix.

## Verification method

For each change:

1. Run the corresponding reproducer against its pinned baseline and record
   the failing assertion. Existing baseline evidence can be reused when test
   stimulus and expectations are unchanged.
2. Make the smallest coherent repair, then run the reproducer plus positive,
   rejected-input, reset, backpressure and wrap controls relevant to that path.
3. Promote its known-issue gate when the defect is fixed. Keep the remaining
   failures visible and gated separately. Document any draft-policy decision.
4. Run VSG for edited VHDL, focused Python/native checks, and the appropriate
   subsystem regression. After integration, run the complete default RSSI suite.

Rogue work belongs on a dedicated branch in its own repository. Test both the
declared hardware version `v6.17.0-4-g6f68bd670` and the corrected build using
the independent peer. A passing Python imitation of Rogue is insufficient.

For each cross-endpoint repair, compare baseline/baseline, fixed receiver with
baseline sender, baseline receiver with fixed sender, and both fixed. Capture
the boundary behavior as well as final payload counts. This distinguishes a
sender that obeys credit from a receiver that safely handles excess traffic,
and exposes compatibility dependencies in ACK-only keepalive.

## Hardware acceptance

Start with the previously failing dual-port 1,000-byte echoes, burst 256 and
5 ms consumer pauses, using matched socket capacities. Include the unpaused
control. Keep the measured four-slot window and 20 ms retry setting fixed.
Repeat across fresh connections, then extend to 4,096-byte fragmentation,
PRBS integrity and longer soaks.

Record application delivery/order, both connection counters, retry/drop
counters and socket drops. Capture UDP traffic before the first prolonged BUSY
interval and derive outstanding sequence depth from DATA/NULL and cumulative
ACKs. Observe RX slot occupancy and read/write pointers if FPGA instrumentation
is available. A monitor carried over the failing RSSI connection cannot be the
only evidence at disconnect.

Success requires continuous connection during the bounded pressure tests,
bounded recovery after loss/release, no ACK retreat, no credit overflow, and
exactly-once payload delivery. Silence and retry exhaustion must still cause
the intended connection failure. Increased timeouts or a lower drop count alone
do not establish those properties. PRBS errors without an RSSI failure remain
a separate open investigation.

## Current status

The receiver guard and its default regressions are implemented. Sender credit,
ACK accounting/repair and accepted BUSY state remain open. This plan adds no
further implementation changes or test results; the existing validation and
hardware limitations are recorded in the investigation README.
