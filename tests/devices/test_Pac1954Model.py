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
# - Sweep: Two PAC1954 addresses with distinct samples on resolved I2C pins.
# - Stimulus: Independent bit-banged master sends pointer/repeated-START reads,
#   command-only refreshes, configuration writes, final NACKs and reset.
# - Checks: Power-on/reset defaults, 1/2/3/4-byte order, address isolation,
#   frozen snapshots, active/latched configuration, sample count, read-clear
#   alerts, absent/injected NACK and reset recovery during a transaction.
# - Timing: 100-MHz model clock, 1-us serial phases and 100-us conversions.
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


@cocotb.test(timeout_time=10, timeout_unit='ms')
async def pac_power_on_defaults(dut):
    # No reset pulse: the model must expose the chip's POR defaults from startup.
    dut.rst.value = 0
    dut.nack.value = 0
    dut.samplevalue.value = 0x1234
    dut.scldrive.value = dut.sdadrive.value = 1
    clock = cocotb.start_soon(Clock(dut.clk, 10, unit='ns').start())
    bus = Bus(dut)
    # DS20006539F table 7-1 and register 7-37 part-specific list, PAC1954-1.
    defaults = (
        (0x01, 2, 0x0700), (0x21, 2, 0x0700), (0x23, 2, 0x0700),
        (0x1C, 1, 0x10), (0x29, 2, 0x5540),
        (0xFD, 1, 0x7B), (0xFE, 1, 0x54), (0xFF, 1, 0x02),
        (0x07, 2, 0), (0x26, 3, 0),
    )
    await Timer(1, unit='us')
    try:
        for reg, size, expected in defaults:
            assert await bus.read(0x10, reg, size) == expected, f'POR register {reg:#04x}'

        # Change writable defaults, latch them, then verify reset restores POR.
        await bus.write(0x10, 0x01, 0xAA55, 2)
        await bus.write(0x10, 0x1C, 0, 1)
        await bus.write(0x10, 0x29, 0, 2)
        await bus.write(0x10, 0)
        await bus.write(0x10, 0)
        assert await bus.read(0x10, 0x21, 2) == 0xAA55
        assert await bus.read(0x10, 0x23, 2) == 0xAA55
        dut.rst.value = 1
        await Timer(1, unit='us')
        dut.rst.value = 0
        await Timer(1, unit='us')
        for reg, size, expected in defaults:
            assert await bus.read(0x10, reg, size) == expected, f'Reset register {reg:#04x}'
    finally:
        clock.cancel()


@cocotb.test(timeout_time=30, timeout_unit='ms')
async def pac_contract(dut):
    dut.rst.value = 1
    dut.nack.value = 0
    dut.samplevalue.value = 0x1234
    dut.scldrive.value = dut.sdadrive.value = 1
    clock = cocotb.start_soon(Clock(dut.clk, 10, unit='ns').start())
    bus = Bus(dut)
    await Timer(1, unit='us')
    dut.rst.value = 0
    await Timer(1, unit='us')
    try:
        # IDs, reset defaults and independent device selection.
        for reg, expected in ((0xFD, 0x7B), (0xFE, 0x54), (0xFF, 2)):
            assert await bus.read(0x10, reg) == expected
        assert await bus.read(0x10, 1, 2) == 0x0700
        assert await bus.read(0x10, 7, 2) == 0
        await bus.write(0x10, 0)
        await bus.write(0x11, 0)
        assert await bus.read(0x10, 7, 2) == 0x1234
        assert await bus.read(0x10, 8, 2) == 0x1235
        assert await bus.read(0x11, 7, 2) == 0x5678
        assert await bus.read(0x10, 0x17, 4) == 0x12340000
        assert await bus.read(0x10, 2, 4) > 0

        # Snapshot changes only on command; active/latched configuration lags.
        dut.samplevalue.value = 0x4321
        assert await bus.read(0x10, 7, 2) == 0x1234
        await bus.write(0x10, 1, 0xAA55, 2)
        await bus.write(0x10, 0x1F)
        assert await bus.read(0x10, 7, 2) == 0x4321
        assert await bus.read(0x10, 0x21, 2) == 0xAA55
        assert await bus.read(0x10, 0x23, 2) == 0x0700
        await bus.write(0x10, 0)
        assert await bus.read(0x10, 0x23, 2) == 0xAA55

        # Three-byte register writes and alert clear after the final read byte.
        await bus.write(0x10, 0x27, 0x123456, 3)
        assert await bus.read(0x10, 0x27, 3) == 0x123456
        await bus.write(0x10, 0x3C, 0x4000, 2)
        await bus.write(0x10, 0x49, 0x008000, 3)
        await bus.write(0x10, 0x1F)
        assert await bus.read(0x10, 0x26, 3) == 0x008000
        assert await bus.read(0x10, 0x26, 3) == 0

        # Absent address and injected address NACK recover without a reset.
        await bus.start()
        await bus.write_byte(0x12 << 1, ack=False)
        await bus.stop()
        dut.nack.value = 1
        for device in (0x10, 0x11):
            await bus.start()
            await bus.write_byte(device << 1, ack=False)
            await bus.stop()
        dut.nack.value = 0
        assert await bus.read(0x10, 0xFE) == 0x54

        # Reset in a partial transaction drops protocol/configuration state.
        await bus.start()
        await bus.write_byte(0x20)
        dut.rst.value = 1
        await Timer(1, unit='us')
        await bus.stop()
        dut.rst.value = 0
        await Timer(1, unit='us')
        assert await bus.read(0x10, 1, 2) == 0x0700
        assert await bus.read(0x10, 7, 2) == 0
    finally:
        clock.cancel()


@pytest.mark.parametrize('scenario', ['pac_power_on_defaults', 'pac_contract'])
def test_pac_model(scenario):
    root = Path(__file__).resolve().parents[2]
    run_surf_vhdl_test(
        test_file=__file__, toplevel='surf.pac1954modelwrapper',
        extra_env=cocotb_filtered_env({}, cocotb_test_filter(scenario)),
        extra_vhdl_sources={'surf': [str(
            root/'devices/Microchip/pac1954/wrappers/Pac1954ModelWrapper.vhd')]})
