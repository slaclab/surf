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
# - Sweep: Keep one small four-bit wrapper. Three lockstep COMMON_CLK_G cases
#   run it with the default generics, with IN_POLARITY_G marking the two low
#   bits active-low, and with CNT_RST_EDGE_G cleared for a level-sensitive
#   counter reset. A fourth lockstep case uses an active-low reset with the
#   DUT `cntRstIn` port left open, and a fifth runs the wrapper's default
#   COMMON_CLK_G=false on unrelated 7 ns and 11 ns clocks. A sixth combines
#   those unrelated clocks with an active-low reset and a level-sensitive
#   counter reset, which puts the counter-reset synchronizer in the path.
# - Stimulus: Drive selected `statusIn` bits to their configured active level
#   and back to idle, assert `wrRst` on its own, and hold `cntRstIn` while
#   pulsing a status bit; sample `statusOut` and the low counter bytes through
#   the flattened AXI-Lite port. The unrelated-clock cases also change
#   `statusIn` between `axilClk` edges. Every case also releases `wrRst` and
#   moves one status bit to its active level on each of the next four `wrClk`
#   edges.
# - Checks: The synchronized status vector must mirror the live input level,
#   each counter must count only the transition into its configured active
#   level, `wrRst` must clear the counters, and a held `cntRstIn` must keep
#   them at zero in level mode but clear them only once in edge mode. With
#   `cntRstIn` open the counters must still count, which requires the port to
#   default to the inactive reset level. With unrelated clocks `statusOut`
#   must not move before the next `axilClk` edge. Each of the four events that
#   directly follow the `wrRst` release must count once, which requires the
#   counter-reset synchronizer to come out of `wrRst` at the inactive level.
# - Timing: The bench waits after each stimulus change so the synchronizer,
#   one-shot and RAM writer can settle through the DUT itself before the
#   AXI-Lite reads: several shared clock cycles in lockstep, and a longer
#   window with unrelated clocks to cover the counter FIFO crossing. The
#   post-reset events are aligned to `wrClk` so each one lands on a known edge
#   after the release.

import os

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

from tests.common.regression_utils import sample_after_tpd
from cocotbext.axi import AxiLiteBus, AxiLiteMaster

from tests.axi.utils import axil_read_u32
from tests.common.regression_utils import env_flag, env_sl, parameter_case, run_surf_vhdl_test, start_lockstep_clocks

STATUS_WIDTH = 4

# Clock periods for the COMMON_CLK_G=false case. They share no common factor,
# so the wrClk and axilClk edges drift through every relative phase.
WR_CLK_PERIOD_NS = 7.0
AXIL_CLK_PERIOD_NS = 11.0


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
        self.common_clk = env_flag("COMMON_CLK_G", default=False)
        self.rst_active = env_sl("RST_POLARITY_G", default=1)
        self.rst_inactive = 1 - self.rst_active
        self.cnt_rst_edge = env_flag("CNT_RST_EDGE_G", default=True)
        self.cnt_rst_open = env_flag("CNT_RST_OPEN_G", default=False)
        # Active-high bits idle low and active-low bits idle high.
        self.idle_status = self.all_bits ^ status_in_polarity_mask()

        if self.common_clk:
            # COMMON_CLK_G bypasses the synchronizers, so both clock ports
            # must share every edge.
            start_lockstep_clocks(dut.wrClk, dut.axilClk, period_ns=5.0)
            self.settle_cycles = 8
        else:
            # Unrelated clocks: the counters also cross through a FIFO that
            # can hold a backlog of older samples, so allow a longer settle.
            cocotb.start_soon(Clock(dut.wrClk, WR_CLK_PERIOD_NS, unit="ns").start())
            cocotb.start_soon(Clock(dut.axilClk, AXIL_CLK_PERIOD_NS, unit="ns").start())
            self.settle_cycles = 64
        dut.wrRst.setimmediatevalue(self.rst_active)
        dut.axilRst.setimmediatevalue(self.rst_active)
        dut.statusIn.setimmediatevalue(self.idle_status)
        if self.cnt_rst_open:
            # The wrapper leaves the DUT cntRstIn port open in this case. Park
            # the unused wrapper input at the active level so the counters can
            # only run if the DUT port really is open and defaults inactive.
            dut.cntRstIn.setimmediatevalue(self.rst_active)
        else:
            dut.cntRstIn.setimmediatevalue(self.rst_inactive)
        dut.rollOverEnIn.setimmediatevalue(0)

    def active_status(self, mask: int) -> int:
        # Move the selected bits to their configured active level and keep the
        # remaining bits at idle.
        return self.idle_status ^ mask

    async def cycle(self, count=1):
        for _ in range(count):
            await sample_after_tpd(self.dut.axilClk)

    async def wr_cycle(self, count=1):
        for _ in range(count):
            await sample_after_tpd(self.dut.wrClk)

    async def settle(self):
        await self.cycle(self.settle_cycles)

    async def reset(self):
        self.dut.wrRst.value = self.rst_active
        self.dut.axilRst.value = self.rst_active
        await self.cycle(4)
        self.dut.wrRst.value = self.rst_inactive
        self.dut.axilRst.value = self.rst_inactive
        await self.settle()

    def start_agents(self):
        if self.axil is None:
            self.axil = AxiLiteMaster(
                AxiLiteBus.from_prefix(self.dut, "S_AXI"),
                self.dut.axilClk,
                self.dut.axilRst,
                reset_active_level=bool(self.rst_active),
            )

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
    await tb.settle()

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
        await tb.settle()
        assert int(dut.statusOut.value) == tb.active_status(1 << index)
        held = await tb.read_counts()
        assert held == expected, f"bit {index} held active: {held} != {expected}"

        # Returning to idle is the inactive transition and must not count.
        dut.statusIn.value = tb.idle_status
        await tb.settle()
        assert int(dut.statusOut.value) == tb.idle_status
        released = await tb.read_counts()
        assert released == expected, f"bit {index} back to idle: {released} != {expected}"


