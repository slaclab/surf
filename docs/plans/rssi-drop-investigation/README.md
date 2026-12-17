# RSSI drop and recovery investigation

Trace the 16 December BICEP measurements to independently reproducible sender
and receiver behavior. Work in `/Users/bareese/surf` on
`rssi-drop-investigation`, branched from `rssi-rx-fsm-fixes` at `d2051e2d9`.
Read the v1 review draft from the `rssi-spec` worktree at `4539db26f`.
The investigation, RX occupied-slot NULL guard and default window regressions
were committed as `26e475ff6`. The earlier uncommitted ACK/window tests and
Rogue peer work were preserved and extended. The follow-up adds ACK
snapshot accounting and the pure-ACK admission needed for full-window
keepalive. The companion Rogue branch is `rssi-window-credit` in `~/rogue`.
It retains fetched `origin/pre-release` at `6f80b8f20` and merges PR 1559's
`fix-rssi-send-order` head `d53d84ae7` as `318bf605d`. The focused NULL-credit
follow-up is recorded separately from that merge.

## Current delivery plan

This document preserves the original investigation and baseline observations.
For current implementation status, use the [repair sequence](repair-plan.md)
and [SURF/Rogue PR split](pr-split.md). SURF replacement ACKs, accepted BUSY,
retry budgets and lost-release recovery are now implemented on
`rssi-ack-busy-recovery`; older open-defect statements below describe the
investigated baseline. Rogue recovery parity and combined qualification remain.

## Evidence and scope

- Hardware report: `~/warm-tdm/docs/reference/measurements/bicep-rssi-2026-12-16.md`.
  Preserve its distinction between stock socket overflow, matched-buffer
  disconnects, rejected controls, and PRBS validation failures.
- Hardware run with the strongest lead: `bicep-rssi-dual-20261216-dlajXA`.
  Three visible failures stopped one sequence before repeated NULL, with
  14 accepted / 42 dropped frames over 14 NULL + three DATA replay rounds.
  The initial receive-slot occupancy was not captured.
- Measured installed Rogue: `v6.17.0-4-g6f68bd670` in the `warm-tdm` conda
  environment, matching the hardware report. The initial inspected source was
  `07aae2832`; new fixes use the separately fetched base above. Tests distinguish
  the unchanged measured installation from the locally rebuilt library.
- Existing [full-window investigation](../rssi-null-window/README.md) and
  [tests](../../../tests/protocols/rssi/README.md) provide the starting point.
- [Relationship to SURF issue 1542](issue-1542.md) maps the earlier full-duplex,
  stale-ACK and GIL findings to these defects. All measured firmware images
  include SURF PR 1543, but measured Rogue `6f68bd670` lacks PR 1558's conditional
  GIL acquisition, which is present in our development base. Account for that
  software difference in hardware comparisons; its role in BICEP is unproven.
- Draft rules are review requirements, not a claim of endpoint conformance.
  In particular, duplicate response ACK-04 is an explicit repair obligation.

## Findings

### 1. Rogue timer exceeds negotiated window credit

With four unacknowledged DATA and remote BUSY, the actual Rogue client emits
a fifth sequence-consuming NULL after about 335 ms. With three outstanding
DATA, the NULL correctly uses the fourth slot. Both retain the connection
and report zero retransmissions while BUSY holds.

In Rogue `src/rogue/protocols/rssi/Controller.cpp`, `stateOpen()` calls
`transportTx(head, doNull, false)` without the credit check used by
`applicationRx()`. `transportTx()` increments `txListCount_` and the sequence
for that NULL. The relevant behavior is present in the measured version
`6f68bd670` and the inspected current source. Draft NEG-03, RTX-01 and LIVE-04
require NULL to obey the sequenced-traffic limit.

The measured 325–342 ms BUSY plateau is consistent with this timer. The test
proves the sender behavior, but initial hardware window occupancy is still
unknown. It does not identify the initiating event in every board failure.

The companion Rogue fix uses PR 1559's DATA admission and send ordering, with
a NULL-credit check under the same locks before send-list insertion. Full
credit converts the timer NULL to an ACK-only keepalive without consuming
SEQ. The earlier CV/generation prototype is preserved separately and deferred;
the focused follow-up does not add cancellation guarantees for waiting DATA.
The baseline fails all four bounded native credit cases. The isolated PR plus
NULL guard passes those cases and the PR's ACK-window suite. The merged branch
passes five native RSSI/SRP targets in both Python-enabled and no-Python builds,
plus all four real UDP peer cases. Results are recorded in Rogue's
`COMPLETED.md`. At approximately 335 ms,
four outstanding DATA now produce ACK-only SEQ 105, while three still permit
NULL SEQ 104. The standalone `test_full` remains opt-in because its default
installed Rogue can predate this fix; the new native Rogue regression is
unconditional. See the companion `docs/plans/rssi-window-credit/PLAN.md`.

