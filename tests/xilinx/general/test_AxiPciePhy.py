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
# - Sweep: Link Capabilities and Link Status values for a plain x16 link, an
#   x8 link with ASPM L0s support (Link Capabilities bit 10), and an x16 link
#   with Link Training active (Link Status bit 11).
# - Stimulus: Real Rogue reads of an AxiPciePhy against an emulated PCI
#   configuration space whose capability list is Power Management at 0x40
#   followed by PCI Express at 0x60, then a LinkStatus evaluation.
# - Checks: LnkCapWidth and LnkStaWidth report bits 9:4 only. Bit 8 of an x16
#   width survives the uint8 array elements returned by rogue >= v6.6.0, and
#   the flags in bits 10 and 11 do not leak into the width. LnkCapSpeed and
#   LnkStaSpeed report bits 3:0.
# - Timing: Synchronous memory transactions with a bounded Rogue timeout. The
#   capability list walk beyond the second entry is not exercised.

import pytest

pr = pytest.importorskip('pyrogue', reason='AxiPciePhy tests require Rogue/PyRogue')
rim = pytest.importorskip('rogue.interfaces.memory', reason='AxiPciePhy tests require Rogue/PyRogue')

from surf.xilinx import AxiPciePhy  # noqa: E402

PM_CAP = 0x40    # First capability, named by the Capabilities Pointer at 0x34
PCIE_CAP = 0x60  # PCI Express capability, named by the PM capability next pointer


class ConfigSpace(rim.Slave):
    """Read-only PCI configuration space image."""

    def __init__(self, linkCap, linkStatus):
        super().__init__(4, 0x100)
        self.image = bytearray(0x100)
        self.image[0x34] = PM_CAP
        self.image[PM_CAP:PM_CAP + 2] = bytes([0x01, PCIE_CAP])
        self.image[PCIE_CAP] = 0x10
        self.image[PCIE_CAP + 0x0C:PCIE_CAP + 0x0E] = linkCap.to_bytes(2, 'little')
        self.image[PCIE_CAP + 0x12:PCIE_CAP + 0x14] = linkStatus.to_bytes(2, 'little')

    def _doTransaction(self, transaction):
        with transaction.lock():
            address = transaction.address()
            transaction.setData(self.image[address:address + transaction.size()], 0)
            transaction.done()


@pytest.mark.parametrize('linkCap,linkStatus,capSpeed,capWidth,staSpeed,staWidth', [
    (0x0104, 0x0103, '16', 16, '8', 16),  # Plain x16: width bit 8 is in the high byte
    (0x0484, 0x0083, '16', 8,  '8', 8),   # x8 with ASPM L0s support
    (0x0104, 0x0903, '16', 16, '8', 16),  # x16 with Link Training active
], ids=['x16', 'x8_aspm_l0s', 'x16_link_training'])
def test_link_speed_and_width_decode(linkCap, linkStatus, capSpeed, capWidth, staSpeed, staWidth):
    memory = ConfigSpace(linkCap, linkStatus)
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    phy = AxiPciePhy(name='Phy', memBase=memory)
    root.add(phy)
    try:
        root.start()
        # Fill the block cache from the emulated registers, then decode it
        root.ReadAll()
        phy.LinkStatus.get()
        assert phy.LnkCapSpeed.valueDisp() == capSpeed
        assert phy.LnkCapWidth.value() == capWidth
        assert phy.LnkStaSpeed.valueDisp() == staSpeed
        assert phy.LnkStaWidth.value() == staWidth
    finally:
        root.stop()
