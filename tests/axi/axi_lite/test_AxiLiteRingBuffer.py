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
# - Sweep: Keep one lockstep-clock 32-bit capture configuration with a 16-entry
#   RAM (RAM_ADDR_WIDTH_G = 4) so the pre-wrap and post-wrap readout contract
#   can be proven with short directed sample streams.
# - Stimulus: Enable capture through the external control pins, push a short
#   sample stream that stays below the RAM depth, then clear the buffer. A
#   second scenario pushes exactly RAM-depth samples and then a few more so the
#   write pointer wraps and the oldest samples are retired.
# - Checks: The control register must report the configured depth field, the
#   enabled state, and a buffer length equal to the number of readable samples.
#   AXI-Lite word 1 (offset 0x04) must return the oldest retained sample and
#   word BufferLength the newest, both before and after the wrap. After the
#   wrap the readable window is the newest 2**RAM_ADDR_WIDTH_G - 1 samples.
#   Clearing must return the length to zero.
# - Timing: Each sample is a single-cycle dataValid pulse. The bench waits for
#   the pointer synchronizer FIFOs to settle before reading status and relies
#   on the DUT's own RAM-read latency tracking so each sample is returned by a
#   single AXI-Lite read.

import cocotb
import pytest

from cocotbext.axi import AxiLiteBus, AxiLiteMaster, AxiResp

from tests.common.regression_utils import run_surf_vhdl_test, sample_after_tpd, start_lockstep_clocks

# Matches the RAM_ADDR_WIDTH_G default of the IP integrator wrapper.
RAM_ADDR_WIDTH = 4
RAM_DEPTH = 2**RAM_ADDR_WIDTH
LENGTH_MASK = RAM_DEPTH - 1


def expected_window(samples):
    # The pointers keep one RAM slot free so an empty buffer can be told apart
    # from a full one. Once the write pointer wraps, the readable window is
    # the newest RAM_DEPTH - 1 samples; before that every sample is readable.
    if len(samples) < RAM_DEPTH:
        return list(samples)
    return list(samples[-(RAM_DEPTH - 1):])


class TB:
    def __init__(self, dut):
        self.dut = dut

        # Drive the data and AXI-Lite domains from the same coroutine because
        # this wrapper is intentionally proving the true common-clock path.
        self._clock_task = start_lockstep_clocks(dut.dataClk, dut.axilClk, period_ns=5.0)

        dut.dataRst.setimmediatevalue(1)
        dut.axilRst.setimmediatevalue(1)
        dut.dataValid.setimmediatevalue(0)
        dut.dataValue.setimmediatevalue(0)
        dut.bufferEnable.setimmediatevalue(0)
        dut.bufferClear.setimmediatevalue(0)

        self.axil = AxiLiteMaster(AxiLiteBus.from_prefix(dut, "S_AXI"), dut.axilClk, dut.axilRst)

    async def cycle(self, count=1):
        for _ in range(count):
            await sample_after_tpd(self.dut.axilClk)

    async def reset(self):
        # Return both domains and the external control pins to a known idle
        # state before exercising any capture or readout behavior.
        self.dut.dataRst.value = 1
        self.dut.axilRst.value = 1
        self.dut.dataValid.value = 0
        self.dut.bufferEnable.value = 0
        self.dut.bufferClear.value = 0
        await self.cycle(4)
        self.dut.dataRst.value = 0
        self.dut.axilRst.value = 0
        await self.cycle(6)

    async def read_reg(self, address: int) -> int:
        txn = await self.axil.read(address, 4)
        assert txn.resp == AxiResp.OKAY
        return int.from_bytes(txn.data, "little")

    async def read_length(self) -> int:
        # The low RAM_ADDR_WIDTH_G bits of the control word are the number of
        # readable samples.
        return (await self.read_reg(0x00)) & LENGTH_MASK

    async def read_window(self, length: int) -> list:
        # Sample words start at offset 0x04: word 1 is the oldest retained
        # sample and word `length` is the newest. The DUT stalls the AXI-Lite
        # response for its RAM-read latency, so one read returns the sample.
        return [await self.read_reg(word * 4) for word in range(1, length + 1)]

    async def push_value(self, value: int):
        self.dut.dataValue.value = value
        self.dut.dataValid.value = 1
        await self.cycle(1)
        self.dut.dataValid.value = 0
        await self.cycle(1)

    async def push_samples(self, samples):
        for sample in samples:
            await self.push_value(sample)
        # Allow firstAddr/bufferLength to cross the synchronizer FIFOs.
        await self.cycle(6)

    async def check_window(self, samples, label: str):
        # Compare both the advertised length and the sample words against the
        # window the ring buffer should retain after `samples` were pushed.
        expected = expected_window(samples)
        length = await self.read_length()
        observed = await self.read_window(len(expected))
        self.dut._log.info(
            f"{label}: pushed={len(samples)} length={length} "
            f"expected={[hex(v) for v in expected]} observed={[hex(v) for v in observed]}"
        )
        assert length == len(expected), f"{label}: length {length} != {len(expected)} after {len(samples)} samples"
        assert observed == expected, f"{label}: words 1..{len(expected)} {observed} != {expected}"


@cocotb.test()
async def capture_readout_and_clear_test(dut):
    tb = TB(dut)
    await tb.reset()

    # The empty control register still reports the configured RAM address width
    # in bits [27:20], so the reset value is not all-zero.
    assert await tb.read_reg(0x00) == (RAM_ADDR_WIDTH << 20)

    # Enable capture through the DUT's external control path and confirm the
    # synchronized status bit reflects that the data-side path is running.
    tb.dut.bufferEnable.value = 1
    await tb.cycle(6)

    control = await tb.read_reg(0x00)
    assert ((control >> 29) & 0x1) == 1

    # Fewer samples than the RAM depth: every sample must be readable, the
    # length must count all of them, and word 1 (offset 0x04) must be the
    # oldest sample.
    samples = [0x10, 0x21, 0x32, 0x43, 0x54, 0x65]
    await tb.push_samples(samples)
    await tb.check_window(samples, "pre-wrap")

    # Clearing through the external control path should flush the visible
    # buffer length back to zero.
    tb.dut.bufferClear.value = 1
    await tb.cycle(2)
    tb.dut.bufferClear.value = 0
    await tb.cycle(6)
    assert await tb.read_length() == 0


@cocotb.test()
async def wrap_readout_test(dut):
    tb = TB(dut)
    await tb.reset()

    tb.dut.bufferEnable.value = 1
    await tb.cycle(6)

    # Fill every RAM entry: the write pointer lands back on firstAddr, which
    # retires the oldest sample so the window is RAM_DEPTH - 1 deep.
    samples = [0x100 + index for index in range(RAM_DEPTH)]
    await tb.push_samples(samples)
    await tb.check_window(samples, "full")

    # Keep pushing past the wrap: the window must slide so that word 1 is
    # still the oldest retained sample and word BufferLength the newest.
    extra = [0x200 + index for index in range(5)]
    await tb.push_samples(extra)
    samples.extend(extra)
    await tb.check_window(samples, "post-wrap")


@pytest.mark.parametrize("parameters", [pytest.param({}, id="lockstep_32bit")])
def test_AxiLiteRingBuffer(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.axiliteringbufferipintegrator",
        parameters=parameters,
        extra_env=parameters,
    )
