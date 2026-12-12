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
# - Sweep: One pop and one loop FIFO with one push FIFO (the DUT default),
#   three (a non-power-of-two count whose internal lane vectors are padded
#   to four) or four at RANGE_LSB_G=8, or eight at 9 (minimum valid) and 10.
#   A separate negative test places the selector at bit 8 with eight FIFOs
#   and checks the RTL assertion because the push index already occupies
#   bits 8..6.
# - Stimulus: Seed one pop word and read it; write and read the loop space;
#   write one distinct payload with a distinct address nibble into every push
#   FIFO; fill the highest-index push FIFO until its status reports full.
# - Checks: Pop and loop reads return the expected data shape. Every push lane
#   holds exactly its own packed address/data word while the other lanes stay
#   empty, and draining one lane leaves the others valid. The full flag reads
#   back only at the filled lane's own status address, and the drained word
#   count and order match the accepted writes.
# - Timing: The bench waits on the real loop-valid and per-lane push-valid
#   signals and polls the status word after each write, so address decode is
#   checked through the DUT's registered FIFO retirement behavior.

import cocotb
import pytest

from cocotbext.axi import AxiLiteBus, AxiLiteMaster, AxiResp

from tests.common.regression_utils import (
    env_int,
    parameter_case,
    run_surf_vhdl_test,
    sample_after_tpd,
    start_lockstep_clocks,
)

# Address layout of surf.AxiLiteFifoPushPop: awaddr(RANGE_LSB_G+1 downto
# RANGE_LSB_G) selects the pop (0), loop (1) or push (2) space. Inside the push
# space, bits [PUSH_SIZE_C+5:6] select the FIFO and bits [5:2] ride along with
# the payload in pushFifoDout[35:32].
POP_SPACE = 0
LOOP_SPACE = 1
PUSH_SPACE = 2
PUSH_LANE_STRIDE = 0x40
PUSH_WORD_BITS = 36
STATUS_FULL = 0x1
STATUS_AFULL = 0x2

# The wrapper leaves PUSH_ADDR_WIDTH_G at its default of 4, so a lane holds on
# the order of 16 words. The fill loop stops on the full flag; this only bounds
# the loop if that flag never appears.
PUSH_FILL_BOUND = (1 << 4) + 8


class TB:
    def __init__(self, dut):
        self.dut = dut
        self.range_lsb = env_int("RANGE_LSB_G", default=8)
        self.push_count = env_int("PUSH_FIFO_COUNT_G", default=4)
        self.pop_base = POP_SPACE << self.range_lsb
        self.loop_base = LOOP_SPACE << self.range_lsb
        self.push_base = PUSH_SPACE << self.range_lsb

        # Keep all three exposed clocks on true shared edges because this bench
        # is intentionally exercising the synchronous stable subset only.
        self._clock_task = start_lockstep_clocks(dut.axiClk, dut.popFifoClk, dut.pushFifoClk, period_ns=5.0)
        dut.axiClkRst.setimmediatevalue(1)
        dut.popFifoRst.setimmediatevalue(1)
        dut.pushFifoRst.setimmediatevalue(1)
        dut.popFifoWrite.setimmediatevalue(0)
        dut.popFifoDin.setimmediatevalue(0)
        dut.pushFifoRead.setimmediatevalue(0)

        self.axil = AxiLiteMaster(AxiLiteBus.from_prefix(dut, "S_AXI"), dut.axiClk, dut.axiClkRst)

    async def cycle(self, count=1):
        for _ in range(count):
            await sample_after_tpd(self.dut.axiClk)

    async def reset(self):
        # Reset all visible domains together before any descriptor-style FIFO
        # traffic is launched into the combined push/pop wrapper.
        self.dut.axiClkRst.value = 1
        self.dut.popFifoRst.value = 1
        self.dut.pushFifoRst.value = 1
        self.dut.pushFifoRead.value = 0
        await self.cycle(4)
        self.dut.axiClkRst.value = 0
        self.dut.popFifoRst.value = 0
        self.dut.pushFifoRst.value = 0
        await self.cycle(4)

    async def axil_read(self, address: int) -> int:
        txn = await self.axil.read(address, 4)
        assert txn.resp == AxiResp.OKAY
        return int.from_bytes(txn.data, "little")

    async def axil_write(self, address: int, value: int):
        txn = await self.axil.write(address, value.to_bytes(4, "little"))
        assert txn.resp == AxiResp.OKAY

    def push_address(self, lane: int, nibble: int = 0) -> int:
        return self.push_base + lane * PUSH_LANE_STRIDE + (nibble << 2)

    def push_valid(self, lane: int) -> int:
        return (int(self.dut.pushFifoValid.value) >> lane) & 0x1

    def push_dout(self, lane: int) -> int:
        return (int(self.dut.pushFifoDout.value) >> (PUSH_WORD_BITS * lane)) & ((1 << PUSH_WORD_BITS) - 1)

    async def seed_pop_fifo(self, value: int):
        # Present one word on the exported pop FIFO interface and wait for the
        # DUT to make it visible to the AXI-Lite pop address space.
        self.dut.popFifoDin.value = value
        self.dut.popFifoWrite.value = 1
        await self.cycle(1)
        self.dut.popFifoWrite.value = 0
        await self.cycle(3)

    async def wait_push_valid(self, lane: int):
        # The push FIFO write is registered behind the AXI-Lite write response,
        # so give the lane a bounded number of cycles to raise valid.
        for _ in range(20):
            if self.push_valid(lane):
                return
            await self.cycle(1)
        raise AssertionError(f"Timed out waiting for push FIFO lane {lane} to become valid")

    async def pop_push_fifo(self, lane: int) -> int:
        # Drain one word from the selected push lane only after the DUT marks
        # it valid, preserving the external consumer handshake behavior.
        await self.wait_push_valid(lane)
        value = self.push_dout(lane)
        self.dut.pushFifoRead.value = 1 << lane
        await self.cycle(1)
        self.dut.pushFifoRead.value = 0
        await self.cycle(1)
        return value

    async def wait_loop_valid(self):
        # The loop FIFO behaves like a real FIFO-backed storage path, so wait
        # until the DUT reports valid data before reading the mapped word back.
        for _ in range(20):
            if int(self.dut.loopFifoValid.value):
                return
            await self.cycle(1)
        raise AssertionError("Timed out waiting for loop FIFO data")


