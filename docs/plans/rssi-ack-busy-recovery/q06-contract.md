# Q-06 recovery contract and evaluation

This completes the existing candidate into a concrete, reviewable contract.
It is an implementation target. SURF now implements the mechanism locally;
endpoint and service-bound qualification remain explicit below.
The user authorized developing/evaluating Q-06 on 2026-12-17. The open draft PRs
remain unchanged. Wire fields, negotiated timer units and sequence credit are
unchanged. Source: `~/surf-rssi-spec/docs/plans/rssi-spec/design-followup.md`,
task 2, and its Q-06 exploration. ACK-04 and RX-03 already supply duplicate
response and validation requirements.

## Timing definitions

Let R, A and N be the selected retransmission, cumulative-ACK and NULL timeout
intervals after multiplying their wire values by the negotiated time unit.
Let q be endpoint timer resolution. Convert the complete interval before
subdivision; do not divide the encoded integer or clock samples per unit first.

For target interval X, schedule after max(1, floor(X/q)) local ticks. This
rounds down to avoid spending the transport margin on avoidable timer rounding.
The minimum one-tick clamp is explicit: X < q cannot be met exactly. Include
that excess in the scheduling allowance; reject or decline qualification of
settings whose deadlines cannot be supported. Zero intervals are not supported.

- Clear/idle status period P0: N/3.
- BUSY status period P1: min(R/2, N/3).
- Receive silence deadline: N, independently in each direction.
- Accepted duplicate response: no later than A after the first pending event,
  subject to the declared local service bound. Subsequent duplicates do not
  restart its deadline.
- Local pressure transitions: request an update immediately; emit by A plus
  the declared local service bound. Recovery does not rely on this first update.

Each endpoint declares a bound J from timer expiry/request through arbitration,
header construction, local queueing and actual transport emission. The actual
maximum gap between status-bearing emissions is G = quantized(P) + J. An
unbounded output stall invalidates the recovery guarantee. Free-running timer
accuracy and receive scheduling belong in the measured service/delivery bounds.

## Sender and receiver rules

1. While established, both endpoints periodically advertise current BUSY and
   their valid cumulative ACK frontier. Ordinary DATA/NULL can carry status.
   Use ACK-only when no other eligible packet services the deadline; it consumes
   no sequence credit. A client may use a sequenced NULL when eligible under
   its existing keepalive rules, but never exceed credit or replace retained DATA.
2. Receive traffic does not restart the transmit-status deadline. A pure ACK
   creates no response obligation. This avoids ACK-for-ACK feedback.
3. An outgoing header services a pressure-transition obligation only if its
   captured BUSY value matches that obligation. A stale frozen header cannot
   erase a newer transition. Likewise, an ACK services only the frontier it
   actually carries. A request arriving during header construction must survive
   unless that header demonstrably covers it.
4. Start status and receive-silence timers at local establishment; stop and clear
   them at disconnect/reset. Only fully accepted peer traffic restarts receive
   silence. Local sends and rejected traffic never do. Close after N of receive
   silence, including while remotely BUSY; do not infer readiness from silence.
5. Retain peer BUSY only from fully accepted segments. BUSY=1 suppresses retry
   exhaustion attributable to pressure; it does not erase outstanding data or
   replenish its retry budget. A real accepted 1-to-0 transition grants retained
   data one fresh R interval. Subsequent BUSY=0 advertisements do not reset it.
   A retry already committed to header construction may finish; BUSY prevents
   starting further retry headers. Canceling a constructed header would lose
   its piggyback ACK under the current header-accounting interface.
6. ACK-only status without cumulative progress does not replenish retries.
   ACK progress releases covered entries; surviving entries keep their budgets.
   SURF uses per-slot budgets; its historical resend-request statistic remains
   separate. Rogue count semantics still require reconciliation.
7. ACK-04 duplicate responses are separate from status refresh. Fully validated
   recognized DATA/NULL duplicates covered by the advertised frontier request
   that frontier or a later valid one by A. Data still waiting behind application
   pressure must not be acknowledged early. Unknown old sequences remain subject
   to Q-03/Q-08 classification, not a broad new modular acceptance rule.

A local request deadline and a wire response deadline are not interchangeable.
Conformance reports must state J; increasing it cannot excuse arbitrarily late
service or make incompatible timeout settings pass.

## Loss and delay bounds

For a stable pressure state, suppose at most L consecutive current-state updates
are lost and every delivered update is accepted within D of transport emission.
A sufficient receive-liveness condition is:

    (L + 1) * G + D < N

Use a strict inequality because timeout and receive acceptance can coincide.
The first post-establishment deadline needs the same margin. Apply the condition
in both directions using the slower endpoint and its actual timer resolution.

Example: R=20 ms, A=5 ms, N=1000 ms, q=1 us, J=2 ms, D=1 ms.
P0=333.333 ms and P1=10 ms. Losing one consecutive clear update gives a maximum
accepted-update gap of 671.666 ms, below N. Two losses give 1006.999 ms and are
not guaranteed to survive. BUSY refresh gives 100 updates/second while clear
idle refresh gives approximately 3/second, before ordinary-traffic substitution.

BUSY has no freshness tag. An old BUSY=1 can arrive after a new clear, and an
old clear can arrive during renewed pressure. Do not interpret unchanged ACK or
pure-ACK SEQ as freshness. If every old advertisement has a finite maximum
remaining lifetime F after a pressure transition, stable clear is restored no
later than F + (L+1)*G + D after that transition, conservatively allowing a final
old BUSY arrival just before F. This requires the application to remain clear.
Unbounded stale replay has no recovery guarantee with this wire format.

