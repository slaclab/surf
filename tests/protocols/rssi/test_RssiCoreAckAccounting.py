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
# - Purpose: An outgoing header retires only the cumulative ACK it encodes.
#   Receive progress during construction must still cause a later ACK.
# - DUT: Production server core, checksum, monitor, RAM and FIFOs, with the
#   independent wire peer and SSI bench shared by the BUSY/recovery tests.
# - Sweep: Peer DATA offsets around server DATA construction; sequence wrap;
#   sustained transport backpressure during a DATA header; reset/close there;
#   a delivered duplicate arriving after a held header captured its snapshot.
# - Checks: Exact payload/framing in both directions, header checksum, final
#   cumulative ACK coverage, continuous connection and stable stalled beats.
#   Internal strobes establish that the intended overlap/stall occurred;
#   expected ACK values come from accepted peer traffic, not DUT registers.
# - Timing: One timeout unit per clock. The 64-clock ACK budget includes the
#   checksum/FIFO pipeline and is below the 256-clock retransmission timer.
#   Reuse falling-edge sources and post-TPD status sampling. TB owns lifetime
#   tasks and finite producers are awaited before each scenario finishes.

import cocotb
import pytest
from cocotb.triggers import RisingEdge

from tests.common.regression_utils import (
    cancel_and_join_tasks, cocotb_filtered_env, run_surf_vhdl_test,
)
from tests.protocols.rssi.rssi_test_utils import RSSI_FLAG_ACK, RSSI_FLAG_RST, build_ack_header
from tests.protocols.rssi.test_RssiCoreAckRecovery import application_word
from tests.protocols.rssi.test_RssiCoreBusy import TB, CLIENT_SEQUENCE, PARAMETERS
from tests.protocols.rssi.test_RssiCoreRxWindow import segment
from tests.protocols.ssi.ssi_test_utils import FlatSsiEndpoint, SsiBeat


# Use the eight-word FIFO pause threshold to hold the fourth DATA header
# while staying inside the negotiated four outstanding slots.
ACCOUNTING_PARAMETERS = {**PARAMETERS, "SEGMENT_ADDR_SIZE_G": 4}
STALLED_LENGTHS = (4, 4, 3, 1)


def payload(frame, words=4):
    return [SsiBeat(data=0xAC00_0000 | (frame << 8) | i,
                    keep=0xFF, sof=int(i == 0), last=int(i == words - 1))
            for i in range(words)]


def check_data(frame, sequence, expected):
    _, header, beats = frame
    assert header.flags == RSSI_FLAG_ACK and header.sequence == sequence, header
    assert len(beats) == len(expected) + 1
    assert beats[0].sof and not beats[0].last
    assert beats[1:] == [SsiBeat(data=b.data, keep=b.keep, sof=0, last=b.last) for b in expected]


class AccountingTB(TB):
    def __init__(self, dut):
        super().__init__(dut)
        self.header_overlaps = []

    async def start(self):
        await super().start()
        self.tasks.append(cocotb.start_soon(self.observe_accounting()))
        self.tasks.append(cocotb.start_soon(self.check_transport_stability()))

    async def observe_accounting(self):
        """Lifetime agent: record DATA-header RX progress until TB cleanup."""
        previous = int(self.dut.u_server.s_rxlastseqn.value)
        while True:
            await self.cycle()
            core = self.dut.u_server
            current = int(core.s_rxlastseqn.value)
            if int(core.s_dataheadst.value) and current != previous:
                self.header_overlaps.append((self.tick, previous, current))
            previous = current

    async def check_transport_stability(self):
        """Lifetime agent: assert stalled wire beat stability until TB cleanup."""
        stalled = None
        while True:
            await RisingEdge(self.clk)
            if int(self.dut.axisRst.value):
                stalled = None
            else:
                valid = int(self.dut.srvMTspTValid.value)
                if stalled is not None:
                    assert valid and self.output.snapshot() == stalled, "Unstable stalled transport beat"
                stalled = self.output.snapshot() if valid and not int(self.dut.srvMTspTReady.value) else None


