# RSSI ACK and BUSY recovery

Follow-up to draft SURF #1596 and Rogue #1646. Work on
`rssi-ack-busy-recovery`, starting at SURF `12bae641d`; preserve the draft heads.
Do not stage or commit without a new explicit request.

## Scope and order

1. Retain remote BUSY only on fully accepted segments, clearing at disconnect
   or reset. The monitor currently consumes parser flags before RX validation.
   Keep the parser flags and public interfaces intact.
2. Request replacement ACKs for accepted duplicate DATA/NULL without advancing
   delivery, and preserve requests across header construction/backpressure.
3. Recover a lost final BUSY-clear advertisement when sender credit is full
   and retained BUSY prevents retransmission. Use the existing Q-06 candidate of timed current-pressure advertisements
   including BUSY=0, with explicit delivery/loss bounds and no ACK-for-ACK
   responses. See the concrete contract for the selected nominal cadence.
4. Apply the corresponding software behavior on a Rogue follow-up branch,
   preserving PR 1559 ordering and the NULL-credit guard.

## Verification

Use existing rejected-BUSY and lost-ACK core regressions as negative evidence.
Add valid-only retained-state unit coverage, malformed payload/framing and
reset controls. Lost-release tests must withhold the final ACK from their
sender model and prohibit new DATA/NULL until credit or BUSY is recovered.
Cover wrap, repeated loss, idle ACK traffic, backpressure and silence timeout.
Run VSG, focused pytest/cocotb, then the default RSSI suite after integration.
Native Rogue validation needs both Python and no-Python builds and the wire peer.

## Status

The monitor retains BUSY only on `rxValid_i`,
clears it on disconnect/reset, and uses retained state for retry suppression and
status history. The new unit case fails on baseline waiting for retransmission
under rejected BUSY, then passes with the change. The full monitor target,
VSG (705 rules), flake8 and whitespace checks pass. Both existing core rejected-BUSY assertion/release cases pass (89.36 s);
The expanded default core target now passes all five cocotb scenarios in
216.17 s: corrupt BUSY assertion/release plus retained BUSY=false/true through
short TKEEP, EOFE, invalid reverse ACK, oversized DATA and out-of-order DATA.
Log: `/tmp/rssi-busy-structure.log`. Default monitor tests, VSG, flake8 and
whitespace checks pass. The final default RSSI suite also passes (details below).
Hardware checks, truncated DATA and broader RX-03/software admission remain
explicit coverage/work items.
Logs: `/tmp/rssi-accepted-busy-baseline.log`,
`/tmp/rssi-accepted-busy-monitor.log`, `/tmp/rssi-accepted-busy-core.log`. No ACK wire-policy or Rogue change yet.

The user authorized completing and evaluating the existing Q-06 proposal.
The concrete [recovery contract](q06-contract.md) defines timer quantization,
status cadence, service/delivery/loss bounds, both-role silence handling,
transition snapshots and a full-window lost-release exchange. The nominal
clear period tolerates one consecutive lost update under the worked timing
budget; two losses exceed the silence bound. Unsupported timer resolution is
explicitly rejected from qualification.

## Retry-budget repair

The historical monitor counterexample configured limit 2 and observed 13
resend requests without closure under unchanged valid ACKs. Evidence remains
in `/tmp/rssi-q06-retry-budget-baseline.log`; its temporary opt-in test has
been superseded by default TX and full-core regressions.

The user authorized the retry-budget repair. TX now owns an 8-bit additional
retry count for each retained window slot. New occupancy initializes that
slot; a retry header emitted at the TX SSI/FIFO boundary increments it. ACKs retire covered slots without
resetting survivors, and BUSY/backpressure waiting consumes no attempts.
Disconnect/reset clears history. At the next due retry after the final legal
attempt, an occupied entry at its limit requests closure without an extra
emission. Unoccupied entries are skipped before header construction. A committed header
finishes even if ACK/BUSY arrives later, preserving its piggyback ACK; BUSY
prevents starting subsequent retries. Exhaustion is checked before header
strobes, so an unsent retry cannot retire receive ACK progress.

`RssiMonitor` retains scheduling and the historical resend-request statistic;
it receives exhaustion from TX and publishes validated retained BUSY to TX.
`RssiCore` wires the two together. Core/wrapper public interfaces and register
addresses are unchanged; direct instantiations of the TX/monitor leaves need
the new ports. Storage cost is eight bits per physical window slot plus one
exhaustion bit, before synthesis optimization. Resource/timing impact is not
measured. The monitor's shared retry timer can still be postponed by outgoing
DATA/NULL header activity; this change bounds retries, not scheduling latency.