@cocotb.test()
async def combined_pop_loop_and_push_spaces_test(dut):
    tb = TB(dut)
    await tb.reset()

    # Exercise the pop path first so the bench proves the wrapper still
    # exposes the dequeue side correctly alongside the loop and push regions.
    await tb.seed_pop_fifo(0x12345678)
    pop_value = await tb.axil_read(tb.pop_base)

    # Then fill and read back the loop FIFO region through the mapped address
    # space, waiting for the DUT to advertise valid loop data.
    await tb.axil_write(tb.loop_base, 0x89ABCDEF)
    await tb.wait_loop_valid()
    loop_value = await tb.axil_read(tb.loop_base)

    # Finally, drive the push address space and confirm the external push FIFO
    # sees the packed address nibble plus payload word on lane 0.
    await tb.axil_write(tb.push_address(0, 0x3), 0xCAFEBABE)
    pushed = await tb.pop_push_fifo(0)

    # Reading the push region returns the addressed lane's status: bit 0 is
    # full and bit 1 is almost-full. Lane 0 has just been drained.
    push_status = await tb.axil_read(tb.push_address(0))

    # As with the standalone pop/loop bench, bit 0 is overlaid with the DUT's
    # valid-bit convention on the readable FIFO-backed spaces.
    assert pop_value == (0x12345678 & ~0x1)
    assert loop_value == (0x89ABCDEF & ~0x1)
    assert pushed == ((0x3 << 32) | 0xCAFEBABE)
    assert (push_status & 0x3) == 0


