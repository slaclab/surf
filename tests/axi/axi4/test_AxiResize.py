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
# - Sweep: Use a curated four-case matrix covering equal-width bypass,
#   32-bit-to-64-bit upsize, 64-bit-to-32-bit downsize, and 128-bit-to-32-bit
#   (4:1) downsize. Downsize writes also cover partial, sparse, and zero
#   strobes in single- and multi-beat bursts.
# - Stimulus: Drive one aligned AXI write burst and one aligned AXI read burst
#   through the slave port while a downstream AXI RAM model services the
#   master side of the wrapper.
# - Checks: Payload bytes must round-trip exactly, the downstream memory image
#   must match the write payload, and the accepted downstream `AWLEN`/`ARLEN`
#   values must match the resized beat count for the active widths. Direct
#   write checks compare every accepted W beat and its WLAST against the
#   advertised length, including zero-strobe slices.
# - Timing: The bench checks accepted downstream transactions after the slave
#   side bursts complete so the resize logic is measured on actual handshakes,
#   not only on source intent. Direct write checks sample handshakes before
#   registered TPD updates and verify stable W outputs during periodic stalls.

import os

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, with_timeout

from tests.common.regression_utils import sample_after_delta_cycles, sample_after_tpd
from cocotbext.axi import AxiBus, AxiMaster, AxiRam

from tests.common.regression_utils import parameter_case, run_surf_vhdl_test


def logic_int(value) -> int:
    try:
        return int(value)
    except ValueError:
        return 0


class TB:
    def __init__(self, dut):
        self.dut = dut
        self.slave_bytes = int(os.environ["SLAVE_DATA_BYTES_G"])
        self.master_bytes = int(os.environ["MASTER_DATA_BYTES_G"])
        self.aw_meta = []
        self.ar_meta = []

        cocotb.start_soon(Clock(dut.axiClk, 5.0, unit="ns").start())

        dut.axiRst.setimmediatevalue(1)
        self.master = None
        self.ram = None

        # Lifetime monitors retained by the bench until cocotb ends the test.
        self._monitor_tasks = (
            cocotb.start_soon(self._monitor_aw()),
            cocotb.start_soon(self._monitor_ar()),
        )

    async def cycle(self, count=1):
        for _ in range(count):
            await sample_after_tpd(self.dut.axiClk)

    async def reset(self):
        # Reset the wrapper shims and the resize state so each parameter case
        # starts from an empty partial-beat accumulator.
        self.dut.axiRst.setimmediatevalue(1)
        await self.cycle(3)
        self.dut.axiRst.value = 0
        await self.cycle(3)

    def start_agents(self):
        if self.master is None:
            self.master = AxiMaster(AxiBus.from_prefix(self.dut, "S_AXI"), self.dut.axiClk, self.dut.axiRst)
        if self.ram is None:
            self.ram = AxiRam(AxiBus.from_prefix(self.dut, "M_AXI"), self.dut.axiClk, self.dut.axiRst, size=2**16)

    async def _monitor_aw(self):
        """Lifetime agent: record resized write metadata for this test."""
        while True:
            await sample_after_tpd(self.dut.axiClk)
            if logic_int(self.dut.M_AXI_AWVALID.value) and logic_int(self.dut.M_AXI_AWREADY.value):
                self.aw_meta.append(
                    (
                        int(self.dut.M_AXI_AWADDR.value),
                        int(self.dut.M_AXI_AWLEN.value),
                        int(self.dut.M_AXI_AWSIZE.value),
                    )
                )

    async def _monitor_ar(self):
        """Lifetime agent: record resized read metadata for this test."""
        while True:
            await sample_after_tpd(self.dut.axiClk)
            if logic_int(self.dut.M_AXI_ARVALID.value) and logic_int(self.dut.M_AXI_ARREADY.value):
                self.ar_meta.append(
                    (
                        int(self.dut.M_AXI_ARADDR.value),
                        int(self.dut.M_AXI_ARLEN.value),
                        int(self.dut.M_AXI_ARSIZE.value),
                    )
                )


@cocotb.test()
async def write_read_round_trip_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    payload_len = 2 * max(tb.slave_bytes, tb.master_bytes)
    payload = bytes((0x40 + i) & 0xFF for i in range(payload_len))
    address = 0x0020

    write_resp = await with_timeout(tb.master.write(address, payload, awid=3), 2, "us")
    read_resp = await with_timeout(tb.master.read(address, payload_len, arid=2), 2, "us")

    expected_beats = (payload_len + tb.master_bytes - 1) // tb.master_bytes
    expected_size = tb.master_bytes.bit_length() - 1

    assert write_resp.resp == 0
    assert bytes(read_resp) == payload
    assert read_resp.resp == 0
    assert tb.ram.read(address, payload_len) == payload
    assert tb.aw_meta[-1] == (address, expected_beats - 1, expected_size)
    assert tb.ar_meta[-1] == (address, expected_beats - 1, expected_size)


