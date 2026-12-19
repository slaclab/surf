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
# - Sweep: Cover byte packing and non-word-multiple 3-to-4/4-to-3 conversion
#   with TSTRB enabled through the existing IP integrator wrapper.
# - Stimulus: Send incrementing payload frames through AXI-Stream agents,
#   and drive strobes directly for all-data and mixed data/position bytes.
# - Checks: Output bytes, byte qualifiers, frame boundaries, `tid`, and `tdest`
#   must match end-to-end, including all-data and mixed data/position bytes.
# - Timing: Apply bounded output stalls and check that buffered beats stay
#   stable until accepted.

import itertools
import os

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge
from cocotbext.axi import AxiStreamBus, AxiStreamFrame, AxiStreamSink, AxiStreamSource

from tests.common.regression_utils import run_surf_vhdl_test


class TB:
    def __init__(self, dut):
        self.dut = dut
        self.source = None
        self.sink = None

        cocotb.start_soon(Clock(dut.AXIS_ACLK, 5.0, unit="ns").start())
        dut.AXIS_ARESETN.setimmediatevalue(0)

    async def reset(self):
        self.dut.AXIS_ARESETN.setimmediatevalue(0)
        for _ in range(4):
            await RisingEdge(self.dut.AXIS_ACLK)
        self.dut.AXIS_ARESETN.value = 1
        for _ in range(2):
            await RisingEdge(self.dut.AXIS_ACLK)

    def start_agents(self):
        if self.source is None:
            self.source = AxiStreamSource(AxiStreamBus.from_prefix(self.dut, "S_AXIS"), self.dut.AXIS_ACLK, self.dut.AXIS_ARESETN, reset_active_level=False)
        if self.sink is None:
            self.sink = AxiStreamSink(AxiStreamBus.from_prefix(self.dut, "M_AXIS"), self.dut.AXIS_ACLK, self.dut.AXIS_ARESETN, reset_active_level=False)


@cocotb.test()
async def narrow_gearbox_payload_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    payload = bytes(itertools.islice(itertools.cycle(range(256)), 11))
    frame = AxiStreamFrame(payload)
    frame.tid = 1
    frame.tdest = 1
    await tb.source.send(frame)

    rx_frame = await tb.sink.recv()
    assert rx_frame.tdata == payload
    assert rx_frame.tid == frame.tid
    assert rx_frame.tdest == frame.tdest


@cocotb.test(skip=os.environ.get("S_HAS_TSTRB", "0") != "1")
async def gearbox_tstrb_test(dut):
    tb = TB(dut)
    slave_bytes = len(dut.S_AXIS_TSTRB)
    master_bytes = len(dut.M_AXIS_TSTRB)
    dut.S_AXIS_TVALID.value = 0
    dut.S_AXIS_TDATA.value = 0
    dut.S_AXIS_TSTRB.value = 0
    dut.S_AXIS_TKEEP.value = (1 << slave_bytes) - 1
    dut.S_AXIS_TLAST.value = 0
    dut.S_AXIS_TID.value = 1
    dut.S_AXIS_TDEST.value = 1
    dut.S_AXIS_TUSER.value = 0
    dut.M_AXIS_TREADY.value = 0
    await tb.reset()
    # Allow the wrapper's reset synchronizer to release before sending data.
    for _ in range(4):
        await FallingEdge(dut.AXIS_ACLK)

    # Drive TSTRB directly because the AXI Stream agents do not carry it.
    for mixed in (False, True):
        payload = bytes(range(0x40, 0x40 + 3 * slave_bytes))
        strobes = [int(not mixed or i % 3 != 1) for i in range(len(payload))]
        sent = 0
        received = 0
        held = None
        for cycle in range(100):
            await FallingEdge(dut.AXIS_ACLK)
            dut.M_AXIS_TREADY.value = int(cycle % 5 >= 2)
            dut.S_AXIS_TVALID.value = int(sent < len(payload))
            if sent < len(payload):
                dut.S_AXIS_TDATA.value = int.from_bytes(payload[sent:sent + slave_bytes], "little")
                dut.S_AXIS_TSTRB.value = sum(bit << i for i, bit in enumerate(strobes[sent:sent + slave_bytes]))
                dut.S_AXIS_TLAST.value = int(sent + slave_bytes == len(payload))

            # Sample accepted beats before the registered TPD update.
            await RisingEdge(dut.AXIS_ACLK)
            await ReadOnly()
            if dut.S_AXIS_TVALID.value and dut.S_AXIS_TREADY.value:
                sent += slave_bytes
            valid = int(dut.M_AXIS_TVALID.value)
            beat = tuple(int(getattr(dut, "M_AXIS_" + name).value)
                         for name in ("TDATA", "TKEEP", "TSTRB", "TLAST", "TID", "TDEST"))
            if held is not None:
                assert valid and beat == held, "Output changed while stalled"
            held = beat if valid and not dut.M_AXIS_TREADY.value else None
            if valid and dut.M_AXIS_TREADY.value:
                data = payload[received:received + master_bytes]
                strb = strobes[received:received + master_bytes]
                assert data, "Unexpected output beat"
                assert beat[0] & ((1 << (8 * len(data))) - 1) == int.from_bytes(data, "little")
                assert beat[1] == (1 << len(data)) - 1
                assert beat[2] == sum(bit << i for i, bit in enumerate(strb)), "TSTRB did not follow input byte qualifiers"
                received += len(data)
                assert beat[3:] == (int(received == len(payload)), 1, 1)
                if received == len(payload):
                    assert sent == len(payload)
                    break
        else:
            raise AssertionError("Timed out waiting for gearbox frame")

        await FallingEdge(dut.AXIS_ACLK)
        dut.S_AXIS_TVALID.value = 0

    # Drain the final handshake and reject any extra output beats.
    for _ in range(4):
        await RisingEdge(dut.AXIS_ACLK)
        await ReadOnly()
        assert not dut.M_AXIS_TVALID.value


@pytest.mark.parametrize(
    "parameters",
    [
        pytest.param({"BYTE_PACKER_MODE": "1", "M_TDATA_NUM_BYTES": "4", "S_TDATA_NUM_BYTES": "3"}, id="pack_3_to_4"),
        pytest.param({"M_TDATA_NUM_BYTES": "4", "S_TDATA_NUM_BYTES": "3", "S_HAS_TSTRB": "1", "M_HAS_TSTRB": "1"}, id="tstrb_3_to_4"),
        pytest.param({"M_TDATA_NUM_BYTES": "3", "S_TDATA_NUM_BYTES": "4", "S_HAS_TSTRB": "1", "M_HAS_TSTRB": "1"}, id="tstrb_4_to_3"),
    ],
)
def test_AxiStreamGearbox(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.axistreamgearboxipintegrator",
        parameters=parameters,
        extra_env=parameters,
    )
