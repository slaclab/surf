# RSSI ACK-only keepalive admission

This implements the pure-ACK receiver prerequisite in the
[RSSI repair sequence](../rssi-drop-investigation/repair-plan.md). Rogue must
respect the same four sequence credits for DATA and NULL. When those credits
are exhausted, an ACK-only keepalive uses next-send SEQ without advancing it.
If earlier DATA was lost, that SEQ can be beyond the receiver's current-or-next
admission range and the existing receiver rejects the keepalive.

## Policy and scope

Resolve the draft Q-06/Q-08 interaction for an established connection: admit a
pure ACK independently of the forward DATA sequence. A pure ACK has ACK set,
SYN/EACK/RST/NULL clear and exactly one complete header word; BUSY may be set.
Require the existing checksum, eight-byte header length and reverse-ACK range
checks, plus full TKEEP and no EOFE. A valid pure ACK updates reverse ACK and
receive liveness through the existing valid-segment path. It neither advances
forward sequence nor allocates an RX slot.

DATA, NULL and RST retain their current sequence rules. The occupied-slot NULL
guard remains unchanged. Handshake ACK admission retains its sequence rule.
This does not address duplicate-triggered ACK scheduling or the independent
problem of raw rejected BUSY flags affecting retransmission. Core public ports,
registers and wire format remain unchanged.

An ACK-only keepalive does not request a response. Losing the final cumulative
ACK/BUSY-release update can therefore leave the sender with a full credit
window and retained remote BUSY while its ACK keepalives keep the server alive.
Duplicate-triggered ACK repair and lost-release recovery remain dependencies;
this change does not complete that repair milestone. The test observes a clear
cumulative ACK returning credit before sending its final new NULL. It does not
claim recovery after losing that final update.

## Files and verification

- [RssiRxFsm.vhd](../../../protocols/rssi/v1/rtl/RssiRxFsm.vhd): pure ACK
  classification, framing checks and established-connection SEQ exception.
- [test_RssiCoreAckKeepalive.py](../../../tests/protocols/rssi/test_RssiCoreAckKeepalive.py):
  independent wire peer against the production server. Checks reverse ACK
  release, duplicates, invalid reverse ACKs and malformed controls; full BUSY
  hold across four NULL periods with and without forward DATA loss; normal and
  wrapping SEQs; exact replay delivery and subsequent silence timeout.
- The separately owned `test_RssiCoreAckRecovery.py` admission characterization
  changes its ahead pure-ACK expectation from rejection to acceptance.

The core tests reuse the existing SSI source/collector and protocol codec.
No physical hardware, external peer or real Rogue executable is exercised here.
Rogue's sender implementation and tests live separately in `~/rogue`; hardware
and actual Rogue-to-RTL qualification remain required for deployment.

## Validation record

Baseline RX is `26e475ff6`; the shared checkout also contained the parallel
ACK-snapshot changes. The new test was run before editing `RssiRxFsm.vhd`, so
these comparisons isolate receiver admission from ACK accounting:

- Both `ahead_ack_releases_reverse_window` cases, base 32 and 252, reject the
  valid ACK: observed `(valid, drop)` delta `(0, 1)`, expected `(1, 0)`.
- `malformed_ack_does_not_bypass_admission` accepts a short-TKEEP pure ACK:
  observed delta `(1, 0)`, expected `(0, 1)`.
- With base 247, lost DATA and real FIFO BUSY, next-send SEQ wraps to zero.
  Repeated ACKs cannot refresh liveness: the server disconnects at cycle 1422
  with status `0x184` (NULL timeout and local/remote BUSY history). This fails
  the collector's continuous-connection assertion during the hold.

The BUSY precondition requires the first outstanding DATA to begin delivery
and assert FIFO pause. The test therefore loses the second outstanding DATA,
retaining four exhausted sender credits and a receive gap. Merely omitting the
first outstanding frame left the FIFO below pause and was not a valid BUSY
reproducer. The corrected test asserts the real local BUSY signal and wire bit.

The initial 8192-clock hold and an unfiltered 1024-clock baseline were stopped
after the ahead-ACK failures to avoid repeating the long no-loss control.
Completed negative runs used focused selectors; the liveness selector was:

```bash
COCOTB_TEST_FILTER='ack_only_full_window_keepalive/base=247/lost=True' \
./.venv/bin/python -m pytest -n 0 -q tests/protocols/rssi/test_RssiCoreAckKeepalive.py
```

With the receiver change:

- VSG reports zero violations across 705 rules.
- `test_RssiRxFsm.py` passes all three pytest cases.
- Selector `ahead_ack|malformed_ack` passes all three new core scenarios:
  both reverse-window release/wrap cases and the malformed-control case.
  This includes no forward sequence advance, duplicate ACK/BUSY acceptance,
  stale/out-of-range reverse ACK rejection, full TKEEP/EOFE/checksum checks,
  retained DATA/NULL/RST sequence rules, and missing-DATA recovery.
- Focused flake8, regression compliance audit and `git diff --check` pass.
- The wrapping lost-DATA case passes four NULL periods, exact replay delivery,
  observed return of all sender credit before the new NULL, NULL release and
  subsequent silence timeout: 61.482 us simulated. The final focused rerun
  with the explicit returned-credit assertion passes in 226.90 seconds.

The new default core test negotiates a 1024-clock NULL timeout using the optional
`TB.null_timeout` argument; existing BUSY TB callers retain their 8192-clock
default. These are independent Python wire-peer tests of RTL, not execution of
Rogue against the RTL. The combined default RSSI suite passes: 40 passed,
17 skipped and 15 subtests passed in 1098.44 seconds. That run began before
the final additional returned-credit assertion; the focused wrapping BUSY/loss
rerun above validates that assertion. No production RTL changed during the run.
