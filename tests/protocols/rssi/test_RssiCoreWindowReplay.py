##############################################################################
## This file is part of 'SLAC Firmware Standard Library'.
## It is subject to the license terms in the LICENSE.txt file found in the
## top-level directory of this distribution and at:
##    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
## No part of 'SLAC Firmware Standard Library', including this file, may be
## copied, modified, propagated, or distributed except according to the terms
## contained in the LICENSE.txt file.
##############################################################################

# Test methodology:
# - Sweep: Probe a full four-slot server with an ACK, duplicate, excess DATA
#   or excess NULL, including sequence rollover. Use the real core and FIFO.
# - Stimulus: Stop the sink until BUSY, fill the window, probe, drain and
#   replay the outstanding group with no unrelated traffic to unblock it.
# - Checks: Count individual accepts/drops, trace wire ACKs and reject ACK
#   retreat, check continuous connection, stalled SSI stability, exact ordered
#   payload and final ACK. Counter totals alone cannot identify accepted frames.
# - Timing: One timeout unit per cycle. Scale payloads to four words and
#   separate arrivals to attribute each counter change to exactly one frame.

import cocotb

from tests.common.regression_utils import (
    cancel_and_join_tasks, cocotb_filtered_env, run_surf_vhdl_test,
)
from tests.protocols.rssi.rssi_test_utils import build_ack_header
from tests.protocols.rssi.test_RssiCoreBusy import PARAMETERS, TB
from tests.protocols.rssi.test_RssiCoreRxWindow import segment
from tests.protocols.ssi.ssi_test_utils import SsiBeat


async def replay(dut, probe, base):
    tb = TB(dut)
    core = dut.u_server
    expected = []

    def counters():
        return int(core.s_validcntreg.value), int(core.s_dropcntreg.value)

    def seq(index):
        return (base + index) & 255

    async def send(index, words=4):
        valid, drop = counters()
        await tb.send(tb.peer, segment(seq(index), ack, words))
        await tb.cycle(12)
        now_valid, now_drop = counters()
        outcome = (now_valid - valid, now_drop - drop)
        assert outcome in ((1, 0), (0, 1)), (index, outcome)
        dut._log.info("SEQ %d %s %s delivered=%d", seq(index), "DATA" if words else "NULL",
                      "valid" if outcome[0] else "dropped", int(core.s_rxlastseqn.value))
        return bool(outcome[0])

    def expect(index):
        expected.extend(SsiBeat(data=seq(index) * 256 + i, keep=255, sof=int(i == 0),
                                last=int(i == 3)) for i in range(4))

    try:
        await tb.start()
        ack = (await tb.connect(client_sequence=base - 1) - 1) & 255
        established = len(tb.wire_history)
        dut.srvMAppTReady.value = 0
        # Five frames reach the FIFO. The next four occupy the RX window.
        for i in range(9):
            assert await send(i)
            expect(i)
            if i <= 4:
                await tb.cycle(24)
                assert tb.wire_history[-1][1].acknowledge == seq(i)
        await tb.cycle(32)
        busy = tb.wire_history[-1][1]
        assert busy.busy and busy.acknowledge == seq(4), busy
        assert not tb.received_app
        assert int(core.s_rxlastseqn.value) == seq(4)

        # A next-send ACK consumes no slot. A duplicate must not replace
        # unread DATA. The two overflow cases deliberately exceed credit.
        if probe == "ack":
            await tb.send_header(build_ack_header(sequence=seq(9), acknowledge=ack))
        elif probe == "duplicate":
            assert await send(8)
        elif probe == "data":
            assert not await send(9)
        else:
            await send(9, 0)
        await tb.cycle(32)
        start = len(tb.wire_history)
        dut.srvMAppTReady.value = 1
        await tb.cycle(96)
        acks = [h.acknowledge for _, h, _ in tb.wire_history[start:]]
        dut._log.info("Drain ACKs %s", acks)
        assert tb.received_app == expected
        assert int(core.s_rxlastseqn.value) == seq(8)
        assert acks

        # The first group after drain establishes what the receiver retained.
        # Stop on successful delivery, otherwise replay as on the bench.
        if probe == "data":
            expect(9)
        for i in range(10, 13):
            expect(i)
        for attempt in range(15):
            valid, drop = counters()
            await send(9, 4 if probe == "data" else 0)
            for i in range(10, 13):
                await send(i)
            await tb.cycle(32)
            dut._log.info("Round %d valid=%d dropped=%d ACK=%d", attempt,
                          counters()[0] - valid, counters()[1] - drop,
                          tb.wire_history[-1][1].acknowledge)
            if len(tb.received_app) >= len(expected):
                break
        await tb.cycle(64)
        # This bounded scenario spans only 13 sequence values, even across
        # rollover. Compare positions relative to SYN to detect a backward ACK.
        acks = [h.acknowledge for _, h, _ in tb.wire_history[established:]]
        positions = [(value - (base - 1)) & 255 for value in acks]
        regressions = [(acks[i - 1], acks[i]) for i in range(1, len(acks))
                       if positions[i] < positions[i - 1]]
        assert tb.received_app == expected and not regressions, (
            probe, "delivered", [b.data >> 8 for b in tb.received_app if b.sof],
            "ACK retreats", regressions,
        )
        final = tb.wire_history[-1][1]
        assert final.ack and not final.busy and final.acknowledge == seq(12), final
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=60, timeout_unit="us")
@cocotb.parametrize(probe=["ack", "duplicate", "data"], base=[52, 247])
async def window_controls(dut, probe, base):
    await replay(dut, probe, base)


@cocotb.test(timeout_time=60, timeout_unit="us")
@cocotb.parametrize(base=[52, 247])
async def excess_null(dut, base):
    await replay(dut, "null", base)


def run_replay(selector):
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.rssicoreintegrationwrapper", parameters=PARAMETERS,
        extra_env=cocotb_filtered_env(PARAMETERS, selector),
    )


def test_RssiCoreWindowReplay():
    run_replay("window_controls")


def test_RssiCoreWindowReplay_overflow():
    run_replay("excess_null")
