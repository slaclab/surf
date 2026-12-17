# Retry scheduling under newer DATA

The shared retransmission timer restarts on new DATA headers. This can delay
an older retained segment beyond one R interval, but it does not by itself
allow indefinite starvation while that segment remains unacknowledged.

Within one connection, cumulative ACK cannot free a newer sequence without
also retiring the older one. Every new DATA header therefore consumes one of
the finite remaining window credits. NULL requires an empty window. Once
credit is exhausted, queued application DATA cannot win TX arbitration, and
retry has priority over ACK-only status. Unchanged clear ACKs do not restart
the timer. No scheduler RTL change is required by this finding.

This reasoning assumes no real BUSY transition, bounded transport/header
service, a valid negotiated window, and normal sequence lifetime. It does not
promise a per-entry R deadline, progress against permanent backpressure, or
progress through arbitrarily frequent BUSY transitions. Those are different
contracts. The existing fresh-R rule still applies after BUSY release.

## Regression

[test_RssiCoreRetryScheduling.py](../../../tests/protocols/rssi/test_RssiCoreRetryScheduling.py)
uses the real server core and FIFOs with four credits and R=256 clocks. An
independent peer keeps the receive-silence timer alive with unchanged ACKs.
New DATA arrives shortly before successive retry deadlines; a fifth frame
then waits behind exhausted credit. Cases cover ordinary/wrapped sequence and
partial cumulative retirement before the pressure interval.

All four cocotb cases passed in two pytest targets (164.97 s), with result XML
counts checked. Log: `/tmp/rssi-retry-scheduling.log`. Assertions establish:

- The oldest segment's first retry occurs later than R but within
  `W * (R + H) = 1280` clocks of its original transmission, for W=4 and the
  bench's H=64-clock local service allowance.
- All four retained payloads and SSI fields survive retransmission exactly.
- No fifth sequence is emitted before cumulative credit returns, and the
  waiting application frame proceeds afterward.

The bound is conservative for this always-ready simulation path. H has not
been measured on FPGA or host transport. This is a characterization of
existing behavior, so a known-bad baseline is not claimed.
