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
# - Sweep: Keep one small four-bit common-clock wrapper and run it with the
#   default generics, with IN_POLARITY_G marking the two low bits active-low,
#   and with CNT_RST_EDGE_G cleared for a level-sensitive counter reset.
# - Stimulus: Drive selected `statusIn` bits to their configured active level
#   and back to idle, assert `wrRst` on its own, and hold `cntRstIn` while
#   pulsing a status bit; sample `statusOut` and the low counter bytes through
#   the flattened AXI-Lite port.
# - Checks: The synchronized status vector must mirror the live input level,
#   each counter must count only the transition into its configured active
#   level, `wrRst` must clear the counters, and a held `cntRstIn` must keep
#   them at zero in level mode but clear them only once in edge mode.
# - Timing: The bench leaves several shared clock cycles after each stimulus
#   change so the synchronizer, one-shot and RAM writer can settle through the
#   DUT itself before the AXI-Lite reads.

import os

import cocotb
import pytest

from tests.common.regression_utils import sample_after_tpd
from cocotbext.axi import AxiLiteBus, AxiLiteMaster

from tests.axi.utils import axil_read_u32
from tests.common.regression_utils import env_flag, parameter_case, run_surf_vhdl_test, start_lockstep_clocks

STATUS_WIDTH = 4


def status_in_polarity_mask() -> int:
    # IN_POLARITY_G reaches the simulator as a bit string such as "1100". A
    # single character applies to every status bit, matching the RTL default.
    raw = os.environ.get("IN_POLARITY_G", "1").strip().strip('"')
    if len(raw) == 1:
        raw = raw * STATUS_WIDTH
    assert len(raw) == STATUS_WIDTH, raw
    return int(raw, 2)


class TB:
    def __init__(self, dut):
        self.dut = dut
        self.axil = None
        self.all_bits = (1 << STATUS_WIDTH) - 1
        self.cnt_rst_edge = env_flag("CNT_RST_EDGE_G", default=True)
        # Active-high bits idle low and active-low bits idle high.
        self.idle_status = self.all_bits ^ status_in_polarity_mask()

        start_lockstep_clocks(dut.wrClk, dut.axilClk, period_ns=5.0)
        dut.wrRst.setimmediatevalue(1)
        dut.axilRst.setimmediatevalue(1)
        dut.statusIn.setimmediatevalue(self.idle_status)
        dut.cntRstIn.setimmediatevalue(0)
        dut.rollOverEnIn.setimmediatevalue(0)

    def active_status(self, mask: int) -> int:
        # Move the selected bits to their configured active level and keep the
        # remaining bits at idle.
        return self.idle_status ^ mask

    async def cycle(self, count=1):
        for _ in range(count):
            await sample_after_tpd(self.dut.axilClk)

    async def reset(self):
        self.dut.wrRst.value = 1
        self.dut.axilRst.value = 1
        await self.cycle(4)
        self.dut.wrRst.value = 0
        self.dut.axilRst.value = 0
        await self.cycle(8)

    def start_agents(self):
        if self.axil is None:
            self.axil = AxiLiteMaster(AxiLiteBus.from_prefix(self.dut, "S_AXI"), self.dut.axilClk, self.dut.axilRst)

    async def read_reg(self, address: int) -> int:
        return await axil_read_u32(self.axil, address)

    async def read_counts(self) -> list[int]:
        # Counter i lives at word offset i; only the low CNT_WIDTH_G byte is
        # implemented in the RAM.
        counts = []
        for index in range(STATUS_WIDTH):
            counts.append((await self.read_reg(4 * index)) & 0xFF)
        return counts

    async def pulse_status(self, mask: int):
        # One cycle at the active level followed by one idle cycle so each
        # pulse is a single countable event for either polarity.
        self.dut.statusIn.value = self.active_status(mask)
        await self.cycle(1)
        self.dut.statusIn.value = self.idle_status
        await self.cycle(1)


@cocotb.test()
async def status_and_counter_visibility_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Toggle two bits on different cycles so the counter writer sees distinct
    # events and the synchronized live-status output has to update as well.
    dut.statusIn.value = tb.active_status(0b0001)
    await tb.cycle(1)
    dut.statusIn.value = tb.active_status(0b0010)
    await tb.cycle(1)
    dut.statusIn.value = tb.idle_status
    await tb.cycle(12)

    assert int(dut.statusOut.value) == tb.idle_status
    assert (await tb.read_reg(0x0) & 0xFF) >= 1
    assert (await tb.read_reg(0x4) & 0xFF) >= 1


@cocotb.test()
async def counter_input_polarity_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Reset left every bit at its idle level, so no counter may have advanced.
    # An active-low bit idling high is not an event.
    assert await tb.read_counts() == [0] * STATUS_WIDTH

    for index in range(STATUS_WIDTH):
        expected = [1 if lane <= index else 0 for lane in range(STATUS_WIDTH)]

        # Move one bit to its configured active level and hold it there. Only
        # the transition into the active level counts, so an active-low bit
        # must count the falling edge rather than the later return high.
        dut.statusIn.value = tb.active_status(1 << index)
        await tb.cycle(8)
        assert int(dut.statusOut.value) == tb.active_status(1 << index)
        held = await tb.read_counts()
        assert held == expected, f"bit {index} held active: {held} != {expected}"

        # Returning to idle is the inactive transition and must not count.
        dut.statusIn.value = tb.idle_status
        await tb.cycle(8)
        assert int(dut.statusOut.value) == tb.idle_status
        released = await tb.read_counts()
        assert released == expected, f"bit {index} back to idle: {released} != {expected}"


@cocotb.test()
async def wr_reset_clears_counters_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    await tb.pulse_status(0b0100)
    await tb.cycle(8)
    assert (await tb.read_counts())[2] == 1

    # The counters live in the wrClk domain, so asserting wrRst on its own
    # must clear them while the AXI-Lite side keeps running.
    dut.wrRst.value = 1
    await tb.cycle(4)
    dut.wrRst.value = 0
    await tb.cycle(8)
    assert await tb.read_counts() == [0] * STATUS_WIDTH


@cocotb.test()
async def counter_reset_mode_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Hold cntRstIn asserted. Wait long enough for an edge-detected reset
    # one-shot to come and go before driving any status activity.
    dut.cntRstIn.value = 1
    await tb.cycle(12)
    for _ in range(3):
        await tb.pulse_status(0b0001)
    await tb.cycle(8)
    counts = await tb.read_counts()
    if tb.cnt_rst_edge:
        # Edge mode: the rising edge of cntRstIn cleared the counters once and
        # the later pulses count normally while cntRstIn stays high.
        assert counts[0] == 3, counts
    else:
        # Level mode: a held cntRstIn keeps the counters at zero.
        assert counts[0] == 0, counts

    # Release the counter reset; counting resumes from the held value.
    dut.cntRstIn.value = 0
    await tb.cycle(4)
    await tb.pulse_status(0b0001)
    await tb.cycle(8)
    counts = await tb.read_counts()
    assert counts[0] == (4 if tb.cnt_rst_edge else 1), counts


PARAMETER_SWEEP = [
    parameter_case("small_common_clk_status_vector"),
    parameter_case("mixed_input_polarity", IN_POLARITY_G="1100"),
    parameter_case("level_counter_reset", CNT_RST_EDGE_G="false"),
]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_AxiLiteRamSyncStatusVector(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.axiliteramsyncstatusvectoripintegrator",
        parameters=parameters,
        extra_env=parameters,
    )
