# Simultaneous RSSI pressure qualification

## Goal and scope

[test_RssiCoreDuplexRecovery.py](../../../tests/protocols/rssi/test_RssiCoreDuplexRecovery.py)
uses the existing `RssiCoreIntegrationWrapper` with real client and server
cores, RAMs, checksum engines and application/transport FIFOs. Its Python
transport loopback is the existing integration helper with a directed ACK
drop hook. No Rogue model or new VHDL fixture is involved.

Concurrent application producers send 24 three-word frames in each direction,
including alternating partial final words. Both application outputs remain
stalled until wire SEQ/ACK arithmetic shows four retained sender credits in
each direction and both endpoints report local and remote BUSY. After allowing
already committed packets to settle, the test holds that state for four
receive-silence intervals. It requires continuous connection, periodic
ACK-only BUSY traffic, no new DATA/NULL and no ACK feedback burst.

Both application outputs then drain concurrently. Each direction loses its
first 64 clocks of clear ACK advertisements and one subsequent clear ACK.
Subsequent delivered clear must arrive within N of the first dropped clear.
The receivers compare every valid payload byte, KEEP, LAST, SOF and EOFE,
then continue accepting for another N clocks to expose trailing duplicates.
Finite producers and consumers are awaited; the test explicitly joins its
wire/connection monitor and both transport loopback tasks.

## Timing and limitations

R=128, N=768, A=4 clocks; the BUSY period is 64 clocks and the clear period is
256 clocks. The steady BUSY check allows 64 clocks for local emission service.
This conservative local observation allowance is not a measured FPGA or host
bound. A continuous connection monitor covers fill, hold and drain so automatic
reconnection cannot hide a failure.

The initial-sequence cases are ordinary (32) and wrapping (250), with both
endpoints using the same initial value to make both directions cross zero.
The test checks simultaneous lost clear recovery. It does not inject reordered
stale BUSY advertisements; the independent-peer reordered-BUSY regression
remains separate. It does not establish mixed Rogue/RTL interoperability,
hardware service bounds, arbitrary loss tolerance or behavior under unbounded
transport stalls. Reset/reconnect and malformed segments remain in their
existing dedicated regressions.

## Validation

Focused execution passed both pytest targets in 305.35 seconds; the result XML
contains exactly one executed cocotb scenario per target, with zero failures or
skips. Both directions retained four sender credits through the 3072-clock
hold, recovered after at least two clear ACK losses each, and delivered all
24 frames per direction exactly once. Python lint and the focused compliance
audit also passed (zero findings). Log: `/tmp/rssi-duplex-recovery.log`.

No additional RTL changes were required. This run used the working tree's
concurrent TX ownership fix; it does not isolate that fix or claim a negative
comparison against earlier recovery RTL. The initial harness attempt stopped
on the reused producer's 1024-clock ready timeout during the deliberately
3072-clock hold. The final test uses the shared sampled-ready helper with an
8192-clock bound for that producer. No DUT timeout was relaxed.

Run from the SURF root:

```bash
./.venv/bin/python -m pytest -q -n 0 tests/protocols/rssi/test_RssiCoreDuplexRecovery.py
```
