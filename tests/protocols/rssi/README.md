# RSSI Regressions

These tests follow the repository-wide [regression style guide](../../README.md)
and [protocol guidance](../README.md). The implementation and sizing guidance
is documented in [`protocols/rssi/README.md`](../../../protocols/rssi/README.md).

## Protocol Oracle And Layers

`rssi_test_utils.py` is the shared oracle for RSSI flags, header encoding,
checksum calculation, frame construction/parsing, SSI transport mechanics, and
common client/server setup. Keep protocol constants and mechanical helpers
there; keep assertions about RSSI policy in the test that names the behavior.

The suite progresses from leaves to integration:

- `test_RssiChksum.py` and `test_RssiHeaderReg.py` cover checksum and wire-header
  formatting.
- `test_RssiRxFsm.py`, `test_RssiTxFsm.py`, `test_RssiMonitor.py`, and
  `test_RssiConnFsm.py` cover receive/transmit legality, ACK/NULL/BUSY timing,
  retransmission, connection negotiation, close, and recovery.
- `test_RssiAxiLiteRegItf.py` covers the register map, range clamping,
  negotiated/current readback, counters, and visible controls/status.
- `test_RssiCoreRx.py` checks default core RX coverage with an independent wire
  peer: DATA+BUSY, duplicate suppression, sequence wrap, and close/reopen with
  unread data. It also checks real client/server negotiation.
