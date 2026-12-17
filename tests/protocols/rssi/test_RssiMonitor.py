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
# - Purpose: Verify the RSSI monitor/timer side effects that drive ACK, NULL,
#   retransmission, BUSY, and close requests.  These behaviors are timing-heavy
#   and easier to isolate here than through a full `RssiCore` integration test.
# - DUT shape: Run `RssiMonitor` through a thin wrapper that flattens RSSI
#   parameter and received-flag records.  Timeout scale is one count per clock
#   so tests can reason in cycles and avoid long protocol-time waits.
# - Stimulus: Start from an active connection and drive received header flags,
#   transmitted-header strobes, local BUSY state, and transmit-buffer
#   occupancy directly.  This bypasses the RX/TX FSMs while still exercising
#   the monitor's policy decisions.
# - Checks: Remote BUSY must suppress retransmission timeout progress.  Server
#   liveness must refresh on valid DATA, NULL, ACK, or BUSY receipt, including
#   sustained ACK-only traffic from Rogue. Silence or invalid control flags
#   must still time out. Local BUSY must request an immediate ACK and then
#   periodic BUSY ACKs at the RSSI page's recommended Retransmission
#   Timeout/2 cadence. Remote BUSY commits only on valid segments and is
#   retained across rejected flags, then cleared at disconnect/reset.
#   ACK bookkeeping retires the transmitted snapshot, preserving receive
#   progress during long header strobes and discarding old connection state.
#   Repeated duplicate events survive held ACK/DATA/NULL strobes, including
#   a coincident first strobe; stale snapshots across wrap cannot retire them.
#   Pure ACKs do not request replies. Disconnect discards pending requests.
#   TX-reported retry exhaustion must close despite coincident ACK/BUSY.
# - Timing: Samples are taken after the default `TPD_G` output delay.  Timeout
#   thresholds are small deterministic cycle counts, and each test uses direct
#   cycle waits rather than real-time delays so failures map cleanly to counter
#   behavior.

import cocotb
import pytest
from cocotb.clock import Clock

from tests.common.regression_utils import run_surf_vhdl_test
from tests.common.regression_utils import sample_after_tpd


