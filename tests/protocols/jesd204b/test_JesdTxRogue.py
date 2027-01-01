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
# - Sweep: numTxLanes of 1, 2, 8 and 16 (the JesdTxReg L_G maximum).
# - Stimulus: Real Rogue start and reads of a JesdTx device against an emulated
#   register image. Every lane status word (0x40 + 4*lane) has its six status
#   bits set, and the word after the last lane also has those bits set so any
#   read beyond the lane range is visible.
# - Checks: Root.start() succeeds, and GTReady, DataValid, IlasActive, nSync,
#   TxEnabled and SysRefDetected are numTxLanes bits wide and read all lanes
#   set, matching the JesdTxReg status layout.
# - Timing: Synchronous memory transactions. Control registers and the
#   firmware status sources themselves are not exercised.

import pytest

pr = pytest.importorskip('pyrogue', reason='JesdTx tests require Rogue/PyRogue')
rim = pytest.importorskip('rogue.interfaces.memory', reason='JesdTx tests require Rogue/PyRogue')

from surf.protocols.jesd204b import JesdTx  # noqa: E402

STATUS_BASE = 0x40   # JesdTxReg: per-lane status words at 0x40 + 4*lane
STATUS_BITS = 0x3F   # GTReady, DataValid, IlasActive, nSync, TxEnabled, SysRefDetected
STATUS_VARS = ['GTReady', 'DataValid', 'IlasActive', 'nSync', 'TxEnabled', 'SysRefDetected']


class RegisterImage(rim.Slave):
    """Byte-addressed register image that keeps every write."""

    def __init__(self, size=0x1000):
        super().__init__(4, size)
        self.image = bytearray(size)

    def setWord(self, address, value):
        self.image[address:address + 4] = value.to_bytes(4, 'little')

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


@pytest.mark.parametrize('numTxLanes', [1, 2, 8, 16])
def test_lane_status_width(numTxLanes):
    memory = RegisterImage()
    for lane in range(numTxLanes + 1):
        memory.setWord(STATUS_BASE + 4 * lane, STATUS_BITS)
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    root.add(JesdTx(name='Tx', memBase=memory, numTxLanes=numTxLanes))
    try:
        root.start()
        for name in STATUS_VARS:
            var = root.Tx.node(name)
            assert len(var.bitSize) == numTxLanes, name
            assert var.get() == (1 << numTxLanes) - 1, name
    finally:
        root.stop()