@cocotb.test(timeout_time=100, timeout_unit="us")
@cocotb.parametrize(base=[CLIENT_SEQUENCE, 254])
async def piggyback_phase(dut, base):
    tb = AccountingTB(dut)
    try:
        await tb.start()
        server_seq = await tb.connect(client_sequence=base)
        peer_seq = base
        expected_app = []
        missing = []
        for offset in range(16):
            start = len(tb.wire_history)
            peer_seq = (peer_seq + 1) & 255
            outgoing = payload(offset)
            producer = cocotb.start_soon(tb.send(FlatSsiEndpoint(dut, prefix="srvSApp"), outgoing))
            tb.tasks.append(producer)
            await tb.cycle(offset + 1)
            await tb.send(tb.peer, segment(peer_seq, (server_seq - 1) & 255, 1))
            await producer
            await tb.cycle(64)
            expected_app.append(application_word(peer_seq))
            assert tb.received_app == expected_app
            frames = tb.wire_history[start:]
            data_frames = [frame for frame in frames if len(frame[2]) > 1]
            assert len(data_frames) == 1, (offset, frames)
            check_data(data_frames[0], server_seq, outgoing)
            assert all(header.flags == RSSI_FLAG_ACK for _, header, _ in frames)
            if frames[-1][1].acknowledge != peer_seq:
                missing.append(offset)
            dut._log.info("offset=%d peer=%d ACKs=%s", offset, peer_seq,
                          [(header.acknowledge, len(beats)) for _, header, beats in frames])
            await tb.send_header(build_ack_header(sequence=(peer_seq + 1) & 255, acknowledge=server_seq))
            await tb.cycle(32)
            server_seq = (server_seq + 1) & 255
        assert tb.header_overlaps, "Sweep did not advance RX during a DATA header"
        assert not missing, f"Missing piggyback/follow-up ACK with offsets {missing}"
    finally:
        await cancel_and_join_tasks(tb.tasks)


async def stall_data_header(tb):
    tb.dut.srvMTspTReady.value = 0
    source = FlatSsiEndpoint(tb.dut, prefix="srvSApp")
    # Fourteen words (including headers) precede the fourth header. The
    # three-word third payload ends at the pause boundary rather than leaving
    # the TX FSM stalled in a payload, where the header strobe is already low.
    await tb.send(source, [beat for frame, words in enumerate(STALLED_LENGTHS)
                           for beat in payload(frame, words)])
    held = 0
    for _ in range(128):
        await tb.cycle()
        held = held + 1 if int(tb.dut.u_server.s_dataheadst.value) else 0
        if held == 16:
            break
    else:
        raise AssertionError(f"Transport pressure did not hold a DATA header; "
                             f"TX state={int(tb.dut.u_server.s_txtspstate.value):02x}, "
                             f"FIFO words={int(tb.dut.u_server.tspfifoout_inst.fifowrcount.value)}")
    assert int(tb.dut.srvMTspTValid.value), "No stalled wire beat"