class TB:
    def __init__(self, dut):
        self.dut = dut
        cocotb.start_soon(Clock(dut.axisClk, 5.0, unit="ns").start())

    async def cycle(self, count: int = 1) -> None:
        for _ in range(count):
            await sample_after_tpd(self.dut.axisClk, propagation_time=2)

    def _set_flag_defaults(self) -> None:
        self.dut.rxFlagsSyn_i.value = 0
        self.dut.rxFlagsAck_i.value = 0
        self.dut.rxFlagsEack_i.value = 0
        self.dut.rxFlagsRst_i.value = 0
        self.dut.rxFlagsNul_i.value = 0
        self.dut.rxFlagsData_i.value = 0
        self.dut.rxFlagsBusy_i.value = 0
        self.dut.rxFlagsEofe_i.value = 0

    def _set_param_defaults(self) -> None:
        self.dut.paramVersion_i.value = 0
        self.dut.paramChksumEn_i.value = 1
        self.dut.paramTimeoutUnit_i.value = 1
        self.dut.paramMaxOutsSeg_i.value = 4
        self.dut.paramMaxSegSize_i.value = 8
        self.dut.paramRetransTout_i.value = 4
        self.dut.paramCumulAckTout_i.value = 4
        self.dut.paramNullSegTout_i.value = 4
        self.dut.paramMaxRetrans_i.value = 10
        self.dut.paramMaxCumAck_i.value = 4
        self.dut.paramMaxOutofseq_i.value = 0
        self.dut.paramConnectionId_i.value = 0

    async def reset(self, *, connected: bool = True) -> None:
        self.dut.axisRst.setimmediatevalue(1)
        self.dut.connActive_i.setimmediatevalue(0)
        self.dut.localBusy_i.setimmediatevalue(0)
        self._set_param_defaults()
        self._set_flag_defaults()
        self.dut.rxLastSeqN_i.setimmediatevalue(0)
        self.dut.txAckSeqN_i.setimmediatevalue(0)
        self.dut.txBusy_i.setimmediatevalue(0)
        self.dut.rxWindowSize_i.setimmediatevalue(4)
        self.dut.txBufferEmpty_i.setimmediatevalue(1)
        self.dut.retryExhausted_i.setimmediatevalue(0)
        self.dut.rxValid_i.setimmediatevalue(0)
        self.dut.rxDuplicate_i.setimmediatevalue(0)
        self.dut.rxDrop_i.setimmediatevalue(0)
        self.dut.ackHeadSt_i.setimmediatevalue(0)
        self.dut.rstHeadSt_i.setimmediatevalue(0)
        self.dut.dataHeadSt_i.setimmediatevalue(0)
        self.dut.nullHeadSt_i.setimmediatevalue(0)
        self.dut.lenErr_i.setimmediatevalue(0)
        self.dut.ackErr_i.setimmediatevalue(0)
        self.dut.peerConnTout_i.setimmediatevalue(0)
        self.dut.paramReject_i.setimmediatevalue(0)
        await self.cycle(4)
        self.dut.axisRst.value = 0
        await self.cycle(2)
        self.dut.connActive_i.value = int(connected)
        await self.cycle(2)

    async def expect_no_resend(self, cycles: int) -> None:
        for _ in range(cycles):
            await self.cycle()
            assert int(self.dut.sndResend_o.value) == 0

    async def wait_for_resend(self, cycles: int) -> None:
        for _ in range(cycles):
            await self.cycle()
            if int(self.dut.sndResend_o.value) == 1:
                return
        raise AssertionError("Timed out waiting for sndResend_o")

    async def wait_for_close(self, cycles: int) -> None:
        for _ in range(cycles):
            await self.cycle()
            if int(self.dut.closeRq_o.value) == 1:
                return
        raise AssertionError("Timed out waiting for closeRq_o")

    async def wait_for_ack(self, cycles: int) -> None:
        for _ in range(cycles):
            await self.cycle()
            if int(self.dut.sndAck_o.value) == 1:
                return
        raise AssertionError("Timed out waiting for sndAck_o")

    async def expect_no_ack(self, cycles: int) -> None:
        for _ in range(cycles):
            await self.cycle()
            assert int(self.dut.sndAck_o.value) == 0

    async def pulse_ack_sent(self) -> None:
        self.dut.txAckSeqN_i.value = int(self.dut.rxLastSeqN_i.value)
        self.dut.txBusy_i.value = int(self.dut.localBusy_i.value)
        self.dut.ackHeadSt_i.value = 1
        await self.cycle()
        self.dut.ackHeadSt_i.value = 0
        await self.cycle()

    async def pulse_rx_flag(self, flag_name: str) -> None:
        self._set_flag_defaults()
        getattr(self.dut, flag_name).value = 1
        self.dut.rxValid_i.value = 1
        await self.cycle()
        self.dut.rxValid_i.value = 0
        getattr(self.dut, flag_name).value = 0


@cocotb.test()
async def remote_busy_suppresses_retransmission_timeout_progress_test(dut):
    tb = TB(dut)
    await tb.reset()

    # An occupied TX buffer lets the retransmission timer run.  While the peer
    # advertises BUSY, the timer must be held reset and no resend request should
    # be generated even after more than one retransmission timeout interval.
    dut.txBufferEmpty_i.value = 0
    dut.rxFlagsBusy_i.value = 1
    dut.rxValid_i.value = 1
    await tb.cycle()
    dut.rxValid_i.value = 0
    await tb.expect_no_resend(cycles=10)
    assert int(dut.statusReg_o.value) & (1 << 8)

    # Releasing BUSY allows the same outstanding segment to time out normally.
    dut.rxFlagsBusy_i.value = 0
    dut.rxValid_i.value = 1
    await tb.cycle()
    dut.rxValid_i.value = 0
    await tb.wait_for_resend(cycles=8)
    assert int(dut.sndResend_o.value) == 1
    await tb.cycle()
    assert int(dut.resendCnt_o.value) == 1


@cocotb.test()
async def remote_busy_requires_valid_segment_and_clears_on_disconnect(dut):
    tb = TB(dut)
    await tb.reset()
    dut.paramNullSegTout_i.value = 1000
    dut.txBufferEmpty_i.value = 0
    # Rejected BUSY must neither suppress retry nor enter status history.
    dut.rxFlagsBusy_i.value = 1
    await tb.wait_for_resend(10)
    assert not int(dut.statusReg_o.value) & (1 << 8)
    # A fully accepted BUSY persists even when the parser sees bad release.
    dut.rxValid_i.value = 1
    await tb.cycle(2)
    dut.rxValid_i.value = 0
    dut.rxFlagsBusy_i.value = 0
    await tb.expect_no_resend(12)
    assert int(dut.statusReg_o.value) & (1 << 8)
    dut.rxValid_i.value = 1
    await tb.cycle(2)
    dut.rxValid_i.value = 0
    await tb.wait_for_resend(10)
    # A new connection cannot inherit the previous peer's BUSY state.
    dut.rxFlagsBusy_i.value = 1
    dut.rxValid_i.value = 1
    await tb.cycle(2)
    dut.rxValid_i.value = 0
    dut.connActive_i.value = 0
    await tb.cycle(2)
    dut.connActive_i.value = 1
    await tb.wait_for_resend(10)
    assert not int(dut.statusReg_o.value) & (1 << 8)


