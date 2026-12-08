---
title: "Reliable SLAC Streaming Interface"
subtitle: "RSSI v1 — Protocol specification"
lang: en
pdf-appendices:
  - open-questions.md
---

# Reliable SLAC Streaming Interface: RSSI v1

Status: **review draft, revision 0.3, 2026-12-08**.

This document specifies RSSI's wire format and endpoint behavior for reliable,
ordered delivery over a datagram transport. Requirements apply to any endpoint
implementing the protocol. Unresolved protocol choices are identified in
[open questions](open-questions.md); they remain explicit review items.

## Contents

- [1. Scope and terminology](#1-scope-and-terminology)
- [2. Protocol model and transport](#2-protocol-model-and-transport)
- [3. Wire encoding](#3-wire-encoding)
- [4. Header checksum](#4-header-checksum)
- [5. Parameters and connection establishment](#5-parameters-and-connection-establishment)
- [6. Sequence space, delivery, and acknowledgments](#6-sequence-space-delivery-and-acknowledgments)
- [7. Retransmission and flow control](#7-retransmission-and-flow-control)
- [8. Keepalive and receive liveness](#8-keepalive-and-receive-liveness)
- [9. Close, reset, and reconnect](#9-close-reset-and-reconnect)
- [10. Invalid input and boundary handling](#10-invalid-input-and-boundary-handling)
- [11. Transport and application boundaries](#11-transport-and-application-boundaries)
- [12. Conformance evidence](#12-conformance-evidence)
- [13. State and timer reference](#13-state-and-timer-reference-informative)
- [14. Worked examples](#14-worked-examples-informative)
- [15. Glossary](#15-glossary-informative)

## 1. Scope and terminology

<a id="RSSI-SCOPE-01"></a>

### Connection roles and directions

<span class="rule-id">RSSI-SCOPE-01</span>

An RSSI connection links two endpoints over a transport that
preserves segment boundaries. Each direction has independent sequence and
acknowledgment state. The client initiates establishment; the server listens.
Once established, either endpoint may transmit application data.

<a id="RSSI-SCOPE-02"></a>

### Reliable operating profile

<span class="rule-id">RSSI-SCOPE-02</span>

This draft covers operation with retransmission and header
checksums enabled. Loss-tolerant operation without retransmission, EACK,
transfer-state extensions, and connection authentication are outside its
scope. Checksum-disabled operation remains an open protocol question.

### 1.1 Reading this specification

The numbered chapters explain the protocol in operational order. Named rules,
identified by stable `RSSI-…` identifiers, define required behavior. The field
and segment tables in section 3 are normative. Within a rule, “may” permits a
choice and “recommended” identifies guidance whose exception needs a documented
reason. Introductions, figures, summary tables, and worked examples are
informative; they explain the rules without adding requirements. Section 12
defines the reporting expectations for conformance evidence.

The [style decisions](../../../docs/protocol-specs/STYLE.md) describe the
editorial conventions. The [open-question register](open-questions.md) records
behavior that is not yet fully specified; this draft is not a claim that those
questions have been resolved.

### 1.2 Reception and responsibility

A segment is **received** when it arrives from the transport. It is **accepted**
only after all applicable framing, checksum, flag, state, sequence, and length
checks succeed. Receiving a valid header alone does not mean accepting its DATA
segment. An accepted duplicate need not advance either sequence frontier.

A segment is **acknowledged** when the peer's valid cumulative ACK covers its
sequence value. It is **delivered** when its application payload crosses the
RSSI application boundary. Acceptance, acknowledgment, and delivery need not
occur at the same instant. These distinctions matter when a receiver buffers
data, advertises BUSY, or fails before its application consumes data.

The contract is ordered, duplicate-free delivery within one live connection,
or explicit connection failure. It is not persistence or exactly-once
application execution across reconnects. An RSSI ACK does not mean an
application transaction has completed or its data has been stored persistently.

## 2. Protocol model and transport

An endpoint maintains a transmit sequence and a receive sequence independently.
An outgoing DATA segment carries application payload in one direction and an
ACK for the other direction. BUSY also describes the other direction: it reports
pressure at the sender's receiver. Client and server name establishment roles,
not the direction in which application data may flow.

![Figure 1. RSSI preserves application segments across a datagram transport; optional application framing sits above RSSI.](assets/layering.svg)

Figure 1 is informative. The transport and application boundary contracts are
specified by [RSSI-WIRE-01](#RSSI-WIRE-01) and
[RSSI-ADAPT-01](#RSSI-ADAPT-01)/[02](#RSSI-ADAPT-02).

<a id="RSSI-WIRE-01"></a>

### Datagram boundary

<span class="rule-id">RSSI-WIRE-01</span>

One transport datagram must carry exactly one RSSI segment.
The transport must preserve its byte count and order. A transport adapter must
not concatenate segments or expose a truncated datagram as a valid segment.
RSSI retransmission may repair datagram loss, duplication, or reordering.

<a id="RSSI-WIRE-02"></a>

### Wire byte order

<span class="rule-id">RSSI-WIRE-02</span>

Byte offsets below start at the first RSSI byte, excluding
UDP/IP/Ethernet headers. Multi-byte integers use network byte order, most
significant byte first. Sequence and ACK values are unsigned 8-bit integers.

<a id="RSSI-WIRE-03"></a>

### Header lengths and DATA recognition

<span class="rule-id">RSSI-WIRE-03</span>

A non-SYN header is exactly 8 bytes. A SYN header is exactly
24 bytes and has no payload. The header-length field counts header bytes,
including the checksum. DATA is identified by payload following a non-SYN
header; there is no DATA flag. An 8-byte ACK with no payload is not a
zero-length application DATA segment.

## 3. Wire encoding

Every segment begins with flags, header length, sequence, and acknowledgment.
SYN extends this common prefix with connection parameters. Other segment forms
use the shorter header; DATA is distinguished by its payload, not by a separate
flag. All tables in this chapter are normative encodings governed by the named
wire rules.

### 3.1 Common prefix and non-SYN header

| Byte offset | Size | Meaning |
| --- | --- | --- |
| 0 | 1 | Flags |
| 1 | 1 | Header length: `0x08` or `0x18` |
| 2 | 1 | SEQ: segment sequence number |
| 3 | 1 | ACK: last cumulatively acknowledged sequence; meaningful when ACK flag is set |
| 4-5 | 2 | Reserved, zero for non-SYN |
| 6-7 | 2 | Non-SYN header checksum |
| 8 onward | Variable | DATA payload only |

| Flag | Bit | Mask | Meaning |
| --- | --- | --- | --- |
| SYN | 7 | `0x80` | Synchronization/parameter exchange |
| ACK | 6 | `0x40` | ACK number is valid |
| EACK | 5 | `0x20` | Unsupported/reserved extended acknowledgment |
| RST | 4 | `0x10` | Reset/close |
| NUL | 3 | `0x08` | Sequenced keepalive with no application payload |
| Reserved | 2-1 | `0x06` | Zero |
| BUSY | 0 | `0x01` | Sender's receive side is under pressure |

<a id="RSSI-WIRE-04"></a>

#### Unsupported and reserved flags

<span class="rule-id">RSSI-WIRE-04</span>

Senders must clear EACK and reserved flag bits. Receivers
must not interpret EACK as supported selective acknowledgment or deliver its
contents as DATA. Handling of otherwise reserved fields is described in
[RSSI-RX-01](#RSSI-RX-01) and [Q-07](open-questions.md#q-07-reserved-fields).

### 3.2 SYN extension

Bytes 0-3 retain their common meanings. Bytes 4-23 replace the non-SYN
reserved/checksum fields:

| Byte offset | Size | Field |
| --- | --- | --- |
| 4 bits 7-4 | 4 bits | Protocol version, `1` |
| 4 bit 3 | 1 bit | Fixed `1` in this profile |
| 4 bit 2 | 1 bit | CHK: header checksum setting |
| 4 bits 1-0 | 2 bits | Reserved, zero |
| 5 | 1 | Maximum outstanding segments |
| 6-7 | 2 | Maximum DATA payload size in bytes |
| 8-9 | 2 | Retransmission timeout |
| 10-11 | 2 | Cumulative ACK timeout |
| 12-13 | 2 | NULL timeout |
| 14 | 1 | Maximum retransmission count |
| 15 | 1 | Maximum cumulative ACK count |
| 16 | 1 | Maximum out-of-sequence ACK count; reserved, send zero |
| 17 | 1 | Timeout unit exponent `u` |
| 18-21 | 4 | Connection identifier |
| 22-23 | 2 | SYN header checksum |

<a id="RSSI-WIRE-05"></a>

#### SYN field encoding

<span class="rule-id">RSSI-WIRE-05</span>

Senders must encode these fields at the stated offsets and
set byte 4 bit 3 to one. EACK-related fields do not enable EACK. The full
32-bit connection identifier occupies bytes 18-21 in network byte order.
The identifier is carried only in SYN and is not a per-DATA connection tag.

### 3.3 Segment forms

<a id="RSSI-WIRE-06"></a>

#### Legal segment forms

<span class="rule-id">RSSI-WIRE-06</span>

Normal transmit forms are:

| Segment | Flags | Payload | Consumes sequence space |
| --- | --- | --- | --- |
| Initial SYN | `0x80` | None; 24-byte header | Establishes initial sequence |
| SYN response | `0xC0` | None; 24-byte header | Establishes responder's initial sequence |
| ACK | `0x40`, or `0x41` while BUSY | None | No |
| DATA | `0x40`, or `0x41` while BUSY | At least one byte | Yes |
| NULL | `0x48`, or `0x49` while BUSY | None | Yes |
| RST | `0x10` | None | Uses next sequence before closing |

DATA must have ACK set and SYN/EACK/RST/NUL clear. **DATA+BUSY is legal**:
outgoing payload and incoming receive pressure describe opposite directions.
NULL must have ACK set and must not carry application payload. SYN must not
combine with EACK/RST/NUL/BUSY or carry application payload. RST must not
carry application payload. Other RST modifiers remain an open receive-grammar
question; see [Q-05](open-questions.md#q-05-reset-modifiers-and-handshake-recovery).

## 4. Header checksum

The checksum protects the protocol header, including the parameters in a SYN.
Payload integrity is a separate transport or application concern. Validation
precedes any use of the header to change connection state: a plausible ACK
number in a damaged header cannot release a transmit buffer.

<a id="RSSI-CHK-01"></a>

### Header checksum calculation

<span class="rule-id">RSSI-CHK-01</span>

With header checksums enabled, the checksum must be the
16-bit one's complement of the one's-complement sum of the header's 16-bit
network-order words, with the checksum field zero during calculation. Add
end-around carries until the sum fits in 16 bits, then complement. Include
all 8 or 24 header bytes and exclude DATA payload bytes. The receive sum,
including the checksum, must fold to `0xFFFF`.

```text
sum = sum of the header's big-endian 16-bit words, checksum field zero
while sum > 0xFFFF:
    sum = (sum & 0xFFFF) + (sum >> 16)
checksum = (~sum) & 0xFFFF
```

<a id="RSSI-CHK-02"></a>

### Checksum rejection

<span class="rule-id">RSSI-CHK-02</span>

Invalid checksums must not acknowledge transmission, publish
negotiated parameters, refresh receive liveness, or deliver payload. A checked
header cannot authorize a truncated or error-marked DATA payload.

CHK=0 is present in the wire format but is outside this draft's defined
operating mode. Its checksum-field value and bootstrap validation rules remain
[Q-01](open-questions.md#q-01-checksum-disabled-operation).

RSSI provides no payload checksum. Payload integrity depends on the underlying
transport and optional upper-layer integrity checks. An RSSI header checksum
does not make undetected payload corruption recoverable.

The exact byte examples in [section 14.1](#141-header-codec-vectors-informative)
illustrate ordinary headers and a checksum requiring two carry folds.

## 5. Parameters and connection establishment

Establishment supplies both the initial sequence context and the operating
limits for the connection. Capacity fields describe what an endpoint can
retain; timeout fields describe time intervals in a separately selected unit.
A field's ability to encode a value does not establish that both endpoints can
support it.

### 5.1 Parameter meanings and constraints

<a id="RSSI-NEG-01"></a>

#### Common operating settings

<span class="rule-id">RSSI-NEG-01</span>

Version, CHK setting, and timeout unit must agree before data
transfer. This draft specifies version 1 and CHK=1. The timeout unit is
selected during connection establishment; milliseconds are not a required
protocol unit.

<a id="RSSI-NEG-02"></a>

#### Timeout representation

<span class="rule-id">RSSI-NEG-02</span>

A timeout field `t` denotes `t * 10^(-u)` seconds. Nonzero
retransmission, cumulative ACK, and NULL timeouts are required. The wire fields
are 16 bits. Exponent 3 means milliseconds, 6 means microseconds. The exponent
occupies one byte; values 0-15 are defined. Endpoints must agree on a value
whose timing requirements they can satisfy.

<a id="RSSI-NEG-03"></a>

#### Outstanding capacity

<span class="rule-id">RSSI-NEG-03</span>

Outstanding count must be nonzero and representable in its
8-bit field; a 256-entry unacknowledged sequence cycle is not representable.
An endpoint must limit outstanding sequenced traffic by the peer-advertised
capacity and its own storage. A receiver must not advertise storage it cannot
retain. Limits needed to distinguish stale ACKs from future ACKs across wrap
remain [Q-03](open-questions.md#q-03-sequence-window-and-packet-lifetime).

<a id="RSSI-NEG-04"></a>

#### Payload capacity

<span class="rule-id">RSSI-NEG-04</span>

Maximum segment size denotes the maximum RSSI DATA **payload**,
excluding the 8-byte header. Each sender must respect the received limit,
its local buffering, and the transport payload budget. The field is a nonzero
16-bit byte count; the wire format imposes no power-of-two or machine-word
alignment restriction. Payload length may be shorter than this maximum.
Negotiation of asymmetric endpoint capacities remains
[Q-02](open-questions.md#q-02-asymmetric-capacity-negotiation).

For IPv4 without options, `RSSI payload + 8 + 8 + 20 <= IP MTU`.
The corresponding RSSI payload budgets are 1464 bytes for MTU 1500 and
8964 bytes for MTU 9000. An endpoint may advertise a smaller limit.
Upper-layer headers and trailers occupy part of this RSSI payload allowance.
Jumbo frames require a compatible complete network path; RSSI does not
negotiate MTU.

<a id="RSSI-NEG-05"></a>

#### Count settings and parameter lifetime

<span class="rule-id">RSSI-NEG-05</span>

This draft uses nonzero retry and cumulative ACK counts.
Each negotiated setting must remain fixed until a new connection is
established. It is recommended that the cumulative ACK timeout be shorter than the
retransmission timeout, with enough NULL timeout margin for scheduling,
transport, and flow control. Exact retry accounting and the interpretation
of zero counts remain [Q-04](open-questions.md#q-04-retry-and-ack-counts).

### 5.2 Handshake

<a id="RSSI-CONN-01"></a>

#### Three-message establishment

<span class="rule-id">RSSI-CONN-01</span>

Establishment uses SYN, SYN+ACK, ACK:

| Step | Sender → receiver | Segment | Sequence | ACK |
| --- | --- | --- | --- | --- |
| 1 | Client → server | SYN, proposed parameters | `c` | Not valid |
| 2 | Server → client | SYN+ACK, selected parameters | `s` | `c` |
| 3 | Client → server | ACK | `(c+1) mod 256` | `s` |
| First client DATA | Client → server | DATA | `(c+1) mod 256` | `s`, unless later server traffic has advanced it |

This table is normative. The final ACK does not consume the first DATA sequence
value; sequence consumption is defined by [RSSI-SEQ-01](#RSSI-SEQ-01).

The client proposes settings. The server returns accepted or alternative
settings. The client must validate the response and either acknowledge it or
reject/close; mismatch must not silently become an established incompatible
connection. A SYN+ACK must acknowledge the initiating SYN. Initial sequence
values are endpoint choices; peers must not require fixed startup constants.

<a id="RSSI-CONN-02"></a>

#### Bounded establishment attempts

<span class="rule-id">RSSI-CONN-02</span>

Handshake retries must be bounded per attempt and preserve
the sequence identity of the segment being retried. Retry exhaustion or
unacceptable parameters must leave the attempt closed, with no application
delivery. A persistent application open request may initiate another attempt.
Before parameter agreement, an endpoint uses its local handshake timeout
policy. The three-message exchange must complete before both peers can rely
on established state. The exact completion point, response to repeated SYNs,
and recovery after a lost final ACK remain
[Q-05](open-questions.md#q-05-reset-modifiers-and-handshake-recovery).

![Figure 2. A successful connection exchange, followed by the first client DATA.](assets/handshake.svg)

Figure 2 is informative and assumes no intervening server DATA. It does not
resolve the completion-point and recovery questions in Q-05.

## 6. Sequence space, delivery, and acknowledgments

Sequence numbers identify reliable units in each direction. Cumulative
acknowledgment advances through a contiguous accepted prefix, allowing the
sender to release retained units. Neither a duplicate nor an ACK-only segment
creates a second application delivery. Wraparound is ordinary operation, so
comparisons depend on the transmitted interval rather than numerical ordering.

### 6.1 Sequence identity and delivery

<a id="RSSI-SEQ-01"></a>

#### Sequence allocation and reuse

<span class="rule-id">RSSI-SEQ-01</span>

All sequence arithmetic must wrap modulo 256. SYN establishes
the initial value; each newly sent DATA or NULL uses the next value. A pure
ACK uses the next-send sequence value without consuming it. A retransmission
must retain the original sequence and payload, while its reverse ACK, BUSY,
and header checksum may be updated.

<a id="RSSI-SEQ-02"></a>

#### Ordered delivery and duplicate handling

<span class="rule-id">RSSI-SEQ-02</span>

A receiver must deliver DATA in sequence order, at most once
per accepted segment within the connection. A duplicate must not overwrite
unread application data or cause a second delivery. NULL occupies sequence
space but must not be delivered as application DATA. A duplicate's validated
reverse ACK can still advance the opposite transmit direction; invalid or
truncated duplicates must not qualify that ACK.

A receiver may discard out-of-order DATA and recover by retransmission, or
buffer it until the gap is filled. Both policies require ordered delivery;
the cumulative ACK must not cross an unaccepted gap. Reordering storage does
not imply EACK support.

### 6.2 Cumulative acknowledgment

<a id="RSSI-ACK-01"></a>

#### Cumulative acknowledgment responsibility

<span class="rule-id">RSSI-ACK-01</span>

ACK `a` acknowledges all previously unacknowledged sequenced
segments through `a`, inclusive. It denotes the last contiguous sequence for
which the receiver accepts responsibility; it is not the next expected value.
An endpoint may defer ACK progress while its application consumes buffered
data or while BUSY is asserted. It must retain acknowledged undelivered data
until delivery or an explicit connection failure.

<a id="RSSI-ACK-02"></a>

#### ACK interval validation

<span class="rule-id">RSSI-ACK-02</span>

An ACK must not free unsent sequence values, move an ACK
frontier backward, or free unrelated slots on wrap. Let `L` be the last ACK
and `N` the number of outstanding contiguous sequence values. A new ACK is in
the transmitted interval when `1 <= (a-L) mod 256 <= N`. Equality to `L` is
a duplicate. Distinguishing older ACKs from impossible future ACKs also needs
window/history context; signed 8-bit comparison alone is insufficient.
Classify an invalid ACK before mutating transmit state. Whether to drop it or
close the link remains part of
[Q-03](open-questions.md#q-03-sequence-window-and-packet-lifetime).

<a id="RSSI-ACK-03"></a>

#### Acknowledgment scheduling

<span class="rule-id">RSSI-ACK-03</span>

Piggybacking pending ACK progress on outgoing DATA or NULL is recommended. Otherwise an endpoint must produce standalone acknowledgment with
bounded delay, using the negotiated cumulative count or timeout. NULL requests
prompt acknowledgment without waiting to accumulate ordinary DATA. ACK-only
traffic must not create an endless ACK-for-ACK exchange.

## 7. Retransmission and flow control

Missing ACK progress can indicate loss or a receiver that cannot yet consume
more data. Retransmission repairs loss; BUSY communicates receive pressure.
Treating both situations as ordinary packet loss can exhaust retries against
a healthy but temporarily stalled receiver.

### 7.1 Retention and retry

<a id="RSSI-RTX-01"></a>

#### Retention and retransmission

<span class="rule-id">RSSI-RTX-01</span>

A sender must retain unacknowledged DATA/NULL for retry and
must not exceed the selected outstanding limit. Missing acknowledgments must
eventually cause retransmission or connection failure, subject to valid BUSY
flow control. Retransmission must preserve original payload bytes, segment
boundaries, and sequence identity, and allow the receiver to recover a gap.

<a id="RSSI-RTX-02"></a>

#### Retry exhaustion

<span class="rule-id">RSSI-RTX-02</span>

Retry exhaustion must produce an observable connection failure
and stop delivery under the failed connection. Sending a reset indication when the transport remains usable is recommended. RST need not itself be buffered and
retransmitted; delivery of RST cannot be guaranteed over a lossy transport.
Per-segment versus whole-window retry accounting remains
[Q-04](open-questions.md#q-04-retry-and-ack-counts).

### 7.2 Receive pressure and BUSY

A full receiver can still transmit its own application data. Consequently,
DATA+BUSY is a normal combination: its payload travels toward the peer while
BUSY asks that peer to account for receive pressure in the reverse direction.

<a id="RSSI-BUSY-01"></a>

#### Direction and meaning of BUSY

<span class="rule-id">RSSI-BUSY-01</span>

BUSY reports the transmitting endpoint's **receive-side**
pressure. It must be permitted on DATA and ACK and does not invalidate their
payload or ACK number. It does not consume additional sequence space. Both
directions may advertise BUSY.

<a id="RSSI-BUSY-02"></a>

#### Persistent receive pressure

<span class="rule-id">RSSI-BUSY-02</span>

While receive pressure persists, an endpoint must continue
communicating BUSY on outgoing headers or periodic ACKs. A nominal refresh
interval no larger than half the retransmission timeout is recommended, with
allowance for transport latency. Valid remote BUSY must suppress retry
exhaustion attributable solely to that pressure. New transmission remains
bounded by the outstanding window; BUSY is not a revocation of already-sent
traffic or an instantaneous transport pause.

<a id="RSSI-BUSY-03"></a>

#### Release of receive pressure

<span class="rule-id">RSSI-BUSY-03</span>

Release must be communicated by a subsequent valid header
with BUSY clear, after which acknowledgment/retry and data progress resume.
Peers must not require an unsolicited immediate BUSY-clear frame. Release
is conveyed by the next valid header; the required scheduling bound and
recovery from a lost release update remain
[Q-06](open-questions.md#q-06-busy-release-and-timer-resumption).

BUSY can delay ACK advancement. A sender must not infer loss from missing ACK
progress while it is receiving valid flow-control updates. Loss of those
updates and the detailed timer restart policy are also part of Q-06.

## 8. Keepalive and receive liveness

During server-to-client streaming, the client may return only acknowledgments.
Those acknowledgments demonstrate that the client is still participating,
even when their sequence and ACK fields do not change. Keepalive therefore
tracks valid arrivals, not only changes in protocol state. Transmit-idle timing
and receive-liveness timing serve different purposes.

<a id="RSSI-LIVE-01"></a>

### Client transmit-idle keepalive

<span class="rule-id">RSSI-LIVE-01</span>

An idle client must provide keepalive traffic, nominally a
NULL after one third of the selected NULL timeout without a transmission.
Transmitted ACKs, DATA, and NULL refresh transmit-idle timing. Receiving DATA
alone is not the refresh; transmitting its ACK is. Scheduling and integer
rounding must leave sufficient margin before server timeout.

<a id="RSSI-LIVE-02"></a>

### Receive-liveness refresh

<span class="rule-id">RSSI-LIVE-02</span>

A server must refresh receive liveness on accepted DATA,
NULL, and ACK traffic, including ACKs carrying BUSY. Sequence
or ACK advancement is not required for a valid pure ACK to demonstrate
liveness. Sustained server-to-client DATA with ACK-only return traffic must
remain connected across multiple NULL timeout intervals.

<a id="RSSI-LIVE-03"></a>

### Arrival qualification and silence expiry

<span class="rule-id">RSSI-LIVE-03</span>

Each receive-liveness refresh must correspond to a newly
accepted segment. Invalid segments and cached header values without a new accepted arrival
must not count as new receive activity. A newly accepted segment may repeat
previously observed header values, as allowed by [RSSI-LIVE-02](#RSSI-LIVE-02). Silence for the selected
NULL timeout must cause the server to close even if its transmit window is
empty. This is distinct from retransmission exhaustion.

An ACK-only return path is sufficient to maintain a healthy connection;
separate client DATA or NULL traffic is not required while those ACKs arrive.

## 9. Close, reset, and reconnect

Reliability applies within a live connection. Failure ends that responsibility
and may leave an application unsure how much work its peer completed. A new
connection establishes new local state; it does not resume the failed
connection's buffered payload or provide application transaction recovery.

<a id="RSSI-CLOSE-01"></a>

### Connection termination

<span class="rule-id">RSSI-CLOSE-01</span>

A valid reset or local close must terminate the active
connection. Local reset must clear connection-owned pending payload,
sequence, and negotiated state before reuse. Accepted-but-undelivered DATA
may be lost at connection failure; applications must handle that failure.

<a id="RSSI-CLOSE-02"></a>

### Fresh connection state

<span class="rule-id">RSSI-CLOSE-02</span>

Reopening must establish fresh sequence/parameter state and
must not replay buffered DATA from the previous connection as new payload.
A mid-frame close must not silently join an old application-frame fragment
to new-connection data. An upper-layer packetizer must discard or explicitly
error-terminate an incomplete frame according to its own contract.

RSSI has only 8-bit sequence numbers and no per-DATA connection ID. This
specification does not promise rejection of every arbitrarily delayed old
datagram after sequence reuse. Required network draining, initial-sequence
selection, and stronger session isolation remain
[Q-03](open-questions.md#q-03-sequence-window-and-packet-lifetime).

## 10. Invalid input and boundary handling

Validation is a boundary around all state-changing effects of a segment, not
just its application payload. A malformed DATA segment may contain a plausible
reverse ACK; accepting that ACK early could lose an unrelated transmission.
Likewise, a new datagram boundary must remain recognizable after partial input.

<a id="RSSI-RX-01"></a>

### Invalid-segment side effects

<span class="rule-id">RSSI-RX-01</span>

Invalid length, checksum, unsupported segment combination,
truncated SYN, or DATA beyond the accepted payload limit must not publish
parameters, qualify an ACK, overwrite valid buffered DATA, or deliver payload.
An endpoint must recover at a later valid segment boundary or close explicitly.
Rejected traffic must not be counted as successful application delivery.

<a id="RSSI-RX-02"></a>

### Incomplete input and boundary recovery

<span class="rule-id">RSSI-RX-02</span>

A segment marked truncated, incomplete, or erroneous by its
transport must not be accepted. The beginning of a new segment must not be
consumed as the preceding segment's payload. After partial reception, the
next valid segment must remain recoverable. An errored control segment must
NOT qualify an ACK.

Senders zero reserved bits/bytes. Rejecting unsupported flags is recommended;
this draft leaves ignore-versus-reject behavior for otherwise reserved bits
open in [Q-07](open-questions.md#q-07-reserved-fields). They must not
reinterpret reserved fields as an unnegotiated extension.

## 11. Transport and application boundaries

RSSI deals in complete segments. Adapters can buffer and move their bytes, and
applications can define larger frames spanning multiple segments. Neither
operation changes the RSSI segment boundary or the meaning of its ACK.

<a id="RSSI-ADAPT-01"></a>

### Transport binding

<span class="rule-id">RSSI-ADAPT-01</span>

A transport binding must preserve RSSI wire byte order,
byte count, and segment boundaries when moving data between interfaces.
Padding must not become delivered payload. Local buffering or backpressure
must not alter segment contents or make incomplete data appear complete.
Interface-specific control signals and storage formats are outside this
protocol specification.

<a id="RSSI-ADAPT-02"></a>

### Upper-layer agreement

<span class="rule-id">RSSI-ADAPT-02</span>

Applications using segmentation or routing above RSSI must
agree on the upper-layer format and destination interpretation. RSSI itself
does not fragment or reconstruct an arbitrary application frame. Application
transaction completion requires the acknowledgment or response defined by
that application protocol; an RSSI ACK alone is insufficient. Upper-layer
recovery after reconnect must respect the connection boundary in section 9.

## 12. Conformance evidence

Conformance evidence ties observable behavior to the named rules. Testing two
endpoints together is valuable because it exercises the deployed interaction;
independent wire checks are also needed because two endpoints can share the
same mistaken assumption. The reporting requirements below are normative.

A conformance report must identify the endpoints and their versions,
selected protocol options, negotiated fields, transport/MTU, and tested
roles/directions. It must list requirement IDs exercised, failures, skips,
and untested behavior. Open draft questions must be accompanied by the
interpretations used for the test; an unresolved choice cannot be silently
reported as conformance to an agreed rule.

It is recommended that conformance testing combine independent encoding/decoding vectors,
invalid-segment tests, controlled loss and reordering, bidirectional payload
checks, flow-control recovery, liveness, and connection lifecycle tests.
Interoperability between independently developed endpoints is additional
evidence. Agreement between endpoints does not override the wire contract.

## 13. State and timer reference (informative)

These tables collect the consequences of the cited rules. They do not define
an internal architecture, add transitions, or resolve open questions. “Opening”
and “established” describe observable connection phases; an endpoint may use
more internal states. Established rows apply after parameter agreement and
completion of the exchange described in section 5.

### 13.1 State, event, and action

| Phase | Event or condition | Observable action or constraint | Authority |
| --- | --- | --- | --- |
| Closed/listening | Client initiates; server accepts a valid proposal | SYN then SYN+ACK exchange establishes sequence context and proposes/selects settings | [CONN-01](#RSSI-CONN-01) |
| Opening | Acceptable SYN+ACK at client | Validate selection and return ACK; completion details remain Q-05 | [CONN-01](#RSSI-CONN-01), [CONN-02](#RSSI-CONN-02) |
| Opening | Retry or exhaustion | Retry preserves identity; exhaustion ends this attempt without application delivery | [CONN-02](#RSSI-CONN-02) |
| Established | Next acceptable DATA | Deliver in order at most once; acknowledgment accepts retention responsibility | [SEQ-02](#RSSI-SEQ-02), [ACK-01](#RSSI-ACK-01) |
| Established | Duplicate or out-of-order DATA | No duplicate delivery or ACK across a gap; a validated duplicate reverse ACK can advance the other direction | [SEQ-02](#RSSI-SEQ-02) |
| Established | Valid ACK | Release only the acknowledged transmitted interval; an ACK-only arrival does not demand another ACK | [ACK-02](#RSSI-ACK-02), [ACK-03](#RSSI-ACK-03) |
| Established | Unacknowledged DATA/NULL and missing ACK progress | Retry or fail, accounting for valid BUSY | [RTX-01](#RSSI-RTX-01), [BUSY-02](#RSSI-BUSY-02) |
| Established | Remote BUSY, then a valid clear update | Account for receive pressure, then resume progress; exact lost-release policy remains Q-06 | [BUSY-02](#RSSI-BUSY-02), [BUSY-03](#RSSI-BUSY-03) |
| Established, server | Newly accepted DATA, NULL, or ACK | Refresh receive liveness even without sequence/ACK progress | [LIVE-02](#RSSI-LIVE-02), [LIVE-03](#RSSI-LIVE-03) |
| Established, server | Silence reaches NULL timeout | Close even when the transmit window is empty | [LIVE-03](#RSSI-LIVE-03) |
| Active connection | Valid reset, local close, or retry exhaustion | End this connection; discard connection-owned state before reuse | [CLOSE-01](#RSSI-CLOSE-01), [RTX-02](#RSSI-RTX-02) |
| Any receiving phase | Invalid or incomplete input | No acceptance side effects; recover a later valid boundary or close explicitly | [RX-01](#RSSI-RX-01), [RX-02](#RSSI-RX-02) |
| Reopening | New establishment | Fresh local sequence/parameter state; no replay of previous buffered payload | [CLOSE-02](#RSSI-CLOSE-02) |

### 13.2 Timer lifecycle

All negotiated intervals use [NEG-02](#RSSI-NEG-02)'s selected unit. Rows describe
logical timing responsibilities, not a requirement for separate physical timers.
A connection close ends timing associated with that connection. Details marked
open require an explicit interpretation in a conformance report.

| Timing responsibility | Start or active condition | Refresh, reset, or stop | Expiry action | Authority / open detail |
| --- | --- | --- | --- | --- |
| Establishment retry | An opening attempt awaits progress | Agreement or attempt termination ends opening policy; retries preserve identity | Retry within a bounded attempt, then close on exhaustion | [CONN-02](#RSSI-CONN-02); local policy before agreement; Q-05 recovery |
| Retransmission | DATA/NULL remains unacknowledged | ACK progress releases covered units; valid BUSY changes retry treatment | Retransmit or report connection failure | [RTX-01](#RSSI-RTX-01)/[02](#RSSI-RTX-02); Q-04 accounting and Q-06 resume details |
| Cumulative ACK | ACK progress is pending | Sending the acknowledgment services the pending obligation | Produce acknowledgment by the negotiated bound; NULL requests prompt ACK | [ACK-03](#RSSI-ACK-03); Q-04 count details |
| BUSY refresh | Local receive pressure persists | Continue indicating BUSY until release; no immediate clear frame is required | Communicate pressure by outgoing headers or periodic ACKs; nominal interval ≤ retransmission timeout / 2 recommended | [BUSY-02](#RSSI-BUSY-02)/[03](#RSSI-BUSY-03); Q-06 release scheduling |
| Client transmit idle | Established client is idle | Transmitted DATA, ACK, or NULL restarts idle timing; received DATA alone does not | Nominally send NULL at NULL timeout / 3 | [LIVE-01](#RSSI-LIVE-01); scheduling/rounding leaves margin |
| Server receive liveness | Established server awaits accepted peer traffic | Each newly accepted DATA, NULL, or ACK restarts the interval; invalid input does not | Close after a full NULL timeout of silence | [LIVE-02](#RSSI-LIVE-02)/[03](#RSSI-LIVE-03); initial establishment point subject to Q-05 |

The draft does not choose a per-segment versus oldest-outstanding retransmission
timer, or a restart policy after partial ACK advancement. Those details remain
within [Q-04](open-questions.md#q-04-retry-and-ack-counts) and
[Q-06](open-questions.md#q-06-busy-release-and-timer-resumption). A test cannot
claim a unique timer trace where the rule still permits multiple interpretations.

## 14. Worked examples (informative)

The examples illustrate the named rules under the stated assumptions. They
are not additional protocol requirements.

### 14.1 Header codec vectors (informative)

These are complete header bytes in wire order.
The DATA example requires a nonempty payload following the listed header.

| Form | Hex bytes |
| --- | --- |
| ACK, SEQ `0x11`, ACK `0x80` | `40 08 11 80 00 00 ae 77` |
| DATA+BUSY, same SEQ/ACK | `41 08 11 80 00 00 ad 77` |
| NULL, same SEQ/ACK | `48 08 11 80 00 00 a6 77` |
| RST, ACK field not valid | `10 08 11 80 00 00 de 77` |
| SYN | `80 18 10 00 1c 08 04 00 00 14 00 05 03 e8 0f 02 00 03 12 34 56 78 d4 2c` |

The SYN proposes version 1, CHK=1, window 8, maximum payload 1024, timeouts
20/5/1000 at `u=3` (milliseconds), retry count 15, cumulative ACK count 2,
reserved out-of-sequence count zero, and connection ID `0x12345678`.

A second-fold checksum vector is:

```text
80 18 10 00 1c 08 04 00 ff ff 00 05 00 01 0f 02 00 03 00 00 40 d5 ff fe
```

Its pre-checksum sum is `0x1FFFF`; the checksum is `0xFFFE`, not `0xFFFF`.
This is a codec boundary vector, not a recommended timeout configuration.
The vector exercises the requirement to fold a second carry.

### 14.2 Cumulative ACK across sequence wrap

Suppose the last acknowledged sequence is `0xFD` and four contiguous units
remain outstanding: `0xFE`, `0xFF`, `0x00`, and `0x01`. An ACK of `0x00` has
`(0x00 - 0xFD) mod 256 = 3`, so it covers the first three outstanding units.
Only `0x01` remains. Another ACK of `0x00` is a duplicate and releases nothing.
An ACK of `0x02` is beyond the sent interval and cannot release an unsent unit.
This is [ACK-02](#RSSI-ACK-02)'s interval check; it does not resolve arbitrary
stale traffic after a complete sequence cycle (Q-03).

### 14.3 Lost DATA and lost ACK

Assume the receiver has accepted through `0x20`. DATA `0x21` is lost and DATA
`0x22` arrives. The receiver may discard `0x22` or retain it pending the gap,
but its ACK cannot advance through the missing `0x21`. Retransmission restores
the missing unit; subsequent progress depends on the selected reordering policy.

![Figure 3. Loss recovery with a receiver that discards out-of-order DATA.](assets/retransmission.svg)

Figure 3 chooses the discard policy permitted by [SEQ-02](#RSSI-SEQ-02); it does
not prescribe a retry batch or exact timing. If an ACK is lost instead, the
sender may retransmit DATA already accepted by the receiver. The receiver does
not deliver that DATA again. Its validated reverse ACK can still be useful to
the opposite transmit direction. The sender retains payload until acknowledgment
or failure under [RTX-01](#RSSI-RTX-01).

### 14.4 Receive pressure while sending DATA

Endpoint A's application stops consuming received data. A advertises BUSY to B,
but may still send its own DATA to B. B accepts that DATA and accounts for A's
receive pressure when managing its own outstanding transmissions. Repeated
valid BUSY updates prevent retry exhaustion caused solely by that pressure.
When A can receive again, a later valid header with BUSY clear communicates
release. Progress then resumes according to [BUSY-03](#RSSI-BUSY-03); this example
does not assign a scheduling deadline or lost-release policy still open in Q-06.

### 14.5 ACK-only return traffic, then silence

Consider a selected NULL timeout of 3 seconds and an established server sending
DATA to a client. If the client returns accepted ACKs every 200 milliseconds,
each arrival restarts server receive liveness. ACK values can remain unchanged
while receive pressure delays progress. No separate client DATA or NULL is
needed while those ACKs continue.

If the last accepted ACK arrives at time 10 seconds and no later valid segment
arrives, a full NULL timeout expires at time 13 seconds. The server closes even
if all its DATA was already acknowledged. Invalid headers between those times
do not postpone expiry. This demonstrates [LIVE-02](#RSSI-LIVE-02) and
[LIVE-03](#RSSI-LIVE-03). The values are illustrative, not fixed protocol defaults.

## 15. Glossary (informative)

| Term | Meaning / authoritative location |
| --- | --- |
| Accepted | Received segment that passes all applicable validation; section 1.2 |
| Acknowledged | Covered by the peer's valid cumulative ACK; [ACK-01](#RSSI-ACK-01) |
| ACK frontier | Last cumulatively acknowledged sequence; [ACK-02](#RSSI-ACK-02) |
| BUSY | Sender's receive-side pressure, independent of its outgoing payload; [BUSY-01](#RSSI-BUSY-01) |
| Client / server | Initiating / listening establishment role; [SCOPE-01](#RSSI-SCOPE-01) |
| Connection identifier | SYN's 32-bit identifier, absent from ordinary DATA headers; [WIRE-05](#RSSI-WIRE-05) |
| DATA | Non-SYN segment with application payload and legal DATA flags; [WIRE-03](#RSSI-WIRE-03), [WIRE-06](#RSSI-WIRE-06) |
| Datagram | Transport unit preserving one RSSI segment boundary; [WIRE-01](#RSSI-WIRE-01) |
| Delivered | Application payload has crossed the RSSI application boundary; section 1.2 |
| NULL | Sequenced keepalive with no application payload; [WIRE-06](#RSSI-WIRE-06) |
| Outstanding | Sent sequenced units not yet cumulatively acknowledged; [RTX-01](#RSSI-RTX-01) |
| Received | Arrived from transport, before implying acceptance; section 1.2 |
| Segment | One RSSI header and, for DATA, its payload; [WIRE-01](#RSSI-WIRE-01) |
| Sequence space | Unsigned 8-bit values interpreted modulo 256; [SEQ-01](#RSSI-SEQ-01) |
| SYN | Establishment segment carrying initial sequence and parameters; [CONN-01](#RSSI-CONN-01) |
| Timeout unit | Negotiated exponent defining seconds per timeout count; [NEG-02](#RSSI-NEG-02) |
