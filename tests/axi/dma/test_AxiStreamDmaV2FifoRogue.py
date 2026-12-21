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
# - Sweep: The default BURST_BYTES_G = 4096 and a burst size below 256 bytes,
#   each with an INCR AXI burst type.
# - Stimulus: Real Rogue reads through the PyRogue AxiStreamDmaV2Fifo against a
#   simulated register window that packs the build-generic words at 0x0C and
#   0x18 exactly as AxiStreamDmaV2Fifo.vhd does (AXI_CACHE_G at 0x0C[3:0],
#   AXI_BURST_G at 0x0C[9:8], BUFF_FRAME_WIDTH_G at 0x18[7:0],
#   AXI_BUFFER_WIDTH_G at 0x18[15:8], BURST_BYTES_G at 0x18[31:16]).
# - Checks: Every generic variable decoded from those words must equal the
#   value packed by the RTL, so a bit offset or width mismatch is caught.
# - Timing: Synchronous memory transactions with a bounded Rogue timeout.

import pytest

pr = pytest.importorskip('pyrogue', reason='AxiStreamDmaV2Fifo tests require Rogue/PyRogue')
rogue = pytest.importorskip('rogue', reason='AxiStreamDmaV2Fifo tests require Rogue/PyRogue')
rim = pytest.importorskip('rogue.interfaces.memory')

from surf.axi import AxiStreamDmaV2Fifo  # noqa: E402


class GenericWordsMemory(rim.Slave):
    """Read-only AxiStreamDmaV2Fifo register window; unset words read 0."""

    def __init__(self, words):
        super().__init__(4, 4)
        self.words = words

    def _doTransaction(self, transaction):
        with transaction.lock():
            if transaction.type() == rim.Write or transaction.type() == rim.Post:
                transaction.done()
                return
            data = bytearray(transaction.size())
            for index in range(0, transaction.size(), 4):
                word = self.words.get(transaction.address() + index, 0)
                data[index:index + 4] = word.to_bytes(4, 'little')
            transaction.setData(data, 0)
            transaction.done()


@pytest.mark.parametrize('burst_bytes', [4096, 128])
def test_AxiStreamDmaV2FifoGenerics(burst_bytes):
    generics = {
        'AXI_CACHE_G': 0xF,
        'AXI_BURST_G': 0x1,
        'BUFF_FRAME_WIDTH_G': 20,
        'AXI_BUFFER_WIDTH_G': 30,
        'BURST_BYTES_G': burst_bytes,
    }
    memory = GenericWordsMemory({
        0x0C: generics['AXI_CACHE_G'] | (generics['AXI_BURST_G'] << 8),
        0x18: (generics['BUFF_FRAME_WIDTH_G']
               | (generics['AXI_BUFFER_WIDTH_G'] << 8)
               | (generics['BURST_BYTES_G'] << 16)),
    })
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    root.add(AxiStreamDmaV2Fifo(name='Fifo', memBase=memory))
    try:
        root.start()
        for name, value in generics.items():
            assert root.Fifo.node(name).get() == value, name
    finally:
        root.stop()
