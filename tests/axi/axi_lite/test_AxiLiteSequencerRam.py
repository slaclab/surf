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
# - Sweep: Two small inferred-RAM cases that differ only in
#   WAIT_FOR_RESPONSE_G: false acknowledges the start write immediately and
#   leaves a done marker at address zero, true holds the acknowledge until the
#   sequence has finished.
# - Stimulus: Load sequenced write/read commands through the slave-side
#   AXI-Lite port and start them either by writing the size to address zero or
#   by pulsing `extStart`/`extSize`. One external case also presents a host
#   AXI-Lite write to the RAM window while the external sequence is running.
# - Checks: The downstream AXI-Lite RAM must see the sequenced write and the
#   sequencer RAM entry for the read must hold the returned data. An
#   AXI-started sequence must be acknowledged exactly once and must not report
#   `extBusy`/`extDone`. An externally started sequence must never raise
#   AWREADY/WREADY or BVALID on the slave port, must report `extBusy` and a
#   single `extDone` pulse, and a host write pending during it must be
#   executed and acknowledged exactly once after `extDone`.
# - Timing: A bounded watch task samples the slave write channel and the
#   external status at every rising edge (after delta settling, as the AXI
#   master sees it) so a spurious or swallowed handshake is visible as a cycle
#   index. Address-zero polling is only used for the non-waiting done marker.

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import with_timeout

from tests.common.regression_utils import env_flag, sample_after_delta_cycles, sample_after_tpd
from cocotbext.axi import AxiLiteBus, AxiLiteMaster, AxiLiteRam, AxiResp

from tests.common.regression_utils import parameter_case, run_surf_vhdl_test

CLK_PERIOD_NS = 5.0

# Rising edges observed by one write-channel watch. A one-entry sequence
# completes in well under this window, including the downstream handshake.
WATCH_CYCLES = 128


class SlaveWriteChannelWatch:
    """Record slave write-channel and external-status activity per clock edge.

    The AXI-Lite master samples AWREADY/WREADY/BVALID at the rising edge, so
    the watch samples there as well (delta-settled, before the TPD_G update of
    the next cycle) and keeps the cycle index of every asserted cycle.
    """

    def __init__(self, dut):
        self.dut = dut
        self.awready_cycles = []
        self.wready_cycles = []
        self.bvalid_cycles = []
        self.ext_busy_cycles = []
        self.ext_done_cycles = []
        self.awvalid_while_busy = False

    async def run(self, cycles):
        for cycle in range(cycles):
            await sample_after_delta_cycles(self.dut.axilClk)
            busy = int(self.dut.extBusy.value)
            if int(self.dut.S_AXI_AWREADY.value):
                self.awready_cycles.append(cycle)
            if int(self.dut.S_AXI_WREADY.value):
                self.wready_cycles.append(cycle)
            if int(self.dut.S_AXI_BVALID.value):
                self.bvalid_cycles.append(cycle)
            if busy:
                self.ext_busy_cycles.append(cycle)
            if int(self.dut.extDone.value):
                self.ext_done_cycles.append(cycle)
            if busy and int(self.dut.S_AXI_AWVALID.value):
                self.awvalid_while_busy = True

    def write_channel_summary(self):
        return (
            f"awready={self.awready_cycles} wready={self.wready_cycles} "
            f"bvalid={self.bvalid_cycles} extDone={self.ext_done_cycles}"
        )


class TB:
    def __init__(self, dut):
        self.dut = dut
        self.axil = None
        self.ram = None
        self.wait_for_response = env_flag("WAIT_FOR_RESPONSE_G", default=False)

        cocotb.start_soon(Clock(dut.axilClk, CLK_PERIOD_NS, unit="ns").start())
        dut.axilRst.setimmediatevalue(1)
        dut.extStart.setimmediatevalue(0)
        dut.extSize.setimmediatevalue(0)

    async def cycle(self, count=1):
        for _ in range(count):
            await sample_after_tpd(self.dut.axilClk)

    async def reset(self):
        self.dut.axilRst.setimmediatevalue(1)
        self.dut.extStart.value = 0
        self.dut.extSize.value = 0
        await self.cycle(3)
        self.dut.axilRst.value = 0
        await self.cycle(3)

    def start_agents(self):
        if self.axil is None:
            self.axil = AxiLiteMaster(AxiLiteBus.from_prefix(self.dut, "S_AXI"), self.dut.axilClk, self.dut.axilRst)
        if self.ram is None:
            self.ram = AxiLiteRam(AxiLiteBus.from_prefix(self.dut, "M_AXI"), self.dut.axilClk, self.dut.axilRst, size=2**16)

    async def load_entry(self, index, data, address, read=False):
        # RAM entry `index` (1-based) is one sequenced transaction: the low
        # word is the write data (or where read data lands), the high word is
        # address[31:2] & '0' & RnW.
        await self.axil.write_dword(8 * index, data)
        await self.axil.write_dword(8 * index + 4, address | (1 if read else 0))

    def start_write_channel_watch(self):
        # Finite watch task; the caller awaits the returned task before it
        # inspects the recorded cycles.
        watch = SlaveWriteChannelWatch(self.dut)
        task = cocotb.start_soon(watch.run(WATCH_CYCLES))
        return watch, task

    async def pulse_ext_start(self, size):
        # One-cycle external start. The size is only sampled in the start cycle.
        self.dut.extSize.value = size
        self.dut.extStart.value = 1
        await self.cycle(1)
        self.dut.extStart.value = 0
        self.dut.extSize.value = 0

    async def wait_done_marker(self):
        for _ in range(80):
            if await self.axil.read_dword(0x00) == 0xFFFFFFFF:
                return
            await self.cycle(1)
        raise AssertionError("Timed out waiting for sequencer done marker")


