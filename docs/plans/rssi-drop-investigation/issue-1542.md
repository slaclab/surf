# Relationship to SURF issue 1542

[SURF issue 1542](https://github.com/slaclab/surf/issues/1542) reports severe
full-duplex throughput loss and FPGA-initiated `ackErr` resets with Rogue
v6.16.0/v6.17.0. It is a useful shared tracking issue for this investigation,
but its original reset mechanism is distinct from several newer defects.

## Mechanism and fix mapping

| Report or finding | Relationship and status |
| --- | --- |
| Rogue sends headers out of stamping order, causing backward reverse ACKs | Direct match to open Rogue [PR 1559](https://github.com/slaclab/rogue/pull/1559). It overlaps our atomic DATA admission and adds send ordering. Its NULL credit gap is independently reproduced and still needs our follow-up. |
| TX ACK walk follows a live ACK, or processes a stale ACK admitted during a walk | Addressed by merged SURF [PR 1543](https://github.com/slaclab/surf/pull/1543). Present in our starting branch and every measured BICEP image. |
| GIL contention stalls ACK/NULL traffic until the FPGA times out | Addressed by merged Rogue [PR 1558](https://github.com/slaclab/rogue/pull/1558). Present in our development base, absent from the measured Rogue source. No GIL stall was established in the BICEP captures. |
| Monitor retires receive progress newer than the outgoing header's ACK snapshot | Our new `RssiHeaderReg`/`RssiMonitor` repair. This accounts for ACKs we send; PR 1543 handles ACKs we receive to free local TX slots. They fix separate state machines. |
| NULL exceeds sender credit and overwrites an occupied receiver slot | Our four-slot BUSY/NULL reproducer and RX guard. Not the stale-ACK walk mechanism from issue 1542. Its replay signature matches BICEP, but the initiating hardware occupancy remains uncaptured. |
| Missing replacement ACKs, lost BUSY-release recovery, rejected BUSY changing retry behavior | Additional recovery/admission holes. Remain open and cannot be counted as fixed by PRs 1543, 1558 or 1559. |

The issue's [ZCU102 follow-up](https://github.com/slaclab/surf/issues/1542#issuecomment-6946489004)
reports that PRs 1543 and 1558 removed resets while backward ACKs and many
segment drops remained. Its send-order patch then removed those drops. This
supports distinguishing connection survival, rejected segments, payload
integrity and throughput in our acceptance tests. Those are reported results
from that setup, not measurements on BICEP or a qualification of our new fixes.

## Verified source identities

Local ancestry and source inspection establish:

- SURF merge `c50df1c9d` (PR 1543) is an ancestor of starting revision
  `d2051e2d9` and all measured images: `3f6346909`, `5ce009d64`, `d68586e5e`.
- Rogue merge `f3e5cfc51` (PR 1558) is an ancestor of development base
  `6f80b8f20`, but not measured revision `6f68bd670`.
- This is a source difference, not just a merge-history distinction:
  `releaseHeaders()` at `6f68bd670` acquires the GIL whenever Python is
  initialized. The development base first checks whether any released header
  owns a Python frame. The hardware report names
  `v6.17.0-4-g6f68bd670`; the installed binary has not been disassembled or
  compared against a complete build provenance record.

Thus a comparison between the measured installed Rogue and our current source
changes more than NULL credit. PR 1558 must be identified explicitly in the
software matrix. Its absence is a plausible independent timeout source, not
proof that it caused the 325–342 ms BUSY plateau or NULL replay failures.

## Next qualification

Use issue 1542 as related tracking context, retaining per-defect reproducers.
The sender follow-up now includes PR 1559 (merged as `318bf605d`), including
its PR 1558 prerequisite, and keeps the additional NULL guard identifiable.
The integration decision and isolated PR 1559 comparison are recorded in
`~/rogue/docs/plans/rssi-window-credit/PR1559.md`.

On hardware, pin software and firmware revisions separately and observe:

- Wire SEQ/ACK order and outstanding DATA/NULL depth.
- First reset initiator and fresh `ackErr`, NULL-timeout and retry status.
- BUSY transitions, cumulative ACK release and receiver slot occupancy.
- Payload order/integrity, retransmissions and host socket drops separately.

Repeat the BICEP paused-echo reproducer as well as simultaneous bidirectional
traffic. The issue's KR260/ZCU102 1G setup and the BICEP four-slot setup exercise
different pressures. A reduced drop count or a surviving connection alone
does not prove all recovery paths work. No new hardware or simulation was run
for this source/document comparison, and no issue or PR comments were posted.
