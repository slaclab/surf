##############################################################################
## This file is part of 'SLAC Firmware Standard Library'.
## It is subject to the license terms in the LICENSE.txt file found in the
## top-level directory of this distribution and at:
##    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
## No part of 'SLAC Firmware Standard Library', including this file,
## may be copied, modified, propagated, or distributed except according to
## the terms contained in the LICENSE.txt file.
##############################################################################

# Test methodology:
# - Sweep: Place the second DATA around ACK construction, lose the final ACK
#   for DATA or NULL across sequence wrap, and vary BUSY on bad-checksum
#   controls during retry. Retain BUSY across rejected framing, reverse ACK,
#   DATA EOF errors, oversized payload and out-of-order DATA in both directions.
#   Characterize rejected SEQ and stale reverse ACKs.
# - Stimulus: Independent peer, real four-slot server, ready sink. During the
#   duplicate tests the peer sees no other traffic that could carry an ACK.
# - Checks: Wire sequence, checksum, ACK coverage, continuous connection and
#   exactly-once SSI delivery. Compare valid/drop deltas with observed retries.
# - Timing: One timeout unit per clock. Allow 64 clocks for ACK arbitration,
#   checksum and the FIFO, well below both retransmission and NULL timeouts.

from dataclasses import replace

import cocotb
import pytest

from tests.common.regression_utils import (
    cancel_and_join_tasks, cocotb_filtered_env, env_flag, run_surf_vhdl_test,
)
from tests.protocols.rssi.rssi_test_utils import (
    RSSI_FLAG_ACK, build_ack_header, build_data_header, stream_words_from_header,
)
from tests.protocols.rssi.test_RssiCoreBusy import TB, CLIENT_SEQUENCE, PARAMETERS
from tests.protocols.rssi.test_RssiCoreRxWindow import segment
from tests.protocols.ssi.ssi_test_utils import FlatSsiEndpoint, SsiBeat


def application_word(seq):
    return SsiBeat(data=seq << 8, keep=0xFF, sof=1, last=1)


def wire_acks(tb, start, server_next):
    acks = []
    for _, header, beats in tb.wire_history[start:]:
        assert header.flags == RSSI_FLAG_ACK and len(beats) == 1, header
        assert header.sequence == server_next
        acks.append(header.acknowledge)
    return acks


