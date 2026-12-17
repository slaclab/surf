# RSSI repair sequence

Restore reliable progress under a full window, ACK loss and BUSY while
preserving ordered, exactly-once delivery. Keep the wire format, negotiated
parameter values, public core interfaces and register addresses stable; call
out changes to timer/retry semantics and direct leaf interfaces explicitly.
The [investigation](README.md) records baseline failures and hardware evidence.

The [PR split and hardware qualification plan](pr-split.md) defines delivery
for **both SURF and Rogue**: retain the two existing foundation PRs, then one
recovery PR per repository. Qualify the combined stacks in one main hardware
campaign rather than repeating a full campaign for every PR. Additional PRs
are conditional on distinct defects or substantial redesigns, not preallocated
for every remaining test.

## Current implementation status

Updated 2026-12-17. This supersedes the earlier status that listed SURF
replacement ACKs, accepted BUSY and lost-release recovery as unimplemented.
The linked investigation remains a historical record of those failures.

| Repair | SURF | Rogue | Evidence still needed |
| --- | --- | --- | --- |
| Window credit and occupied RX slots | New NULL cannot overwrite unread DATA; implemented in #1596. | Timer NULL credit and ACK-only fallback implemented in #1646, on #1559 send ordering/admission. | Final synchronized heads, actual paired endpoints and board acceptance. |
| Transmitted ACK accounting and ACK-only admission | Frozen ACK snapshot and validated pure-ACK admission implemented in #1596. | Preserve #1559 ordering and the NULL-credit follow-up. | Mixed-version checks under lost forward DATA and full windows. |
| Duplicate replacement ACKs | Retention across frozen/stalled headers implemented in `rssi-ack-busy-recovery`. | Recovery follow-up remains to implement for DATA/NULL. | Real Rogue pairing and combined stress. |
| Accepted BUSY state | Retained only on complete RX acceptance; malformed duplicate framing tightened. | Full admission review and recovery follow-up remain; checksum-only checks are insufficient. | Rejected sequences/payloads must not apply BUSY or reverse ACK effects. |
| Lost BUSY release and receive silence | Periodic current status, blocked-client ACK fallback and both-role silence timeout implemented. | Matching periodic recovery, receive-silence and transition-only retry resumption remain. | Both receivers pressured, lost/reordered status, deployment service bounds. |
| Retry accounting and timing | Additional-retry budgets retained per slot; unchanged ACKs cannot replenish them. | Reconcile original-inclusive counting with the selected additional-retry contract and preserve survivors. | Retry scheduling under sustained DATA, timer conversion and ownership checks below. |

SURF #1456 has merged; [#1596](https://github.com/slaclab/surf/pull/1596)
now targets `pre-release`. [Rogue #1646](https://github.com/slaclab/rogue/pull/1646)
still targets [#1559](https://github.com/slaclab/rogue/pull/1559)'s
`fix-rssi-send-order` branch. Recheck current refs before starting follow-ups.
The old `rssi-window-credit` development history and its discarded prototype
are not substitutes for the focused PR branches.

The SURF recovery work is committed as `cb2ec772d` and `db673a1c0`.
[Its plan](../rssi-ack-busy-recovery/PLAN.md) records 55 default pytest targets
covered across the full run and focused assertion rerun, 14 expected skips,
and the subsequent arithmetic-package correction with six passing monitor
targets. The full integration suite was not repeated after that correction.
Earlier Rogue native/UDP-peer checks qualify the source identities recorded
in its `docs/plans/rssi-window-credit/COMPLETED.md`, not newly advanced PR heads.
No combined Rogue/RTL or fixed-hardware acceptance is claimed.

## Remaining work and PR ownership

1. **SURF payload lifetime:** hold a retry after header construction, retire its
   slot by ACK, then reuse that RAM for new application DATA. Prove the held
   retry retains its original payload. This is an unverified risk, not yet a
   demonstrated defect. Test with S2; use the split criteria if a redesign is
   needed.
2. **SURF retry scheduling:** bound retry delay for older outstanding DATA while
   newer DATA/NULL continue. The shared timer can restart on header activity;
   bounded retry counts alone do not prove bounded service. Test with S2.
3. **Rogue recovery parity:** implement R2's accepted-state, replacement-ACK,
   periodic status, silence and retry behavior against the
   [Q-06 contract](../rssi-ack-busy-recovery/q06-contract.md), preserving R1/#1559.
   Recheck current upstream handling of frame lifetime/GIL and waiting-producer
   reset/stop before treating historical concerns as unfixed defects.
4. **Combined stress and gates:** add simultaneous pressure/loss coverage and
   audit remaining AXI-Lite/core/wrapper/multi-stream gates. Promote passing
   cases; assign distinct reproduced defects rather than counting each skipped
   target as a separate bug or PR.
5. **Qualification:** fractional clocks-per-time-unit, bounded status service,
   FPGA resources/timing, real Rogue-to-RTL and hardware acceptance. Freeze
   synchronized candidate SHAs before the shared campaign.

Older-sequence/history admission, sequence lifetime across wrap/reconnect and
handshake confirmation remain protocol-design follow-ups, not additions to the
current recovery PRs. Unassigned PRBS/fragmentation failures must be investigated
on their evidence rather than assumed fixed by RSSI connection recovery.

## Verification method

For each repair, retain a defect-catching assertion and a failing baseline
comparison when practical. Positive, malformed-input, reset, backpressure and
wrap controls belong in the same PR. Remove a known-issue gate only after its
specific failure is repaired; do not infer coverage from a zero-test selection.

ACK retirement must use the transmitted snapshot. New receive progress and
duplicate-response requests arriving during an older header must remain pending;
repeated duplicates cannot postpone the first obligation. Do not acknowledge
retained but undelivered DATA early.

BUSY and reverse ACK effects require full segment acceptance, including payload
termination and framing. A held accepted BUSY is distinct from parser flags or
one-cycle valid pulses. Reordered valid BUSY still needs subsequent current
status; no existing wire field proves its freshness.

Run VSG and appropriate cocotb regressions for SURF. Run Rogue's native RSSI/SRP
checks with Python enabled and disabled, real wire-peer tests and applicable
Linux concurrency/lifecycle cases. The independent wire peer must use the
actual Rogue implementation where software conformance is being claimed.

Compare baseline/baseline, corrected firmware with baseline software, baseline
firmware with corrected software, and both corrected at the **stack level**.
Use per-fix simulations/native reproducers for finer attribution. The
[hardware plan](pr-split.md#one-main-hardware-campaign-for-the-combined-stacks)
limits physical-image combinations and avoids a full soak for every PR.

## Hardware acceptance

Track the [issue 1542 version matrix](issue-1542.md) explicitly: the measured
Rogue source lacks PR 1558, while the development base includes it, and all
measured firmware already includes SURF PR 1543. Separate those existing fixes
from PR 1559's ordering and our NULL-credit/snapshot repairs when attributing
improvements or remaining failures.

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

## Delivery and completion

Open focused drafts without waiting for every broader design question. Their
Details must disclose dependencies, compatibility changes and qualification
gaps. Use one shared hardware report naming the exact combined revisions;
do not describe an intermediate PR head as independently hardware-tested when
only the full stack was tested.

The default grouping is S1/R1 foundations followed by S2/R2 recovery, with
reviewable commits inside each. Concrete ownership/scheduling failures that
require a separate S3/R3 remain release blockers for affected deployments.
See the [split criteria and execution order](pr-split.md) before growing a PR
or creating another one.
