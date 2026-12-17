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
# - Purpose: Qualify simultaneous application pressure and lost BUSY releases
#   between two production RTL endpoints, with both sender windows exhausted.
# - DUT: Existing RssiCoreIntegrationWrapper, real client/server cores, RAMs,
#   checksum engines and FIFOs. Python owns the existing transport loopback;
#   no replacement peer state machine or Rogue model is involved.
# - Stimulus: Concurrent finite application producers fill both receive paths.
#   Stall both application sinks for four receive-silence intervals, then drain
#   both while dropping each direction's initial clear burst and next refresh.
# - Checks: Wire SEQ/ACK prove four retained credits in both directions. Stable
#   pressure permits only ACK-only status at bounded cadence, with no connection
#   interruption. Drain preserves valid bytes, KEEP, LAST, SOF and EOFE exactly,
#   including partial final words, and has no trailing duplicates.
# - Parameters: Ordinary/wrapping initial SEQ, R=128, N=768 clocks. Clear loss
#   lasts 64 clocks plus one refresh; subsequent clear arrives within N under
#   this ready transport. This is a bounded simulation claim, not hardware J/D.
# - Ownership: All producers/collectors are finite and awaited; connection and
#   wire monitors plus transport agents are explicitly canceled/joined.

import cocotb
import pytest
from cocotb.triggers import RisingEdge

from tests.axi.utils import wait_sampled_ready
from tests.common.regression_utils import cancel_and_join_tasks, run_surf_vhdl_test
from tests.protocols.rssi.rssi_test_utils import parse_header, protocol_bytes_from_stream_word
from tests.protocols.rssi.test_RssiCore import TB as CoreTB
from tests.protocols.ssi.ssi_test_utils import SsiBeat, data_mask_from_keep


PARAMETERS = {
    "WINDOW_ADDR_SIZE_G": 2,
    "SEGMENT_ADDR_SIZE_G": 5,
    "MAX_NUM_OUTS_SEG_G": 4,
    "MAX_SEG_SIZE_G": 32,
    "ACK_TOUT_G": 4,
    "RETRANS_TOUT_G": 128,
    "NULL_TOUT_G": 768,
    "MAX_RETRANS_CNT_G": 4,
    "MAX_CUM_ACK_CNT_G": 1,
}
SILENCE = PARAMETERS["NULL_TOUT_G"]
BUSY_PERIOD = PARAMETERS["RETRANS_TOUT_G"] // 2


class TB(CoreTB):
    def __init__(self, dut):
        super().__init__(dut)
        self.tick = 0
        self.check_connected = False
        self.connection_errors = []
        self.clear_loss_armed = False
        self.first_clear = {}
        self.extra_clear_dropped = set()
        self.clear_drops = {side: 0 for side in ("client", "server")}
        self.emitted = {side: [] for side in ("client", "server")}
        self.delivered = {side: [] for side in ("client", "server")}

    def should_drop_transport_frame(self, *, side, beat):
        if self.clear_loss_armed and beat.sof and beat.last:
            header = parse_header(protocol_bytes_from_stream_word(beat.data))
            if header.ack and not (header.syn or header.nul or header.rst or header.busy):
                self.first_clear.setdefault(side, self.tick)
                if self.tick - self.first_clear[side] < 64:
                    self.clear_drops[side] += 1
                    return True
                if side not in self.extra_clear_dropped:
                    self.extra_clear_dropped.add(side)
                    self.clear_drops[side] += 1
                    return True
        return super().should_drop_transport_frame(side=side, beat=beat)

    async def monitor(self):
        """Lifetime agent: test-owned handshake and connection history monitor."""
        endpoints = [
            (self.clt_tsp_output, self.emitted["client"]),
            (self.srv_tsp_input, self.delivered["client"]),
            (self.srv_tsp_output, self.emitted["server"]),
            (self.clt_tsp_input, self.delivered["server"]),
        ]
        pending = [[] for _ in endpoints]
        while True:
            await RisingEdge(self.clk)
            self.tick += 1
            # Sample the handshake before registered outputs change at TPD.
            for index, (endpoint, history) in enumerate(endpoints):
                if int(endpoint._sig("TValid").value) and int(endpoint._sig("TReady").value):
                    beat = endpoint.snapshot()
                    pending[index].append(beat)
                    if beat.last:
                        frame = pending[index]
                        raw = b"".join(protocol_bytes_from_stream_word(word.data) for word in frame)
                        history.append((self.tick, parse_header(raw), frame))
                        pending[index] = []
            if self.check_connected:
                if not (int(self.dut.cltConnected_o.value) and int(self.dut.srvConnected_o.value)):
                    self.connection_errors.append((self.tick,
                        int(self.dut.cltStatusReg_o.value), int(self.dut.srvStatusReg_o.value)))

    def retained(self, side):
        opposite = "server" if side == "client" else "client"
        sequenced = [h.sequence for _, h, frame in self.emitted[side]
                     if not h.syn and (h.nul or len(frame) > 1)]
        acknowledgments = [h.acknowledge for _, h, _ in self.delivered[opposite] if h.ack]
        return (sequenced[-1] - acknowledgments[-1]) & 255 if sequenced and acknowledgments else 0