@cocotb.test()
async def wr_reset_clears_counters_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    await tb.pulse_status(0b0100)
    await tb.settle()
    assert (await tb.read_counts())[2] == 1

    # The counters live in the wrClk domain, so asserting wrRst on its own
    # must clear them while the AXI-Lite side keeps running.
    dut.wrRst.value = tb.rst_active
    await tb.cycle(4)
    dut.wrRst.value = tb.rst_inactive
    await tb.settle()
    assert await tb.read_counts() == [0] * STATUS_WIDTH


@cocotb.test()
async def first_events_after_wr_reset_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Assert wrRst on its own, aligned to wrClk, while the AXI-Lite side keeps
    # running.
    await tb.wr_cycle(1)
    dut.wrRst.value = tb.rst_active
    await tb.wr_cycle(4)

    # Release wrRst and move a different bit to its active level ahead of each
    # of the next four wrClk edges, so the very first edges out of reset each
    # carry one event.
    dut.wrRst.value = tb.rst_inactive
    for index in range(STATUS_WIDTH):
        dut.statusIn.value = tb.active_status(1 << index)
        await tb.wr_cycle(1)
    dut.statusIn.value = tb.idle_status
    await tb.settle()

    # cntRstIn was never asserted, so all four events must be counted. A
    # counter-reset synchronizer that comes out of wrRst at the asserted level
    # keeps clearing the counters until the inactive level has propagated,
    # which drops the earliest events.
    counts = await tb.read_counts()
    assert counts == [1] * STATUS_WIDTH, counts


# Inapplicable when the wrapper leaves the DUT cntRstIn port open.
@cocotb.test(skip=env_flag("CNT_RST_OPEN_G", default=False))
async def counter_reset_mode_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Hold cntRstIn asserted. Wait long enough for an edge-detected reset
    # one-shot to come and go before driving any status activity.
    dut.cntRstIn.value = tb.rst_active
    await tb.settle()
    for _ in range(3):
        await tb.pulse_status(0b0001)
    await tb.settle()
    counts = await tb.read_counts()
    if tb.cnt_rst_edge:
        # Edge mode: the rising edge of cntRstIn cleared the counters once and
        # the later pulses count normally while cntRstIn stays high.
        assert counts[0] == 3, counts
    else:
        # Level mode: a held cntRstIn keeps the counters at zero.
        assert counts[0] == 0, counts

    # Release the counter reset; counting resumes from the held value.
    dut.cntRstIn.value = tb.rst_inactive
    await tb.cycle(4)
    await tb.pulse_status(0b0001)
    await tb.settle()
    counts = await tb.read_counts()
    assert counts[0] == (4 if tb.cnt_rst_edge else 1), counts


# Only meaningful with unrelated clocks: COMMON_CLK_G bypasses the synchronizer.
@cocotb.test(skip=env_flag("COMMON_CLK_G", default=False))
async def status_out_synchronized_test(dut):
    tb = TB(dut)
    await tb.reset()

    # Change every status bit just after an axilClk rising edge, then sample
    # at the falling edge of that same cycle. No axilClk rising edge has
    # passed, so a synchronized statusOut must still hold the old level. A
    # bypassed synchronizer would already show the new one here.
    active = tb.active_status(tb.all_bits)
    await tb.cycle(1)
    dut.statusIn.value = active
    await FallingEdge(dut.axilClk)
    await ReadOnly()
    assert int(dut.statusOut.value) == tb.idle_status

    # The new level arrives once the synchronizer stages have been clocked.
    await tb.settle()
    assert int(dut.statusOut.value) == active


PARAMETER_SWEEP = [
    parameter_case("small_common_clk_status_vector", COMMON_CLK_G="true"),
    parameter_case("mixed_input_polarity", COMMON_CLK_G="true", IN_POLARITY_G="1100"),
    parameter_case("level_counter_reset", COMMON_CLK_G="true", CNT_RST_EDGE_G="false"),
    parameter_case(
        "active_low_open_cnt_rst",
        COMMON_CLK_G="true",
        RST_POLARITY_G="'0'",
        CNT_RST_EDGE_G="false",
        CNT_RST_OPEN_G="true",
    ),
    parameter_case("async_clocks", COMMON_CLK_G="false"),
    parameter_case(
        "async_active_low_level_cnt_rst",
        COMMON_CLK_G="false",
        RST_POLARITY_G="'0'",
        CNT_RST_EDGE_G="false",
    ),
]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_AxiLiteRamSyncStatusVector(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.axiliteramsyncstatusvectoripintegrator",
        parameters=parameters,
        extra_env=parameters,
    )