@cocotb.test()
async def tx_budget_exhaustion_closes_despite_ack_or_busy(dut):
    tb = TB(dut)
    await tb.reset()
    dut.paramNullSegTout_i.value = 1000
    dut.rxFlagsAck_i.value = 1
    dut.rxFlagsBusy_i.value = 1
    dut.rxValid_i.value = 1
    dut.retryExhausted_i.value = 1
    await tb.cycle(3)
    assert int(dut.closeRq_o.value)
    assert int(dut.statusReg_o.value) & (1 << 1)
    dut.connActive_i.value = 0
    dut.retryExhausted_i.value = 0
    await tb.cycle(2)
    assert not int(dut.closeRq_o.value)


@cocotb.test()
async def server_valid_traffic_refreshes_null_timeout_test(dut):
    tb = TB(dut)

    # Rogue suppresses NULL keepalives while it is sending frequent ACKs.
    # Exercise each qualifying receive flag separately for several timeout
    # periods so DATA/NULL cannot conceal broken ACK/BUSY liveness handling.
    for flag_name in ("rxFlagsAck_i", "rxFlagsBusy_i", "rxFlagsData_i", "rxFlagsNul_i"):
        await tb.reset()
        for _ in range(12):
            await tb.pulse_rx_flag(flag_name)
            assert int(dut.closeRq_o.value) == 0, flag_name
            await tb.cycle(2)
            assert int(dut.closeRq_o.value) == 0, flag_name

        # A peer that actually stops transmitting must still be disconnected.
        await tb.wait_for_close(cycles=8)
        await tb.cycle()
        assert int(dut.statusReg_o.value) & (1 << 2), flag_name


@cocotb.test()
async def server_invalid_control_flags_do_not_refresh_null_timeout_test(dut):
    tb = TB(dut)
    await tb.reset()
    await tb.pulse_rx_flag("rxFlagsNul_i")

    # Flags may remain asserted between packets or accompany a rejected frame.
    # Without rxValid, neither ACK nor BUSY is evidence of a live peer.
    dut.rxFlagsAck_i.value = 1
    dut.rxFlagsBusy_i.value = 1
    dut.rxValid_i.value = 0
    dut.rxDrop_i.value = 1
    await tb.wait_for_close(cycles=8)
    await tb.cycle()
    assert int(dut.statusReg_o.value) & (1 << 2)


@cocotb.test()
async def local_busy_rising_edge_requests_ack_test(dut):
    tb = TB(dut)
    await tb.reset()
    dut.paramNullSegTout_i.value = 1000

    # Local busy is advertised through the next outgoing header.  The monitor
    # must request an ACK immediately so the header generator can carry BUSY
    # even when no cumulative ACK threshold has been reached.
    dut.localBusy_i.value = 1
    await tb.wait_for_ack(cycles=2)
    assert int(dut.sndAck_o.value) == 1
    assert int(dut.statusReg_o.value) & (1 << 7)

    await tb.pulse_ack_sent()
    assert int(dut.sndAck_o.value) == 0


@cocotb.test()
async def local_busy_generates_periodic_ack_after_cumulative_timeout_test(dut):
    tb = TB(dut)
    await tb.reset()

    # Local BUSY periodic ACKs follow the RSSI page recommendation of
    # Retransmission Timeout/2, not the shorter cumulative ACK timeout.
    dut.paramNullSegTout_i.value = 1000
    dut.paramCumulAckTout_i.value = 2
    dut.paramRetransTout_i.value = 20
    dut.localBusy_i.value = 1

    await tb.wait_for_ack(cycles=2)
    await tb.pulse_ack_sent()
    await tb.expect_no_ack(cycles=6)
    await tb.wait_for_ack(cycles=6)
    assert int(dut.sndAck_o.value) == 1


