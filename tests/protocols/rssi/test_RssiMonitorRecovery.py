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
# - Purpose: Periodic current-pressure updates recover lost BUSY release without
#   ACK-for-ACK traffic or sequence credit; both roles detect receive silence.
# - DUT: Production monitor through its record-flattening wrapper; accepted RX
#   events and frozen TX header snapshots are driven at the leaf boundary.
# - Sweep: Client/server, one/five clocks per unit, timer subdivision and the
#   one-clock clamp, empty/occupied TX window, remote BUSY, and disabled timers.
# - Checks: Exact nominal status expiry independent of received ACKs, client
#   NULL eligibility with ACK fallback, stale-BUSY header request retention,
#   and receive timeout despite local sends and rejected input. Integration
#   tests separately establish wire behavior and service delay.
# - Timing: Sample after TPD through the shared TB; all stimulus is finite.

import cocotb
import pytest

from tests.common.regression_utils import (
    cocotb_filtered_env, env_int, run_surf_vhdl_test,
)
from tests.protocols.rssi.test_RssiMonitor import TB


async def start(tb, *, null=101, retrans=41):
    await tb.reset(connected=False)
    tb.dut.paramNullSegTout_i.value = null
    tb.dut.paramRetransTout_i.value = retrans
    tb.dut.paramCumulAckTout_i.value = 5
    tb.dut.connActive_i.value = 1
    await tb.cycle()


@cocotb.test()
@cocotb.parametrize(null=[1, 7, 101], busy=[False, True])
async def status_cadence_ignores_received_acks(dut, null, busy):
    tb = TB(dut)
    scale = env_int("RSSI_SCALE", default=1)
    await start(tb, null=null, retrans=5)
    dut.txBufferEmpty_i.value = 0  # ACK fallback in both roles
    # Set BUSY and serve the transition before measuring its periodic cadence.
    dut.localBusy_i.value = busy
    dut.rxFlagsAck_i.value = 1
    dut.rxValid_i.value = 1
    dut.txBusy_i.value = busy
    dut.ackHeadSt_i.value = 1
    await tb.cycle()
    dut.ackHeadSt_i.value = 0
    period = max(1, null * scale // 3)
    if busy:
        period = min(period, max(1, 5 * scale // 2))
    for tick in range(1, period + 1):
        await tb.cycle()
        assert bool(dut.sndAck_o.value) == (tick == period), (tick, period)
        assert not int(dut.sndNull_o.value)
        assert not int(dut.closeRq_o.value)


@cocotb.test()
@cocotb.parametrize(blocked=[False, True], busy=[False, True])
async def client_null_uses_ack_fallback(dut, blocked, busy):
    tb = TB(dut)
    scale = env_int("RSSI_SCALE", default=1)
    server = bool(env_int("RSSI_SERVER", default=1))
    await start(tb)
    dut.txBufferEmpty_i.value = not blocked
    dut.rxFlagsAck_i.value = 1
    dut.rxFlagsBusy_i.value = busy
    dut.rxValid_i.value = 1
    await tb.cycle(101 * scale // 3)
    expected_null = not server and not blocked and not busy
    assert bool(dut.sndNull_o.value) == expected_null
    assert bool(dut.sndAck_o.value) != expected_null
    assert not int(dut.closeRq_o.value)


@cocotb.test()
async def stale_busy_snapshot_cannot_erase_release(dut):
    tb = TB(dut)
    await start(tb, null=1000, retrans=200)
    dut.localBusy_i.value = 1
    await tb.wait_for_ack(2)
    await tb.pulse_ack_sent()
    assert not int(dut.sndAck_o.value)
    dut.dataHeadSt_i.value = 1
    dut.txBusy_i.value = 1
    await tb.cycle(3)
    dut.localBusy_i.value = 0
    await tb.cycle(8)
    assert int(dut.sndAck_o.value), "Frozen BUSY header erased its clear obligation"
    dut.dataHeadSt_i.value = 0
    await tb.cycle(2)
    dut.ackHeadSt_i.value = 1
    dut.txBusy_i.value = 0
    await tb.cycle(3)
    assert not int(dut.sndAck_o.value)
    dut.ackHeadSt_i.value = 0
    await tb.expect_no_ack(12)
    # The next connection must discard both the pending transition and history.
    dut.localBusy_i.value = 1
    await tb.cycle(2)
    dut.connActive_i.value = 0
    dut.localBusy_i.value = 0
    await tb.cycle(2)
    dut.connActive_i.value = 1
    await tb.expect_no_ack(12)


@cocotb.test()
async def local_transmissions_cannot_keep_silent_peer_alive(dut):
    tb = TB(dut)
    scale = env_int("RSSI_SCALE", default=1)
    await start(tb, null=31)
    dut.rxFlagsAck_i.value = 1
    dut.rxValid_i.value = 1
    for tick in range(2 * 31 * scale):
        dut.ackHeadSt_i.value = tick % 2
        await tb.cycle()
        assert not int(dut.closeRq_o.value)
    dut.rxValid_i.value = 0
    dut.rxDrop_i.value = 1
    for tick in range(1, 31 * scale + 1):
        dut.ackHeadSt_i.value = tick % 2
        await tb.cycle()
        assert bool(dut.closeRq_o.value) == (tick == 31 * scale), tick
    await tb.cycle()
    assert int(dut.statusReg_o.value) & 4


@cocotb.test()
async def disabled_periodic_timers_remain_disabled(dut):
    tb = TB(dut)
    await start(tb, null=7)
    await tb.cycle(100)
    assert not int(dut.sndAck_o.value)
    assert not int(dut.sndNull_o.value)
    assert not int(dut.closeRq_o.value)


@pytest.mark.parametrize("server", [False, True], ids=["client", "server"])
@pytest.mark.parametrize("scale", [1, 5], ids=["one_clock", "five_clocks"])
def test_RssiMonitorRecovery(server, scale):
    parameters = {"SERVER_G": server, "CLOCK_SCALE_G": scale}
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.RssiMonitorWrapper", parameters=parameters,
        extra_env=cocotb_filtered_env({"RSSI_SERVER": int(server), "RSSI_SCALE": scale},
                                     "^(?!.*disabled_periodic).*$"),
    )


def test_RssiMonitorRecovery_disabled():
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.RssiMonitorWrapper",
        parameters={"SERVER_G": False, "RETRANSMIT_ENABLE_G": False},
        extra_env=cocotb_filtered_env({}, "disabled_periodic"),
    )
