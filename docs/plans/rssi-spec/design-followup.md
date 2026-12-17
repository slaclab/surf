# RSSI protocol design follow-up

## Goal and status

Capture the three areas requiring additional design before revision 0.4 can
guide independent implementations without undocumented protocol choices.
Requested on 2026-12-08 after commit `53d8095e0`. All three areas remain open.
The approaches below are candidates discussed with the user, not adopted rules.
This update records planning only. No protocol text, implementation, or test
behavior has changed, and no model or interoperability experiment has run.

The [task index](README.md) records the completed review and publishing work.
The [open-question register](../../../protocols/rssi/spec/open-questions.md)
remains the authoritative list of unresolved protocol decisions. These three
areas organize the hardest linked decisions and do not replace the other
questions in that register.

## Investigation record

The [open-question explorations](open-question-explorations.md) collect the
analysis, code evidence, recommendations, and closure cases for Q-01 through
Q-09. Add future findings and author responses there. This document tracks the
three coupled design tasks that follow from those investigations.

[Q-01](open-question-explorations.md#q-01-checksum-disabled-operation) remains
deferred pending the user's author consultation. The
[Q-02 recommendation](open-question-explorations.md#q-02-asymmetric-capacity-negotiation)
now starts from directional receive limits after review of the standards lineage.
Both remain unresolved, as do the other seven questions. No proposed protocol
change has been adopted.

## 1. Sequence lifetime and unambiguous admission

**Dependencies:** [Q-03](../../../protocols/rssi/spec/open-questions.md#q-03-sequence-window-and-packet-lifetime),
[Q-08](../../../protocols/rssi/spec/open-questions.md#q-08-receive-sequence-and-control-admission),
and Q-09's limits on connection-ID meaning.

Define the usable send window, receive/duplicate history, and ACK classification
together. A candidate maximum window of 127 is not sufficient protection against
old packets after a complete sequence cycle. Specify the handling of distance
128 and distinguish outstanding, duplicate, recognized stale, and impossible
ACKs without permitting an ACK to release an unsent unit.

The design must state a bound on how far sequence state can advance while an old
datagram remains deliverable. Relate that bound to the retained history and
window rules. Cover both wrap within a live connection and reuse after reconnect.
The transport binding must explain how the assumption is enforced, including
any rate/lifetime restriction or isolation/draining procedure. Random initial
SEQ values and the SYN-only identifier are not sufficient by themselves.

Use a small executable model or equivalent exhaustive analysis to evaluate the
candidate classification rules under bounded delay, duplication, and reordering.
Check wrap, the half-range boundary, full windows, delayed DATA/ACK/NULL/RST, and
reconnect with old traffic still in flight. Include counterexamples outside the
assumed bound so the guarantee's limits are explicit. Then assess whether the
intended deployment can satisfy the bound. If it cannot, record the need for a
stronger binding or future wire format rather than asserting v1 provides it.

Closure requires precise admission rules, a defensible transport assumption,
model results, and boundary examples mapped to SEQ-01/02, ACK-02/04, RX-03,
CLOSE-02, and ADAPT-01. This establishes the assumptions used by the other two
design areas.

Background: [RFC 1982, section 3.2](https://www.rfc-editor.org/rfc/rfc1982.html#section-3.2)
defines the ambiguous half-range comparison.
[RFC 8085, section 3.3](https://www.rfc-editor.org/rfc/rfc8085.html#section-3.3)
explains why generic UDP does not supply a guaranteed maximum delay for old or
duplicate packets. These inform the analysis without automatically supplying
RSSI's admission policy.

## 2. BUSY recovery, keepalive, and retry resumption

**Dependencies:** [Q-06](../../../protocols/rssi/spec/open-questions.md#q-06-busy-release-and-timer-resumption),
[Q-04](../../../protocols/rssi/spec/open-questions.md#q-04-retry-and-ack-counts),
and Q-03/Q-08's lifetime and control-admission rules.

Specify one complete recovery exchange for sustained pressure, a blocked NULL,
and lost or reordered pressure updates. The candidate approach is:

- Send client ACK-only keepalive when a sequenced NULL cannot be sent. It must
  consume no window slot and must not acknowledge DATA beyond the receiver's
  responsibility.
- Have both endpoints periodically announce their current receive pressure while
  idle, including BUSY=0. Ordinary outgoing traffic may carry the update.
- Schedule these announcements from local timers, without ACK-for-ACK responses.
  A lost clear update must have a later opportunity for repair.
- Close a sender blocked by remote BUSY after a defined interval without accepted
  peer traffic. Do not treat outgoing traffic as evidence of a living peer.
- On a valid BUSY-to-clear transition, start a fresh retransmission interval for
  retained outstanding traffic while preserving retry counts. Further clear
  updates must not repeatedly postpone that deadline.

Choose exact scheduling bounds in terms of the negotiated timers, with explicit
rounding and transport/scheduling margins. Decide which traffic services each
obligation, how peer silence is measured in each role, and how reordered BUSY
updates are repaired without a wire freshness tag. Compare the proposed fresh
retry interval with preserving the remaining interval before choosing one.
Record the control-traffic cost of periodic clear announcements.

Exercise full send windows, both receivers stalled, pressure lasting multiple
NULL intervals, lost clear updates, stale BUSY arriving after clear, and peer
death during pressure. Check resumed payload progress, retained retry budgets,
no NULL slot overrun, no ACK loop, and bounded failure after true silence.
ACK-only SEQ may be ahead of the receive frontier after lost DATA, so admission
must be tested as part of the exchange.

Closure requires a complete timing example, start/refresh/stop/expiry rules,
and focused verification cases for BUSY-02/03, LIVE-01 through LIVE-04, RTX-01/02,
and RX-03. The reported sustained-BUSY issue and source differences are recorded
in [compatibility notes C-07 and C-12](../../../protocols/rssi/engineering/compatibility.md).
Existing results do not establish the behavior of the proposed mechanism.

## 3. Handshake recovery and confirmation

**Dependencies:** [Q-05](../../../protocols/rssi/spec/open-questions.md#q-05-reset-modifiers-and-handshake-recovery),
Q-04's retry budgets, Q-03/Q-08's admission rules, and Q-09's handshake metadata.

Define state-dependent handling of lost and repeated handshake messages,
especially a lost final ACK after the client has entered its local established
state and already sent DATA. The preferred candidate is to repeat the original
final ACK with SEQ `c+1` and ACK `s` after recognizing a matching repeated
SYN+ACK. This needs an explicit, narrowly scoped exception to SEQ-01's ordinary
pure-ACK next-send rule. Compare it against the alternative of using current
next-send SEQ with an adjusted server admission rule.

Specify the fields and connection context that identify a matching exchange,
what handshake state is retained, and when the client considers establishment
confirmed. Define how later duplicate SYN, SYN+ACK, and final ACK messages are
ignored or answered. Distinguish those duplicates from a new or mismatched
proposal. No retry may silently replace negotiated live state, discard retained
DATA, advance across a gap, or produce duplicate application delivery.

Choose whether only an explicit final ACK completes server establishment or
whether an ACK-bearing DATA/NULL may substitute. If substitution is allowed,
define the acceptance and payload-delivery ordering. Define the deadline and
retry-budget interaction while one endpoint is opening and the other is locally
established. Complete related RST modifier/SEQ checks, treatment of invalid
reverse ACKs, and closed/listening behavior without creating reset-response loops.

Exercise loss and duplication of each handshake message, client DATA sent before
the server receives confirmation, delayed handshake messages after ordinary
traffic, changed parameters on a repeated message, and close/reset during opening.
Use nonzero initial sequences and wrap cases in both roles. Preserve all retained
payload until acknowledgment or explicit connection failure.

Closure requires a role-specific event/action table, a complete lost-final-ACK
trace with intervening DATA, and focused cases mapped to CONN-01/02, SEQ-01/02,
RX-03, and CLOSE-01/02. Compare observed behavior with
[compatibility notes C-09](../../../protocols/rssi/engineering/compatibility.md)
before claiming compatibility with existing endpoints.

## Work order and completion evidence

Start with sequence lifetime and receive admission. Use that result to complete
the BUSY and handshake designs, coordinating both with retry accounting. Review
the remaining common-profile decisions alongside them, including checksum mode,
capacity negotiation, reserved fields, and identifier semantics.

For each decision, prepare normative wording in the affected specification
sections, a worked example distinguishing the alternatives, and a focused test
with expected outcomes and timing bounds. Update the
[verification map](../../../protocols/rssi/engineering/verification.md) for
material rule changes. Preserve the distinction between an adopted requirement
and measured implementation conformance.

Validate candidate behavior with an independent wire peer, then qualify the
pinned SURF and Rogue revisions in both roles under controlled impairments.
Record incompatibilities and required implementation changes explicitly. Future
RTL, software, and hardware work follows the repository's applicable verification
instructions. No open question is closed merely by adding this plan.

This planning update was checked for local links/anchors and whitespace.
Behavioral validation remains future work as described above.
