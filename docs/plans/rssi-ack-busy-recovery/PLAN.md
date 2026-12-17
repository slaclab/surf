# RSSI ACK and BUSY recovery

Follow-up to draft SURF #1596 and Rogue #1646. Work on
`rssi-ack-busy-recovery`, starting at SURF `12bae641d`; preserve the draft heads.
Do not stage or commit without a new explicit request.

## Delivery grouping

Follow the shared [SURF/Rogue PR split](../rssi-drop-investigation/pr-split.md).
This branch is S2: one recovery PR containing the accepted-BUSY, retry-budget,
replacement-ACK and lost-release work. Rogue R2 is its recovery counterpart.
Keep S1 (#1596) and R1 (#1646) focused. Small corrections and coverage for the
remaining ownership/scheduling questions can stay with their recovery PR;
a substantial redesign gets a focused follow-up under the plan's split criteria.
The target is one main hardware campaign for the combined stacks, with exact
candidate revisions and mixed-version checks, rather than a full run per PR.

## Scope and order

1. Retain remote BUSY only on fully accepted segments, clearing at disconnect
   or reset. The baseline monitor consumed parser flags before RX validation.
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

## Active follow-up: ownership and software recovery

The user authorized parallel work in the main `~/surf` and `~/rogue`
workspaces on 2026-12-17. SURF stays on `rssi-ack-busy-recovery`; Rogue now has
its own `rssi-ack-busy-recovery` branch based on R1 `fa36e8f17`. The user has
authorized committing and pushing this checkpoint. Rogue #1559's checked RSSI
source matches R1 apart from R1's NULL-credit guard and its test target; generic
upstream differences still need synchronization before final qualification.

- A stalled committed retry can outlive ACK retirement and RAM-slot reuse.
  The directed leaf test reproduced payload corruption on unchanged RTL.
  The local TX fix keeps that active retry slot unavailable to application
  writes through header/payload capture; it adds no interface or state.
  All 43 TX leaf cases (eight new ownership cases) and the real-core/FIFO
  overlap case pass; see [ownership evidence](tx-ownership.md). This correction
  remains within S2's planned scope.
- [Retry scheduling](retry-scheduling.md) has a finite-credit bound under
  bounded local service and no BUSY transitions. Four real-core cases pass;
  no timer-policy change was needed. The bound is not a per-entry R guarantee.
- The two-real-core [simultaneous-pressure regression](duplex-pressure.md)
  passes both ordinary/wrapping cases: both full windows survive 4*N under
  ACK-only status, then recover after clear losses in both directions with
  exact delivery and no duplicates (305.35 s, XML counts checked).
- Rogue R2 implements the corresponding validated admission, duplicate
  request, periodic status, silence and retry rules, preserving OOO buffering
  and PR #1559 send ordering. It also fixes a reproduced crash when an
  immediate retry ACK leaves a Python-owned frame's final reference without
  GIL-aware cleanup. This is a local correction within R2, not an ownership
  redesign. Its repository-local plan records six failing recovery controls,
  19 final recovery cases, and the failing/passing isolated Python-frame test.
  Final native matrices pass seven Python-enabled and six no-Python targets;
  existing Python integration reports one UDP lifecycle pass and seven macOS
  skips. These are native/in-memory/software-pair results, not RTL pairing.

Final SURF validation against the current RTL: **58 pytest targets passed,
14 expected skips and 15 passing subtests** in 1161.42 s
(`/tmp/rssi-followup-suite.log`). This integrated run excluded the new duplex
file to avoid concurrent builds while its focused two-target run finished.
Together they cover all **60 default passing targets**. Result XML confirms
321 executed cocotb cases in the integrated run and two duplex cases, with no
failures, unfinished files or zero-case selections. This run includes the
earlier timer arithmetic correction and the final RAM ownership fix.

```bash
./.venv/bin/python -m pytest -n 4 --dist=worksteal -q tests/protocols/rssi --ignore=tests/protocols/rssi/test_RssiCoreDuplexRecovery.py
./.venv/bin/python -m pytest -n 0 -q tests/protocols/rssi/test_RssiCoreDuplexRecovery.py
```

Edited TX RTL passes VSG; all four edited/new Python regressions pass flake8.
Documentation links and whitespace checks pass. No gates were removed.
Live Rogue to RTL pairing, Linux-specific lifecycle tests and FPGA
qualification remain separate from endpoint simulations/native tests.

## Current slice: replacement ACK and lost-release recovery

Implemented on `rssi-ack-busy-recovery`, above `cb2ec772d`, in this change.
The user authorized this next slice on 2026-12-17 and subsequently requested
that the completed changes be committed.

- RX emits a duplicate event only for a completely accepted DATA/NULL duplicate
  already covered by delivery. Retained undelivered DATA is not ACKed early.
  Short non-SYN headers, bad payload keeps/EOFE and truncated DATA are rejected;
  a new SOF after truncation is preserved for the next frame.
- The monitor retains replacement requests through an old header. Only a new
  covering header can retire them; a simultaneous duplicate wins. NULL response
  requests use the same retention. HeaderReg exports its captured BUSY so a
  frozen old status cannot erase a pressure transition.
- Both roles schedule status independently of received ACKs: clear N/3, BUSY
  min(R/2,N/3). Multiply the full selected interval before dividing and clamp
  to at least one clock. Client NULL requires empty TX and clear peer BUSY;
  otherwise ACK-only provides status without spending credit. Both roles now
  time out on accepted-peer receive silence, regardless of local transmissions.
- Core/wrapper external ports, registers and wire format remain unchanged;
  direct leaf users need RX duplicate and HeaderReg frozen-BUSY connections.
  This adds idle control traffic and client receive-silence detection.

Focused evidence (actual cocotb XML cases checked):

- Lost DATA ACK: the two ordinary/wrap cases fail on `cb2ec772d` with “No
  replacement ACK” and pass after retention. Logs:
  `/tmp/rssi-replacement-ack-baseline.log`, `/tmp/rssi-replacement-ack-fixed.log`.
- Lost BUSY release: all three full-window cases pass (142.86 s), including
  wrap, an additional periodic loss and missing DATA. The ordinary case fails
  on isolated `cb2ec772d` with “No periodic BUSY-clear recovery”. Logs:
  `/tmp/rssi-busy-release-core.log`, `/tmp/rssi-busy-release-baseline.log`.
  The early green runs had zero selected cocotb cases and are invalid evidence;
  long string parameter values caused cocotb to use numeric IDs. Short names
  and verified XML counts correct this. The baseline harness is
  `/tmp/rssi_busy_baseline.py`; it substitutes committed sources in a separate
  temporary build without swapping working files.
- Reordered BUSY/current clear passes with an actual RTL sender (43.46 s,
  `/tmp/rssi-reordered-busy.log`); unchanged clear ACKs cannot postpone retry.
- Actual client full-window ACK fallback and receive silence pass (49.36 s,
  `/tmp/rssi-client-status-core.log`). Prolonged real-wrapper BUSY passes for
  512 clocks across four receive deadlines, with all 40 SSI frames exact
  (`/tmp/rssi-prolonged-busy-wrapper.log`).
- Four monitor role/clock configurations execute 12 cases each, plus a disabled
  timer case; HeaderReg snapshot checks also pass (`/tmp/rssi-status-leaf.log`).
- Real-checksum RX now executes 71 cases, including delivered/retained DATA/NULL
  duplicates and truncated DATA preserving the next SOF. A core case injects
  repeated duplicates during a real held DATA header and requires a subsequent
  ACK. Both targets pass (`/tmp/rssi-duplicate-held-truncated.log`, 31.22 s).
  Before RX framing repair, the short-header case failed at malformed index 3
  (`/tmp/rssi-duplicate-framing-baseline.log`).

The full default run completed in 1080.90 s: **54 pytest targets passed,
14 expected skips, 15 subtests passed**, and one target failed in two cases
(`/tmp/rssi-recovery-suite.log`). Those cases asserted that the wire must stay
completely quiet after reverse DATA was ACKed. The observed frames were valid
periodic ACK-only status, not retransmissions. The assertions now inspect every
queued frame: ACK-only, no payload, unchanged next-send SEQ and exact receive
frontier, with the TX window still empty. No RTL change was needed.

The two corrected ordinary/wrap cases pass in a focused rerun (48.97 s,
`/tmp/rssi-ack-keepalive-status-rerun.log`; XML confirms two executed cases).
The other five cases in that target passed in the full run. Together these
runs cover all **55 default pytest targets**, with the existing 14 skips and
15 passing subtests. The full suite was not repeated after this test-only fix.

```bash
./.venv/bin/python -m pytest -n 4 --dist=worksteal -q tests/protocols/rssi
COCOTB_TEST_FILTER=ahead_ack_releases_reverse_window ./.venv/bin/python -m pytest -n 0 -q tests/protocols/rssi/test_RssiCoreAckKeepalive.py
```

All ten edited VHDL files pass VSG (705 rules each); Python lint, whitespace
and local documentation links pass. HeaderReg also checks the encoded BUSY
bit against its frozen snapshot (`/tmp/rssi-busy-wire-snapshot.log`, 7.51 s).
PyRogue edits are descriptions only; register names/addresses are unchanged.

Arithmetic-package review correction: `RssiMonitor` uses only its existing
`std_logic_unsigned`/`std_logic_arith` family; the added `numeric_std` import
and qualified types were removed. For divisors 1..3, the timer helper computes
`value * (samples / divisor) + (value * (samples mod divisor)) / divisor`.
The large product stays a full-width vector, and the integer remainder product
is bounded by 131070. This preserves full-interval floor rounding and the
one-tick clamp. Both monitor pytest files pass after this correction: six
targets in 18.24 s (`/tmp/rssi-monitor-arithmetic-tests.log`), covering both
roles, one/five clocks per unit, nondivisible intervals and disabled timers.
VSG passes all 705 rules (`/tmp/rssi-monitor-arithmetic-vsg.log`). The full
integration run above preceded this arithmetic-only correction and was not
repeated.

Remaining qualification: FPGA resource/timing, bounded local service J and
network delay/loss, fractional clocks-per-unit conversion (the existing integer
conversion is retained), live Rogue pairing, and Rogue's corresponding recovery
implementation. Unknown older-sequence admission, retry scheduling under
continued DATA and retired-slot RAM lifetime remain separate work. The status
wire format has no freshness tag; bounded stale BUSY is repaired by later
updates, but unbounded replay cannot be guaranteed to recover.

## Completed preceding slice (`cb2ec772d`)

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

Commit `cb2ec772d` included neither periodic status refresh nor Rogue changes.
The current slice above adds SURF status refresh. Rogue's original-inclusive
count convention still needs Q-04 reconciliation.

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
