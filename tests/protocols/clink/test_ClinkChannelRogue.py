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
# - Sweep: Distinct 4-bit patterns for the software camera control value and
#   enable mask of one ClinkChannel placed at the ClinkTop channel A offset.
# - Stimulus: Real Rogue writes of SwControlValue and SwControlEn into an
#   emulated register image.
# - Checks: Each variable lands on the ClinkReg.vhd word that drives the same
#   field: x"118" is swCamCtrlEn and x"11C" is swCamCtrl.
# - Timing: Synchronous memory transactions. Other ClinkChannel registers and
#   the ClinkCtrl override logic itself are not exercised.

import pytest

pr = pytest.importorskip('pyrogue', reason='ClinkChannel tests require Rogue/PyRogue')
rim = pytest.importorskip('rogue.interfaces.memory', reason='ClinkChannel tests require Rogue/PyRogue')

from surf.protocols.clink import ClinkChannel  # noqa: E402

CHAN_A_BASE = 0x100       # ClinkTop places Ch[0] at 0x100
SW_CAM_CTRL_EN = 0x118    # ClinkReg.vhd: chanConfig(0).swCamCtrlEn
SW_CAM_CTRL = 0x11C       # ClinkReg.vhd: chanConfig(0).swCamCtrl


class RegisterImage(rim.Slave):
    """Byte-addressed register image that keeps every write."""

    def __init__(self, size=0x1000):
        super().__init__(4, size)
        self.image = bytearray(size)

    def word(self, address):
        return int.from_bytes(self.image[address:address + 4], 'little')

    def _doTransaction(self, transaction):
        address = transaction.address()
        size = transaction.size()
        with transaction.lock():
            if transaction.type() in (rim.Write, rim.Post):
                data = bytearray(size)
                transaction.getData(data, 0)
                self.image[address:address + size] = data
            else:
                transaction.setData(self.image[address:address + size], 0)
            transaction.done()


@pytest.mark.parametrize('value,enable', [(0x5, 0xA), (0xC, 0x3)])
def test_sw_control_register_offsets(value, enable):
    memory = RegisterImage()
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    root.add(ClinkChannel(name='Ch', memBase=memory, offset=CHAN_A_BASE))
    try:
        root.start()
        root.Ch.SwControlValue.set(value)
        root.Ch.SwControlEn.set(enable)
        assert memory.word(SW_CAM_CTRL_EN) == enable
        assert memory.word(SW_CAM_CTRL) == value
    finally:
        root.stop()
