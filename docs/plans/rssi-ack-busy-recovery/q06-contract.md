# Q-06 recovery contract and evaluation

This completes the existing candidate into a concrete, reviewable contract.
It is an implementation target, not a claim that either endpoint implements it.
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
   This is the Q-04 candidate dependency, not the existing RTL resend counter.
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

- SURF monitor: accepted-BUSY retention is implemented locally and passes its
  unit and five core scenarios, including short header TKEEP, EOFE, invalid
  reverse ACK, oversized DATA and out-of-order DATA in both retained states.
  The final default suite passes; truncated DATA and hardware checks remain pending.
- SURF retry budget: the old monitor reset its count on every valid ACK. A
  directed test with limit 2 observed 13 resend requests without closure
  (`/tmp/rssi-q06-retry-budget-baseline.log`). TX now retains additional-retry
  counts per occupied slot; unchanged/partial ACKs and BUSY waiting do not
  replenish them. Default leaf and seven full-core cases pass. The same limit-2
  core case fails against pre-fix RTL because unchanged ACKs prevent exhaustion
  (`/tmp/rssi-budget-core-baseline.log`). Periodic refresh remains disabled.
  Shared retry scheduling still needs service-bound qualification under
  outgoing DATA/NULL activity.
- SURF monitor: retirement now uses the actual ACK snapshot, but pressure
  transition servicing needs an equivalent captured-BUSY contract.
- Current timer subdivision needs repair: SURF divides samples-per-time-unit
  by three before multiplying the selected NULL timeout; one sample per unit
  gives zero. Rogue divides the integer timer field before conversion, so small
  fields lose their fractional interval. Neither establishes the specified
  convert-then-subdivide and minimum-tick behavior.
- SURF client: no receive-silence timeout in the current monitor client branch.
  Add independent receive timing; do not reuse transmit-idle timing.
- SURF TX: NULL is inhibited by outstanding traffic, so client keepalive needs
  an ACK-only fallback in that state. The Rogue NULL-credit repair alone does
  not implement this for an RTL client.
- Rogue: per-header budgets exist, but counts include original transmission;
  Q-04's additional-retry interpretation must be reconciled separately. Peer
  receive-silence tracking and transition-only retry resumption are also needed.
- Rogue: BUSY is updated after checksum verification but before DATA sequence
  classification; full RX-03 admission requires a wider review than the RTL
  monitor latch. Do not claim both endpoints conform based on checksum tests.

## Acceptance and next implementation slices

1. Complete RX-03 retained-BUSY tests: bad checksum, invalid reverse ACK, short
   header, EOFE, oversized/truncated DATA, valid assert/release, disconnect/reset.
2. Implement ACK-04 request retention and coverage: covered vs retained duplicate,
   ordinary/wrapping SEQ, repeated duplicates, held headers, reset, exactly-once
   payload and response deadline. Keep unknown-old admission separate.
3. Fix retry-budget refresh and establish actual service bounds; exercise limits
   1 and 2, duplicate ACK traffic and partial progress. Do not count BUSY waiting
   as a retry, or erase survivor budgets on a partial ACK.
4. Implement timed status plus both-role silence detection, including transition
   snapshots and RTL-client ACK fallback. Exercise the worked exchange with a
   peer model that actually loses the release and retains exhausted credit.
5. Repeat losses, delay stale BUSY behind clear, run simultaneous pressure,
   verify no ACK feedback, and prove timeout under one-way silence.
6. Validate native Rogue, GHDL, then actual paired endpoints and hardware. Tests
   of separate endpoint models do not establish deployed interoperability.

This contract resolves the candidate mechanism and nominal scheduling choices.
Implementation conformance, service bounds on target systems, and the related
Q-03/Q-04/Q-08 classification/budget work remain explicit release gates.
