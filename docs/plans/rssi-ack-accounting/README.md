# RSSI ACK snapshot accounting

## Goal and scope

Fix the lost cumulative ACK when receive progress advances during construction
of an outgoing header. Preserve the public `RssiCore` interface, register map,
wire format and existing ACK scheduling/timer policy. The separate duplicate
DATA replacement-ACK and corrupt BUSY defects remain open in the
[drop investigation](../rssi-drop-investigation/README.md).

## Design

`RssiHeaderReg` already captures `rxAckN_i` while no header strobe is active and
freezes it during checksum/header construction. `RssiMonitor` previously
retired live `rxLastSeqN_i` on every cycle of that strobe. Later receive progress
could therefore be marked acknowledged even though the frozen header carried
an older number. Taking live RX on the first strobe edge also lacks a shared
capture contract with the header register.

The header register now exports its retained ACK as `txAckSeqN_o`. An internal
core wire connects it to the monitor's new `txAckSeqN_i` input. The monitor
retires that snapshot for ACK, DATA, NULL and RST headers, retaining the
existing strobe and timer timing. The value is already aligned on the first
strobe cycle. New receive progress remains pending until a later header
captures it. During disconnection the monitor still initializes from the live
receive sequence, and reset clears both registers.

These are internal leaf interface changes: a direct `RssiMonitor` instantiator
must connect the header snapshot input. `RssiHeaderReg` instantiators that do
not account ACKs can leave its new output open. The core and flattened test
wrappers provide the connections; the standalone TX-FSM wrapper leaves the
snapshot output open. No ruckus manifest change is needed.

## Validation and status

Implementation and focused regression are complete.
The combined default RSSI regression with the
[pure-ACK keepalive admission repair](../rssi-ack-keepalive/README.md) passes:
40 passed, 17 skipped and 15 subtests passed in 1098.44 seconds.

- The existing core `ack_phase` sweep now passes for gaps 0–15 and starting
  sequences 32 and 254. Before the repair, gaps 0–3 miss the final ACK. This
  scenario is promoted from the known-issue gate to the default suite.
- Header-register unit cases compare the exported snapshot with the encoded
  ACK across live RX changes, all header kinds, wrap and reset. Monitor cases
  exercise first-cycle RX progress, held ACK/DATA/NULL/RST strobes, wrap, and
  close/reopen with a different initial sequence. Both leaf suites pass.
- Bidirectional DATA tests sweep 16 receive offsets at initial sequences 32
  and 254, proving RX progress occurs during an outgoing DATA header. Both
  directions deliver exact payload, and a piggyback or later standalone ACK
  covers every accepted peer frame.
- With an eight-word transport FIFO pause threshold, four DATA payloads of
  4, 4, 3 and 1 words hold the fourth header before emission. New peer DATA
  crosses 255 to 0 during that hold. Releasing transport preserves every old
  header snapshot and emits a covering ACK, with no later retry. Separate
  reset and close/reopen cases during the hold negotiate a fresh sequence
  and verify the old ACK obligation does not leak into the new session.
- An isolated source tree retains all current interfaces/tests and restores
  only `v.lastAckSeqN := rxLastSeqN_i` in the monitor's header branch. All four
  snapshot unit variants fail waiting for an ACK. Both core piggyback sweeps
  miss final ACKs at offsets 0–2; the held-header case fails because its last
  wire ACK remains 254 instead of 0. The same cases pass with snapshot
  retirement. Payload and setup assertions precede these failures.
- VSG reports no violations in all six edited VHDL files; flake8 on the four
  edited/new test files and `git diff --check` pass. The standalone TX-FSM
  regression also passes with its updated header-register instantiation.

Tests reuse the independent RSSI wire codec and existing core bench. The core
assertions check exact payload and SSI framing, checksums, cumulative ACK
coverage and connection continuity. Internal strobes only establish coverage
of the intended construction overlap; they do not supply expected ACK values.

Focused commands from the SURF root:

```bash
./.venv/bin/python -m pytest -n 0 -q \
    tests/protocols/rssi/test_RssiHeaderReg.py \
    tests/protocols/rssi/test_RssiMonitor.py \
    tests/protocols/rssi/test_RssiTxFsm.py \
    tests/protocols/rssi/test_RssiCoreAckRecovery.py::test_RssiCoreAckRecovery_phase \
    tests/protocols/rssi/test_RssiCoreAckAccounting.py
```

For the negative comparison, repeat the monitor and accounting tests in an
isolated imported tree with only the assignment above restored. The added
snapshot port remains connected, ensuring the comparison changes behavior
without changing source topology or test stimulus.

## Remaining work and limits

The GHDL tests use inferred FIFOs; they do not establish
vendor FIFO timing, synthesis timing closure or deployed Rogue/UDP/FPGA
behavior. Hardware acceptance remains necessary before release. Separate
duplicate replacement-ACK and rejected BUSY repairs must retain their gates
until their own regressions pass.