@cocotb.test()
async def programmed_write_then_read_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Entry 1 writes 0xDEADBEEF to downstream 0x20, entry 2 reads it back.
    await tb.load_entry(1, 0xDEADBEEF, 0x00000020)
    await tb.load_entry(2, 0x00000000, 0x00000020, read=True)
    await tb.cycle(2)

    # Start the two-entry sequence through the register map.
    watch, watch_task = tb.start_write_channel_watch()
    if tb.wait_for_response:
        # The start write is only acknowledged once the sequence has finished,
        # so the downstream write must already be visible when it returns.
        await tb.axil.write_dword(0x00, 0x00000002)
        assert tb.ram.read(0x20, 4) == b"\xEF\xBE\xAD\xDE"
    else:
        await tb.axil.write_dword(0x00, 0x00000002)
        await tb.wait_done_marker()
    await watch_task

    # The start write is answered exactly once and the sequence was not
    # reported as externally started.
    assert len(watch.bvalid_cycles) == 1, watch.write_channel_summary()
    assert watch.ext_busy_cycles == [], watch.ext_busy_cycles
    assert watch.ext_done_cycles == [], watch.ext_done_cycles

    assert tb.ram.read(0x20, 4) == b"\xEF\xBE\xAD\xDE"
    assert await tb.axil.read_dword(0x10) == 0xDEADBEEF
    assert await tb.axil.read_dword(0x14) == 0x00000021


@cocotb.test()
async def external_start_no_write_response_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Entry 1 writes 0xCAFE0001 to downstream 0x40.
    await tb.load_entry(1, 0xCAFE0001, 0x00000040)
    await tb.cycle(2)

    # Run the one-entry sequence from the external port with no host write
    # outstanding, then let the watch window close.
    watch, watch_task = tb.start_write_channel_watch()
    await tb.pulse_ext_start(1)
    await watch_task

    assert watch.ext_busy_cycles, "external start did not make the sequencer busy"
    assert len(watch.ext_done_cycles) == 1, watch.ext_done_cycles
    assert tb.ram.read(0x40, 4) == b"\x01\x00\xFE\xCA"

    # There was no slave write to answer, so the write channel must stay idle.
    assert watch.awready_cycles == [], watch.write_channel_summary()
    assert watch.wready_cycles == [], watch.write_channel_summary()
    assert watch.bvalid_cycles == [], watch.write_channel_summary()

    # The slave port still serves an ordinary RAM write afterwards.
    await tb.axil.write_dword(0x10, 0x5A5A5A5A)
    assert await tb.axil.read_dword(0x10) == 0x5A5A5A5A


@cocotb.test()
async def external_start_pending_axi_write_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Entry 1 writes 0xCAFE0002 to downstream 0x40. Entry 2's low word gets a
    # known value so the later host write is visible as a change.
    await tb.load_entry(1, 0xCAFE0002, 0x00000040)
    await tb.axil.write_dword(0x10, 0xA5A5A5A5)
    await tb.cycle(2)

    # Start externally, then present a host write to the RAM window one cycle
    # later so it is pending while the external sequence runs.
    watch, watch_task = tb.start_write_channel_watch()
    await tb.pulse_ext_start(1)
    await tb.cycle(1)
    write_task = cocotb.start_soon(tb.axil.write(0x10, (0x12345678).to_bytes(4, "little")))
    await watch_task
    write_resp = await with_timeout(write_task, WATCH_CYCLES * CLK_PERIOD_NS, "ns")

    assert watch.awvalid_while_busy, "host write was not pending during the external sequence"
    assert len(watch.ext_done_cycles) == 1, watch.ext_done_cycles
    assert tb.ram.read(0x40, 4) == b"\x02\x00\xFE\xCA"

    # Exactly one write handshake and one response, both after the sequence
    # ended, and the write must actually have reached the RAM.
    assert len(watch.awready_cycles) == 1, watch.write_channel_summary()
    assert len(watch.wready_cycles) == 1, watch.write_channel_summary()
    assert len(watch.bvalid_cycles) == 1, watch.write_channel_summary()
    assert watch.awready_cycles[0] > watch.ext_done_cycles[0], watch.write_channel_summary()
    assert write_resp.resp == AxiResp.OKAY
    assert await tb.axil.read_dword(0x10) == 0x12345678


PARAMETER_SWEEP = [
    parameter_case("two_step_inferred_ram", WAIT_FOR_RESPONSE_G="false"),
    parameter_case("wait_for_response", WAIT_FOR_RESPONSE_G="true"),
]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_AxiLiteSequencerRam(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.axilitesequencerramipintegrator",
        parameters=parameters,
        extra_env=parameters,
    )