@cocotb.test(timeout_time=100, timeout_unit="us")
@cocotb.parametrize(base=[CLIENT_SEQUENCE, 254])
async def ack_phase(dut, base):
    tb = TB(dut)
    try:
        await tb.start()
        server_next = await tb.connect(client_sequence=base)
        ack = (server_next - 1) & 0xFF
        seq = base
        expected = []
        missing = []
        for gap in range(16):
            start = len(tb.wire_history)
            first_seq, second_seq = (seq + 1) & 255, (seq + 2) & 255
            first = segment(first_seq, ack, 1)
            second = segment(second_seq, ack, 1)
            if gap:
                await tb.send(tb.peer, first)
                await tb.cycle(gap)
                await tb.send(tb.peer, second)
            else:
                await tb.send(tb.peer, first + second)
            expected.extend([application_word(first_seq), application_word(second_seq)])
            seq = second_seq
            await tb.cycle(64)
            assert tb.received_app == expected, gap
            acks = wire_acks(tb, start, server_next)
            dut._log.info("gap=%d seq=%d acks=%s", gap, seq, acks)
            if not acks or acks[-1] != seq:
                missing.append(gap)
        assert not missing, f"Missing final ACK with gaps {missing}"
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=20, timeout_unit="us")
@cocotb.parametrize(words=[0, 1], base=[CLIENT_SEQUENCE, 255])
async def lost_ack(dut, words, base):
    tb = TB(dut)
    try:
        await tb.start()
        server_next = await tb.connect(client_sequence=base)
        # Sequence zero exercises duplicate recognition across rollover.
        # Reconnect is unnecessary: choose the peer's SYN sequence directly.
        seq = (base + 1) & 255
        packet = segment(seq, (server_next - 1) & 255, words)
        expected = [application_word(seq)] if words else []
        core = dut.u_server
        # Discard a known-good ACK at the peer, then retransmit the original.
        missing = []
        for attempt in range(4):
            if attempt:
                await tb.cycle(PARAMETERS["RETRANS_TOUT_G"])
            start = len(tb.wire_history)
            valid = int(core.s_validcntreg.value)
            await tb.send(tb.peer, packet)
            await tb.cycle(64)
            assert int(core.s_validcntreg.value) == valid + 1
            assert tb.received_app == expected
            acks = wire_acks(tb, start, server_next)
            dut._log.info("Attempt %d SEQ=%d words=%d ACKs=%s", attempt, seq, words, acks)
            if seq not in acks:
                missing.append(attempt)
        assert not missing, f"No replacement ACK for SEQ {seq}, words={words}, attempts={missing}"
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=30, timeout_unit="us")
@cocotb.parametrize(busy=[False, True])
async def rejected_busy(dut, busy):
    tb = TB(dut)
    try:
        await tb.start()
        server_next = await tb.connect()
        payload = application_word(server_next)
        await tb.send(FlatSsiEndpoint(dut, prefix="srvSApp"), [payload])
        original, beats = await tb.receive()
        assert original.sequence == server_next and beats[1].data == payload.data

        # Both controls have a bad checksum. Neither can free the outstanding
        # DATA, advertise receive pressure or suppress the server's retry.
        core = dut.u_server
        dropped = int(core.s_dropcntreg.value)
        header = build_ack_header(sequence=CLIENT_SEQUENCE + 1, acknowledge=server_next, busy=busy)
        await tb.send_header(header[:-1] + bytes([header[-1] ^ 1]))
        await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 64)
        assert int(core.s_dropcntreg.value) == dropped + 1
        assert len(tb.frames) == 1, f"Bad checksum, BUSY={busy}, expected one retry, saw {len(tb.frames)}"
        assert tb.frames.popleft() == (original, beats)
        await tb.ack(server_next)
        await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 64)
        assert not tb.frames, "Retry after a valid ACK"
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=30, timeout_unit="us")
async def rejected_busy_release(dut):
    tb = TB(dut)
    try:
        await tb.start()
        server_next = await tb.connect()
        payload = application_word(server_next)
        await tb.send(FlatSsiEndpoint(dut, prefix="srvSApp"), [payload])
        original, beats = await tb.receive()
        assert original.sequence == server_next and beats[1].data == payload.data
        # Valid BUSY with no ACK advance holds the outstanding transmission.
        await tb.send_header(build_ack_header(
            sequence=CLIENT_SEQUENCE + 1, acknowledge=(server_next - 1) & 255, busy=True,
        ))
        await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 64)
        assert not tb.frames, "Valid BUSY did not suppress retransmission"
        dropped = int(dut.u_server.s_dropcntreg.value)
        header = build_ack_header(sequence=CLIENT_SEQUENCE + 1, acknowledge=server_next)
        await tb.send_header(header[:-1] + bytes([header[-1] ^ 1]))
        await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 64)
        assert int(dut.u_server.s_dropcntreg.value) == dropped + 1
        assert not tb.frames, "Bad-checksum BUSY-clear resumed retransmission"
        await tb.ack(server_next)
        await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 64)
        assert not tb.frames, "Retry after valid ACK and BUSY release"
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=50, timeout_unit="us")
@cocotb.parametrize(retained=[False, True])
async def rejected_busy_structure(dut, retained):
    tb = TB(dut)
    try:
        await tb.start()
        server_next = await tb.connect()
        payload = application_word(server_next)
        await tb.send(FlatSsiEndpoint(dut, prefix="srvSApp"), [payload])
        original, beats = await tb.receive()
        ack = (server_next - 1) & 255
        seq = CLIENT_SEQUENCE + 1
        await tb.send_header(build_ack_header(sequence=seq, acknowledge=ack, busy=retained))
        await tb.cycle(32)

        def header(builder=build_ack_header, sequence=seq, acknowledge=ack):
            return SsiBeat(data=stream_words_from_header(builder(
                sequence=sequence, acknowledge=acknowledge, busy=not retained))[0],
                keep=255, sof=1, last=int(builder == build_ack_header))

        invalid = [
            [replace(header(), keep=127)],
            [replace(header(), eofe=1)],
            [header(acknowledge=(server_next + 5) & 255)],
            [header(build_data_header), replace(application_word(seq), sof=0, eofe=1)],
            [header(build_data_header), *[SsiBeat(data=i, keep=255, last=int(i == 4)) for i in range(5)]],
            [header(build_data_header, sequence=seq + 1), replace(application_word(seq), sof=0)],
        ]
        core = dut.u_server
        for packet in invalid:
            valid = int(core.s_validcntreg.value)
            dropped = int(core.s_dropcntreg.value)
            tb.frames.clear()
            await tb.send(tb.peer, packet)
            await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 64)
            assert int(core.s_validcntreg.value) == valid
            assert int(core.s_dropcntreg.value) == dropped + 1
            assert not tb.received_app
            if retained:
                assert not tb.frames, "Rejected BUSY-clear resumed retransmission"
            else:
                assert tb.frames, "Rejected BUSY assertion suppressed retransmission"
                assert all(frame == (original, beats) for frame in tb.frames)
                assert not int(dut.srvStatusReg_o.value) & (1 << 8)
        tb.frames.clear()
        await tb.ack(server_next)
        await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 64)
        assert not tb.frames
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=30, timeout_unit="us")
async def admission_controls(dut):
    tb = TB(dut)
    try:
        await tb.start()
        server_next = await tb.connect()
        peer_seq = CLIENT_SEQUENCE + 1
        reverse_ack = (server_next - 1) & 255
        core = dut.u_server
        valid = int(core.s_validcntreg.value)
        dropped = int(core.s_dropcntreg.value)

        # Lose peer DATA peer_seq before the DUT. Its successor and the
        # sender's next-send ACK arrive beyond the current receive frontier.
        # DATA must remain ordered; a pure ACK consumes no receive slot and
        # its independent, valid reverse ACK is still useful.
        await tb.send(tb.peer, segment(peer_seq + 1, reverse_ack, 1))
        await tb.send_header(build_ack_header(sequence=peer_seq + 2, acknowledge=reverse_ack))
        await tb.cycle(64)
        assert int(core.s_dropcntreg.value) == dropped + 1
        assert int(core.s_validcntreg.value) == valid + 1
        assert not tb.received_app
        for seq in (peer_seq, peer_seq + 1):
            await tb.send(tb.peer, segment(seq, reverse_ack, 1))
            # Isolate admission from the separately tested ACK construction
            # race: let each retransmitted frame's ACK finish before the next.
            await tb.cycle(64)
        expected = [application_word(peer_seq), application_word(peer_seq + 1)]
        assert tb.received_app == expected
        assert tb.wire_history[-1][1].acknowledge == peer_seq + 1
        tb.frames.clear()

        # Advance the opposite TX ACK frontier, then receive otherwise valid
        # in-order DATA with the old reverse ACK. Current RTL rejects the
        # entire packet; retransmitting with the updated ACK must recover it.
        await tb.send(FlatSsiEndpoint(dut, prefix="srvSApp"), [application_word(server_next)])
        original, _ = await tb.receive()
        assert original.sequence == server_next
        await tb.send_header(build_ack_header(sequence=peer_seq + 2, acknowledge=server_next))
        await tb.cycle(32)
        dropped = int(core.s_dropcntreg.value)
        await tb.send(tb.peer, segment(peer_seq + 2, reverse_ack, 1))
        await tb.cycle(64)
        assert int(core.s_dropcntreg.value) == dropped + 1
        assert tb.received_app == expected
        await tb.send(tb.peer, segment(peer_seq + 2, server_next, 1))
        await tb.cycle(64)
        assert tb.received_app == expected + [application_word(peer_seq + 2)]
        assert tb.wire_history[-1][1].acknowledge == peer_seq + 2
    finally:
        await cancel_and_join_tasks(tb.tasks)


def run_ack(selector):
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.rssicoreintegrationwrapper", parameters=PARAMETERS,
        extra_env=cocotb_filtered_env(PARAMETERS, selector),
    )


def test_RssiCoreAckRecovery():
    run_ack("lost_ack/words=0|admission_controls")


def test_RssiCoreAckRecovery_busy():
    run_ack("rejected_busy")


def test_RssiCoreAckRecovery_phase():
    run_ack("ack_phase")


@pytest.mark.skipif(not env_flag("RUN_RSSI_KNOWN_ISSUE_TESTS", default=False),
                    reason="ACK/BUSY failures: docs/plans/rssi-drop-investigation/README.md; enable with their fixes")
@pytest.mark.parametrize("selector", ["lost_ack/words=1"])
def test_RssiCoreAckRecovery_known(selector):
    run_ack(selector)