- [`test_RssiCoreRxWindow.py`](test_RssiCoreRxWindow.py) checks immediate
  NULL/DATA spacing and [full-window recovery](#full-window-null-recovery).
- `test_RssiCore.py` covers direct client/server negotiation, payload transfer,
  backpressure, loss/retransmission, checksums, keepalive, close/reopen, BUSY,
  and AXI-Lite-controlled behavior.
- `test_RssiCoreBusy.py` runs by default and checks application FIFO pause/BUSY
  advertisement and recovery through the production server and a wire peer.
- `test_RssiCoreKeepalive.py` covers sustained server DATA with an independent
  ACK-only wire peer and subsequent receive-liveness timeout through the real
  server core. It runs by default, independently of the gated core tests.
- `test_RssiCoreStaleAck.py` reproduces slaclab/surf#1542 through the real
  server core: a wire peer delivers an older ACK right behind a newer one,
  sweeping the gap across the TX window walk, and the link must not reset.
  An ACK for unsent data during a walk must still raise an ACK error and
  close the connection.
- `test_RssiCoreWrapper.py` and `test_RssiCoreWrapperMultiStream.py` cover the
  packetizer/chunker boundary, segment/window configurations, routing,
  multi-stream loss recovery, and application-side sidebands.
  The focused wrapper BUSY/delivery regression runs by default; the broader
  wrapper sweeps remain gated.

Default CI runs the currently stable RSSI cases. Focused cases that still expose
unresolved RTL behavior are opt-in behind `RUN_RSSI_KNOWN_ISSUE_TESTS=1`, and a
smaller group of long-running integration cases additionally uses
`RUN_RSSI_EXTENDED_TESTS=1`. `COCOTB_TESTCASE` selects one named scenario, while
`COCOTB_TEST_FILTER` selects an applicable scenario group such as the client or
server connection-FSM cases. The `RUN_*` gates decide whether the corresponding
pytest node is eligible to launch a simulation. Keep these roles separate so an
enabled node cannot silently run unrelated scenarios.

Keep the skip reason beside each gated pytest entry. A known-issue case must
identify a durable defect reference or documented local issue, state the
expected failure, and say what change allows the gate to be removed. Promote the
case to default coverage in the same change that fixes the blocking RTL. Keep
stable-but-long coverage under the extended gate rather than calling it a known
issue.

## Hardware loopback

Run [rssi_hw_loopback.py](rssi_hw_loopback.py) directly with Rogue, PyRogue
and exclusive board access. Pytest only runs the [offline checks](test_RssiHardwareLoopback.py)
with synthetic counters and arguments. Those checks need no board or Rogue.

The peer needs an application echo
route behind RSSI and Packetizer V2. Confirm the UDP ports and TDESTs in
the target before sending. An SRP command input cannot serve as an echo.
The following commands run from the SURF root, with shell variables set
for the actual target. Use a fresh process for each trial.

```bash
timeout -s INT -k 5s 90s python -u tests/protocols/rssi/rssi_hw_loopback.py connection \
    --ip "$BOARD_IP" --data-port "$DATA_PORT" --dest "$ECHO_DEST" \
    --frames 100000 --size 1000 --burst 256 --pause-ms 5
timeout -s INT -k 5s 180s python -u tests/protocols/rssi/rssi_hw_loopback.py prbs \
    --ip "$BOARD_IP" --data-port "$DATA_PORT" --dest "$ECHO_DEST" \
    --port data --sizes 64 1000 4096 --frames 4096 --burst 32
```

- `connection` checks sequence, length and frame error. It leaves the rest
  of each payload unchecked. It rejects fragmentation by default. With
  1,024-byte negotiated segments the aligned payload limit is 1,000 bytes
  after RSSI and Packetizer headers and trailer. Add `--allow-fragmentation`
  for larger frames and check `negotiated` for expected transmit segments.
- `prbs` checks payload, errors and cumulative frame and byte counts. Use
  `--port srp` or `--port both` for the second echo path. The optional
  `--srp-rx-buffers` changes only that test socket after negotiation.
- `--dual` in connection mode alternates echoes between both ports and
  matches receive buffer requests in bytes. Both modes drain each burst.
  Counts are per port. A nonzero pause starts with echo one and repeats
  every 64 echoes per sink. Use zero for the control.
- Defaults are UDP 8193 for data and 8192 for SRP. Set `--srp-port` and
  `--srp-dest` to override the second port and shared echo destination.
  `--jumbo` and `--srp-jumbo` select Rogue UDP modes independently. Neither
  changes NIC MTU or forces the negotiated segment size.

### Optional read-only monitoring

Connection mode opens only the requested echo sockets by default. Supply
`--data-rssi-base` and/or `--srp-rssi-base` to read the corresponding
`RssiAxiLiteRegItf` blocks via SRPv3 on the SRP port. Supply **core base
addresses** in decimal or hex. The tester reads 13 words starting at offset
`0x40`. `--register-dest` defaults to zero and must be distinct from an
active SRP-port echo. For simultaneous echoes and both monitors, append

```bash
--dual --srp-port "$SRP_PORT" --srp-dest "$SRP_ECHO_DEST" --register-dest "$REG_DEST" \
    --data-rssi-base "$DATA_BASE" --srp-rssi-base "$SRP_BASE"
```

Save stdout and stderr. JSON events can be interspersed with Rogue messages.
Compare `sample` events to the initial snapshot through the 250 ms tail,
before intentional teardown. Dual polling publishes the latest completed
non-atomic pair. Check `read_epoch` for freshness during a slow SRP read.
The default sampling delay is 5 ms. A monitor timeout is a read failure.

In `result`, `down` and `monitor_down` mark data and SRP connection loss.
A link closing, a change in host down count, or a sampled inactive FPGA
or changed FPGA connection count qualifies. Echo errors, stalls, blocked
workers, incomplete counts and sender/read failures also cause nonzero
exit. FPGA drop counts include control traffic. A drop alone cannot
establish application loss. PRBS emits `complete` per stage and port and
ends with `done` or `failure`. A watchdog stop without a final record is
inconclusive. See [the independent RTL tests](#full-window-null-recovery)
for controlled wire timing.

## Full-window NULL recovery

Use the existing [test setup](../../README.md) and run from the SURF root.

```bash
python -m pytest -q tests/protocols/rssi/test_RssiCoreRxWindow.py
python -m pytest -q tests/protocols/rssi/test_RssiCoreRxWindow.py -k _full
```

The default group sends NULL 61 then DATA 62–64 at 0, 1, 2 and 8 idle
clocks with a ready sink. It also checks recovery after stalling the sink
and filling all four slots with 57–60, waiting to send NULL until the sink
drains. The independent peer checks payload words and framing at the
application boundary, including a tail for duplicate delivery.

The full-window case also runs by default and sends an additional NULL 61
while full. This tests receiver robustness to a fifth sequence-consuming
segment. On `d68586e5e` delivery stops at 60 even after retries with space
available. The receiver now rejects a new NULL targeting an occupied slot,
preserving pending data and delivering 56–60 and 62–64 exactly once after
retries, with the link still open. See the
[investigation](../../../docs/plans/rssi-null-window/README.md).

## ACK and window recovery investigation

[test_RssiCoreAckRecovery.py](test_RssiCoreAckRecovery.py) uses the real server
and an independent wire peer. Default controls cover repeated NULL after ACK
loss (including sequence zero), rejection of a corrupt non-BUSY ACK, and
recovery after out-of-order DATA and a stale reverse ACK. Pure ACKs carry
independent reverse-direction progress and remain admissible with an
ahead-of-frontier sequence. DATA retries are spaced to isolate admission
from ACK construction timing.

The default ACK timing sweep covers 0–15 idle clocks between two DATA frames,
with ordinary and wrapping sequence numbers. The monitor retires the ACK
snapshot encoded by the header, preserving receive progress made during
header construction. [test_RssiCoreAckAccounting.py](test_RssiCoreAckAccounting.py)
adds bidirectional piggyback timing, a DATA header held by real transport FIFO
backpressure, and reset or close/reopen during that hold. Header-register and monitor
unit tests check snapshot alignment on the first strobe cycle and close/reopen.
See the [design record](../../../docs/plans/rssi-ack-accounting/README.md).

[test_RssiCoreAckKeepalive.py](test_RssiCoreAckKeepalive.py) holds a four-credit
sender window under real receiver BUSY for four NULL periods, with and without
lost DATA and with sequence wrap. ACK-only keepalives use next-send SEQ without
allocating a receive slot; a valid reverse ACK still frees the server TX window.
Malformed/checksum/reverse-ACK controls retain rejection, drain/replay checks
exact SSI payload, and subsequent silence must still close the connection.
See the [admission decision](../../../docs/plans/rssi-ack-keepalive/README.md).

The default `test_RssiCoreAckRecovery_busy` target checks that rejected BUSY
assertions/releases cannot change retained flow control: bad checksum, short
TKEEP, EOFE, invalid reverse ACK, oversized DATA and out-of-order DATA. Monitor
unit coverage also checks clearing retained BUSY on disconnect.

Duplicate-DATA lost-ACK recovery now runs by default as
`test_RssiCoreAckRecovery_duplicate_data`, including sequence wrap. RX leaf
cases distinguish delivered duplicates from retained DATA/NULL and reject
malformed or truncated duplicates. Monitor cases retain requests across
ACK/DATA/NULL header strobes; core accounting coverage injects repeated
duplicates while a real DATA header is held by transport backpressure.
[test_RssiCoreRetryBudget.py](test_RssiCoreRetryBudget.py) runs by default and
negotiates retry limits one and two. Unchanged ACK keepalives cannot replenish
retained DATA budgets; partial ACK progress preserves the survivor's budget;
BUSY pauses preserve counts and release grants a fresh interval. The final
permitted retry can be acknowledged successfully. Exhaustion closes with the
retry status after a response interval, without emitting an extra DATA retry.
TX leaf cases add NULL, sequence wrap, slot reuse, disconnect and ACK/BUSY arrival during a committed header. The historical monitor-only counterexample is recorded
in the [Q-06 contract](../../../docs/plans/rssi-ack-busy-recovery/q06-contract.md).
Observation budgets
include the header/checksum/FIFO pipeline; they do not certify the draft's
precise deadline.

[test_RssiCoreWindowReplay.py](test_RssiCoreWindowReplay.py) distinguishes
accepted frames from delivered payload and traces cumulative ACKs. Default
controls probe a full window with ACK, duplicate DATA, and excess DATA, then
drain/replay. All run with and without sequence wrap. The excess-NULL case
also runs by default and detects a backward ACK. Before the RX occupancy
guard, it reproduced the board's one-valid/three-dropped replay totals and
identified the accepted frame as the final duplicate DATA. Counters alone
cannot identify that distinction.

```bash
./.venv/bin/python -m pytest -n 0 -q \
    tests/protocols/rssi/test_RssiCoreAckRecovery.py \
    tests/protocols/rssi/test_RssiCoreWindowReplay.py
```

See the
[investigation record](../../../docs/plans/rssi-drop-investigation/README.md)
for causes, validation and the condition for removing each gate.

### Real Rogue peer without hardware

Run [rssi_rogue_peer.py](rssi_rogue_peer.py) from the repository root using an
environment with Rogue installed. It prints the library version and binds
only ephemeral localhost UDP ports. It shares the RSSI wire codec with the
RTL tests and uses neither a board nor a simulated Rogue implementation.

```bash
python -m tests.protocols.rssi.rssi_rogue_peer
RUN_RSSI_KNOWN_ISSUE_TESTS=1 python -m tests.protocols.rssi.rssi_rogue_peer
```

Default controls check idle NULL with one available slot and corrupt BUSY
assertion/release. Gated cases expose timer NULL exceeding a four-slot window
and lost-ACK repair for duplicate DATA/NULL. The duplicate peer sends at most
14 retries at 20 ms intervals and allows 100 ms scheduling tolerance for a
negotiated 5 ms ACK deadline; current Rogue waits approximately 335 ms for its
idle NULL. These are standalone `unittest` cases because the normal SURF test
environment does not require the native Rogue library. Promote each gated
case after the corresponding repair; the timing checks need a responsive host.

## RSSI-Specific Expectations

The SURF RSSI profile uses 8-byte non-SYN headers, 24-byte SYN headers, 8-bit
sequence numbers, cumulative ACKs, ordered delivery, retransmission, NULL
keepalives, and BUSY flow control. Current hardware does not implement EACK
out-of-sequence delivery. Tests should use the SURF/Rogue profile as the
concrete contract and consult the RUDP lineage only where the profile leaves a
behavior unspecified.

Directed negative cases should verify that illegal flag combinations, malformed
headers, bad checksums, and out-of-order frames do not leak application payload.
Recovery cases should then send valid traffic and prove that the endpoint makes
forward progress without duplicate delivery.

## RX Frame Boundaries And Payload Limits

The real-checksum cases in `test_RssiRxFsm.py` reject split and truncated SYNs,
unexpected continuation SOF, and short `TKEEP` or EOFE on any SYN word. They
immediately send a valid SYN and DATA to check recovery. Invalid SYNs must
not publish parameters, initialize sequence state, or write payload.
Adjacent ACKs must retain their own ACK numbers and checksum results.

DATA limit cases use one, three and four full words plus 0, 1, 5 or 7 bytes
in a four-word RAM. Oversized new and duplicate DATA must drop without
validating an ACK or writing past the negotiated or physical limit. The tests
retain unread DATA, verify its contents and retry with a partial final word.

`test_RssiCoreRx.py` checks that the server ignores a 22-byte SYN and stays
connected when a corrupt RST follows a valid ACK by zero to two idle clocks.
With a negotiated 13-byte limit, it checks delivery and cumulative ACKs for
8 and 9 bytes, rejection of 14 bytes and a 13-byte retry with the same SEQ.

The injected-checksum and checksum-disabled scenarios remain separate from
these wire-format cases. Run the leaf and core integration checks with:

```bash
./.venv/bin/python -m pytest -n 0 -q \
    tests/protocols/rssi/test_RssiRxFsm.py \
    tests/protocols/rssi/test_RssiCoreRx.py
```

## RX Delivery Timing

`test_RssiRxFsmDelivery.py` checks queued DATA with one, two and four payload
words, negotiated windows of two and four slots, partial final `TKEEP`, pauses
between frames and repeated buffer reuse. With no pause, successive queued
N-word frames must start N+1 clocks apart: three clocks for two-word frames.
Every beat's data and framing are checked alongside that timing requirement.

The release state can enter READ directly only for an already committed next
DATA slot. Freshly published slots retain the buffer-check/read sequence so a
first-word RAM read cannot race the final write. Arrival offsets around the
preceding frame's release exercise this boundary; a single-slot window checks
that the released slot is not delivered again. Close/reopen during the queued
handoff must discard the old connection's remaining frame. These tests use the
production checksum and synchronous RAM and run in the default suite.

## Keepalive Compatibility Regression

The [implementation compatibility contract](../../../protocols/rssi/README.md#keepalive-compatibility-contract)
requires a server to remain connected while receiving valid ACKs, including
ACKs carrying BUSY. Rogue and the RTL client postpone NULL transmission while
transmitting ACKs. Requiring DATA/NULL-only reverse traffic would disconnect a
healthy server-to-client stream. ACKs need not advance the receive sequence to
demonstrate liveness.

| Layer | Required checks | Scope |
| --- | --- | --- |
| Monitor: `test_RssiMonitor.py` | Valid DATA, NULL, ACK and BUSY independently refresh liveness; silence and invalid flags time out; periodic BUSY ACK behavior remains covered. | Drives decoded inputs directly; does not validate wire frames. |
| Core: `test_RssiCoreKeepalive.py` | Negotiate SYN/SYN+ACK/ACK; verify every server DATA payload, sequence, checksum and SSI boundary; send only ACK replies for at least four negotiated NULL timeout periods; require continuous connection, then silence-triggered closure with the NULL-timeout status. | Production server TX/RX, checksum, monitor, connection FSM, FIFOs and RAM, using an independent Python wire peer. |
| Rogue/hardware acceptance | Sustain server-to-host traffic through the deployed Rogue, UDP/Ethernet and FPGA image; verify received data and absence of timeout/reconnect cycles, then verify recovery after peer loss. | Actual interoperability; the first two layers do not establish this result. |

The core regression checks ACK spacing below the nominal client NULL interval
and deliberately sends no client DATA/NULL after connection setup. It drains
the acknowledged transmit window before silence so retransmission failure
cannot substitute for a receive-liveness timeout. The unused RTL client in the
existing integration wrapper remains closed; the test does not claim to test
the client NULL generator or the Rogue executable. Payload or initialization
errors must fail the scenario, not be hidden by draining unexpected frames.

For a keepalive behavior change, run this regression against both the corrected
RTL and the known-bad monitor from `ce66ccf99` (the v2.75.0 monitor behavior).
Use a separate scratch source tree/build for the comparison, changing only
`RssiMonitor.vhd`; retain the same test and all other RTL. The bad monitor must
fail on connection continuity during ACK-only streaming, before the silence
phase. A passing monitor unit test alone is not enough evidence.

```bash
./.venv/bin/python -m pytest -n 0 -q \
    tests/protocols/rssi/test_RssiMonitor.py \
    tests/protocols/rssi/test_RssiCoreKeepalive.py
```

Historical RSSI prose is not a substitute for an interoperability check. When
it conflicts with the transmit/receive behavior of supported peers, record the
discrepancy and evidence before choosing a test expectation. In particular,
the DATA/NULL-only expectation introduced with #1454 was incorrect even though
its directed monitor test passed.

## Suite Organization And Commands

When one methodology block can no longer describe a coherent set of scenarios,
split the integration suite by behavior while continuing to share the RSSI
oracle. Useful boundaries are negotiation and close, data and retransmission,
flow control and keepalive, connection lifecycle, AXI-Lite control, and
multi-stream integration. Preserve the existing pytest case names and gate
semantics during such a split so coverage does not disappear unnoticed.

Run the default suite with:

```bash
make MODULES="$PWD" import
./.venv/bin/python -m pytest -n auto --dist=worksteal -q tests/protocols/rssi
```

Run known-issue and extended cases explicitly with:

```bash
RUN_RSSI_KNOWN_ISSUE_TESTS=1 RUN_RSSI_EXTENDED_TESTS=1 \
    ./.venv/bin/python -m pytest -n 0 -q tests/protocols/rssi
```

## Wrapper BUSY And Delivery Regression

`test_RssiCoreWrapper.py::test_RssiCoreWrapper_backpressure` runs by default
through real RTL client/server wrappers. A finite producer submits 40 distinct
one-word frames while the server output is stalled. After remote BUSY arrives,
the sink drains concurrently with the producer and checks every payload and
SSI field, then checks for trailing output. A monitor records any disconnect
from connection establishment through the final quiet interval; automatic
reconnection cannot conceal a failure. Both local and remote BUSY must appear.

The focused case uses retransmission/NULL timeouts of **64/128 clocks**, with
one clock per timeout unit. The former **16/48** combination retries while ACKs
are still being processed. The added RX read cycle changes that timing enough
to replay another stale packet, producing a measured 50-clock gap between
accepted packets and a NULL-timeout closure before BUSY. In the controlled
probe, 16/49 fails and 16/50, 16/64 and 64/48 pass. These are measurements for
this topology and traffic, not universal supported-timeout limits. The default
64/128 budgets provide margin without making NULL timeout exceed the entire
transfer. Other wrapper scenarios retain their existing parameters.

The old BUSY-only assertion passed on base RX despite a corrupt 17-word first
frame. Bypassing READ also reaches BUSY but delivers the wrong first payload.
Neither is a valid passing baseline for delivery; retain the RX corrections.

```bash
./.venv/bin/python -m pytest -n 0 -q \
    tests/protocols/rssi/test_RssiCoreWrapper.py::test_RssiCoreWrapper_backpressure
```

The default target includes immediate drain and a further 512-clock BUSY hold,
covering four negotiated receive deadlines. This checks the RTL client's
ACK-only fallback when outstanding DATA and peer BUSY block NULL/retry, the
failure previously tracked in [#1580](https://github.com/slaclab/surf/issues/1580).
Both cases require continuous connection and exact delivery. Diagnostic
`RSSI_WRAPPER_BUSY_HOLD`, `RSSI_WRAPPER_RETRANS_TOUT`, and
`RSSI_WRAPPER_NULL_TOUT` overrides remain part of the build identity. The old
16/48 timing combination is not qualified by the default cases.

## Lost BUSY-Release Recovery

[test_RssiCoreRetryScheduling.py](test_RssiCoreRetryScheduling.py) fills a
four-entry transmit window with DATA arriving shortly before each shared
retry deadline. Ordinary/wrapped sequence and partial-ACK cases require a
bounded oldest retry, exact retained payloads and no fifth sequence until
credit returns. The timer can postpone an older segment beyond R; finite
credit bounds this delay under the test's bounded local service assumptions.
See the [scheduling analysis](../../../docs/plans/rssi-ack-busy-recovery/retry-scheduling.md).

[test_RssiCoreRetryOwnership.py](test_RssiCoreRetryOwnership.py) fills the
real transport FIFO with replacement ACKs, holds the first retry header,
retires its credit, and submits new application DATA for the same physical
slot. Exact old/new payload and framing checks complement the TX leaf's
header/payload stalls, wrap, partial final keep and reset/disconnect cases.
See the [ownership finding](../../../docs/plans/rssi-ack-busy-recovery/tx-ownership.md).

[test_RssiMonitorRecovery.py](test_RssiMonitorRecovery.py) checks both roles at
one and five clocks per unit, including timeout fields not divisible by three,
minimum-tick clamping, repeated incoming ACKs, frozen BUSY snapshots, disabled
timers, disconnect and silence despite local transmissions.

[test_RssiCoreBusyRecovery.py](test_RssiCoreBusyRecovery.py) uses an independent
wire peer with a full four-entry window. It drops the initial clear updates
while retaining BUSY and all credit, then checks periodic recovery with only
ACK keepalives in the reverse direction. Cases cover sequence wrap, another
lost periodic clear and missing DATA. Exact SSI delivery is checked after
recovery. A separate case delays an old BUSY behind clear at an unchanged ACK
frontier; the real RTL sender pauses again, then resumes after a fresh retry
interval despite repeated clear ACKs.

[test_RssiCoreClientRecovery.py](test_RssiCoreClientRecovery.py) checks a real
RTL client with all credit occupied: ACK-only status during peer BUSY, recovery
after a withheld clear, NULL after credit returns, and receive-silence closure
despite its own outgoing traffic. The server case also checks silence closure.
These are bounded simulation checks, not measured FPGA/host service guarantees;
see the [timing contract](../../../docs/plans/rssi-ack-busy-recovery/q06-contract.md).

[test_RssiCoreDuplexRecovery.py](test_RssiCoreDuplexRecovery.py) connects two
real RTL endpoints with both four-entry windows exhausted and both application
outputs paused for four receive-silence intervals. Ordinary/wrapped cases
require ACK-only status, drop clear advertisements in both directions, and
check exact bidirectional delivery with partial final KEEP and no duplicates.
This complements the separate reordered-BUSY test; it does not execute Rogue.
See [duplex qualification](../../../docs/plans/rssi-ack-busy-recovery/duplex-pressure.md).

Cocotb can replace long string parameter values with numeric IDs. Keep selectors
consistent with generated test names, and inspect result XML for executed cases;
a green pytest process with zero cocotb cases is not validation.

## FIFO Pause/BUSY Regression

`test_RssiCoreBusy.py` fills the real application FIFO while its output is
stalled, at segment address widths 4 and 5 (pause thresholds 8 and 16 words).
It stops DATA on the first BUSY header, checks repeated BUSY ACKs with stable
sequence/ACK values, drains and compares every payload/SSI beat, probes release
with NULL, resumes DATA, and checks quiet below the clear-status deadline. It also checks
application beat stability under backpressure and wire header checksums.
Before filling, it checks LocalBusy=0 during disconnected startup, quiet
connection establishment and a clean close/reconnect. After draining, it
checks that real LocalBusy history survives close and clears on reconnect.

The entire bounded scenario fits inside the negotiated 8192-clock NULL
timeout, so it does not depend on ACK/BUSY keepalive refresh of the NULL
timer. The unused RTL client stays closed. The test does not execute Rogue,
establish hardware timing, or exercise lost-release recovery by itself.

```bash
./.venv/bin/python -m pytest -n 0 -q tests/protocols/rssi/test_RssiCoreBusy.py
```

For a negative comparison, use the same test in an isolated source tree with
only `RssiCore.vhd` restored to the old occupancy-bit BUSY condition. The
`pause16` case must fail waiting for a reply during FIFO filling, before the
periodic/release checks. This verifies the test detects the threshold mismatch.

To reproduce reset-induced BUSY separately, retain the current test and restore
only `RssiCore.vhd` from PR #1496's reviewed head `5b649db5e`. The startup
LocalBusy=0 assertion must fail before connection establishment. The default
GHDL regression exercises inferred FIFOs; it does not validate the vendor XPM
model or FPGA reset timing.

Before release, run Rogue + UDP + FPGA with a slow application consumer.
Observe BUSY assertion and release, verify payload integrity and throughput,
and require the connection to remain up through repeated BUSY transitions.
This hardware acceptance remains separate from the cocotb regression.
