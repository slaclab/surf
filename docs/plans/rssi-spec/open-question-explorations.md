# RSSI open-question explorations

## Purpose, status, and evidence

This is the shared investigation record for all nine questions in the
[revision 0.4 question register](../../../protocols/rssi/spec/open-questions.md).
It consolidates the Q-01 through Q-03 discussions and extends the same review to
Q-04 through Q-09. Updated 2026-12-08 at the user's request.

Every question remains open. Recommendations below are candidates for review,
not adopted requirements or claims of implementation conformance. Q-01 awaits
the user's consultation with the original authors. Q-02's recommendation changed
after examining the standards lineage. The question register still contains the
earlier common-minimum proposal, which remains an alternative under review.

The evidence baseline is:

- Specification revision 0.4, commit
  `53d8095e084a84f0d07823b5189fa1038f031a4c` in `docs/rssi-spec`.
- SURF RTL and tests unchanged from
  `e4f7b2b1438978c041fe5a8e78e56dd2273078ff`. Relative source links and line numbers
  below refer to that worktree snapshot.
- Rogue source inspected locally at
  `11836b029963054c345b5827f31d962a56890742`. Links pin that revision.
- The [archived source collection](../../../protocols/rssi/references/README.md),
  including the RSSI page, RFC 908, RFC 1151, and the RUDP Internet-Draft.
  RFC 1982 and RFC 8085 provide additional sequence/lifetime context.

RFC behavior is evidence of lineage, not automatically an RSSI requirement.
The RUDP source is an expired Internet-Draft. Code observations establish what
the inspected paths implement, not why they were designed that way or whether
all deployments exercise them. Existing test bodies were inspected but not run.
No simulation, executable protocol model, or live interoperability experiment
was performed for this investigation.

The [design follow-up](design-followup.md) tracks the three coupled design tasks
and their completion criteria. The
[compatibility notes](../../../protocols/rssi/engineering/compatibility.md)
retain the broader implementation comparison. This document replaces the
separate Q-02 capacity investigation and is the place to add further question
explorations and author responses.

