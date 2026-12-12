# RSSI protocol review questions

These are unresolved choices in the [v1 draft](rssi-v1.md). They concern
externally observable behavior and do not excuse an endpoint from the rules
already stated. **Proposed resolutions below are discussion text, not normative
requirements.** They make each decision reviewable without claiming agreement.
The receive matrix marks where a decision is still needed.

## Q-01: Checksum-disabled operation

Define the transmitted checksum field when CHK=0 and how a SYN is validated
before agreement exists. The defined profile continues to require CHK=1.

Proposed resolution: defer disabled operation to a separate profile defining
SYN validation and the disabled checksum field. Corrupting CHK in an unchecked
proposal must not disable validation.

## Q-02: Asymmetric capacity negotiation

Decide whether window and maximum payload remain directional receive limits or
the exchange selects common limits. The client cannot send revised values in
the final ACK. A sender must never exceed the peer's receive capacity.

Proposed resolution: for this profile, the server returns the minimum of the
client's proposal and its own supported value for each capacity. Both directions
use those common values. The client validates that neither exceeds its proposal
or local capacity, then accepts the whole selection or rejects the attempt.
Common minima may underuse an asymmetric connection.

Compare the directional alternative in
[section 14.6](rssi-v1.md#146-asymmetric-capacity-proposals).

## Q-03: Sequence window and packet lifetime

Define the usable window, retained history, and maximum lifetime/sequence lag
of delayed packets. A smaller window alone cannot prevent aliases after a
complete sequence cycle. The assumption applies within a connection and across
reconnects. The SYN-only identifier does not tag DATA.

Proposed direction: evaluate a half-range profile with at most 127 outstanding
units and an explicit limit on delayed sequence history. Specify how distance
128 is rejected, how older ACKs are recognized, and when an ACK outside the
transmitted interval closes the connection rather than being discarded. Do not
adopt 127 as a sufficient safety condition by itself.

The binding must state how it prevents old packets surviving reuse: a bounded
transport lifetime with a compatible reuse rate, or an isolated/drained
transport association. Choose a measurable bound rather than relying only on
random initial SEQ values.

## Q-04: Retry and ACK counts

ACK-03/04 define nonzero cumulative thresholds and response deadlines. Retry
budgets, timer resumption, and optional zero values remain open.

Proposed resolution: maximum retransmissions counts retries of each sequenced
unit, excluding its original transmission. A value of one permits one retry.
An ACK releases covered units without replenishing other units' budgets.
Batch retransmission services each affected budget. New DATA cannot postpone
repair of older unacknowledged units indefinitely.

Choose how the oldest outstanding deadline resumes after partial ACK progress
and after Q-06's BUSY interval. Keep zero retry/ACK counts outside this profile.
Define unlimited retries or immediate acknowledgment separately if needed.

## Q-05: Reset modifiers and handshake recovery

CONN-01 now defines the ordinary client/server completion events. Decide the
recovery transitions, reset receive grammar, and treatment of traffic received
without an established connection.

Proposed resolution: during opening, repeat SYN and SYN+ACK with unchanged
sequence identities and settings. An established client receiving a matching
repeated SYN+ACK resends the final ACK without resetting its live state. If the
client has already sent DATA, decide whether this confirmation repeats the
original `c+1` SEQ (requiring an explicit exception to SEQ-01) or uses its current
next-send SEQ with a corresponding server admission rule. Neither choice may
skip the DATA sent since the original final ACK. The
server waits for that ACK and retries SYN+ACK within its opening budget. DATA
or NULL does not substitute for the final ACK. Payload arriving before server
establishment is discarded and can be retransmitted after recovery. A new SYN
in an established connection causes explicit termination before a new attempt.
Simultaneous active open remains outside this profile.

For receive grammar, consider plain RST and RST with ACK and/or BUSY, always
without payload or SYN/EACK/NUL. Q-08 must define the applicable SEQ checks and
the treatment of an invalid reverse ACK. Define whether an accepted RST is
answered and what closed/listening endpoints do with non-SYN traffic, avoiding
an endless reset exchange.

## Q-06: BUSY release and timer resumption

Set bounds for pressure refresh, release notification, peer-silence detection,
and retry resumption. Cover full windows, both receivers stalled, reordered
BUSY bits, and lost refresh/release traffic. Incoming BUSY proves activity only
in its own direction. It does not refresh the sender's receive-liveness timer.

Proposed resolution for client keepalive: use a sequenced NULL when eligible.
Otherwise, send periodic ACK-only traffic by the normal client idle deadline.
An ACK-only keepalive does not request an ACK response. It consumes no send-window
entry and cannot advance beyond the receiver's acknowledgment responsibility.
Q-08 must admit its
SEQ even when the peer has missed intervening DATA. If the client is itself
BUSY, its schedule must also meet the pressure-refresh requirement.

Pressure must expire after a bounded absence of accepted peer traffic rather
than remain latched forever. Choose whether that expiry restarts retry or closes
the connection, and set the bound relative to selected NULL/retransmission
timeouts. Require recurring clear updates or a bounded probe response so one
lost release does not strand traffic. The protocol does not currently define
a freshness tag for reordered BUSY updates. Address that limitation explicitly.

[Section 14.7](rssi-v1.md#147-sustained-busy-and-keepalive) demonstrates the
ACK-only proposal and the independent silence deadline under stated assumptions.

## Q-07: Reserved fields

Specify whether receivers ignore or reject nonzero reserved bits/fields and a
zero value of the fixed-one SYN bit. EACK remains unsupported.

Proposed resolution: transmit the exact prescribed values. On receive, ignore
ordinary reserved bits without assigning them meaning. Reject EACK and
structurally invalid flag combinations. Require the fixed-one SYN bit.
Review extension compatibility before adopting this policy. Ignoring a reserved
bit must never turn EACK contents or control payload into application DATA.

## Q-08: Receive sequence and control admission

Complete RX-03's matrix. Distinguish DATA/NULL sequence identity from the
informational next-send SEQ on a pure ACK. Define duplicate history and whether
valid reverse control can survive out-of-order DATA or a stale reverse ACK.

Proposed resolution: for established ACK-only segments, validate the ACK number
against the transmitted interval/history without requiring SEQ to be current
or next at the receiver. SEQ does not advance the receive frontier. Independently
use a validated reverse ACK and BUSY on structurally valid out-of-order DATA/NULL,
even if payload retention is declined. A stale reverse ACK releases nothing and
does not by itself discard otherwise valid in-order DATA. Impossible ACKs follow
Q-03's selected error policy. These choices require the lifetime/peer-association
assumptions. Checksum validity alone is insufficient.

Choose discard or reorder retention for NULL beyond a gap. It can never skip
that gap. Define RST admission separately: a valid sender may have DATA lost in
flight before it sends RST at its next-send SEQ. A current-or-next-only rule can
prevent that reset from being accepted. Settle its usable sequence/history range
and control effects before completing the matrix.

## Q-09: Connection identifier semantics

The four-byte encoding is defined. Decide whether each endpoint selects its own
identifier or echoes the proposal, whether uniqueness is required, and what a
receiver validates or retains. No ordinary DATA header carries this identifier.

Proposed resolution: treat it as endpoint-supplied diagnostic metadata, retain
the peer's value for the connection, and do not use equality or uniqueness as
proof of session isolation. Review the independently selected versus echoed
wire convention before adopting it. If stronger connection matching is intended,
define the exact handshake checks and their limits. Do not imply authentication
or protection from old DATA that the wire format cannot supply.