@cocotb.test(timeout_time=30, timeout_unit="us")
async def stalled_piggyback_preserves_new_ack(dut):
    tb = AccountingTB(dut)
    try:
        await tb.start()
        server_seq = await tb.connect(client_sequence=254)
        start = len(tb.wire_history)
        await stall_data_header(tb)
        await tb.send(tb.peer, segment(255, (server_seq - 1) & 255, 1) +
                      segment(0, (server_seq - 1) & 255, 1))
        await tb.cycle(32)
        assert tb.received_app == [application_word(255), application_word(0)]
        assert not tb.wire_history[start:], "Transport accepted a beat while stalled"
        assert int(dut.u_server.s_dataheadst.value), "Header completed without transport space"
        assert tb.header_overlaps, "Receive progress did not overlap the held DATA header"
        dut.srvMTspTReady.value = 1
        await tb.cycle(64)
        frames = tb.wire_history[start:]
        data_frames = [frame for frame in frames if len(frame[2]) > 1]
        assert len(data_frames) == 4, frames
        for i, frame in enumerate(data_frames):
            check_data(frame, (server_seq + i) & 255, payload(i, STALLED_LENGTHS[i]))
            assert frame[1].acknowledge == 254, "Held header changed its ACK snapshot"
        assert frames[-1][1].acknowledge == 0, "New RX progress was retired by a stale held header"
        await tb.send_header(build_ack_header(sequence=1, acknowledge=(server_seq + 3) & 255))
        start = len(tb.wire_history)
        await tb.cycle(PARAMETERS["RETRANS_TOUT_G"] + 64)
        assert len(tb.wire_history) == start, "Traffic continued after all ACKs were exchanged"
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=30, timeout_unit="us")
@cocotb.parametrize(boundary=["reset", "close"])
async def restart_during_header_discards_old_ack(dut, boundary):
    tb = AccountingTB(dut)
    try:
        await tb.start()
        server_seq = await tb.connect(client_sequence=254)
        await stall_data_header(tb)
        await tb.send(tb.peer, segment(255, (server_seq - 1) & 255, 1))
        await tb.cycle(24)
        assert tb.received_app == [application_word(255)]
        assert int(dut.u_server.s_dataheadst.value)
        tb.require_connected = False
        if boundary == "reset":
            # No old wire beat has been accepted. Restart the owned bench tasks
            # and assert the real core/FIFO reset before releasing transport.
            await cancel_and_join_tasks(tb.tasks)
            tb = AccountingTB(dut)
            await tb.start()
            expected = []
        else:
            # Request close while the header is still held, then allow the
            # old transmission and RST to complete before negotiating anew.
            start = len(tb.wire_history)
            dut.srvOpen_i.value = 0
            dut.srvClose_i.value = 1
            await tb.cycle(4)
            dut.srvMTspTReady.value = 1
            for _ in range(128):
                await tb.cycle()
                frames = tb.wire_history[start:]
                if frames and frames[-1][1].flags == RSSI_FLAG_RST and not int(dut.srvConnected_o.value):
                    break
            else:
                raise AssertionError("Close did not finish after releasing the held header")
            assert len(frames[-1][2]) == 1
            assert all(header.flags == RSSI_FLAG_ACK for _, header, _ in frames[:-1])
            tb.frames.clear()
            dut.srvClose_i.value = 0
            await tb.cycle(32)
            assert not tb.frames and not int(dut.srvConnected_o.value)
            expected = [application_word(255)]
        server_seq = await tb.connect(client_sequence=73)
        start = len(tb.wire_history)
        await tb.send(tb.peer, segment(74, (server_seq - 1) & 255, 1) +
                      segment(75, (server_seq - 1) & 255, 1))
        await tb.cycle(64)
        assert tb.received_app == expected + [application_word(74), application_word(75)]
        frames = tb.wire_history[start:]
        assert frames and frames[-1][1].acknowledge == 75
        assert all(len(beats) == 1 and header.flags == RSSI_FLAG_ACK and
                   header.acknowledge in (74, 75) for _, header, beats in frames)
    finally:
        await cancel_and_join_tasks(tb.tasks)


@pytest.mark.parametrize("selector", ["piggyback_phase", "stalled_piggyback", "restart_during_header", "stalled_duplicate"])
def test_RssiCoreAckAccounting(selector):
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.rssicoreintegrationwrapper", parameters=ACCOUNTING_PARAMETERS,
        extra_env=cocotb_filtered_env(ACCOUNTING_PARAMETERS, selector),
    )


@cocotb.test(timeout_time=30, timeout_unit="us")
async def stalled_duplicate_requires_later_header(dut):
    tb = AccountingTB(dut)
    try:
        await tb.start()
        server_seq = await tb.connect(client_sequence=254)
        packet = segment(255, (server_seq - 1) & 255, 1)
        await tb.send(tb.peer, packet)
        await tb.cycle(64)
        assert tb.received_app == [application_word(255)]
        assert tb.wire_history[-1][1].acknowledge == 255
        start = len(tb.wire_history)
        await stall_data_header(tb)
        for _ in range(3):
            await tb.send(tb.peer, packet)
            await tb.cycle(12)
            assert int(dut.u_server.s_dataheadst.value)
        assert not tb.wire_history[start:]
        dut.srvMTspTReady.value = 1
        await tb.cycle(64)
        frames = tb.wire_history[start:]
        data = [frame for frame in frames if len(frame[2]) > 1]
        assert len(data) == 4
        for index, frame in enumerate(data):
            check_data(frame, (server_seq + index) & 255, payload(index, STALLED_LENGTHS[index]))
        assert all(h.acknowledge == 255 for _, h, _ in frames)
        assert len(frames[-1][2]) == 1, "Held header erased replacement request"
        assert frames[-1][0] > data[-1][0]
        assert tb.received_app == [application_word(255)], "Duplicate delivered twice"
    finally:
        await cancel_and_join_tasks(tb.tasks)