| Question | Current recommendation | What prevents closure |
|---|---|---|
| [Q-01](#q-01-checksum-disabled-operation) | Keep the current CHK=1 scope while investigating a separate disabled profile | Author intent, deployments, bootstrap validation |
| [Q-02](#q-02-asymmetric-capacity-negotiation) | Start from directional receive advertisements | Whether RSSI intentionally chose common minima |
| [Q-03](#q-03-sequence-window-and-packet-lifetime) | Specify window, history, and packet lifetime together | Admission model and enforceable transport bounds |
| [Q-04](#q-04-retry-and-ack-counts) | Count additional transmissions per sequenced unit and preserve budgets | Exact timer rules and distinguishing traces |
| [Q-05](#q-05-reset-modifiers-and-handshake-recovery) | Retain and repeat the original confirmation without resetting live state | Complete opening/recovery transitions |
| [Q-06](#q-06-busy-release-and-timer-resumption) | Use periodic current-pressure updates, ACK-only fallback, and bounded silence failure | Timing bounds and loss/reordering analysis |
| [Q-07](#q-07-reserved-fields) | Send exact values, ignore ordinary padding, reject unsupported structure | Field-by-field receive policy and extension intent |
| [Q-08](#q-08-receive-sequence-and-control-admission) | Separate payload sequencing from validated reverse control | Q-03 classification and RST admission |
| [Q-09](#q-09-connection-identifier-semantics) | Use stable 32-bit handshake metadata without an equality requirement | Historical uniqueness intent and echo convention |

## Q-01: Checksum-disabled operation

### Question

What is transmitted in the checksum field when CHK=0, and how is the initial
SYN validated before the endpoints have agreed on a checksum mode? Does the
completed profile need this mode at all?

### Evidence and interpretation

The [archived RSSI page][rssi-history] explicitly describes disabling header
checksum calculation and verification. SURF also contains deliberate support:

- [RssiTxFsm][surf-tx], lines 374-376, selects `chksum_i` when
  `HEADER_CHKSUM_EN_G` is true and an all-zero field otherwise. The SYN transmit
  path uses that selection too.
- [RssiRxFsm][surf-rx], line 276, substitutes true for checksum correctness when
  the same local generic is false. SYN validation at lines 484-498 uses this
  locally selected result. The incoming CHK bit does not itself switch checking
  off for that SYN.
- The [RX test][surf-rx-test], lines 334-353, supplies a bad checksum status and
  expects DATA acceptance in the disabled configuration. This is evidence of
  intended coverage, not a new test result.
- [RssiConnFsm][surf-conn], lines 277-315 and 369-382, compares checksum settings.
  A client rejects a mismatch, while a server can propose its local settings.
  Negotiation and the local checksum circuitry are distinct mechanisms.

Rogue implements a different contract. [Header::verify()][rogue-header], lines
127-138, checks the checksum before reading CHK. `Header::update()`, line 202,
always writes a computed checksum. [Controller][rogue-controller], lines 858 and
890, sets CHK on both SYN and SYN+ACK. No disabled-mode agreement is implemented
by these paths.

Together, the historical text, explicit RTL branches, and test support the
user's reading that SURF was trying to provide a disabled checksum profile.
Rogue's behavior does not establish that SURF's mode is unused or mistaken.
Neither source establishes the motivation or the integrity assumptions of
deployments that use it.

### Recommendation and disposition

The user deferred this decision pending consultation with the authors. Preserve
the current draft's CHK=1 scope in the meantime. A separately specified disabled
profile remains a candidate, not an agreed exclusion or deprecation of CHK=0.

If a negotiated disabled profile is wanted, a checksummed bootstrap followed by
an explicitly agreed transition is one possible design. It would differ from
SURF's locally disabled SYN path. If the intended use is a preconfigured pair
that sends zero checksums from the first SYN, document that prerequisite and its
integrity assumptions. Do not let an unvalidated CHK bit select its own validation
policy.

### Evidence needed to resolve it

The author consultation should establish the motivation and measured benefit,
active deployments and peers, whether mode selection is local or negotiated,
whether zero is intended on every segment including SYN, and what underlying
integrity protection was assumed. The user will obtain this input.

Then specify bootstrap, mismatch, and transition behavior. Exercise both modes,
both roles, corrupted CHK, a bad SYN checksum, and disabled-mode field values.
Compatibility with Rogue requires an explicit implementation/profile decision.
Do not infer a deployment requirement from the generic's existence alone.

## Q-02: Asymmetric capacity negotiation

### Question

Does each SYN advertise its sender's receive capacity, or does the exchange
select one window and payload limit for both directions?

For a client advertising 8 slots/1024 payload bytes and a server advertising
4/512, the alternatives are:

| Interpretation | Client to server | Server to client |
|---|---|---|
| Directional receive limits | 4 slots, 512 bytes | 8 slots, 1024 bytes |
| Common minima | 4 slots, 512 bytes | 4 slots, 512 bytes |

### Standards and implementation evidence

[RFC 908, section 3.2.4](https://www.rfc-editor.org/rfc/rfc908.html#section-3.2.4)
separates local receive capacity from remote limits on transmission. Its
[flow-control section](https://www.rfc-editor.org/rfc/rfc908.html#section-3.5)
and [SYN fields](https://www.rfc-editor.org/rfc/rfc908.html#section-4.3)
describe independent receive advertisements.
[RFC 1151](https://www.rfc-editor.org/rfc/rfc1151.html)'s buffering discussion
does not replace this with common minima.

The [RUDP SYN definitions][rudp-format] explicitly make both capacities
non-negotiable receive limits and allow different segment sizes at each peer.
Its general negotiation procedure does not override those field definitions.
RDP includes IP/RDP headers in its size limit, and RUDP includes its own header.
Neither accounting convention changes RSSI's separate payload-only units.

SURF's [connection FSM][surf-conn], lines 387-403, selects common minima in its
normal server path. Lines 542-545 publish the same selected sizes to both RX and
TX:

```vhdl
rxBufferSize_o <= r.txBufferSize;
rxWindowSize_o <= r.txWindowSize;
txBufferSize_o <= r.txBufferSize;
txWindowSize_o <= r.txWindowSize;
```

The client also clamps a larger response at lines 289-305. The
[client test][surf-conn-test], lines 292-315, expects a 4/64 proposal to accept
an 8/128 response, select 4/64 locally, and open. Under common-limit semantics,
that silently introduces a third selection the server cannot see in the final
ACK. Under directional semantics, limiting local transmission is legitimate,
but reducing the receiver below its own advertisement is not.

[Rogue Controller][rogue-controller], lines 815-822, adopts received capacities
directly. Its server sends those values back at lines 891-892 without taking a
local minimum in that path. `curMaxBuffers_` controls both DATA transmit admission
at line 407 and receive reordering at line 316. This is not evidence that Rogue
fully implements directional capacities in both roles either.

Physical clamping is a separate issue. SURF's helpers at lines 178-202 clamp to
storage and convert payload sizes into eight-byte words. Rogue's frame allocation
has its own header-size concern. See
[compatibility C-03](../../../protocols/rssi/engineering/compatibility.md#c-03-segment-size-and-negotiation).
Wire units should not be redefined to conceal either implementation restriction.

### Revised recommendation

The initial recommendation favored common minima because they match SURF's main
path. The field-specific standards text changes the starting point: directional
receive limits are the inherited semantics. Determine whether RSSI deliberately
departed from them before adopting common limits.

The final ACK's lack of parameters does not force a common selection. The client
can advertise its own receiver, the server its own receiver, and the final ACK
can confirm the exchange. A sender may voluntarily transmit below the permitted
limit. A receiver cannot advertise 8 slots and then configure only 4 because its
peer advertised 4 for the opposite direction. That peer could legally send 8.
SURF's coupled RX/TX assignments therefore matter beyond conservative sending.

If common minima were intentional, document the RSSI departure and require
acceptance or rejection of the server's exact selection. Otherwise, specify
directional receive advertisements and record the implementation changes needed.
No interpretation has been adopted by this investigation.

### Evidence needed to resolve it

Ask the authors whether the common minimum was a protocol decision or a hardware
simplification, and identify supported asymmetric deployments. Test unequal
windows and payload limits in both roles, including exercising the larger
advertised receiver while its own transmit limit is smaller. Include a server
response larger than the client's proposal, physical storage limits, and exact
payload boundaries. Update the parameter rules, worked example, and verification
map once the interpretation is chosen.

## Q-03: Sequence window and packet lifetime

### Question

How large may the window and duplicate history be, and how old may a datagram
be when it arrives? These are coupled questions because RSSI has only 256
sequence values and ordinary segments carry no connection identifier.

### Evidence and failure cases

[RssiTxFsm][surf-tx], lines 457-490, computes eight-bit forward distances from
the last acknowledged sequence. It accepts a nonzero ACK distance within the
outstanding interval, ignores a duplicate or sufficiently recent stale ACK,
and treats other values as errors. Its stale interval uses the configured window.
The forward and backward interpretations must remain disjoint. The source's
classification alone does not establish the packet-age assumptions it needs.

[RssiRxFsm][surf-rx], lines 393-404, independently filters ordinary segments by
current-or-next receive SEQ and a forward ACK window. An ACK that TX could safely
ignore as stale can therefore cause RX to drop its entire carrier first.

[Rogue Controller][rogue-controller], lines 223-238, instead walks the ACK value
around the sequence space without an outstanding-interval check in that path:

```cpp
do {
    acked.push_back(std::move(txList_[++lastAckRx_]));
    if (txListCount_ != 0) txListCount_--;
} while (lastAckRx_ != head->acknowledge);
```

A stale ACK just behind `lastAckRx_` can make this loop traverse 255 positions.
That can release unrelated retained entries. This is a source-derived failure
case to reproduce, not an observed test result. The receive reorder comment at
lines 285-286 assumes that a window smaller than the sequence space prevents
stale entries. It does not prove safety against delayed packets from an earlier
complete cycle.

For example, an old DATA segment with SEQ `0x21` can be duplicated and delayed
until the receiver again expects `0x21`. Its sequence identity is then
indistinguishable from a new segment, even with a window of 8. The same problem
can occur after reconnect. [RssiHeaderReg][surf-header], lines 160-167, shows
that the DATA header has no session identifier. Fixed startup defaults in the
implementations do not provide session isolation.

[RFC 1982, section 3.2](https://www.rfc-editor.org/rfc/rfc1982.html#section-3.2)
leaves half-range comparisons undefined. For eight bits, that distance is 128.
It supplies arithmetic guidance, not a complete RSSI window proof.
[RFC 8085, section 3.3](https://www.rfc-editor.org/rfc/rfc8085.html#section-3.3)
explains that UDP does not guarantee a maximum lifetime for delayed duplicates.
Its recommended robustness interval is not such a guarantee. RDP's larger
sequence space also prevents directly importing its window rules as an
eight-bit safety argument.

### Recommendation

Evaluate a bounded-lifetime profile with a candidate maximum window of 127.
Define the transmitted interval, retained duplicate history, distance-128
behavior, and impossible-ACK policy together. Do not declare 127 sufficient.

Specify a measurable bound on sequence advancement while an old packet remains
deliverable. The binding must enforce compatible lifetime/reuse limits or an
isolation/draining mechanism, within a connection and across reconnects. A drain
only at reconnect cannot solve wrap inside a long-lived connection. Random
initial SEQ and unique SYN identifiers cannot identify an old DATA packet after
reuse.

The initial classification candidate is: release only actually transmitted
units, ignore equal and recognized stale ACKs, and discard ambiguous values.
Evaluate explicit connection failure for an ACK outside all permitted intervals.
Whether to discard or terminate on impossible ACKs remains a design choice.

### Evidence needed to resolve it

Use an executable finite model or equivalent exhaustive argument for window,
history, wrap, loss, duplication, and reordering. Include distances 0, 1, 127,
128, 129, and 255, delayed DATA/ACK/NULL/RST, and reconnect. Demonstrate a
counterexample outside the proposed lifetime bound, then establish that the
intended transport can satisfy the bound. If it cannot, document the need for a
stronger binding or a future wire format. This is
[design task 1](design-followup.md#1-sequence-lifetime-and-unambiguous-admission),
and it supplies assumptions for Q-05, Q-06, and Q-08.

## Q-04: Retry and ACK counts

### Question

Does a maximum of one mean one transmission or one additional attempt? Is the
budget per segment, per resend batch, or per period without ACK progress? What
happens to retry deadlines after partial acknowledgment or BUSY?

### Evidence and interpretation

The [archived RSSI page][rssi-history] has conflicting zero-value descriptions.
Revision 0.4 already limits this profile to nonzero counts and defines cumulative
ACK thresholds/deadlines in ACK-03/04. Those rules need implementation validation,
but their basic threshold meaning is no longer undecided.

[RssiMonitor][surf-monitor], lines 219-244, resets a shared retransmission timer
on new DATA/NULL transmit strobes and while remote BUSY is set. Lines 256-275
count rising resend requests and clear that count on any valid ACK-bearing
arrival, without requiring new ACK progress. These are resend-event semantics,
not a per-unit lifetime budget. New sends can postpone the shared timeout, and
repeated ACK traffic can replenish the count without repairing the missing unit.

Rogue's [Header][rogue-header], lines 80 and 202-204, initializes `count_` to zero
and increments it on the original send as well as every retry.
[Controller::retransmit()][rogue-controller], lines 686-690, first checks the
per-header deadline and then rejects another attempt if
`head->count() >= curMaxRetran_`. A maximum of one therefore permits the original
transmission and no retry in this path. Its remaining headers retain individual
timestamps and counts when an earlier header is acknowledged.

The [RUDP draft][rudp-format] describes retransmissions and per-segment counting,
but its threshold wording still needs an explicit boundary interpretation.
Neither that wording nor these differing implementations establishes a common
off-by-one convention.

### Recommendation

Count additional transmissions of each retained DATA/NULL unit. A value of one
permits the original plus one retry. If that retry remains unacknowledged when
the next retry becomes due, fail the connection instead of sending a second
retry. Do not close immediately after sending the last permitted retry, before
its acknowledgment has had a chance to arrive.

An ACK releases covered units without replenishing any surviving unit's budget.
A batch resend consumes one retry for each unit actually retransmitted. This
specifies observable behavior and does not require a separate hardware timer
for every entry. Keep zero retry and cumulative-ACK counts outside this profile
until any unlimited/immediate variants are explicitly designed.

For ordinary partial ACK progress, preserve the remaining units' deadlines
relative to their own last transmissions. New DATA and duplicate ACKs must not
restart an older unit's deadline. After a BUSY-to-clear transition, the preferred
Q-06 candidate grants a fresh retransmission interval while preserving counts.
Repeated clear updates must not continually restart it. A shared oldest-unit
timer is an alternative only if its externally visible postponement bounds are
specified and verified.

### Evidence needed to resolve it

Trace maximum counts 1 and 2 with complete loss, loss of the final ACK, and
partial cumulative ACK progress. Mix duplicate ACKs and new DATA into the trace
and check that the oldest missing unit still retries or fails within the chosen
bound. Exercise BUSY entry/exit just before expiry and after the last allowed
retry. Separately verify ACK threshold 1, earliest pending deadline, duplicate
response, and NULL response under application backpressure. Opening retries
also need a defined budget in Q-05 rather than inheriting a counter accidentally.

## Q-05: Reset modifiers and handshake recovery

### Question

How does the handshake recover when its final ACK is lost after the client has
opened and sent DATA? Which repeated messages belong to the same attempt? Which
RST forms are accepted, and what happens outside an established connection?

### Evidence and failure cases

[RssiConnFsm][surf-conn], lines 329-345, opens the client after the final ACK
transmit strobe. The server waits in `WAIT_ACK_S`, but its actual condition at
lines 447-448 is only `rxValid_i` and the ACK flag. It does not itself require a
pure ACK or compare the final SEQ/ACK pair. Upstream RX filtering must therefore
be considered before describing this as strict final-ACK validation.

The same FSM retries opening messages using the initial sequence via `closed`
at lines 318-325 and 451-458. Its open-state branch, lines 467-487, handles reset
and local close but supplies no repeated-SYN+ACK confirmation response.

[Rogue Controller][rogue-controller], lines 882-905, enters Open immediately
after sending SYN+ACK. `transportTx(head, true, true)` also clears the transmit
list after inserting that header at lines 624-635. This path does not retain the
SYN+ACK for ordinary resend processing. The server's ACK initialization needs a
separate nonzero-initial-SEQ check: SYN receipt updates `lastSeqRx_`, while the
explicit assignment to `ackSeqRx_` occurs in the client final-ACK path at line
917. The constructor initializes `ackSeqRx_` to zero.

For an established Rogue endpoint, `transportRx()` at lines 254-258 overwrites
`lastSeqRx_` and `nextSeqRx_` on a SYN before queuing it. `stateOpen()` at lines
935-945 then treats a SYN without ACK as an error, but consumes SYN+ACK without
repeating the final ACK. Thus even a repeated SYN+ACK can change receive sequence
state before its opening relevance has been established. A recovery rule must
explicitly prevent that side effect.

RST modifiers also differ from the old prose. [RssiHeaderReg][surf-header],
lines 150-154, can transmit RST+BUSY. Rogue's common transmit path supplies BUSY
for RST too. SURF answers an accepted RST with RST before closing, and Rogue's
open-state reset handling also goes through its reset transmitter.

[RFC 1151](https://www.rfc-editor.org/rfc/rfc1151.html) corrects RDP's opening
ACK-test ordering, half-open cleanup, and closed-state reset handling. It supports
writing explicit state-dependent rules, but does not supply RSSI's missing
recovery transitions unchanged.

### Recommendation

Retain the original opening context. Repeat SYN and SYN+ACK with unchanged
sequence identities and settings. Prefer an explicit final ACK for server
completion, with SEQ `c+1` and ACK `s`. If the final ACK is lost, a client receiving
a matching repeated SYN+ACK repeats that original confirmation. This needs a
narrow exception to the normal pure-ACK next-send SEQ rule.

Match the transport association, initial sequences, selected parameters, and
the identifier actually received in that exchange. Identifier matching here
means stability of the peer's retry, not equality of the two peers' identifiers.
Never replace live parameters, rewind receive state, or discard retained DATA
merely to answer a handshake retry.

For example, the client can retain DATA `c+1` and `c+2` while the server is still
opening. The repeated final ACK confirms the SYN exchange without acknowledging
or skipping either DATA unit. The server discards premature payload under this
candidate, then accepts retransmission after opening. Allowing ACK-bearing DATA
to complete opening is an alternative, but needs explicit payload admission and
delivery ordering.

Accept payload-free RST with optional ACK/BUSY only after Q-07/Q-08 checks.
Prefer no response to an accepted RST and discard non-SYN traffic while closed
or listening. That makes reset loops unnecessary and is a proposed change from
the observed reset-response paths. A genuinely new SYN in an established
association should cause explicit termination before another attempt. Matching
retries must first be distinguished from new attempts. Simultaneous active open
remains outside the profile.

### Evidence needed to resolve it

Complete a state/event/action table for both roles. Define how long confirmation
context is retained, what proves server establishment to the client, and what
happens to late matching messages after confirmation. Coordinate the opening
retry deadline with the already-open client's DATA budget. Resolve an RST with
an impossible reverse ACK under Q-08 before allowing any partial control effect.

Exercise loss/duplication of all three handshake messages, intervening client
DATA, changed retry parameters, nonzero/wrapped initial sequences, delayed SYN
after data progress, RST modifiers, and close during opening. Check exactly-once
delivery and unchanged live state. See
[design task 3](design-followup.md#3-handshake-recovery-and-confirmation).

## Q-06: BUSY release and timer resumption

### Question

How does pressure recover when a release is lost or reordered? How do endpoints
prove liveness when BUSY blocks retries and a full window blocks NULL? What
deadlines survive the pause?

### Evidence and failure cases

[RssiMonitor][surf-monitor], lines 219-244, holds retry timing reset while
`rxFlags_i.busy` is set. The client idle timer includes ACK transmissions at
lines 283-305. Server receive liveness is refreshed by valid incoming DATA,
NULL, ACK, or BUSY at lines 311-333. Outgoing BUSY traffic cannot service that
receive timer.

[RssiTxFsm][surf-tx], lines 918-923, permits an ACK with outstanding DATA but
permits NULL only when the transmit buffer is empty and the application path is
not busy. Therefore a stalled server can keep sending BUSY while its client has
neither a retry nor a NULL to send back. The server eventually sees silence.
[Issue #1580](https://github.com/slaclab/surf/issues/1580) reports this scenario
on a different revision. It was not rerun here. The relevant source conditions
also exist at this investigation's baseline.

The monitor requests periodic BUSY ACKs at approximately half the retransmission
timeout, and an immediate request on BUSY assertion, at lines 381-404. It has no
corresponding falling-edge request there. Once clear and idle, that periodic
BUSY mechanism no longer repeats the release.

There is an additional validation concern: the retry reset tests BUSY without
`rxValid_i`. [RssiRxFsm][surf-rx] loads flags at lines 354-359, exposes them at
line 803, and does not restore prior flags in `DROP_S` at lines 605-618. The
[core wiring][surf-core], lines 540-541 and 744-746, connects these signals to
the monitor. This suggests that even a subsequently rejected header can change
retry suppression. It requires a focused behavioral check. The liveness refresh
path, in contrast, explicitly requires receive validity.

[Rogue Controller][rogue-controller], line 244, replaces remote BUSY on each
verified header and suppresses its retry loop at lines 969-977. It does not
reset each retained header's timestamp on BUSY release, so a previously expired
deadline can trigger promptly after clear. Its idle NULL path at lines 954-966
lacks the outstanding-count admission gate used for application DATA, and its
open loop does not implement SURF's explicit server receive-silence timer.

The [historical RSSI flow-control description][rssi-history] motivates periodic
BUSY and a release ACK, but leaves loss and reordering of that release incomplete.
BUSY is an RSSI addition, so the RDP/RUDP lineage cannot settle its full behavior.

### Recommendation

Use a sequenced client NULL when eligible. Otherwise send ACK-only keepalive by
the client idle deadline. This uses no send-window entry and does not request
an ACK response. Q-08 must admit its informational SEQ even when forward DATA
is missing.

Have both endpoints periodically advertise their current receive pressure while
idle, including BUSY=0. Ordinary traffic can carry the update. Announce a local
pressure transition promptly, and repeat the current state so one lost release
cannot strand traffic. Schedule from local timers, without ACK-for-ACK loops.

Treat BUSY as temporary state supplied by accepted traffic. Close after a
bounded interval without accepted peer traffic while blocked, rather than
silently treating an absent peer as ready again. On a valid BUSY-to-clear
transition, grant retained traffic a fresh retransmission interval without
replenishing retry counts. Further clear updates do not restart the deadline.

BUSY has no freshness tag. An older BUSY=1 can arrive after BUSY=0, or an old
clear can arrive during new pressure. Periodic updates provide eventual repair
only under stated bounds on delay, loss, and scheduling. They cannot guarantee
delivery under unlimited loss. Do not infer freshness from a pure ACK's SEQ or
unchanged ACK frontier. If a bounded release exchange cannot be established,
failure must remain possible even while stale traffic is arriving.

### Evidence needed to resolve it

Choose update and silence bounds relative to NULL, retransmission, and cumulative
ACK timeouts. Include timer granularity, minimum nonzero intervals, transport
delay, and permitted consecutive losses. SURF divides clock samples while Rogue
divides integer timeout fields, so small values need explicit rounding rules.
The existing one-third NULL and half-retransmission BUSY schedules are starting
points, not a proof that every negotiated timer combination works.

Test full windows, both receivers stalled, pressure lasting several NULL periods,
lost/reordered BUSY and clear updates, invalid headers carrying BUSY, asymmetric
loss, peer death, and retry resumption after budget exhaustion. Check no slot
overrun, no premature ACK advance, no ACK loop, eventual recovery under the
assumed delivery bound, and bounded failure after actual silence. See
[design task 2](design-followup.md#2-busy-recovery-keepalive-and-retry-resumption).

## Q-07: Reserved fields

### Question

Which nonzero reserved values are harmless padding, and which indicate an
unsupported or malformed segment? Is the fixed-one SYN bit actually required
on receive?

### Evidence and interpretation

[RssiHeaderReg][surf-header], lines 125-140 and 150-195, generates zero reserved
flag bits and ordinary reserved bytes, and sets the fixed-one SYN bit. The SYN
out-of-sequence count is copied from configuration. Rogue's
[Header::update()][rogue-header], lines 172-199, clears the header before writing
fields, sets the fixed-one bit, and leaves the unused count byte zero.

Receive behavior is less strict. [RssiRxFsm][surf-rx], lines 354-404, explicitly
examines EACK in admission. It does not extract the ordinary reserved flag bits
or fixed-one SYN bit for validation. It captures the out-of-sequence count at
line 476, but [RssiConnFsm][surf-conn]'s `validPeerParams()` at lines 168-175 does
not validate it. These paths do not establish a strict all-reserved-zero policy.

Rogue's [Header::verify()][rogue-header], lines 121-150, extracts known flags and
parameters but does not check EACK, ordinary reserved bits, the fixed-one bit,
or the unused count byte. A checksum-valid frame with EACK set and payload can
therefore reach ordinary DATA classification in
[Controller][rogue-controller], line 262. Ignoring a feature bit is materially
different from ignoring padding. This is a source-derived case to test.

The [archived RSSI page][rssi-history] calls the spare space useful for alignment
and future extension. The [RUDP options definition][rudp-format] also prescribes
a fixed-one bit. Neither fact alone defines RSSI's complete receive policy.

### Recommendation

Use an explicit field table rather than one blanket reserved-field rule:

| Field | Proposed transmit policy | Proposed receive policy |
|---|---|---|
| Reserved flag bits 2:1 | Zero | Ignore without assigning meaning |
| Ordinary header bytes 4-5 | Zero | Ignore without assigning meaning |
| SYN option bits 1:0 | Zero | Ignore without enabling any option |
| SYN fixed-one bit | One | Reject if zero |
| EACK flag | Zero | Reject the segment |
| SYN out-of-sequence ACK count | Zero | Prefer requiring zero as an unsupported-feature parameter |
| Version, length, CHK, and defined control flags | Their specified values | Apply their own validation rules |

Requiring a zero out-of-sequence count is a further recommendation to review,
not an implication that existing code does so. The alternative is to ignore
that field while explicitly keeping EACK disabled. Keeping this choice separate
from padding makes the extension consequences clear.

Reject structurally invalid flag combinations and control payload regardless of
padding policy. In particular, EACK cannot become DATA merely because its bit
was ignored. Any future extension that changes interpretation needs an explicit
version or agreement mechanism. Permissive padding does not negotiate features.

### Evidence needed to resolve it

Ask whether any intended v1 peer emits noncanonical fixed/reserved values.
For each field, mutate an otherwise valid segment and recompute its checksum so
the test isolates field policy. Cover SYN+NUL, RST+NUL, EACK with ordinary length
and payload, fixed-one zero, and nonzero out-of-sequence count. Verify malformed
segments have no ACK, BUSY, liveness, or delivery side effects. Strict feature
rejection will require changes in the inspected Rogue path.

## Q-08: Receive sequence and control admission

### Question

Which parts of a structurally valid segment may take effect when its DATA is
out of order, its reverse ACK is stale, or its SEQ merely reports next-send
state? What admits a reset after lost DATA?

### Evidence and failure cases

[RssiRxFsm][surf-rx], lines 393-404, applies the same two screens to ordinary
segments:

```vhdl
(r.rxSeqN - r.inOrderSeqN) <= 1
(r.rxAckN - lastAckN_i) <= txWindowSize_i
```

The ACK-number screen there is not conditional on the ACK flag. The SEQ screen
also applies to pure ACK and RST. After several lost DATA segments, a pure ACK
can legally report a next-send SEQ more than one ahead, yet fail this screen.
Likewise, valid in-order DATA with an old reverse ACK can be dropped before TX's
stale-ACK handling runs. A field whose flag is clear must not accidentally become
an admission requirement.

[Rogue Controller][rogue-controller], lines 223-244, processes ACK and BUSY
before DATA/NULL sequence classification at lines 262-329. It already separates
the two directions, but Q-03's missing ACK bounds and Q-07's incomplete structural
checks mean this ordering cannot simply be copied as the complete rule.
Its in-order/reorder queues treat DATA and NULL as sequenced units, and
`applicationTx()` at lines 345-370 filters NULL out of application delivery.

The [RUDP standalone-ACK description][rudp-format] assigns next-send SEQ to a
pure ACK. That supports treating it as information rather than a new received
unit, but does not define every RSSI admission or lifetime check.

### Recommendation

Complete RX-03 using a conceptual validation order:

1. Validate transport association, frame completion/integrity, length, flags,
   parameter/profile constraints, and absence of forbidden control payload.
2. Apply connection-state admission, including Q-05's handshake exceptions.
3. Classify the reverse ACK using Q-03's transmitted interval and history. Ignore
   the field when ACK is clear. Resolve an impossible ACK before committing any
   effect from that segment.
4. Apply valid reverse ACK/BUSY independently of whether otherwise valid
   out-of-order DATA/NULL is retained. Recognized stale ACKs release nothing and
   do not by themselves invalidate in-order DATA.
5. Advance receive sequencing and ACK responsibility only for permitted units.
   Never acknowledge across a gap or deliver a NULL/control header as payload.

These are behavioral dependencies, not a required pipeline architecture. Full
validation must precede externally visible effects. SURF's exposed BUSY path in
Q-06 needs attention even though its ACK path uses a receive-valid gate.

For established pure ACKs, do not require current-or-next receive SEQ and do not
advance the receive frontier. Continue to require valid reverse ACK classification
and the selected transport/lifetime assumptions. An ACK-only keepalive after
lost DATA must remain useful to Q-06.

Permit either discard or bounded retention of a NULL beyond a gap, as for DATA.
It cannot skip the gap or be acknowledged beyond unaccepted predecessors.
Specify duplicate response for already-covered NULL/DATA separately from units
still waiting for acknowledgment responsibility.

RST needs its own range. A sender with several lost DATA segments can legitimately
send RST at a later next-send SEQ. Requiring current-or-next is too restrictive,
but accepting every checksum-valid RST can admit a stale reset. Derive the
permitted range/history from Q-03 and Q-05, including opening-state resets. Do
not pick a numeric range without that analysis. Prefer discarding a segment with
an impossible reverse ACK before honoring its RST, unless the selected ACK error
policy itself terminates the connection.

### Evidence needed to resolve it

Use a matrix covering segment kind, connection state, forward sequence class,
reverse ACK class, BUSY, and structural validity. Start with pure ACK several
SEQ values ahead after loss, in-order DATA with stale ACK, valid reverse ACK on
discarded out-of-order DATA, NULL behind a gap, ACK-clear with arbitrary ACK
bytes, and RST after multiple lost DATA units. Check retained send entries,
receive frontier, ACK responsibility, delivery, pressure, and liveness separately.
Repeat at wrap and history boundaries from Q-03. This is part of design task 1.

## Q-09: Connection identifier semantics

### Question

Does each endpoint choose its own identifier or echo the peer? Must it be unique?
What should a receiver validate or retain, and what protection can it provide?

### Standards and implementation evidence

The [archived RSSI page][rssi-history] asks each endpoint to transmit an identifier
unique among current RSSI connections and save the received value, while labeling
the field negotiable. That leaves the selection/echo procedure insufficiently
defined.

The [RUDP draft][rudp-format] assigns unique local identifiers, saves the peer's
value, and echoes that saved value during auto-reset. RSSI's archived differences
explicitly remove auto-reset and transfer-state functionality. The inherited
field therefore cannot be assumed to retain those mechanisms.

[RssiHeaderReg][surf-header], lines 137-140, transmits all 32 bits in network
order. [RssiRxFsm][surf-rx], line 478, captures all 32. In the normal server path,
[RssiConnFsm][surf-conn] copies the received parameter record at line 385 and
changes capacity fields, so it echoes the client's identifier. The counterproposal
path instead copies local parameters at line 378. A client adopts the returned
record at line 287. The inspected matching checks do not require identifier
equality or uniqueness.

[Rogue Controller][rogue-controller], lines 867 and 899, supplies `locConnId_`
for both SYN and SYN+ACK. Its constructor sets that value to `0x12345678`, and
`remConnId_` appears only in initialization in this source file. However,
[Header][rogue-header], lines 148 and 199, reads and writes only `data[18]`.
The header is first zeroed, so the other three wire bytes remain zero on transmit.
This is a codec difference, not evidence that the protocol identifier is one byte.

Ordinary DATA has no identifier field. Even a correctly encoded unique identifier
cannot distinguish old DATA after sequence reuse. It also supplies no
authentication. Those limits are independent of the preferred echo convention.

### Recommendation

Prefer stable, opaque 32-bit metadata for an opening exchange. Allow a server
either to supply its own value or echo the client's. Do not require equality
between peers or global uniqueness as an admission condition. This accommodates
the observed selection conventions while making their limited meaning explicit.
It deliberately relaxes the historical uniqueness statement and therefore needs
an explicit decision.

Retain the received identifier with the opening context for Q-05 retry matching
and diagnostics. An endpoint must repeat its selected value on retries of that
same exchange. Do not switch between echo and local values halfway through an
attempt, or treat a different identifier as permission to replace live state.
Correct four-byte encoding remains required regardless of semantic choice.

If the authors intended stronger connection matching, specify precisely which
SYN checks use identifiers and how uniqueness is generated and scoped. Keep
that claim limited to handshake identification. Isolation of ordinary traffic
still requires Q-03's transport/lifetime contract or a future format change.

### Evidence needed to resolve it

Confirm whether any deployment uses identifiers for admission, diagnostics, or
recovery beyond the inspected paths. Test independent and echoed values in both
roles, retry stability, mismatched repeated SYN+ACK, zero, all-ones, and values
with four distinct nonzero bytes. A real Rogue codec test is needed to verify
the source-derived truncation. A test that compares only the first wire byte
cannot qualify the specified encoding.

## Work order and validation

The explorations are recorded. Protocol decisions and behavioral validation are
still outstanding. Obtain the Q-01/Q-02 author input while working through the
Q-03/Q-08 admission model. Then complete Q-06 timing and Q-05 handshake recovery,
coordinating their budgets with Q-04. Q-07 and Q-09 can be reviewed alongside
those tasks but must feed their field-validation and retry-matching rules.

For each accepted decision, update its normative rule, a distinguishing worked
example, the question register, and the verification map. Preserve the distinction
between adopting a contract and demonstrating that SURF or Rogue implements it.
Documentation validation passed for 67 local link uses across the three planning
documents, all nine question headings, code fences, prose punctuation, and
whitespace. Behavioral validation remains future work. No question is closed by
recording a recommendation here.

[surf-conn]: ../../../protocols/rssi/v1/rtl/RssiConnFsm.vhd
[surf-rx]: ../../../protocols/rssi/v1/rtl/RssiRxFsm.vhd
[surf-tx]: ../../../protocols/rssi/v1/rtl/RssiTxFsm.vhd
[surf-header]: ../../../protocols/rssi/v1/rtl/RssiHeaderReg.vhd
[surf-monitor]: ../../../protocols/rssi/v1/rtl/RssiMonitor.vhd
[surf-core]: ../../../protocols/rssi/v1/rtl/RssiCore.vhd
[surf-rx-test]: ../../../tests/protocols/rssi/test_RssiRxFsm.py
[surf-conn-test]: ../../../tests/protocols/rssi/test_RssiConnFsm.py
[rogue-header]: https://github.com/slaclab/rogue/blob/11836b029963054c345b5827f31d962a56890742/src/rogue/protocols/rssi/Header.cpp
[rogue-controller]: https://github.com/slaclab/rogue/blob/11836b029963054c345b5827f31d962a56890742/src/rogue/protocols/rssi/Controller.cpp
[rssi-history]: ../../../protocols/rssi/references/confluence/reliable-slac-streaming-protocol-rssi.html
[rudp-format]: https://datatracker.ietf.org/doc/html/draft-ietf-sigtran-reliable-udp-00#section-1.3