### 2. Full-window NULL corrupts RX metadata and can retreat the ACK

At the baseline revision, [RssiRxFsm](../../../protocols/rssi/v1/rtl/RssiRxFsm.vhd)
`CHECK_S` checks slot occupancy for new DATA, but its non-DATA branch goes
directly to `VALID_S`. That state publishes a new in-order NULL into the current receive
slot without checking whether unread DATA already owns it.

The independent peer reproduces this sequence on baseline RTL:

1. DATA 52–56 reach the application FIFO. With the sink stalled, DATA 57–60
   occupy all four RX slots and the wire reports BUSY with ACK 56.
2. NULL 61 is accepted into an occupied slot. After drain, DATA 52–60 are
   delivered, but wire ACKs include **61 followed by 59**. The overwritten
   slot's metadata is consumed while retiring the older DATA.
3. First replay of NULL 61 and DATA 62–64 counts four valid frames. The NULL
   is already the accepted sequence, so it does not recreate its slot. DATA
   62–64 queue behind a hole and application delivery remains at 60.
4. Fourteen subsequent groups each count **one valid and three dropped**.
   The valid frame is **duplicate DATA 64**; NULL 61 and DATA 62/63 drop.
   ACK and delivery remain at 60 despite space being available.

The aggregate 14/42 signature matches the monitored board incidents, but
cannot by itself identify which packet was accepted there. This corrects a
possible interpretation that each repeated NULL must have been the valid one.
The same failure occurs with NULL 0 after DATA 255. ACK then retreats from
0 to 254. Tests compare relative sequence positions, so wrap is not confused
with retreat.

An isolated source snapshot with just the following admission condition before
the non-DATA branch passes all eight window cases: six ACK/duplicate/excess-DATA
controls plus the two excess-NULL cases. It rejects an in-order NULL when
`windowArray(rxBufferAddr).occupied = '1'`. This reproduces the previous
simulation-only guard experiment on the current branch, with additional
wire-ACK, duplicate and wrap checks. VSG reports zero violations. The guard
has now been copied into this branch's production RX source. It has not been
loaded onto a board.

Both window-overflow gates have been removed. The default regressions require
pending data and monotonic ACK progress to survive excess NULL and replay to
deliver all expected DATA exactly once.
The existing `test_RssiCoreRxWindow.py` covers the larger 127-word payload;
the new replay uses four-word payloads to trace individual counter changes.

### 3. ACK construction can erase unsent ACK progress

[RssiHeaderReg](../../../protocols/rssi/v1/rtl/RssiHeaderReg.vhd) captures
`rxAckN` outside header construction and freezes it during construction. At the
baseline, [RssiMonitor](../../../protocols/rssi/v1/rtl/RssiMonitor.vhd) updates
`lastAckSeqN` from the live `rxLastSeqN_i` on every asserted header strobe.
Consequently the monitor can record more progress than the emitted header
actually acknowledges and suppress the remaining cumulative ACK timer/request.

For two one-word DATA frames with 0–3 idle clocks between them, both payloads
arrive but only the first sequence is ACKed during a 64-clock observation
(negotiated ACK timeout is four clocks). Gaps 4–15 ACK both. The sweep also
crosses 255→0. This is a standalone defect: it needs no packet loss or BUSY.

The [ACK snapshot fix](../rssi-ack-accounting/README.md) exports the retained
header ACK to the monitor. Later delivery remains pending. The `ack_phase`
gate is removed; leaf, standalone, piggybacked, transport-stall, wrap, reset
and reconnect cases pass. Restoring only live-sequence retirement makes the
snapshot tests and integrated piggyback/stalled-header checks fail again.

### 4. Lost ACK repair is missing for covered duplicates

The RTL accepts a clean duplicate of its latest DATA, prevents second
application delivery, and validates its reverse ACK. However,
`RssiMonitor` has no request for a duplicate DATA whose forward ACK has already
been advertised. Retries one retransmission timeout apart get no replacement
ACK. Repeated NULL does request a response and passes the corresponding control.
Both behaviors are tested at sequence 33 and sequence zero. Valid duplicate
traffic also refreshes receive liveness, so receipt alone does not release the
sender's retained data.

The real Rogue endpoint shows a related defect for both DATA and NULL:
`transportRx()` classifies the already-consumed sequence as a drop, while
`stateOpen()` sees no new ACK progress. In the standalone test, a peer discards
the first ACK and sends up to 14 duplicates at 20 ms intervals. No timely ACK
appears; an idle NULL finally carries ACK 89 after approximately 334–335 ms.
The application receives DATA exactly once and neither control causes a down.
Under concurrent compilation, 12–14 duplicates were counted before that NULL.