Focused validation passes: 35 TX leaf scenarios, 11 monitor scenarios, and
seven full-core scenarios (241.30 s). Core cases negotiate limits one/two,
exercise unchanged ACKs, successful final-retry ACKs, partial ACKs and accepted
BUSY pause/release, and check exact retry frames and exhaustion status.
Leaf coverage adds DATA/NULL, sequence wrap, stale/duplicate ACKs, slot reuse,
disconnect and ACK/BUSY arrival during a committed header. Logs:
`/tmp/rssi-budget-leaves.log`, `/tmp/rssi-budget-core.log`.

The limit-2 core case fails on the pre-fix `12bae641d` RTL with
“Unchanged ACKs prevented retry-budget exhaustion” after 38.442 us simulated
traffic. The isolated comparison substitutes HEAD's five edited RTL/wrapper
files in the imported source list and uses a separate temporary simulator
build; the test and remaining sources are identical. Harness:
`/tmp/rssi_retry_baseline.py`; log: `/tmp/rssi-budget-core-baseline.log`.
The working sources/build are not swapped. This is expected negative evidence.

The first broad run passed 41 pytest targets, skipped 15 gated targets, and
passed 15 subtests in 1029.19 s (`/tmp/rssi-budget-suite.log`). Final review found
that canceling a retry header after construction could discard a piggyback ACK
already accounted for by the monitor. The final implementation checks the
budget, BUSY and occupancy before entering header construction; a committed
header finishes. No extra state or public core port is needed. Leaf checks
explicitly prohibit header strobes on exhaustion and require the newer ACK in
a header held across ACK/BUSY arrival. This also avoids starting an unnecessary
checksum operation for an exhausted entry.

The final TX/monitor leaf checks pass. The 35 TX and seven core scenarios
also pass after the header-ordering refinement (403.37 s;
`/tmp/rssi-budget-preflight.log`). The rest of the default suite passes against
the final sources: **41 pytest targets, 15 expected skips, 15 passing subtests**
in 1078.22 s (`/tmp/rssi-budget-suite-final.log`). Combined with the separately
run new core target, this covers **42 passing default pytest targets**.
Commands:

```bash
./.venv/bin/python -m pytest -n 0 -q tests/protocols/rssi/test_RssiTxFsm.py tests/protocols/rssi/test_RssiCoreRetryBudget.py
./.venv/bin/python -m pytest -n 4 --dist=worksteal -q tests/protocols/rssi --ignore=tests/protocols/rssi/test_RssiCoreRetryBudget.py
```

Five edited VHDL files pass VSG (705 rules), edited Python tests pass flake8,
and `git diff --check` passes.
Hardware, synthesis/timing and live Rogue-to-RTL checks have not run.

Follow-up coverage: the committed-header ACK case does not concurrently reuse
that retired slot's RAM for new application data. Verify that payload lifetime
separately under a stalled retry; do not infer that guarantee from the budget
checks. This preserves existing in-flight header behavior rather than proving
all RAM/ACK overlap cases.

No periodic status refresh or Rogue change is included in this slice. Rogue's
original-inclusive count convention still needs Q-04 reconciliation.

## Specification and lineage check

The initial policy question omitted existing design work. The `rssi-spec`
worktree already separates draft requirements from an explicit Q-06 candidate:

- `protocols/rssi/spec/rssi-v1.md`, ACK-04: repeat the current/later valid ACK
  for a recognized covered duplicate within one cumulative ACK timeout;
  subsequent duplicates must not postpone the deadline.
- RX-03: classify and validate the complete segment before applying effects.
- BUSY-03 and LIVE-04 explicitly leave lost-release scheduling and blocked-NULL
  details open under Q-06. ACK-only traffic does not request ACK-for-ACK replies.
- `docs/plans/rssi-spec/open-question-explorations.md`, Q-06, and
  `docs/plans/rssi-spec/design-followup.md`, task 2, already recommend periodic
  current-pressure advertisements including BUSY=0, local timer scheduling,
  bounded peer-silence failure, and fresh retry timing without replenishing
  counts on a real BUSY-to-clear transition. They remain proposals, not adopted
  rules. Remaining work is concrete timing, rounding, loss/reordering bounds,
  retry/liveness accounting and tests.

RFC 908 sections 3.4.3/3.7.2 support duplicate ACK repair and no ACK-for-ACK
responses. RFC 1151 notes that RDP cannot close the sender's window and discusses
withholding ACK until application delivery. The RUDP draft defines sequenced
NULL keepalive, but has no RSSI BUSY bit. These do not supply a lost-BUSY-release
algorithm. The historical RSSI page adds periodic BUSY and a clear update but
leaves loss of that update unspecified. TCP RFC 9293 section 3.8.6.1 supplies a
useful analogy: zero-window probes recover lost window reopening. Its probing
rules are not automatically RSSI requirements.

The contract records an implementation target and its prerequisites. It does
not silently promote the older proposal to deployed endpoint conformance.
