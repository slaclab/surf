# RSSI protocol review questions

These are unresolved choices in the [v1 draft](rssi-v1.md). They concern
externally observable protocol behavior. They do not describe particular
implementations or excuse an endpoint from the requirements already stated.

## Q-01: Checksum-disabled operation

Define the transmitted checksum field when CHK=0 and how a SYN is validated
before the CHK agreement exists. Until those rules are complete, the draft's
defined operating mode uses CHK=1.

## Q-02: Asymmetric capacity negotiation

Decide whether each direction retains a distinct receiver-advertised window
and maximum payload size, or the handshake selects common limits. Specify
exactly which fields a server may reduce and how a client confirms them.
Limits must be byte counts independent of storage alignment, and no sender
may exceed its peer's receive capacity.

## Q-03: Sequence window and packet lifetime

Define the maximum usable window and the history needed to distinguish an
old ACK from an impossible future ACK across the 256-value sequence cycle.
Specify drop-versus-close handling for impossible ACKs. Establish the packet
lifetime or connection-draining assumption needed to avoid accepting delayed
old DATA after reconnect or sequence reuse; the SYN-only connection ID does
not tag each DATA segment.

## Q-04: Retry and ACK counts

Define whether the retransmission limit counts retries or total transmissions,
whether it is per segment or per resend round, and which ACK events reset it.
Settle whether zero means unlimited retries and whether cumulative ACK count
zero means immediate acknowledgment. The current draft uses nonzero counts
without claiming that these detailed counting rules are resolved.

## Q-05: Reset modifiers and handshake recovery

Define the complete accepted RST flag combinations, including ACK and BUSY.
Specify when each role considers the connection established and its response
to repeated SYN, a lost final ACK, or a new SYN during an active connection.
Retries must preserve sequence identity and cannot deliver application data
under an unestablished connection.

## Q-06: BUSY release and timer resumption

Set a bound for communicating BUSY release, including when neither side has
application traffic. Define timer resumption after BUSY clears and recovery
when BUSY refresh or release traffic is lost. Preserve both bounded recovery
and the ability to tolerate a slow receiver without spurious retry exhaustion.

## Q-07: Reserved fields

Specify whether receivers ignore or reject nonzero reserved flag bits and
header fields. Senders clear them, and receivers cannot treat them as an
unnegotiated extension. EACK remains unsupported regardless of this decision.