For stronger loss tolerance, choose a shorter local refresh period that meets
the inequality, or a larger compatible N. N/3 alone is not a promise to tolerate
two consecutive losses plus real latency. Do not silently enlarge negotiated N.

## Worked full-window exchange

Use four outstanding DATA 101-104; next-send SEQ is 105. The receiver last
advertised ACK 100 and BUSY=1. The sender retains all four entries.

- While BUSY, the sender emits ACK-only keepalives at its deadline using SEQ 105.
  It sends no new NULL and no DATA retransmission against BUSY.
- The application drains. The receiver requests a clear advertisement carrying
  ACK 104. Drop this packet at the peer.
- The sender still has four entries and BUSY=1. Its only outgoing traffic remains
  ACK-only. Those keepalives refresh receiver liveness but do not solicit ACKs.
- The receiver's local status deadline emits another ACK 104/BUSY=0. Delivery
  releases all four entries. Only then may a new sequenced NULL/DATA use SEQ 105.
- If forward DATA 103 was also lost, the receiver instead advertises its actual
  frontier (at most 102). The clear enables retries after one fresh R interval;
  no ACK may jump over 103. Delivery remains exactly once.
- Reordered old BUSY may temporarily pause the sender again. Subsequent current
  status repairs that state within the stated finite-lifetime/loss bound.

Neither half of the connection may remain alive solely because it transmits.
When one peer stops sending, the other must close after N, despite its own
periodic status transmissions.

## Implementation findings and gates

- SURF retains BUSY only after full RX acceptance. Replacement DATA/NULL ACK
  requests survive old headers and retire against a new covering snapshot.
  HeaderReg also exports frozen BUSY for pressure-transition retirement.
  RX rejects short headers, malformed payload byte enables/EOFE and truncated
  DATA; unexpected SOF is preserved for the following frame.
- SURF TX retains additional-retry counts per occupied slot. Unchanged/partial
  ACKs and BUSY waiting do not replenish survivors. Limits one/two and final
  legal-retry ACKs pass directed leaf/core checks. Newer DATA can postpone the
  shared timer beyond R, but finite window credit bounds the delay under
  bounded local service and no BUSY transitions; see the
  [scheduling analysis](retry-scheduling.md). Hardware service bounds remain
  unmeasured. A committed retry now retains its RAM slot through final payload
  capture even if ACK retirement frees sequence credit.
- SURF implements periodic status, ACK-only fallback for blocked client NULL,
  and receive-silence detection in both roles. Full selected timeout values
  are multiplied before subdivision and clamped to one tick. Tests cover one
  and five clocks per unit, including nondivisible intervals. The existing
  integer conversion of `TIMEOUT_UNIT_G * CLK_FREQUENCY_G` is retained;
  fractional-clock factors remain outside current timing qualification.
- Directed wire tests cover full-window retained BUSY after lost clear, another
  periodic clear loss, missing DATA, wrap, delayed old BUSY after clear, and
  both-role silence despite local sends. Real RTL wrappers survive prolonged
  BUSY and deliver exact payloads. A two-real-core test also holds both windows
  full for 4*N, loses clear updates in both directions and checks exact drain
  for ordinary/wrapping sequence. See [validation notes](PLAN.md).
- These simulation bounds do not measure hardware J/D or establish deployed
  interoperability. Synthesized timer arithmetic, storage and timing remain
  unmeasured. No wire field supplies status freshness.
- Rogue's companion `rssi-ack-busy-recovery` branch now implements periodic
  recovery, independent receive silence, transition-only retry resumption,
  established-segment admission before BUSY/ACK effects, additional-retry
  accounting and convert-before-divide arithmetic. Native qualification is
  recorded in `~/rogue/docs/plans/rssi-ack-busy-recovery/PLAN.md`. The new
  software behavior has not been qualified against actual RTL or hardware;
  these source changes reside in Rogue R2, not in the SURF branch.

## Acceptance and remaining qualification

1. Retain RX-03 coverage for bad checksum, invalid reverse ACK, short
   header, EOFE, oversized/truncated DATA, valid assert/release, disconnect/reset.
2. Retain ACK-04 request retention and coverage: covered vs retained duplicate,
   ordinary/wrapping SEQ, repeated duplicates, held headers, reset, exactly-once
   payload and response deadline. Keep unknown-old admission separate.
3. Qualify actual retry service bounds; exercise limits
   1 and 2, duplicate ACK traffic and partial progress. Do not count BUSY waiting
   as a retry, or erase survivor budgets on a partial ACK.
4. Retain timed status plus both-role silence detection, including transition
   snapshots and RTL-client ACK fallback. Exercise the worked exchange with a
   peer model that actually loses the release and retains exhausted credit.
5. Extend directed loss/reordered-BUSY checks to simultaneous pressure;
   verify no ACK feedback, and prove timeout under one-way silence.
6. Validate native Rogue, GHDL, then actual paired endpoints and hardware. Tests
   of separate endpoint models do not establish deployed interoperability.

This contract resolves the candidate mechanism and nominal scheduling choices.
Implementation conformance, service bounds on target systems, and the related
Q-03/Q-04/Q-08 classification/budget work remain explicit release gates.