Draft ACK-04 explicitly adds the repair obligation; this is a conformance gap
against that review rule. Even the test's generous 100 ms ACK tolerance exceeds
the negotiated 5 ms and fails. Idle repair at 333 ms can be later than the
20 ms × 15 retry budget used on the board. This is a plausible independent
disconnect mechanism, not a demonstrated explanation for a specific board log.

ACK-only keepalive also exposes why liveness and recovery are separate: if the
last cumulative ACK/BUSY-release update is lost, the sender can retain all four
credits and remote BUSY while its pure ACKs keep the server connected. Pure
ACK receipt does not itself request a replacement ACK. The new admission test
observes returned credit before sending a new NULL and does not claim to fix
this lost-release case. Treat ACK repair as required follow-up before calling
the whole full-window recovery milestone complete.

Remove `lost_ack/words=1` and the two Rogue duplicate gates when covered,
validated duplicates request a repeated frontier without duplicate delivery or
requiring fresh application traffic. Do not ACK unread duplicates prematurely.
The current test covers the latest recognized sequence; retained-history
classification of older duplicates remains part of the draft's open questions.

### 5. Rejected BUSY headers still change RTL retry behavior

`RssiRxFsm.CHECK_S` publishes decoded flags before checksum admission. The
monitor uses `rxFlags_i.busy` directly to reset its retransmission timer and
request, independently of `rxValid_i`. A rejected bad-checksum BUSY=1 header
therefore suppresses an outstanding DATA retry. Conversely, a rejected BUSY=0
header clears a previously valid BUSY hold and resumes retransmission.

Both directions fail directed wire tests. A corrupt BUSY=0 control from an
initially non-BUSY peer increments the drop counter and leaves ordinary retry
working; a subsequent valid ACK stops it. Rogue rejects both corrupt BUSY
transitions correctly. The RTL monitor's sticky remote-BUSY history also samples
raw flags. Draft RX-03 requires malformed traffic to have no BUSY effect.

Remove `rejected_busy/busy=True` and `rejected_busy_release` gates when retained
remote BUSY updates only after full admission and clears appropriately on
connection reset. This needs a committed BUSY value, not simply a one-cycle
`rxValid AND busy` pulse. No bad-checksum packet was identified in the board
report, so this defect currently has no direct hardware attribution.

## Drops that are not proof of lost application payload