def payloads(tag):
    return [[
        SsiBeat(data=(tag << 56) | (index << 8) | word,
                keep=(0x1F if word == 2 and index % 2 else 0xFF),
                sof=int(word == 0), last=int(word == 2), eofe=0)
        for word in range(3)] for index in range(24)]


async def produce(tb, endpoint, frames):
    for frame in frames:
        for beat in frame:
            endpoint.drive(beat)
            await wait_sampled_ready(endpoint._sig("TReady"), clk=tb.clk, timeout_cycles=8192)
        endpoint.set_idle()


async def collect(tb, endpoint, expected):
    endpoint._sig("TReady").value = 1
    actual = []
    frame = []
    for _ in range(8192):
        await RisingEdge(tb.clk)
        if int(endpoint._sig("TValid").value):
            frame.append(endpoint.snapshot())
            if frame[-1].last:
                actual.append(frame)
                frame = []
                if len(actual) == len(expected):
                    break
    assert len(actual) == len(expected), f"{endpoint.prefix}: received {len(actual)} / {len(expected)} frames"
    for received, wanted in zip(actual, expected):
        assert len(received) == len(wanted)
        for beat, reference in zip(received, wanted):
            assert (beat.keep, beat.last, beat.sof, beat.eofe) == (
                reference.keep, reference.last, reference.sof, reference.eofe)
            mask = data_mask_from_keep(reference.keep)
            assert beat.data & mask == reference.data & mask
    for _ in range(SILENCE):
        await RisingEdge(tb.clk)
        assert not int(endpoint._sig("TValid").value), "Duplicate/trailing application data"


@cocotb.test(timeout_time=100, timeout_unit="us")
async def simultaneous_pressure_and_lost_release(dut):
    tb = await TB.create(dut)
    tasks = [*tb.loopback_tasks, cocotb.start_soon(tb.monitor())]
    try:
        await tb.wait_connected(timeout_cycles=1024)
        tb.check_connected = True
        await tb.drain_app_outputs()
        client_frames, server_frames = payloads(0xC1), payloads(0x5E)
        producers = [cocotb.start_soon(produce(tb, tb.clt_source, client_frames)),
                     cocotb.start_soon(produce(tb, tb.srv_source, server_frames))]
        tasks.extend(producers)
        for _ in range(2048):
            await tb.cycle()
            statuses = [int(dut.cltStatusReg_o.value), int(dut.srvStatusReg_o.value)]
            if all(status & 0x180 == 0x180 for status in statuses) and all(
                    tb.retained(side) == 4 for side in ("client", "server")):
                break
        else:
            raise AssertionError(("Did not exhaust both BUSY sender windows", statuses,
                                  {side: tb.retained(side) for side in ("client", "server")}))

        # Settle already committed headers before requiring ACK-only traffic.
        await tb.cycle(128)
        hold_start = tb.tick
        await tb.cycle(4 * SILENCE)
        assert not tb.connection_errors, tb.connection_errors[:4]
        for side in ("client", "server"):
            history = [(tick, h, frame) for tick, h, frame in tb.emitted[side] if tick >= hold_start]
            assert tb.retained(side) == 4
            assert len(history) >= 4 * SILENCE // (BUSY_PERIOD + 64)
            assert len(history) <= 4 * SILENCE // BUSY_PERIOD + 4, "ACK-for-ACK feedback"
            for _, h, frame in history:
                assert len(frame) == 1 and h.ack and h.busy and not (h.syn or h.nul or h.rst)
            ticks = [hold_start, *(tick for tick, _, _ in history), tb.tick]
            assert max(b - a for a, b in zip(ticks, ticks[1:])) <= BUSY_PERIOD + 64

        tb.clear_loss_armed = True
        receivers = [cocotb.start_soon(collect(tb, tb.srv_sink, client_frames)),
                     cocotb.start_soon(collect(tb, tb.clt_sink, server_frames))]
        tasks.extend(receivers)
        for receiver in receivers:
            await receiver
        for producer in producers:
            await producer
        assert not tb.connection_errors, tb.connection_errors[:4]
        assert tb.extra_clear_dropped == {"client", "server"}, tb.clear_drops
        assert all(count >= 2 for count in tb.clear_drops.values()), tb.clear_drops
        for side in ("client", "server"):
            clears = [tick for tick, h, _ in tb.delivered[side]
                      if tick >= tb.first_clear[side] and not h.busy]
            assert clears and clears[0] - tb.first_clear[side] < SILENCE
        dut._log.info("Duplex recovery: clear drops %s; both four-credit windows survived %s clocks",
                      tb.clear_drops, 4 * SILENCE)
    finally:
        await cancel_and_join_tasks(tasks)


@pytest.mark.parametrize("initial", [32, 250], ids=["ordinary", "wrap"])
def test_RssiCoreDuplexRecovery(initial):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.rssicoreintegrationwrapper",
        parameters={**PARAMETERS, "CLIENT_INIT_SEQ_N_G": initial, "SERVER_INIT_SEQ_N_G": initial},
    )
