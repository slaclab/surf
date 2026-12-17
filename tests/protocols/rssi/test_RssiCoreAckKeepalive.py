#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------

# Test methodology:
# - Sweep: Four-slot server, ordinary and wrapping peer SEQs, with/without a
#   missing DATA within the outstanding window; pure ACK and ACK+BUSY.
# - Stimulus: Independent wire peer fills the application FIFO, exhausts its
#   four sequence credits, and sends only ACK keepalives using next-send SEQ.
#   Separately acknowledge server DATA across a forward gap, reject malformed
#   controls, replay the missing window, and finally make the peer silent.
# - Checks: Continuous connection across four NULL periods, exact valid/drop
#   deltas, reverse TX window release, no forward SEQ advance or slot/payload
#   creation by ACK, BUSY release and exactly-once SSI delivery after replay.
#   After reverse credit retires, only valid periodic ACK-only status is legal;
#   no DATA retry or sequence-consuming control may remain.
# - Timing: Production checksum, RX/TX, monitor, connection logic and FIFOs.
#   One timeout unit per clock; inherited TB owns clock/collect tasks, checks
#   stalled application stability and samples accepted SSI handshakes.
#   This validates draft Q-06/Q-08 admission, not a real Rogue/UDP endpoint.

from dataclasses import replace

import cocotb

from tests.common.regression_utils import (
    cancel_and_join_tasks, cocotb_filtered_env, run_surf_vhdl_test,
)
from tests.protocols.rssi.rssi_test_utils import (
    RSSI_FLAG_ACK, build_ack_header, build_null_header, build_rst_header, stream_words_from_header,
)
from tests.protocols.rssi.test_RssiCoreBusy import PARAMETERS as BUSY_PARAMETERS, TB
from tests.protocols.rssi.test_RssiCoreRxWindow import segment
from tests.protocols.ssi.ssi_test_utils import FlatSsiEndpoint, SsiBeat


PARAMETERS = {**BUSY_PARAMETERS, "NULL_TOUT_G": 1024}


def counters(dut):
    return (int(dut.u_server.s_validcntreg.value),
            int(dut.u_server.s_dropcntreg.value))


def control(header):
    return SsiBeat(data=stream_words_from_header(header)[0], keep=255, sof=1, last=1)


async def check_admission(tb, beats, accepted):
    before = counters(tb.dut)
    await tb.send(tb.peer, beats)
    await tb.cycle(24)
    after = counters(tb.dut)
    delta = tuple(b - a for a, b in zip(before, after))
    assert delta == ((1, 0) if accepted else (0, 1)), (accepted, delta)