Open Rogue [PR 1559](https://github.com/slaclab/rogue/pull/1559), reviewed at
`d53d84ae7`, addresses an additional sender ordering cause: header stamping and
transport callbacks can reorder, putting a stale reverse ACK after a newer
one. Its current implementation adds a separate send-order mutex and atomic
DATA admission, overlapping the local sender work. It explicitly leaves timer
NULL credit unresolved. In an isolated source comparison, the PR passes its
expanded ACK-window suite but fails all four new bounded NULL-credit cases;
adding only the full-window NULL-to-ACK guard makes those four cases and its
ACK-window suite pass. That PR is now merged into `rssi-window-credit`, with
the focused NULL follow-up applied on top and the PR's DATA admission retained.
See `~/rogue/docs/plans/rssi-window-credit/PR1559.md`.

Baseline `admission_controls` rejects out-of-order DATA and a pure ACK whose
next-send SEQ is beyond current-or-next. The latter prevents Rogue's ACK-only
keepalive from maintaining liveness after missing DATA. The
[pure-ACK admission repair](../rssi-ack-keepalive/README.md) separates that
control class from forward DATA sequencing, while retaining reverse ACK range,
checksum and clean single-word framing checks. DATA, NULL and RST keep their
forward admission rules. This explicitly resolves draft Q-08 for this repair.
Otherwise in-order DATA carrying a stale reverse ACK still drops; ordered
replay with a current reverse ACK recovers payload exactly once.

Thus the report's many FPGA drops during successful echo runs need not imply
application loss. Stock socket overflow is separately established by the
matched-buffer controls. PRBS error `0x80`, ordering errors without retries,
and fragmentation/packetizer behavior remain unassigned by these new tests.

## Validation and reproduction

Use the commands in the [test README](../../../tests/protocols/rssi/README.md#ack-and-window-recovery-investigation).
The normal SURF suite excludes known defects; set
`RUN_RSSI_KNOWN_ISSUE_TESTS=1` explicitly to reproduce them. The standalone
Rogue suite requires its native library and localhost socket access. The tested
interpreter was `~/miniforge3/envs/warm-tdm/bin/python`.

- Before the guard, baseline RTL matched the latest measured `d68586e5e`
  under `protocols/rssi` except for README text. The branch now adds the
  occupied-slot NULL admission guard in `RssiRxFsm.vhd`.
- Expanded opt-in RTL run confirms ACK phase failures at 0–3 clocks, lost
  DATA ACK at ordinary/wrapped SEQ, and both corrupt BUSY transitions.
  The first admission control also hit the ACK phase defect; spacing its
  recovery packets by 64 clocks isolates the intended admission checks.
- Isolated guard comparison: eight cocotb scenarios pass (one pytest node),
  using `COCOTB_TEST_FILTER='window_controls|excess_null'`. Only the RX NULL
  occupancy guard differs from production HDL. VSG: zero violations.
- Real Rogue expanded run: three controls pass and three known cases fail
  (window overflow, duplicate DATA ACK, duplicate NULL ACK).
  Default selection passes those three controls and skips the three known
  cases. The peer handles identical SYN retries during a bounded handshake;
  this matters when the test host is compiling other simulations.
- Python lint and `git diff --check` pass. The subsystem compliance check finds
  one pre-existing unclassified loop in `rssi_hw_loopback.py:214`, also present
  in HEAD. A focused compliance check of all five new/modified Python modules
  passes with no enforced baseline differences.
- Before the guard, ten new RTL control scenarios passed: four in ACK recovery
  and six in window replay. Eight opt-in scenarios failed on baseline RTL:
  two ACK phase, two duplicate DATA ACK, two corrupt BUSY, and two excess NULL.
- Before the guard, the default RSSI suite had **33 passed, 20 skipped,
  15 subtests passed** in 493.98 seconds using
  `./.venv/bin/python -m pytest -n 4 --dist=worksteal -q
  tests/protocols/rssi`. Known-issue and extended gates remain explicit;
  this passing result does not include those skipped behaviors.
- After copying the guard into the main workspace, **12 focused pytest cases
  passed** in 207.84 seconds: `RssiRxFsm` (including real and disabled checksum),
  `RssiRxFsmDelivery`, `RssiCoreRx`, both `RssiCoreRxWindow` nodes, both
  `RssiCoreWindowReplay` nodes, both `RssiCoreBusy` parameters and wrapper
  backpressure. Main-workspace VSG reports zero violations; Python lint,
  focused regression compliance and `git diff --check` pass. The two formerly
  gated window nodes now run by default; ACK/BUSY and Rogue defect gates remain.
  The full default-suite result above predates this RTL change. Hardware
  validation remains outstanding.
- Combined current RTL default suite: **40 passed, 17 skipped, 15 subtests
  passed** in 1098.44 seconds using `./.venv/bin/python -m pytest -n 4
  --dist=worksteal -q tests/protocols/rssi`. This includes snapshot accounting,
  pure-ACK admission, the committed NULL guard and the new integration tests.
  The final extra pre-NULL returned-credit assertion was added while this run
  was active; a separate final wrapping BUSY/loss rerun checks that assertion
  and passes. Known duplicate-ACK and rejected-BUSY scenarios retain their
  gates. All seven edited VHDL files pass VSG; focused Python checks pass.
- Companion Rogue validation passes all five native RSSI/SRP targets in both
  Python-enabled and no-Python/static builds, plus four actual localhost UDP
  peer cases. Its lifecycle pytest has one pass and two repository-defined
  macOS skips. Its docs build and cpplint pass. These separate endpoint checks
  do not establish actual Rogue-to-RTL interoperability or hardware recovery.

Temporary logs are `/tmp/rssi-investigation-initial.log`,
`/tmp/rssi-ack-expanded.log`, `/tmp/rssi-window-final.log`,
`/tmp/rssi-guard-replay.log`, `/tmp/rssi-rogue-final.log`, and
`/tmp/rssi-default-suite.log`. Main-workspace guard checks are recorded in
`/tmp/rssi-guard-main-tests.log` and `/tmp/rssi-guard-main-vsg.log`.
The guard snapshot is
`/tmp/surf-rssi-investigation-3ha2bbwy`. These are disposable; the findings,
source identities, expected outcomes and commands above are the handoff record.
The combined default-suite log is `/tmp/rssi-combined-default.log`; detailed
new baselines and focused checks are in the linked ACK accounting/admission
records and `~/rogue/docs/plans/rssi-window-credit/`.

## Next steps

Follow the [current repair sequence](repair-plan.md) and
[PR/hardware grouping](pr-split.md): retain the foundation PRs, review SURF
recovery as one follow-up, implement the matching Rogue follow-up, and resolve
the concrete ownership/scheduling questions before the shared hardware campaign.
Actual paired-endpoint, synthesis/timing and hardware acceptance remain open.
