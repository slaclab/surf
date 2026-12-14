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
# - Sweep: Sweep the baseline pipeline, a registered-output variant, and
#   active-low reset variants with and without the output register so the
#   programmable delay line and its reset polarity handling are exercised in
#   both output styles.
# - Stimulus: Program several delay values, drive changing input patterns
#   through the line, pause the enable once a nonzero word has reached the
#   selected tap, and assert reset only after a nonzero word is visible on the
#   output.
# - Checks: Each output sample must equal the input sample from the requested
#   number of cycles earlier, disabled cycles must hold the current nonzero
#   output, and reset must clear both the stored history and the output
#   register. The cycle-by-cycle model tracks the output register separately
#   so the registered-output checks cannot be satisfied by an output stuck at
#   its INIT_G value.
# - Timing: Latency is checked in exact clock cycles, with the
#   registered-output case expected to add one more cycle after the programmed
#   delay before data becomes visible. The output register samples the
#   selected tap on every edge regardless of enable and is cleared on the edge
#   where the reset of the configured polarity is active.

import os

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

from tests.common.regression_utils import (
    env_flag,
    env_sl,
    hdl_parameters_from,
    parameter_case,
    run_surf_vhdl_test,
)


class TB:
    def __init__(self, dut):
        self.dut = dut
        self.width = int(os.environ["WIDTH_G"])
        self.delay_depth = int(os.environ["DELAY_G"])
        self.init_value = 0
        self.rst_polarity = env_sl("RST_POLARITY_G", default=1)
        self.reg_output = env_flag("REG_OUTPUT_G", default=False)
        self.clk_period_ns = float(os.environ["CLK_PERIOD_NS"])

        dut.rst.value = self.reset_active_value()
        dut.en.value = 1
        dut.din.value = 0
        dut.delay.value = 0

        # Start the free-running source clock before any test traffic so every
        # helper can express stimulus in "clock cycles" instead of raw delays.
        cocotb.start_soon(Clock(dut.clk, self.clk_period_ns, unit="ns").start())
        self.history = [self.init_value for _ in range(self.delay_depth)]
        self.output_reg = self.init_value
        self.current_din = 0
        self.current_delay = 0
        self.current_en = 1

    def observed_output(self) -> int | None:
        try:
            return int(self.dut.dout.value)
        except ValueError:
            return None

    def reset_active_value(self) -> int:
        return self.rst_polarity

    def reset_inactive_value(self) -> int:
        return 1 - self.rst_polarity

    async def settle(self) -> None:
        await Timer(2, unit="ns")

    async def cycle(self, *, din: int | None = None, delay: int | None = None, en: int | None = None) -> int:
        # Update whichever inputs this step wants to change, then leave the
        # others alone so the helper mirrors a normal cycle-by-cycle driver.
        if din is not None:
            self.dut.din.value = din
            self.current_din = din
        if delay is not None:
            self.dut.delay.value = delay
            self.current_delay = delay
        if en is not None:
            self.dut.en.value = en
            self.current_en = en

        await RisingEdge(self.dut.clk)
        await self.settle()

        # Maintain a tiny software model of the delay line so each cycle can
        # check the RTL output immediately after the active edge. The optional
        # output register samples the selected tap before the history shifts
        # and is not gated by the enable, so it is modeled first.
        if int(self.dut.rst.value) == self.reset_active_value():
            self.history = [self.init_value for _ in range(self.delay_depth)]
            self.output_reg = self.init_value
        else:
            self.output_reg = self.history[self.current_delay]
            if self.current_en == 1:
                if self.delay_depth > 1:
                    self.history = [self.current_din] + self.history[:-1]
                else:
                    self.history = [self.current_din]

        expected = self.output_reg if self.reg_output else self.history[self.current_delay]
        observed = self.observed_output()
        # The optional output register can remain unresolved during the first
        # reset/load edge under GHDL. Once it resolves, the test keeps checking
        # the exact delayed value cycle by cycle.
        if observed is not None:
            assert observed == expected, f"dout={observed:#x} expected={expected:#x}"
        return expected

    async def reset(self) -> None:
        # Drive one reset cycle, release reset, then give the optional output
        # register one more edge so all variants start from a known state.
        self.dut.rst.value = self.reset_active_value()
        await self.cycle()
        self.dut.rst.value = self.reset_inactive_value()
        await self.cycle()
        if self.reg_output:
            await self.cycle()


@cocotb.test()
async def programmable_delay_test(dut):
    tb = TB(dut)
    await tb.reset()

    # Change the selected tap while feeding distinct words so the test proves
    # the mux picks the requested historical sample, not just the newest word.
    # With REG_OUTPUT_G the model expects each word one cycle later, so the
    # same sequence also proves the extra output register follows the tap.
    await tb.cycle(din=0x11, delay=0)
    await tb.cycle(din=0x22, delay=1)
    await tb.cycle(din=0x33, delay=2)
    await tb.cycle(din=0x44, delay=2)
    await tb.cycle(din=0x55, delay=3)


@cocotb.test()
async def enable_hold_test(dut):
    tb = TB(dut)
    await tb.reset()

    # Load two words so a nonzero sample sits on the selected tap, then drop
    # enable and confirm later input changes stop shifting the history
    # register until enable returns.
    await tb.cycle(din=0xAA, delay=1, en=1)
    await tb.cycle(din=0xBB, delay=1, en=1)
    held = await tb.cycle(din=0x55, delay=1, en=0)
    await tb.cycle(din=0x33, delay=1, en=0)
    assert held == 0xAA
    assert int(dut.dout.value) == held


@cocotb.test()
async def reset_behavior_test(dut):
    tb = TB(dut)
    await tb.reset()

    # First move the output away from the reset value so the test proves reset
    # actually clears the history and output register instead of merely
    # observing the power-up state. The second cycle gives the optional output
    # register time to pick up the word.
    await tb.cycle(din=0xF0, delay=0)
    await tb.cycle(din=0xF0, delay=0)
    assert int(dut.dout.value) == 0xF0

    # Assert reset between active edges to exercise the same asynchronous-looking
    # test flow against both reset polarities and both output styles.
    await FallingEdge(dut.clk)
    await Timer(1, unit="ns")
    dut.rst.value = tb.reset_active_value()
    await tb.settle()
    await tb.cycle()
    assert int(dut.dout.value) == tb.init_value


PARAMETER_SWEEP = [
    parameter_case(
        "baseline",
        RST_POLARITY_G="'1'",
        SRL_EN_G="false",
        REG_OUTPUT_G="false",
        DELAY_G="4",
        WIDTH_G="8",
        CLK_PERIOD_NS="5",
    ),
    parameter_case(
        "registered_output",
        RST_POLARITY_G="'1'",
        SRL_EN_G="false",
        REG_OUTPUT_G="true",
        DELAY_G="4",
        WIDTH_G="8",
        CLK_PERIOD_NS="5",
    ),
    parameter_case(
        "active_low_reset",
        RST_POLARITY_G="'0'",
        SRL_EN_G="false",
        REG_OUTPUT_G="false",
        DELAY_G="4",
        WIDTH_G="8",
        CLK_PERIOD_NS="7",
    ),
    parameter_case(
        "active_low_reset_registered_output",
        RST_POLARITY_G="'0'",
        SRL_EN_G="false",
        REG_OUTPUT_G="true",
        DELAY_G="4",
        WIDTH_G="8",
        CLK_PERIOD_NS="5",
    ),
]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_SlvDelay(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.slvdelay",
        parameters=hdl_parameters_from(parameters),
        extra_env=parameters,
    )
