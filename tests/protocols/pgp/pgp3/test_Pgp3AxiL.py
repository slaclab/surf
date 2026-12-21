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
# - Sweep: Keep one common-clock register wrapper with the writable monitor
#   surface enabled, which is the Pgp3Core default (EN_PGP_MON_G=true).
# - Stimulus: Toggle the TX control register (0x080) disable and flow-control
#   bits, then drive the local TX disable and reset inputs directly.
# - Checks: The exported pgpTxIn disable, flow-control and reset fields must be
#   driven and must follow both the register state and the local inputs.
# - Timing: The bench waits several AXI-Lite clock cycles after each change so
#   the two-stage TX control synchronizers settle before sampling.

import cocotb
import pytest

from tests.axi.utils import axil_read_u32, axil_write_u32
from tests.common.regression_utils import parameter_case
from tests.protocols.pgp.axil_test_utils import PgpAxiLiteTb
from tests.protocols.pgp.pgp_test_utils import run_pgp_wrapper_test


def resolved(signal) -> int:
    assert signal.value.is_resolvable, f"{signal._name} is not driven"
    return int(signal.value)


@cocotb.test()
async def pgp3_axil_tx_control_test(dut):
    tb = PgpAxiLiteTb(dut, initial_values={"locTxDisable": 0, "locResetTx": 0})
    await tb.reset()
    tb.start_axil_master()
    assert tb.axil is not None
    await tb.cycle(4)

    # Out of reset nothing is disabled or held in reset.
    assert resolved(dut.txDisableOut) == 0
    assert resolved(dut.flowCntlDisOut) == 0
    assert resolved(dut.resetTxOut) == 0

    # TxDisable (bit 1) must reach pgpTxIn.disable independently of
    # FlowControlDisable (bit 0).
    await axil_write_u32(tb.axil, 0x080, 0x2)
    assert await axil_read_u32(tb.axil, 0x080) == 0x2
    await tb.cycle(4)
    assert resolved(dut.txDisableOut) == 1
    assert resolved(dut.flowCntlDisOut) == 0

    await axil_write_u32(tb.axil, 0x080, 0x1)
    await tb.cycle(4)
    assert resolved(dut.txDisableOut) == 0
    assert resolved(dut.flowCntlDisOut) == 1

    await axil_write_u32(tb.axil, 0x080, 0x0)
    await tb.cycle(4)
    assert resolved(dut.txDisableOut) == 0
    assert resolved(dut.flowCntlDisOut) == 0

    # The local TX disable and reset inputs must pass through to pgpTxIn.
    dut.locTxDisable.value = 1
    dut.locResetTx.value = 1
    await tb.cycle(2)
    assert resolved(dut.txDisableOut) == 1
    assert resolved(dut.resetTxOut) == 1

    dut.locTxDisable.value = 0
    dut.locResetTx.value = 0
    await tb.cycle(2)
    assert resolved(dut.txDisableOut) == 0
    assert resolved(dut.resetTxOut) == 0


PARAMETER_SWEEP = [parameter_case("common_clock_axil")]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_Pgp3AxiL(parameters):
    run_pgp_wrapper_test(
        test_file=__file__,
        toplevel="surf.pgp3axildirectwrapper",
        wrapper_source="protocols/pgp/pgp3/core/wrappers/Pgp3AxiLDirectWrapper.vhd",
        extra_env=parameters,
    )
