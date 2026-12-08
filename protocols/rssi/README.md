# RSSI

This directory contains the Reliable SLAC Streaming Interface implementation.
Most firmware applications should instantiate `v1/rtl/RssiCoreWrapper.vhd`
rather than `RssiCore.vhd` directly.

The [RSSI v1 specification draft](spec/rssi-v1.md) documents the wire format
and behavioral requirements independently of any implementation. A
[PDF reading edition](spec/rssi-v1.pdf) is available for sharing and review. See the
[specification index](spec/README.md) for protocol review questions, and the
[engineering notes](engineering/README.md) for implementation comparisons,
test mappings, and recovered source references.

`RssiCoreWrapper` adds the user-facing AXI Stream mux/demux and optional
packetizer/depacketizer layer around `RssiCore`. `RssiCore` is still useful for
focused protocol integration tests or custom wrappers that already own stream
chunking and routing.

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

The existing monitor advertises BUSY on outgoing headers and repeats ACKs
while pressure persists. After draining, a subsequent header communicates
BUSY=0; an immediate falling-edge notification is not implemented. The
`LocalBusy` register records sticky history until reset or a new connection.
See the [BUSY integration coverage](../../tests/protocols/rssi/README.md#fifo-pausebusy-regression)
for the independent wire-peer regression and its recovery limits.

## Keepalive Compatibility Contract

This section records the SURF/Rogue implementation compatibility contract for
an established connection with retransmission/keepalive enabled. The historical
[SLAC RSSI page](https://confluence.slac.stanford.edu/x/1IyfD) and its attached
Word document are useful protocol references, but archived versions contain
DATA/NULL-only timeout wording that does not describe deployed ACK keepalive
behavior. The live page still needs reconciliation. This is a
maintained statement of that behavior. The [specification draft](spec/rssi-v1.md)
incorporates this contract and records open protocol questions; the
archived references have not been rewritten and full conformance is not claimed.

- **Client NULL generation:** NULLs supply keepalive traffic when the client
  is transmit-idle. The RTL client and Rogue v6.15.0 postpone NULL transmission
  when they transmit ACKs, as well as DATA or NULL segments. The idle interval
  is nominally one third of the negotiated NULL timeout. Receipt of server
  DATA alone is not the timer refresh; transmitting its ACK is.
- **Server receive liveness:** accepted DATA, NULL, ACK, or BUSY-bearing traffic
  refreshes the server's NULL timeout. This includes pure ACKs and ACKs with
  BUSY set. Continuous server-to-client streaming can therefore remain open
  with only ACKs in the reverse direction and no client DATA/NULL segments.
- **Validation and silence:** only traffic accepted by the receiver
  (`rxValid_i`) qualifies. Stale flag values and rejected frames do not refresh
  liveness. The server closes the connection when qualifying traffic stops for
  the negotiated timeout, even if its transmit window has already drained.
- **Separate mechanisms:** a pure ACK does not consume a DATA sequence number.
  Sequence advancement is not required to demonstrate receive liveness. BUSY
  flow control, periodic BUSY ACKs, and retransmission accounting have their
  own rules; this keepalive correction does not change them. DATA+BUSY legality
  is a separate receive-validation question.

ACK/BUSY timeout refresh was explicitly added in
[2016](https://github.com/slaclab/surf/commit/b768834bd43c47fc32765de980fe54b3c505a701).
[PR #1454](https://github.com/slaclab/surf/pull/1454) removed it while adding
periodic BUSY ACK handling. The removal shipped in v2.74.0 and remains in
v2.75.0; this branch restores keepalive compatibility while retaining the
periodic BUSY ACK changes. Rogue's
[`transportTx()`](https://github.com/slaclab/rogue/blob/e30812114e7e6c338d8ab204d2ec2f61aa1527e8/src/rogue/protocols/rssi/Controller.cpp#L590-L619)
updates the last-transmit timestamp for ACKs, and
[`stateOpen()`](https://github.com/slaclab/rogue/blob/e30812114e7e6c338d8ab204d2ec2f61aa1527e8/src/rogue/protocols/rssi/Controller.cpp#L914-L934)
uses that timestamp to decide when to send NULLs. The RTL client implements the
corresponding ACK-sensitive idle counter in `RssiMonitor`.

`test_RssiMonitor.py` checks individual timer inputs and invalid flags.
`test_RssiCoreKeepalive.py` checks the complete server core against an
independent Python wire peer, including payload delivery with ACK-only replies
for several timeout periods followed by silence and timeout. Neither runs the
Rogue implementation or Ethernet. Sustained server-to-host acceptance through
the deployed Rogue, Ethernet and FPGA image remains necessary; see the
[test guide](../../tests/protocols/rssi/README.md#keepalive-compatibility-regression).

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

## Regression Coverage

Cocotb regression coverage under `tests/protocols/rssi/` includes:
Stable cases, including the monitor and core keepalive regressions, run by
default. Set `RUN_RSSI_KNOWN_ISSUE_TESTS=1` to enable gated characterization
cases; see the [test guide](../../tests/protocols/rssi/README.md).

- Module-level checksum, header, RX FSM, TX FSM, monitor, connection FSM, and
  AXI-Lite register-interface tests.
- `test_RssiCoreKeepalive.py`: default-enabled server-core integration with
  SYN negotiation, checked DATA delivery, ACK-only reverse traffic for four
  NULL timeout periods, and NULL-timeout closure when the peer becomes silent.
- `test_RssiCore.py`: direct `RssiCore` client/server integration with
  connection, parameter negotiation, payload delivery, retransmission,
  checksum-corruption recovery, keepalive, missing-keepalive close, explicit
  close, close/reopen lifecycle, partial `TKEEP` delivery, transport
  backpressure stalls, and backpressure-driven BUSY reporting. Focused pytest
  entries also cover duplicate-free BUSY recovery, AXI-Lite controlled
  open/parameter writes/status/counter reads/checksum injection/close, and
  `HEADER_CHKSUM_EN_G=false` connection/payload delivery.
- `test_RssiCoreWrapper.py`: one-stream `RssiCoreWrapper` smoke coverage across
  bypass-chunker and legacy packetizer/depacketizer modes, including
  `WINDOW_ADDR_SIZE_G` values 1, 2, and 3 and `MAX_SEG_SIZE_G` values 64, 128,
  and 256. Partial-`TKEEP` coverage compares only bytes selected by `TKEEP`;
  bytes outside `TKEEP` are not part of the payload contract and may be changed
  by the packetizer path.
- `test_RssiCoreWrapperMultiStream.py`: two-stream `RssiCoreWrapper` active-open
  and routed client-to-server payload coverage with `APP_STREAMS_G=2`, routed
  stream destinations, `APP_ILEAVE_EN_G=true`, and the
  packetizer2/depacketizer2 path. The routed payload test waits after RSSI
  connection so the server-side `AxiStreamDepacketizer2` can finish
  initializing its per-`TDEST` route state. Extended coverage covers
  bidirectional routing, routed partial-`TKEEP` and EOFE preservation through
  the packetizer2 application boundary, one routed DATA loss/retransmit case,
and a second window/segment-size parameter set. Run it with `RUN_RSSI_KNOWN_ISSUE_TESTS=1` (and `RUN_RSSI_EXTENDED_TESTS=1` for extended cases).

Current EOFE behavior is path-specific in the regression suite: direct
`RssiCore` and the one-stream legacy wrapper path clear application EOFE on
receive, while the packetizer2 routed wrapper path preserves EOFE at the routed
application boundary.

Known remaining test gaps:

- Hardware resource reduction from smaller `WINDOW_ADDR_SIZE_G` values still
  needs synthesis or target-level validation. The cocotb tests prove
  elaboration and basic behavior, not BRAM inference.
- Repeated same-direction DATA loss without an intervening clean ACK/drain
  interval remains a future characterization item if that behavior becomes part
  of the hardware contract.