@cocotb.test(timeout_time=50, timeout_unit="us")
@cocotb.parametrize(base=[32, 252])
async def ahead_ack_releases_reverse_window(dut, base):
    tb = TB(dut, null_timeout=PARAMETERS["NULL_TOUT_G"])
    try:
        await tb.start()
        server_next = await tb.connect(client_sequence=base)
        ack = (server_next - 1) & 255
        # A lost forward DATA leaves a gap. Its successor remains inadmissible.
        await check_admission(tb, segment((base + 2) & 255, ack, 1), False)
        app = FlatSsiEndpoint(dut, prefix="srvSApp")
        for index in range(4):
            payload = SsiBeat(data=0xACC0 + index, keep=255, sof=1, last=1)
            await tb.send(app, [payload])
            header, beats = await tb.receive()
            assert header.sequence == (server_next + index) & 255
            assert beats[1:] == [replace(payload, sof=0)]
        assert not int(dut.u_server.s_txbufferempty.value)

        # ACK next-send SEQ is five beyond received SEQ. It frees reverse
        # credits without allocating a forward slot or changing forward ACK.
        ack = (server_next + 3) & 255
        keepalive = control(build_ack_header(sequence=(base + 5) & 255, acknowledge=ack))
        await check_admission(tb, [keepalive], True)
        assert int(dut.u_server.s_txbufferempty.value)
        assert int(dut.u_server.s_rxlastseqn.value) == base
        assert not tb.received_app
        # Duplicate ACKs remain acceptable, including the BUSY variant.
        await check_admission(tb, [keepalive], True)
        await check_admission(tb, [control(build_ack_header(
            sequence=(base + 5) & 255, acknowledge=ack, busy=True))], True)
        await check_admission(tb, [keepalive], True)

        # Old and out-of-range reverse ACKs still drop even for a pure ACK.
        for bad_ack in ((ack - 1) & 255, (ack + 5) & 255):
            await check_admission(tb, [control(build_ack_header(
                sequence=(base + 5) & 255, acknowledge=bad_ack))], False)
        await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 32)
        # The status deadline can expire during this observation. It may
        # produce ACK-only status, but cannot retransmit retired DATA or spend
        # another sequence credit. Check every queued frame rather than discard it.
        for header, beats in tb.frames:
            assert len(beats) == 1, "Already acknowledged server DATA was retransmitted"
            assert header.flags == RSSI_FLAG_ACK
            assert header.sequence == (server_next + 4) & 255
            assert header.acknowledge == base
        assert int(dut.u_server.s_txbufferempty.value)

        # Original missing SEQ is still available; ACK did not consume it.
        for offset in (1, 2):
            await check_admission(tb, segment((base + offset) & 255, ack, 1), True)
            await tb.cycle(64)
        expected = [SsiBeat(data=((base + i) & 255) << 8, keep=255, sof=1, last=1)
                    for i in (1, 2)]
        assert tb.received_app == expected
        assert tb.wire_history[-1][1].acknowledge == (base + 2) & 255
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=120, timeout_unit="us")
@cocotb.parametrize(base=[52, 247], lost=[False, True])
async def ack_only_full_window_keepalive(dut, base, lost):
    tb = TB(dut, null_timeout=PARAMETERS["NULL_TOUT_G"])
    try:
        await tb.start()
        ack = (await tb.connect(client_sequence=(base - 1) & 255) - 1) & 255
        dut.srvMAppTReady.value = 0

        def seq(index):
            return (base + index) & 255

        # Five acknowledged DATA fill the output FIFO. The next DATA begins
        # delivery and raises pause, retaining its slot until the sink drains.
        # Four DATA consume all sender credits; lose the second of these so
        # later arrivals are out-of-order while real local BUSY remains high.
        for index in range(9):
            if lost and index == 6:
                continue
            await check_admission(tb, segment(seq(index), ack, 4), not (lost and index > 6))
            await tb.cycle(24)
        await tb.cycle(32)
        assert not tb.received_app
        assert int(dut.u_server.s_rxlastseqn.value) == seq(4)
        assert int(dut.u_server.s_localbusy.value)
        assert tb.wire_history[-1][1].busy

        # Use next-send SEQ without consuming it. Deliberately defer counter
        # assertions until after the long hold so the baseline demonstrates
        # receive-liveness failure, independently of the short admission test.
        before = counters(dut)
        start = tb.tick
        history = len(tb.wire_history)
        dut._log.info("Hold BUSY after SEQ %d; next-send=%d, lost DATA=%s",
                      seq(4), seq(9), lost)
        for index in range(16):
            await tb.send_header(build_ack_header(
                sequence=seq(9), acknowledge=ack, busy=bool(index % 2),
            ))
            await tb.cycle(PARAMETERS["NULL_TOUT_G"] // 4)
            assert int(dut.u_server.s_rxlastseqn.value) == seq(4)
            assert not tb.received_app
            if (index + 1) % 4 == 0:
                dut._log.info("Completed %d NULL periods with ACK-only keepalive", (index + 1) // 4)
        assert tb.tick - start >= 4 * PARAMETERS["NULL_TOUT_G"]
        after = counters(dut)
        assert after == (before[0] + 16, before[1])
        for _, header, beats in tb.wire_history[history:]:
            assert header.busy and header.acknowledge == seq(4) and len(beats) == 1

        # Release the sink and retry using the original SEQs. With loss,
        # this fills the hole; otherwise duplicates must not create payload.
        dut.srvMAppTReady.value = 1
        await tb.cycle(128)
        for index in range(5, 9):
            await tb.send(tb.peer, segment(seq(index), ack, 4))
            await tb.cycle(64)
        # Observe returned credit before sending a new sequenced NULL.
        # Lost final ACK/release repair is covered by the dedicated recovery tests.
        returned_credit = tb.wire_history[-1][1]
        assert not returned_credit.busy and returned_credit.acknowledge == seq(8)
        await tb.send_header(build_null_header(sequence=seq(9), acknowledge=ack))
        await tb.cycle(64)
        expected = [SsiBeat(data=(seq(index) << 8) | word, keep=255,
                            sof=int(word == 0), last=int(word == 3))
                    for index in range(9) for word in range(4)]
        assert tb.received_app == expected
        assert int(dut.u_server.s_rxlastseqn.value) == seq(9)
        release = tb.wire_history[-1][1]
        assert release.ack and not release.busy and release.acknowledge == seq(9)

        # ACK-only keepalive must not disable the receive-liveness timeout.
        tb.require_connected = False
        for _ in range(PARAMETERS["NULL_TOUT_G"] + 64):
            await tb.cycle()
            if not int(dut.srvConnected_o.value):
                break
        else:
            raise AssertionError("Silent peer did not trigger the NULL timeout")
        await tb.cycle(2)
        assert int(dut.srvStatusReg_o.value) & (1 << 2)
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=40, timeout_unit="us")
async def malformed_ack_does_not_bypass_admission(dut):
    tb = TB(dut, null_timeout=PARAMETERS["NULL_TOUT_G"])
    try:
        await tb.start()
        base = 254
        ack = (await tb.connect(client_sequence=base) - 1) & 255
        for offset in (1, 5):
            sequence = (base + offset) & 255
            header = build_ack_header(sequence=sequence, acknowledge=ack)
            good = control(header)
            invalid = [
                [control(header[:-1] + bytes([header[-1] ^ 1]))],
                [replace(good, keep=0x7F)],
                [replace(good, eofe=1)],
            ]
            if offset == 5:
                # Header EOF distinguishes ACK from DATA. Appended DATA and
                # sequence-consuming control flags must keep the SEQ gate.
                invalid.extend([
                    segment(sequence, ack, 1),
                    [control(build_null_header(sequence=sequence, acknowledge=ack))],
                    [control(build_rst_header(sequence=sequence, acknowledge=ack))],
                ])
            for beats in invalid:
                await check_admission(tb, beats, False)
                assert int(dut.u_server.s_rxlastseqn.value) == base
                assert not tb.received_app
                # Every rejection is followed by valid ACK to prove recovery.
                await check_admission(tb, [good], True)
        await check_admission(tb, segment(255, ack, 1), True)
        await tb.cycle(64)
        assert tb.received_app == [SsiBeat(data=255 << 8, keep=255, sof=1, last=1)]
    finally:
        await cancel_and_join_tasks(tb.tasks)


def test_RssiCoreAckKeepalive():
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.rssicoreintegrationwrapper", parameters=PARAMETERS,
        extra_env=cocotb_filtered_env(PARAMETERS, ".*"),
    )
