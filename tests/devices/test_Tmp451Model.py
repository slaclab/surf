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
# - Sweep: One TMP451 on resolved I2C pins; startup and operating scenarios.
# - Stimulus: Independent bit-banged master sends pointer/repeated-START reads,
#   configuration writes, final NACKs and reset with changing temperature input.
# - Checks: Power-on/reset defaults, paired temperature fractions, write aliases,
#   standby/range/mask, alerts, absent/injected NACK and partial-transfer reset.
# - Timing: 100-MHz model clock, 1-us serial phases and 100-us conversions;
#   startup uses 10 MHz to read all temperature bytes before conversion.
#   Checks cover the documented simulation subset, not complete chip compliance.
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import Timer

from tests.common.regression_utils import (
    cocotb_filtered_env, cocotb_test_filter, run_surf_vhdl_test,
)

from tests.devices.i2c_model_test_utils import Bus


@cocotb.test(timeout_time=20, timeout_unit='ms')
async def tmp_power_on_defaults(dut):
    # No reset pulse; 10 MHz leaves 1 ms to observe POR temperature registers.
    dut.rst.value = 0
    dut.nack.value = 0
    dut.temperature.value = 0x1980
    dut.scldrive.value = dut.sdadrive.value = 1
    clock = cocotb.start_soon(Clock(dut.clk, 100, unit='ns').start())
    bus = Bus(dut)
    # TI SBOS686A table 3. Status is dynamic, and write-only 0x0F has no POR.
    defaults = (
        (0x00, 0), (0x15, 0), (0x01, 0), (0x10, 0),
        (0x03, 0), (0x04, 0x08), (0x05, 0x55), (0x06, 0),
        (0x07, 0x55), (0x08, 0), (0x11, 0), (0x12, 0),
        (0x13, 0), (0x14, 0), (0x19, 0x6C), (0x20, 0x55),
        (0x21, 0x0A), (0x22, 0x01), (0x23, 0), (0x24, 0), (0xFE, 0x55),
    )
    await Timer(1, unit='us')
    try:
        assert int(dut.alertl.value) == 1, 'Spurious startup high-limit alert'
        for reg, expected in defaults:
            assert await bus.read(0x4C, reg) == expected, f'POR register {reg:#04x}'

        # Temperature updates after conversion; assert alert with a lower limit.
        assert await bus.read(0x4C, 0x00) == 0x19
        assert await bus.read(0x4C, 0x15) == 0x80
        await bus.write(0x4C, 0x0B, 1, 1)
        assert await bus.read(0x4C, 0x05) == 1
        assert int(dut.alertl.value) == 0

        # Exercise writable nonzero defaults, including the read/write aliases.
        for reg, value in ((0x0A, 0), (0x0D, 0), (0x19, 0),
                           (0x20, 0), (0x21, 0), (0x22, 0), (0x09, 0x40)):
            await bus.write(0x4C, reg, value, 1)
        assert await bus.read(0x4C, 0x03) == 0x40
        dut.rst.value = 1
        await Timer(1, unit='us')
        dut.rst.value = 0
        await Timer(1, unit='us')
        assert int(dut.alertl.value) == 1
        for reg, expected in defaults:
            assert await bus.read(0x4C, reg) == expected, f'Reset register {reg:#04x}'
    finally:
        clock.cancel()


@cocotb.test(timeout_time=30, timeout_unit='ms')
async def tmp_contract(dut):
    dut.rst.value = 1
    dut.nack.value = 0
    dut.temperature.value = 0x1980
    dut.scldrive.value = dut.sdadrive.value = 1
    clock = cocotb.start_soon(Clock(dut.clk, 10, unit='ns').start())
    bus = Bus(dut)
    await Timer(1, unit='us')
    dut.rst.value = 0
    await Timer(1, unit='us')
    try:
        # Allow the first temperature conversion independently of bus traffic.
        await Timer(110, unit='us')
        assert await bus.read(0x4C, 0xFE) == 0x55

        # Fraction remains paired with the high-byte command across conversions.
        assert await bus.read(0x4C, 0) == 0x19
        dut.temperature.value = 0x1A40
        await Timer(110, unit='us')
        assert await bus.read(0x4C, 0x15) == 0x80
        assert await bus.read(0x4C, 1) == 0x1A
        assert await bus.read(0x4C, 0x10) == 0x40

        # Standby, write alias readback, extended range, high limit and mask.
        await bus.write(0x4C, 9, 0x40, 1)
        assert await bus.read(0x4C, 3) == 0x40
        dut.temperature.value = 0x2280
        await Timer(110, unit='us')
        assert await bus.read(0x4C, 0) == 0x1A
        await bus.write(0x4C, 9, 4, 1)
        await Timer(110, unit='us')
        assert await bus.read(0x4C, 0) == 0x62
        await bus.write(0x4C, 0x0B, 0x60, 1)
        assert await bus.read(0x4C, 5) == 0x60
        assert int(dut.alertl.value) == 0
        assert await bus.read(0x4C, 2) == 0x40
        await bus.write(0x4C, 9, 0x84, 1)
        assert int(dut.alertl.value) == 1

        # Absent address and injected address NACK recover without a reset.
        await bus.start()
        await bus.write_byte(0x4D << 1, ack=False)
        await bus.stop()
        dut.nack.value = 1
        await bus.start()
        await bus.write_byte(0x4C << 1, ack=False)
        await bus.stop()
        dut.nack.value = 0
        assert await bus.read(0x4C, 0xFE) == 0x55

        # Reset in a partial transaction drops protocol/configuration state.
        await bus.start()
        await bus.write_byte(0x4C << 1)
        dut.rst.value = 1
        await Timer(1, unit='us')
        await bus.stop()
        dut.rst.value = 0
        await Timer(1, unit='us')
        assert await bus.read(0x4C, 3) == 0
        assert int(dut.alertl.value) == 1
    finally:
        clock.cancel()


@pytest.mark.parametrize('scenario', ['tmp_power_on_defaults', 'tmp_contract'])
def test_tmp_model(scenario):
    root = Path(__file__).resolve().parents[2]
    run_surf_vhdl_test(
        test_file=__file__, toplevel='surf.tmp451modelwrapper',
        extra_env=cocotb_filtered_env({}, cocotb_test_filter(scenario)),
        extra_vhdl_sources={'surf': [str(
            root/'devices/Ti/tmp451/wrappers/Tmp451ModelWrapper.vhd')]})