@cocotb.test()
@cocotb.parametrize(strobe=["ackHeadSt_i", "dataHeadSt_i", "nullHeadSt_i", "rstHeadSt_i"])
async def header_snapshot_preserves_later_ack_progress(dut, strobe):
    tb = TB(dut)
    await tb.reset(connected=False)
    dut.paramNullSegTout_i.value = 1000
    dut.paramMaxCumAck_i.value = 1
    dut.rxLastSeqN_i.value = 254
    await tb.cycle(2)
    dut.connActive_i.value = 1
    await tb.cycle(2)

    # The first strobe edge already has newer RX progress than the frozen
    # header. More progress crosses wrap while the same header remains active.
    dut.txAckSeqN_i.value = 254
    dut.rxLastSeqN_i.value = 255
    getattr(dut, strobe).value = 1
    await tb.cycle(2)
    dut.rxLastSeqN_i.value = 0
    await tb.cycle(8)
    getattr(dut, strobe).value = 0
    await tb.wait_for_ack(3)

    # An actual covering snapshot retires the obligation, without generating
    # ACK-for-ACK traffic once the header completes.
    dut.txAckSeqN_i.value = 0
    getattr(dut, strobe).value = 1
    await tb.cycle(3)
    getattr(dut, strobe).value = 0
    await tb.expect_no_ack(8)

    # Close while a stale header snapshot exists. A fresh connection starts
    # from its new initial sequence, not the previous outstanding obligation.
    dut.rxLastSeqN_i.value = 1
    getattr(dut, strobe).value = 1
    await tb.cycle()
    dut.connActive_i.value = 0
    await tb.cycle(2)
    getattr(dut, strobe).value = 0
    dut.rxLastSeqN_i.value = 73
    await tb.cycle(2)
    dut.connActive_i.value = 1
    await tb.expect_no_ack(8)
    dut.rxLastSeqN_i.value = 74
    await tb.wait_for_ack(3)


PARAMETER_SWEEP = [pytest.param({}, id="server_monitor")]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_RssiMonitor(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.rssimonitorwrapper",
        parameters=parameters,
        extra_env=parameters,
    )


@cocotb.test()
@cocotb.parametrize(strobe=["ackHeadSt_i", "dataHeadSt_i", "nullHeadSt_i"], offset=[0, 3])
async def replacement_ack_survives_frozen_header(dut, strobe, offset):
    tb = TB(dut)
    await tb.reset(connected=False)
    dut.paramNullSegTout_i.value = 1000
    dut.rxLastSeqN_i.value = 0
    dut.txAckSeqN_i.value = 0
    dut.connActive_i.value = 1
    await tb.cycle(2)
    getattr(dut, strobe).value = 1
    await tb.cycle(offset)
    # The old header already contains this frontier, but predates the duplicate.
    for _ in range(3):
        dut.rxDuplicate_i.value = 1
        dut.rxValid_i.value = 1
        dut.rxFlagsData_i.value = 1
        await tb.cycle()
        dut.rxDuplicate_i.value = 0
        dut.rxValid_i.value = 0
        await tb.cycle(2)
        assert int(dut.sndAck_o.value), "Frozen header erased replacement ACK"
    getattr(dut, strobe).value = 0
    await tb.cycle(2)
    # A new but stale snapshot cannot service a frontier across wrap.
    dut.txAckSeqN_i.value = 255
    getattr(dut, strobe).value = 1
    await tb.cycle(3)
    assert int(dut.sndAck_o.value)
    getattr(dut, strobe).value = 0
    await tb.cycle(2)
    dut.txAckSeqN_i.value = 0
    getattr(dut, strobe).value = 1
    await tb.cycle(3)
    assert not int(dut.sndAck_o.value)
    getattr(dut, strobe).value = 0
    await tb.expect_no_ack(12)
    # Pure ACK receipt cannot create an ACK-for-ACK response.
    await tb.pulse_rx_flag("rxFlagsAck_i")
    await tb.expect_no_ack(12)
    dut.rxDuplicate_i.value = 1
    dut.rxValid_i.value = 1
    await tb.cycle(2)
    assert int(dut.sndAck_o.value)
    dut.rxDuplicate_i.value = 0
    dut.rxValid_i.value = 0
    dut.connActive_i.value = 0
    await tb.cycle(2)
    dut.connActive_i.value = 1
    await tb.expect_no_ack(12)
