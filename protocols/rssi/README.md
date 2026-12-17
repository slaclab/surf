# RSSI

This directory contains the Reliable SLAC Streaming Interface implementation.
Most firmware applications should instantiate `v1/rtl/RssiCoreWrapper.vhd`
rather than `RssiCore.vhd` directly.

`RssiCoreWrapper` adds the user-facing AXI Stream mux/demux and optional
packetizer/depacketizer layer around `RssiCore`. `RssiCore` is still useful for
focused protocol integration tests or custom wrappers that already own stream
chunking and routing.

See the [hardware loopback procedure](../../tests/protocols/rssi/README.md#hardware-loopback)
for Rogue PRBS, connection checks and optional SRPv3 monitoring.

## Application FIFO BUSY

`RssiCore` drives local BUSY from the application output FIFO's pause signal,
the same backpressure that stops RX application delivery. A higher occupancy
threshold can be unreachable after RX pauses: at `SEGMENT_ADDR_SIZE_G=5`,
pause asserts at 16 words while the former BUSY count bit required 32 words.
The receive window holds accepted DATA until application delivery resumes.

FIFO reset also asserts pause. BUSY advertisement is therefore disabled while
disconnected and until pause is first observed low after connection. Once
armed, BUSY follows pause until the connection closes. RX still observes raw
pause throughout reset recovery. This avoids a reset-generated BUSY pulse or
sticky LocalBusy indication without assuming a fixed FIFO recovery latency.

The monitor requests an update on both BUSY assertion and release. It repeats
current ACK/BUSY status while connected, including BUSY=0, so loss of a release
packet cannot permanently strand a full sender window. A header captured before
a pressure change cannot retire that change's request. `LocalBusy` remains
sticky history until reset or a new connection; it is not the current wire bit.

When peer BUSY or outstanding DATA prevents client NULL transmission, the
client emits ACK-only keepalives without spending sequence credit. The
[wrapper regression](../../tests/protocols/rssi/README.md#wrapper-busy-and-delivery-regression)
checks exact delivery through prolonged pressure with real RTL endpoints.
See [status timing](#keepalive-and-status-timing) for the loss and service bounds;
these simulations do not establish hardware or Rogue interoperability.

## Retained retry budgets

The negotiated maximum retransmission count limits **additional retries per
retained DATA or NULL segment**. A limit of one permits the original and one
retry. The final retry receives another response interval before exhaustion
closes the connection; no extra retry is emitted. Unchanged ACKs and partial
ACK progress cannot replenish a surviving segment's count. BUSY and transport
pause do not spend attempts. A retry header committed before BUSY or a reverse
ACK arrives finishes so its piggyback ACK is preserved; BUSY blocks further
retry headers. New slot occupancy and disconnect/reset clear slot history. The `RetransmitCnt` register still counts resend requests, not
individual emitted retries.

`RssiCore` and `RssiCoreWrapper` interfaces and register addresses are unchanged.
Direct users of the TX and monitor leaves must connect TX's `maxRetrans_i` to
the negotiated parameter, monitor's `remoteBusy_o` to TX's `remoteBusy_i`, and
TX's `retryExhausted_o` to monitor's `retryExhausted_i`. See the
[retry-budget regression](../../tests/protocols/rssi/test_RssiCoreRetryBudget.py).
This bounds attempts; the shared retry timer's scheduling under continuing
outgoing traffic and Rogue's count convention remain separate work.

## Keepalive And Status Timing

With `RETRANSMIT_ENABLE_G=true`, both roles periodically advertise their current
ACK frontier and BUSY state. With negotiated retransmission timeout R and NULL
timeout N, the nominal clear period is N/3 and the BUSY period is min(R/2, N/3).
The monitor multiplies the selected timeout by clocks per unit before division,
floors the result, and clamps it to at least one clock. The existing conversion
of `TIMEOUT_UNIT_G * CLK_FREQUENCY_G` to an integer is retained; qualification
currently covers integral clocks per unit. Fractional conversion error needs
separate timing qualification.

DATA/NULL headers can service the deadline. An idle client uses NULL only with
an empty TX window and clear retained peer BUSY; otherwise it uses ACK-only.
Servers use ACK-only when no ordinary transmission services the deadline.
Receiving ACKs does not postpone the transmit deadline or solicit ACK replies.
This adds idle control traffic, nominally three clear updates per N per endpoint
before ordinary traffic substitutes for them.

Both roles close after N of receive silence. Only fully accepted peer traffic
refreshes that timer; rejected packets and local sends do not. This extends
receive-silence detection to the RTL client. A real accepted BUSY-to-clear
transition gives retained DATA a fresh R interval. Repeated clear ACKs neither
restart that interval nor replenish retry counts.

Recovery requires bounded transport stalls and loss. If J bounds local status
service, D bounds delivery/acceptance, and L is the maximum consecutive lost
updates, require `(L + 1) * (period + J) + D < N` in both directions. N/3 does
not promise survival of two losses plus nonzero delay. BUSY has no freshness
tag: delayed old BUSY can pause a sender again until a current update arrives.
Unbounded replay cannot be repaired by this wire format. See the
[Q-06 contract](../../docs/plans/rssi-ack-busy-recovery/q06-contract.md).

Core/wrapper wire formats, public ports and register addresses are unchanged.
Direct leaf instantiators must additionally connect RX `rxDuplicate_o` to
monitor `rxDuplicate_i`, and header register `txBusy_o` to monitor `txBusy_i`.
The latter must be the frozen transmitted value, not live local pressure.
Rogue's corresponding recovery changes and paired endpoint/hardware acceptance
remain separate work; this is the SURF behavior, not a deployed-peer guarantee.

## Replacement ACKs

A fully validated duplicate of the most recently accepted DATA/NULL requests
a replacement ACK once that sequence is covered by the delivery frontier.
Retained but undelivered DATA does not get acknowledged early. The request
survives an already constructed header and is retired by a later covering ACK
snapshot. Repeated duplicates cannot postpone the request. Unknown older
sequences retain the existing admission policy.

Malformed header/payload byte enables, EOFE, checksum errors and truncated DATA
must not trigger duplicate responses. A new SOF after truncated DATA starts its
own frame rather than being consumed as the previous payload.

## Typical Instantiation

Common SLAC application patterns instantiate one `RssiCoreWrapper` server behind
an Ethernet/UDP server path, or a matched client/server pair in a testbench.
Most designs drive `openRq_i` high after reset and use AXI-Lite only when they
need runtime parameter control or status access.

Set these generics deliberately:

- `SERVER_G`: `true` for a passive listener, `false` for an active opener.
- `APP_AXIS_CONFIG_G`: one entry per application stream. Use an SSI-compatible
  config. Multi-stream routed applications should include enough `TDEST` bits
  for the route table.
- `TSP_AXIS_CONFIG_G`: match the lower transport stream, usually the Ethernet
  or UDP engine AXI Stream config.
- `APP_STREAMS_G`: number of application streams exposed by the wrapper.
- `APP_STREAM_ROUTES_G`: route table used by the wrapper mux/demux. A common
  pattern is `0 => x"00"`, `1 => x"01"`, and so on.
- `BYPASS_CHUNKER_G`: `true` when the application already provides frames that
  fit the negotiated RSSI segment size; `false` to use the wrapper
  packetizer/depacketizer.
- `APP_ILEAVE_EN_G`: enables the packetizer2/depacketizer2 path for interleaved
  multi-stream traffic. Leave `false` for the simpler legacy packetizer path.
- `WINDOW_ADDR_SIZE_G`: transmit/receive window depth is
  `2**WINDOW_ADDR_SIZE_G` segments. Reducing this lowers buffer depth and can
  reduce memory use, at the cost of fewer outstanding segments.
- `MAX_SEG_SIZE_G`: maximum RSSI segment size in bytes. It must be a power of
  two. `RssiCoreWrapper` derives the core segment-buffer address width from
  this value.
- `ACK_TOUT_G`, `RETRANS_TOUT_G`, `NULL_TOUT_G`, `MAX_RETRANS_CNT_G`, and
  `MAX_CUM_ACK_CNT_G`: local defaults advertised during negotiation unless
  AXI-Lite register mode is enabled.

The wrapper currently forces `MAX_NUM_OUTS_SEG_G` passed into `RssiCore` to
`2**WINDOW_ADDR_SIZE_G`; the legacy wrapper generic with the same name is not
used.

## Segment Size Selection

`MAX_SEG_SIZE_G` is the maximum RSSI DATA payload size, in bytes, that this
endpoint can advertise and buffer. It is not the full Ethernet frame size. A
DATA segment sent on the transport stream also carries the 8-byte RSSI DATA
header, and lower layers may add UDP/IP/Ethernet headers.

When using `RssiCoreWrapper`, configure `MAX_SEG_SIZE_G` and leave
`SEGMENT_ADDR_SIZE_G` alone. The wrapper's `SEGMENT_ADDR_SIZE_G` generic is a
legacy generic and is not passed through; the wrapper derives the core value
from `MAX_SEG_SIZE_G`.

For UDP/IPv4 over Ethernet, choose a value that fits inside the path MTU:

```text
MAX_SEG_SIZE_G + 8 <= UDP payload budget
UDP payload budget = Ethernet MTU - 20-byte IPv4 header - 8-byte UDP header
```

For a standard 1500-byte Ethernet MTU, the UDP payload budget is 1472 bytes, so
the RSSI payload budget is 1464 bytes. Because `MAX_SEG_SIZE_G` must be a power
of two, `1024` is the usual safe choice.

For a 9000-byte jumbo Ethernet MTU, the UDP payload budget is 8972 bytes, so
the RSSI payload budget is 8964 bytes. The usual power-of-two choice is `8192`.
Only use a jumbo-sized RSSI segment when every relevant MAC, UDP/IP block, peer,
switch path, and software endpoint is configured for jumbo frames. Otherwise the
design may rely on IP fragmentation or drop oversized frames, depending on the
transport.

Smaller values such as `64`, `128`, or `256` are useful when minimizing memory
or testing constrained links, but they increase per-payload overhead and may
reduce throughput. Larger values improve efficiency for bulk transfer, but
increase per-endpoint buffer memory. With `RssiCoreWrapper`, the segment buffer
depth scales with both `MAX_SEG_SIZE_G` and `WINDOW_ADDR_SIZE_G`; each side has
TX and RX segment storage sized roughly by:

```text
2**WINDOW_ADDR_SIZE_G * MAX_SEG_SIZE_G
```

per direction, before implementation overhead and extra FIFOs.

When `BYPASS_CHUNKER_G=false`, the wrapper packetizer uses the negotiated RSSI
segment size as its maximum output packet size. The packetizer header/tail words
fit inside the RSSI payload budget, so the maximum original application payload
per RSSI DATA segment is smaller than `MAX_SEG_SIZE_G`. When
`BYPASS_CHUNKER_G=true`, the application must already keep each transmitted
frame within the negotiated RSSI segment size.

## Direct Core Buffer Sizing

`SEGMENT_ADDR_SIZE_G` only matters when instantiating `RssiCore` directly. It is
the address width of one segment buffer, measured in 64-bit RSSI words:

```text
segment capacity in bytes = 2**SEGMENT_ADDR_SIZE_G * 8
```

For direct `RssiCore` use, set it to the smallest value that can hold
`MAX_SEG_SIZE_G`:

```text
2**SEGMENT_ADDR_SIZE_G * 8 >= MAX_SEG_SIZE_G
```

For power-of-two segment sizes, this means:

```text
SEGMENT_ADDR_SIZE_G = log2(MAX_SEG_SIZE_G / 8)
```

Common examples:

- `MAX_SEG_SIZE_G=64` uses `SEGMENT_ADDR_SIZE_G=3`
- `MAX_SEG_SIZE_G=128` uses `SEGMENT_ADDR_SIZE_G=4`
- `MAX_SEG_SIZE_G=256` uses `SEGMENT_ADDR_SIZE_G=5`
- `MAX_SEG_SIZE_G=1024` uses `SEGMENT_ADDR_SIZE_G=7`
- `MAX_SEG_SIZE_G=8192` uses `SEGMENT_ADDR_SIZE_G=10`

So an application using `SEGMENT_ADDR_SIZE_G=7` is sized for 128 64-bit words,
or 1024 bytes per RSSI segment. That is the natural direct-core pairing for
`MAX_SEG_SIZE_G=1024`; it is not independently tuned beyond matching the segment
size. A larger value wastes buffer memory unless `MAX_SEG_SIZE_G` is also
larger.

## Direct `RssiCore` Use

Instantiate `RssiCore` directly only when the surrounding design already
handles application stream resizing, packetization, and routing. Direct use
requires one application AXI Stream and one transport AXI Stream.

For direct `RssiCore`, keep these relationships valid:

- `MAX_NUM_OUTS_SEG_G <= 2**WINDOW_ADDR_SIZE_G`
- `MAX_SEG_SIZE_G <= (2**SEGMENT_ADDR_SIZE_G)*8`
- `SEGMENT_ADDR_SIZE_G` is the number of 64-bit payload words per segment.

## DATA And BUSY

DATA carries payload and an ACK. SYN, EACK, RST, and NULL are clear; BUSY may
be set. BUSY reports the sender's receive-side backpressure independently of
its outgoing payload. This matches the clarification to the
[RSSI specification](https://confluence.slac.stanford.edu/spaces/ppareg/pages/211782868/Reliable+SLAC+Streaming+Protocol+RSSI)
and the existing SURF header generator and Rogue transmitter.

RX enforces the negotiated DATA payload limit in bytes. With a 13-byte
limit, a full eight-byte word can be followed by up to five valid bytes
on the final word. The receiver uses `TKEEP` to check that word and drops
oversized DATA without accepting its ACK. SYN always requires three full
eight-byte words, including both checksum bytes.

A duplicate of the most recently accepted DATA segment does not rewrite the
receive buffer or produce another application frame. Its ACK is still reported
when the header, ACK window, and payload termination pass validation. This
allows acknowledgment progress for traffic in the opposite direction.

Already buffered DATA segments drain to the application with one idle clock
between frames when pause is clear. Thus queued two-word segments start three
clocks apart. The receiver retains the synchronous RAM read wait for newly
published segments; this is an application-buffer rate, not an end-to-end
transport throughput guarantee.

## Regression Coverage

Run the default suite with:

```sh
make MODULES="$PWD" import
.venv/bin/pytest -q tests/protocols/rssi
```

Default coverage includes the checksum and header generator, RX and TX FSMs,
monitor, connection FSM, the core keepalive regression, and the focused core-RX
entries described below. AXI-Lite and broad core/wrapper regressions remain
gated by `RUN_RSSI_KNOWN_ISSUE_TESTS=1`; see the
[test guide](../../tests/protocols/rssi/README.md).
Their presence in the tree does not mean they pass by default.

- `test_RssiRxFsm.py` uses the production synchronous payload RAM. It checks
  DATA+BUSY with one-word, two-word and full-buffer payloads and partial final
  `TKEEP`; duplicate ACK validation without RAM writes or second delivery;
  a wrapped, occupied receive window; malformed duplicate rejection; closure
  before the first beat, mid-frame, before the final beat and at completion;
  and the actual PyRogue application-state map. A separate case connects the
  real checksum block for standalone and contiguous SYN/DATA traffic and
  malformed-SYN recovery. Checksum-disabled behavior has its own entry.
- `test_RssiConnFsm.py::test_RssiConnFsm_timeout` checks bounded retries and
  timeout closure in both client and server modes. The full connection suite
  also runs by default, including parameter negotiation and rejection.
- `test_RssiCoreRx.py` checks real client/server negotiation and drives an
  independent Python wire peer into a server core. The latter exercises the
  real checksum, payload RAM and application FIFO through DATA+BUSY,
  duplicate suppression, sequence wrap, and close/reopen with unread data.
  Unexpected application output is an error; the test does not drain it away.
- `test_RssiCoreKeepalive.py` checks server-core SYN negotiation, checked DATA
  delivery, ACK-only reverse traffic for four NULL timeout periods, and
  NULL-timeout closure when the peer becomes silent.

Broader core and wrapper regressions remain opt-in. A passing default run does
not establish complete retransmission, backpressure, or wrapper integration
coverage.

Simulation does not establish FPGA resource use or timing closure. In
particular, compare synthesis/timing reports for representative window and
segment sizes before treating this critical-path review as complete.
