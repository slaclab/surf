# RSSI compatibility decisions and open questions

These engineering notes assess implementations against the
[v1 review draft](../spec/rssi-v1.md). They are not part of the protocol
specification. An implementation observation is evidence about a specific
revision. Neither an archived review nor current code alone resolves a protocol
disagreement. Protocol-level decisions are listed separately in
[open questions](../spec/open-questions.md).

## Evidence baseline

- SURF: `e4f7b2b1438978c041fe5a8e78e56dd2273078ff`, the `origin/pre-release`
  tip used to create this worktree. Relevant files are
  [RssiHeaderReg](../v1/rtl/RssiHeaderReg.vhd),
  [RssiRxFsm](../v1/rtl/RssiRxFsm.vhd),
  [RssiTxFsm](../v1/rtl/RssiTxFsm.vhd),
  [RssiConnFsm](../v1/rtl/RssiConnFsm.vhd), and
  [RssiMonitor](../v1/rtl/RssiMonitor.vhd).
- Rogue source inspection: `11836b029963054c345b5827f31d962a56890742`, particularly
  [Header.cpp](https://github.com/slaclab/rogue/blob/11836b029963054c345b5827f31d962a56890742/src/rogue/protocols/rssi/Header.cpp),
  [Controller.cpp](https://github.com/slaclab/rogue/blob/11836b029963054c345b5827f31d962a56890742/src/rogue/protocols/rssi/Controller.cpp),
  [Controller.h](https://github.com/slaclab/rogue/blob/11836b029963054c345b5827f31d962a56890742/include/rogue/protocols/rssi/Controller.h), and
  [_Network.py](https://github.com/slaclab/rogue/blob/11836b029963054c345b5827f31d962a56890742/python/pyrogue/protocols/_Network.py).
  The inspected files were unmodified locally. This is not a test of a running
  Rogue process or a claim about the latest release.
- [Recovered source index](../references/README.md) and its integrity manifest.
  Archived prose and review findings are historical evidence, not overrides
  of the reconciled contract.

## Reconciled historical contradictions

| Subject | Archived wording | Draft disposition and evidence |
| --- | --- | --- |
| DATA+BUSY | General-header prose forbids it, while flow-control prose recommends it | Legal. SURF header generation, Rogue transmission, and the maintained RSSI README agree; BUSY describes receive pressure independently of outgoing payload. |
| ACK-only keepalive | Server times out without DATA/NULL | Accepted ACKs, including BUSY ACKs, refresh the SURF server's receive liveness. Both client implementations postpone NULLs while transmitting ACKs. Existing monitor/core keepalive regressions support this contract. |
| Payload limit | Archived prose contains conflicting inclusion/exclusion wording | RSSI wire contract counts DATA payload excluding the 8-byte header; SURF sizing guidance and buffer organization support this. Software allocation details still need reconciliation under C-03. |
| EACK and out-of-order storage | RUDP background supports behavior not present in SURF | No EACK. Private software reordering is allowed without requiring hardware reorder storage or selective acknowledgment. |
| Server BUSY | Old deviations list says only clients advertise BUSY | Both directions may advertise it. Current SURF core explicitly derives server BUSY from the application FIFO pause. |

These are compatibility reconciliations, not authorization for RTL or Rogue
changes in this documentation branch.

## C-01: Baseline receive validation

The baseline RX does not contain the later hardening on
[PR #1456](https://github.com/slaclab/surf/pull/1456). In particular, its
non-SYN DATA admission does not require ACK and its SYN parameter handling
predates the staged/framing-hardened receiver. Do not transfer successful
results from `rssi-rx-fsm-fixes` to this branch's baseline.

[Issue #1578](https://github.com/slaclab/surf/issues/1578) records missing DATA
EOF consuming the following frame; [#1579](https://github.com/slaclab/surf/issues/1579)
records error-marked standalone ACK acceptance. The malformed-input and
duplicate requirements are desired correctness properties, not claims that
all existing receivers meet them. Close with permanent negative tests against
both the baseline and corrected RTL, including preserved unread data and
recovery of the next valid frame.

## C-02: Checksum-disabled mode

The archived CHK bit and SURF checksum-disabled tests describe CHK=0. The
inspected Rogue `Header::verify()` always compares the header checksum and
its `update()` always calculates it; connection setup transmits CHK=1.
The common deployment profile therefore selects CHK=1. Define SYN bootstrap
validation and the allowed CHK=0 wire value before qualifying a disabled mode
against software. Do not infer interoperability from a firmware-only test.

## C-03: Segment size and negotiation

SURF `RssiConnFsm` selects the smaller advertised/local maximum segment and
window values, clamps them to physical storage, and converts byte capacity to
64-bit words by discarding the low three size bits. Its parameter validator
rejects zero windows, sizes below 8, and zero timeout fields. It does not
establish exact-byte capacity for arbitrary unaligned advertised sizes.

Rogue `_Network.py` supplies `udp.maxPayload()-8` to the RSSI constructor,
but `Controller::reqFrame()` adds 8 to the application request and then caps
that total against `curMaxSegment_`/`locMaxSegment_` before reserving the
header. This can reduce usable payload by another 8 bytes. This is a source
observation about allocation, not proof of receiver overflow or packet loss.

Rogue `stateClosedWait()` adopts the received values directly; its validation
is not the same as SURF's validator. Archived text also permits asymmetric
peer capacities, whereas SURF returns a reduced common parameter set.
Resolve using both-role tests at size minus/at/plus the negotiated boundary,
asymmetric capacities, and actual packetizer output sizes. Keep the payload
definition explicit instead of masking an allocation discrepancy in the spec.

## C-04: Connection identifier

The diagram, SURF header generator, and Python wire oracle encode a big-endian
32-bit ID at bytes 18-21. The inspected Rogue `Header::update()` assigns only
`data[18] = connectionId`, after clearing the header, and `verify()` reads only
`data[18]`. For `0x12345678`, its source writes `78 00 00 00`, rather than
`12 34 56 78`.

The specification retains the documented 32-bit encoding. Neither the static software
default nor a SYN-only field provides per-DATA session isolation. Qualify the
field with cross-codec vectors and establish whether any deployment relies on
the legacy software encoding before changing it. No Rogue change is made here.

## C-05: Checksum carry boundary

The archived checksum definition and SURF test oracle use end-around carry
until no carry remains. Rogue `Header::compSum()` folds the total once and
then complements/truncates it. At a pre-checksum total of `0x1FFFF`, this
source expression produces `0xFFFF`; repeated folding produces `0xFFFE`.
The draft includes an explicit SYN vector with this sum.

The difference was reproduced arithmetically from the source expression while
checking the document vectors. It was not exercised through a live Rogue
codec, RTL receiver, or hardware. Add the vector to both codec regressions and
determine affected releases before treating this as a closed compatibility fix.

## C-06: Retry count and timeout details

Archived prose says retry count 1-255; its table also says zero means infinity.
Likewise cumulative ACK count zero is described as immediate in prose but
excluded by the table. Neither zero case is a qualified common behavior.

SURF counts resend-request events and resets its count on valid ACK traffic.
Rogue tests each retained header's `count()` against the selected maximum;
that count is incremented by `Header::update()` on the original transmission
as well as retransmission. Thus a setting must not be assumed to mean the
same exact number of retries on both sides. Add traces for counts 1, 2, and
a normal operating value, with and without intervening ACKs.

SURF uses a global resend request; Rogue uses per-header timers. New sends,
ACK processing, and BUSY affect them differently. The draft requires bounded
recovery/failure rather than identical internal timer scheduling. A future
revision should settle exact retry-budget meaning with measured traces.

SURF scales timeout fields by `TIMEOUT_UNIT_G * CLK_FREQUENCY_G`; NULL's
one-third timer uses integer division of samples per unit. Rogue converts a
fixed exponent 3 to microseconds and divides integer timeout fields for
scheduled checks. Very small values can round to zero. Choose realizable
clock/timer values with margin; a cocotb cycle is not a Rogue wall-clock tick.

## C-07: BUSY release and timeout interaction

The inspected SURF monitor holds retry timing reset while its retained remote
BUSY flag is set. Rogue suppresses resend processing while `remBusy_` is set.
Their timer-resume details are not identical. Both rely on subsequent headers
to update remote BUSY. A lost BUSY-clear notification must not silently strand
traffic indefinitely; test repeated control traffic, idle peers, loss, and
bounded recovery or explicit failure.

The existing SURF BUSY test probes release with NULL and documents that
immediate falling-edge notification is absent. Tests must distinguish the
sticky LocalBusy history register from current wire BUSY. The earlier review
also found short-timeout integration failures. Longer-timeout success alone
does not resolve whether that operating point is supported.

[Issue #1580](https://github.com/slaclab/surf/issues/1580) supplies a more specific
case: sustained server BUSY with outstanding client DATA prevents client NULL
transmission, while BUSY suppresses retransmission. The server's outgoing BUSY
ACKs cannot refresh its incoming liveness timer. The reported reproduction is
on `a23d3ccf6` with a local test follow-up; this review did not rerun it. The
relevant TX/monitor behavior is also present in the specification baseline.
The issue does not establish the behavior of a real Rogue pairing.

Revision 0.4's LIVE-04 makes the interaction explicit. Q-06 proposes ACK-only
client keepalive when a new NULL is blocked, with bounded pressure expiry and
lost-release recovery still to decide. This proposal also depends on Q-08's
ACK-only SEQ admission policy; it is not an implemented fix.

## C-08: ACK validation and large windows

Current SURF TX distinguishes outstanding, recent stale, and unsent ACKs using
modulo distances and the configured window, including a latched cumulative
walk target. RX separately filters ACK range and can drop an entire DATA frame
whose reverse ACK is stale; retransmission must recover that DATA.

Rogue `transportRx()` at the inspected revision walks `lastAckRx_` to the
received value when ACK changes; it does not apply the same outstanding-range
classification there. Validated checksums alone do not make arbitrary ACK
numbers safe. Exercise duplicates, reordered ACKs, unsent ACKs, and wrap
against each endpoint independently as well as together.

For windows approaching half the 256-value sequence space, the forward
outstanding interval and recent-stale interval can overlap. The draft does
not qualify all 1-255 wire-representable windows as safe deployments. Start
interoperability acceptance at a pinned small window (for example 8), then
qualify larger windows and delayed traffic explicitly.

## C-09: Reset modifiers and handshake recovery

Archived prose makes SYN/BUSY/RST mutually exclusive. SURF's header generator
can place BUSY on RST; Rogue updates BUSY on all transmitted headers. The
normal draft transmit form uses plain RST without requiring receivers to
reject deployed RST+BUSY. Decide the complete receive grammar after testing
these combinations; they must not carry application payload.

SURF waits for the final handshake ACK. Revision 0.4 now defines ordinary
client establishment after submitting the final ACK and server establishment
after accepting it. Inspected Rogue server source enters Open after transmitting
SYN+ACK. Its ACK-number initialization also requires separate verification:
the constructor initializes `ackSeqRx_` to zero, the SYN receive path updates
`lastSeqRx_` but not `ackSeqRx_`, and only the client final-ACK path assigns
`ackSeqRx_ = lastSeqRx_`. Test a server with a nonzero client initial sequence.
Test lost SYN, SYN+ACK, final ACK, repeated SYN during
Open, and close while negotiating, in both roles. A working software client
against a hardware server does not qualify Rogue's server role.

## C-10: Liveness and NULL scheduling by role

The maintained compatibility contract and tests establish ACK-based SURF
server liveness and ACK-sensitive client transmit-idle behavior. The inspected
Rogue `stateOpen()` generates idle NULLs without a server/client branch and
does not show the same explicit server receive-liveness timeout as SURF.
Qualify server-role silence handling rather than claiming symmetric behavior.

SURF TX prevents a NULL from being inserted while its transmit buffer is not
empty. Rogue's open-state NULL decision is based on transmit idle time. Test
idle-with-outstanding-DATA, loss, and late ACKs so a NULL cannot cause skipped
DATA delivery. Keepalive and loss recovery must both hold.

Rogue's `stateOpen()` NULL path has no corresponding outstanding-count gate
before `transportTx(head, doNull, false)`, although `applicationRx()` gates DATA
on `txListCount_ < curMaxBuffers_`. Check full-window NULL generation against
LIVE-04. This is a source-derived test requirement, not an observed overflow.

Rogue's open-state ACK scheduling also lacks a special immediate-NULL branch;
SURF's monitor requests one on valid NULL. Revision 0.4 ACK-03 makes the intended
response opportunity and cumulative-timeout ceiling explicit. Neither source
inspection nor the existing NULL tests qualifies all application-stall cases.

## C-11: Reconnection and old datagrams

The old specification asks for a unique connection identifier, but the field
is only in SYN and default implementations use fixed values. Neither that
field nor 8-bit sequence numbers guarantee identification of arbitrarily
delayed old DATA after reconnect/wrap. Separate local FIFO cleanup from
network session isolation. Specify a network lifetime/drain assumption or a
future extension if stronger isolation is required; do not invent a v1 field.

## C-12: Receive sequence and independent control admission

Baseline `RssiRxFsm` lines 395-419 apply a current-or-next SEQ screen to all
ordinary segments. The RX at `a23d3ccf6` retains it. Rogue `transportRx()` processes
ACK and BUSY before DATA/NULL sequence classification and has no equivalent
pure-ACK SEQ gate. After missed DATA, the sender's next-send SEQ in a pure ACK
may be ahead of the peer's receive frontier by more than one.

RX-03 now distinguishes these decisions from ACK-number interval validation.
Q-08 proposes independent admission of pure ACK/control and states the remaining
NULL/RST sequence questions. Exercise pure ACK after several lost forward DATA
segments, valid DATA with a stale reverse ACK, out-of-order NULL, and RST after
lost DATA. A correct header checksum alone does not establish full admission.

## C-13: Lost ACK and duplicate response

Revision 0.4 adds ACK-04: a recognized, fully validated duplicate already covered
by the advertised ACK frontier requests another ACK within the cumulative ACK
timeout. This is an explicit repair obligation, not a claim of current endpoint
conformance. `RssiMonitor` has no duplicate-DATA-specific request; Rogue uses
pending ACK progress, BUSY, or idle NULL scheduling rather than that trigger.

The existing `lost_server_ack_control_does_not_duplicate_delivery_test` checks
one delivered frame, dropped control traffic, and connection state during a
fixed observation interval. Add an assertion that the original sender's retained
slot is released without requiring new application DATA. Cover already-covered
duplicates separately from duplicates still waiting behind application pressure,
and verify that repeated duplicates cannot postpone the first response deadline.

## Standards lineage and source-to-rule comparison

These are references for review, not incorporation of another protocol's rules
into RSSI. The original RSSI HTML and Word attachment disagree on some details;
reconciliations and proposed new obligations remain explicitly identified.

| Source section | RSSI area | Relationship |
| --- | --- | --- |
| [RFC 908](../references/rfc/rfc908.txt), sections 3.4.1-3.4.4 and OPEN processing, page 28 | SEQ-01/02, ACK-01/04, RTX-01 | Sequence/cumulative-ACK lineage; OPEN processing repeats the current ACK for unacceptable SEQ. RDP has different sequence width, EACK, and checksum behavior. |
| [RFC 908](../references/rfc/rfc908.txt), section 3.2.5 | CLOSE-01/02, Q-03 | CLOSE-WAIT is historical protection during teardown; RSSI must define its own lifetime/isolation policy rather than silently inheriting that state. |
| [RFC 1151](../references/rfc/rfc1151.txt), header changes and minor errors | CHK-01, ACK-01/02 | Introduces the 16-bit Internet checksum for RDP and corrects oldest-unacknowledged versus last-ACK arithmetic. Discusses receive storage when ACK precedes application consumption. |
| [RUDP draft](../references/rfc/draft-ietf-sigtran-reliable-udp-00.txt), section 1.3 | WIRE-01 through WIRE-06, NEG-02/04 | RUDP uses 6/28-byte headers, different CHK semantics, header-inclusive maximum size, and fixed millisecond units. RSSI uses 8/24-byte headers and its own size/unit conventions. |
| RUDP section 1.4; archived RSSI connection section | CONN-01/02, Q-02/05 | Client proposal, server selection, and client acceptance/rejection; RSSI recovery decisions remain explicit. |
| [RSSI page](../references/confluence/reliable-slac-streaming-protocol-rssi.html), NULL and flow-control sections; [SYN diagram](../references/confluence/attachments/rssi-syn-segment.png) | WIRE-05, ACK-03, BUSY-01/02, LIVE-01 | RSSI field placement, one-third client NULL interval, immediate NULL response, and BUSY refresh guidance; ACK-based liveness is the maintained reconciliation described above. |

The original 32-bit RDP checksum is not RSSI's checksum. The RUDP draft's CHK
bit selects checksum coverage; RSSI's SYN CHK bit enables header checksumming.
Those distinctions should remain visible when importing examples or tests.

## Review exit criteria

Review the requirements with both implementation owners, decide the remaining
wire-policy questions, add independent codec vectors to the production test
suites, and obtain real Rogue/RTL plus FPGA evidence for the selected common
profile. Preserve versioned deviations where changing behavior would break a
supported peer. Until then this is a substantive review draft, not a release
conformance certificate.

## Transport binding observations

The SURF AXI/SSI adapter places the first wire byte in bits 7:0 of a 64-bit
word; header logic may byte-swap internally. Final TKEEP preserves the payload
byte count. SOF/EOF/EOFE indicate local framing and error conditions and are
not RSSI wire fields. Ready/valid outputs must remain stable while stalled.
The internal RssiRxFsm application boundary uses FIFO pause; downstream
capacity must accommodate that interface's latency. RAM-read latency and
queued delivery cadence are implementation properties.

Use the [module README](../README.md) for buffer sizing and deployment-specific
power-of-two limits. These do not impose byte-alignment or power-of-two
restrictions on the protocol's maximum-payload field.