@cocotb.test(skip=int(os.getenv("SLAVE_DATA_BYTES_G", "0")) <= int(os.getenv("MASTER_DATA_BYTES_G", "0")))
async def partial_strobe_downsize_test(dut):
    tb = TB(dut)
    # Drive the write channels directly so WSTRB is independent of AWSIZE.
    for prefix, fields in (
        ("S_AXI_", "AWID AWADDR AWLEN AWSIZE AWBURST AWLOCK AWCACHE AWPROT "
         "AWREGION AWQOS AWVALID WID WDATA WSTRB WLAST WVALID BREADY "
         "ARID ARADDR ARLEN ARSIZE ARBURST ARLOCK ARCACHE ARPROT ARREGION "
         "ARQOS ARVALID RREADY"),
        ("M_AXI_", "AWREADY WREADY BID BRESP BVALID ARREADY RID RDATA RRESP RLAST RVALID"),
    ):
        for field in fields.split():
            getattr(dut, prefix + field).value = 0
    await tb.reset()

    ratio = tb.slave_bytes // tb.master_bytes
    full = (1 << tb.slave_bytes) - 1
    low = (1 << tb.master_bytes) - 1
    high = low << (tb.slave_bytes - tb.master_bytes)
    sparse = sum(1 << (i * tb.master_bytes + tb.master_bytes - 1) for i in range(ratio))
    cases = ((low,), (high,), (0,), (sparse,), (full,), (low, 0, high, 0))

    def active_data(word, strobe):
        # Only strobed byte lanes have defined write data.
        return word & sum(0xFF << (8 * i) for i in range(tb.master_bytes) if strobe & (1 << i))

    for stalls in (False, True):
        for masks in cases:
            await FallingEdge(dut.axiClk)
            dut.S_AXI_AWADDR.value = 0x20
            dut.S_AXI_AWID.value = 3
            dut.S_AXI_AWLEN.value = len(masks) - 1
            dut.S_AXI_AWSIZE.value = tb.slave_bytes.bit_length() - 1
            dut.S_AXI_AWBURST.value = 1
            dut.S_AXI_AWCACHE.value = 0xF
            dut.S_AXI_AWVALID.value = 1
            dut.M_AXI_AWREADY.value = 1
            await sample_after_delta_cycles(dut.axiClk)
            assert int(dut.S_AXI_AWREADY.value) == 1
            assert int(dut.M_AXI_AWVALID.value) == 1
            assert int(dut.M_AXI_AWLEN.value) == len(masks) * ratio - 1
            assert int(dut.M_AXI_AWSIZE.value) == tb.master_bytes.bit_length() - 1
            await FallingEdge(dut.axiClk)
            dut.S_AXI_AWVALID.value = 0

            words = [int.from_bytes(bytes(0x40 + i + j * tb.slave_bytes
                                         for i in range(tb.slave_bytes)), "little")
                     for j in range(len(masks))]
            expected = [
                (active_data(word >> (8 * tb.master_bytes * i), mask >> (tb.master_bytes * i)),
                 (mask >> (tb.master_bytes * i)) & low,
                 int(j == len(masks) - 1 and i == ratio - 1), 3)
                for j, (word, mask) in enumerate(zip(words, masks)) for i in range(ratio)
            ]
            accepted = 0
            observed = []
            held = None
            # Set inputs between edges and sample handshakes before registered TPD updates.
            for cycle in range(64):
                await FallingEdge(dut.axiClk)
                dut.S_AXI_WVALID.value = int(accepted < len(masks))
                if accepted < len(masks):
                    dut.S_AXI_WDATA.value = words[accepted]
                    dut.S_AXI_WSTRB.value = masks[accepted]
                    dut.S_AXI_WLAST.value = int(accepted == len(masks) - 1)
                    dut.S_AXI_WID.value = 3
                dut.M_AXI_WREADY.value = int(not stalls or cycle % 4 == 3)
                await sample_after_delta_cycles(dut.axiClk)
                valid = int(dut.M_AXI_WVALID.value)
                ready = int(dut.M_AXI_WREADY.value)
                beat = tuple(int(signal.value) for signal in
                             (dut.M_AXI_WDATA, dut.M_AXI_WSTRB, dut.M_AXI_WLAST, dut.M_AXI_WID))
                if held is not None:
                    assert valid and beat == held, "W output changed while stalled"
                held = beat if valid and not ready else None
                if valid and ready:
                    observed.append((active_data(beat[0], beat[1]), *beat[1:]))
                if accepted < len(masks) and int(dut.S_AXI_WREADY.value):
                    accepted += 1
            assert accepted == len(masks)
            assert observed == expected, f"masks={masks}, stalls={stalls}: {observed} != {expected}"


PARAMETER_SWEEP = [
    parameter_case("equal_width", SLAVE_DATA_BYTES_G="4", MASTER_DATA_BYTES_G="4"),
    parameter_case("upsize", SLAVE_DATA_BYTES_G="4", MASTER_DATA_BYTES_G="8"),
    parameter_case("downsize", SLAVE_DATA_BYTES_G="8", MASTER_DATA_BYTES_G="4"),
    parameter_case("downsize_4to1", SLAVE_DATA_BYTES_G="16", MASTER_DATA_BYTES_G="4"),
]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_AxiResize(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.axiresizeipintegrator",
        parameters=parameters,
        extra_env=parameters,
        extra_vhdl_sources={
            "surf": [
                "axi/axi4/ip_integrator/SlaveAxiIpIntegrator.vhd",
                "axi/axi4/ip_integrator/MasterAxiIpIntegrator.vhd",
                "axi/axi4/ip_integrator/AxiResizeIpIntegrator.vhd",
            ],
        },
    )