@cocotb.test()
async def push_fifo_lanes_independently_addressable_test(dut):
    tb = TB(dut)
    await tb.reset()

    lanes = list(range(tb.push_count))

    # Give every lane a distinct payload and a distinct low address nibble so a
    # word that lands in the wrong lane, or carries the wrong nibble, is
    # visible in that lane's own output word.
    payloads = {lane: 0xA5000000 | (lane << 16) | (0xFF - lane) for lane in lanes}
    nibbles = {lane: 0xF - lane for lane in lanes}
    expected = {lane: (nibbles[lane] << 32) | payloads[lane] for lane in lanes}

    for lane in lanes:
        await tb.axil_write(tb.push_address(lane, nibbles[lane]), payloads[lane])

    # Every lane must now hold exactly its own word, and no lane may report a
    # full condition through its own status address.
    for lane in lanes:
        await tb.wait_push_valid(lane)
        observed = tb.push_dout(lane)
        assert observed == expected[lane], (
            f"push lane {lane}: expected {expected[lane]:#011x}, observed {observed:#011x}"
        )
        status = await tb.axil_read(tb.push_address(lane))
        assert (status & (STATUS_FULL | STATUS_AFULL)) == 0, f"push lane {lane} status {status:#x}"

    # Drain from the highest index down. After each drain only the drained lane
    # may have gone empty; the remaining lower lanes must still hold their word.
    for lane in reversed(lanes):
        value = await tb.pop_push_fifo(lane)
        assert value == expected[lane], (
            f"push lane {lane} drained {value:#011x}, expected {expected[lane]:#011x}"
        )
        for other in lanes:
            want = 1 if other < lane else 0
            assert tb.push_valid(other) == want, (
                f"after draining lane {lane}: lane {other} valid={tb.push_valid(other)}, expected {want}"
            )


@cocotb.test()
async def push_fifo_full_status_decode_test(dut):
    tb = TB(dut)
    await tb.reset()

    lanes = list(range(tb.push_count))
    lane = lanes[-1]

    # Fill the highest-index lane one word at a time, checking its own status
    # word after each write, so every accepted write is accounted for and the
    # loop stops at the first full indication.
    written = []
    for index in range(PUSH_FILL_BOUND):
        word = 0x5A000000 | (lane << 16) | index
        await tb.axil_write(tb.push_address(lane), word)
        written.append(word)
        status = await tb.axil_read(tb.push_address(lane))
        if status & STATUS_FULL:
            break
    else:
        raise AssertionError(f"push lane {lane} never reported full after {PUSH_FILL_BOUND} writes")

    # The full flag belongs to the filled lane only; every other lane's status
    # address must read idle and its output must still be empty.
    for other in lanes:
        if other == lane:
            continue
        status = await tb.axil_read(tb.push_address(other))
        assert (status & (STATUS_FULL | STATUS_AFULL)) == 0, f"push lane {other} status {status:#x}"
        assert tb.push_valid(other) == 0, f"push lane {other} unexpectedly valid"

    # Drain the filled lane and confirm count and order match what was accepted;
    # the fill writes used nibble 0, so the upper word bits are zero.
    drained = [await tb.pop_push_fifo(lane) for _ in written]
    assert drained == written, f"push lane {lane} drained {len(drained)} words, mismatch against writes"
    assert tb.push_valid(lane) == 0, f"push lane {lane} still valid after draining {len(written)} words"
    status = await tb.axil_read(tb.push_address(lane))
    assert (status & (STATUS_FULL | STATUS_AFULL)) == 0, f"push lane {lane} status {status:#x} after drain"


PARAMETER_SWEEP = [
    parameter_case("push1_range_lsb_8", PUSH_FIFO_COUNT_G="1", RANGE_LSB_G="8"),
    parameter_case("push3_range_lsb_8", PUSH_FIFO_COUNT_G="3", RANGE_LSB_G="8"),
    parameter_case("push4_range_lsb_8", PUSH_FIFO_COUNT_G="4", RANGE_LSB_G="8"),
    parameter_case("push8_range_lsb_9", PUSH_FIFO_COUNT_G="8", RANGE_LSB_G="9"),
    parameter_case("push8_range_lsb_10", PUSH_FIFO_COUNT_G="8", RANGE_LSB_G="10"),
]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_AxiLiteFifoPushPop(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.axilitefifopushpopipintegrator",
        parameters=parameters,
        extra_env=parameters,
    )


def test_push_index_overlaps_space_selector(caplog):
    # GHDL stops at time zero. Check the diagnostic as well as the failure so
    # an unrelated build error or a later FIFO timeout cannot pass this test.
    with caplog.at_level("INFO", logger="cocotb"), pytest.raises(SystemExit):
        run_surf_vhdl_test(
            test_file=__file__,
            toplevel="surf.axilitefifopushpopipintegrator",
            parameters={"PUSH_FIFO_COUNT_G": "8", "RANGE_LSB_G": "8"},
        )

    assert "RANGE_LSB_G is too small for PUSH_FIFO_COUNT_G: must be greater than 8" in caplog.text
