##############################################################################
## This file is part of 'SLAC Firmware Standard Library'.
## It is subject to the license terms in the LICENSE.txt file found in the
## top-level directory of this distribution and at:
##    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
## No part of 'SLAC Firmware Standard Library', including this file,
## may be copied, modified, propagated, or distributed except according to
## the terms contained in the LICENSE.txt file.
##############################################################################

# Emulated GTYE3 (UltraScale GTY) and GTHE4 (UltraScale+ GTH) DRP memories for
# the eye-scan tests. The GTHE3 state machine is reused as it is, since it
# derives every field position from the live driver variables.
#
# GTYE3 (UG578 Table B-2) has the GTYE4 eye-scan layout: status words at 0x251
# to 0x253, ten individually named words per mask array, RX_DATA_WIDTH codes
# up to 160 bits and RX_INT_DATAWIDTH up to 2, so its model is the GTYE4 one
# with a 64-bit seed. No GTYE3 card has been run.
#
# GTHE4 (UG576 Table C-2 and the UltraScale+ entry of Table 4-20) has the same
# layout: ten mask words per array over an 80-bit Sdata bus, with the data of a
# W-bit lane at bits 80-W to 79, which a KU15P (MicrowaveMuxBpEthGen2) showed.
# Its model is therefore the GTYE4 sampler over the Gthe4Channel positions,
# seeded as a 32-bit lane (RX_DATA_WIDTH raw 6, RX_INT_DATAWIDTH raw 1) like
# the SURF UltraScale+ GTH IP cores, with the eye-scan 4T clock phase word
# 0x094 seeded so the scan's writes to it are checked.

import pytest

pr = pytest.importorskip('pyrogue', reason='Eye-scan tests require Rogue/PyRogue')

from tests.xilinx.eyescan.gthe3_eye_model import Gthe3EyeModel  # noqa: E402
from tests.xilinx.eyescan.gtye4_eye_model import Gtye4EyeModel  # noqa: E402

# Seed of the clock phase word 0x094: SAMPLE_CLK_PHASE (bit 9) and unnamed bits set, both phase bits 0
CLK_PHASE_SEED = 0x8201


class Gtye3EyeModel(Gtye4EyeModel):
    """GTYE4 sampler model over the Gtye3Channel field positions."""

    FAMILY = 'GTYE3'


class Gthe4EyeModel(Gtye4EyeModel):
    """GTYE4 sampler model (80-bit bus, ten words per mask array) over the Gthe4Channel field positions.

    Seeded as a 32-bit lane like the SURF UltraScale+ GTH IP cores, and with
    the eye-scan 4T clock phase word that the GTHE4 scan writes.
    """

    FAMILY = 'GTHE4'

    def seedHardwareLike(self, gt):
        """Load the register values of a cold GTH lane: W 32 (RX_DATA_WIDTH raw 6, RX_INT_DATAWIDTH raw 1), RXOUT_DIV 1."""
        Gthe3EyeModel.seedHardwareLike(self, gt)

    def seedNeighbours(self, gt):
        """Fill the shared words, all thirty mask words and the clock phase word with non-zero values."""
        super().seedNeighbours(gt)
        self.setWord(gt.USE_PCS_CLK_PHASE_SEL.offset >> 2, CLK_PHASE_SEED)

    def seedSnapshot(self, gt):
        """Raw words of every register the engine reads or writes, the clock phase word included."""
        words = super().seedSnapshot(gt)
        addr = gt.USE_PCS_CLK_PHASE_SEL.offset >> 2
        words[addr] = self.word(addr)
        return dict(sorted(words.items()))


def _makeRoot(cls, model, neighbours, **kw):
    import surf.xilinx as xil
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    gt = getattr(xil, cls)(name='Gt', memBase=model)
    root.add(gt)
    model.seedHardwareLike(gt)
    if neighbours:
        model.seedNeighbours(gt)
    root.start()
    return root, gt, model


def makeGtye3Root(neighbours=True, **kw):
    """Started root with one Gtye3Channel over an emulated GT; returns (root, gt, model)."""
    return _makeRoot('Gtye3Channel', Gtye3EyeModel(**kw), neighbours)


def makeGthe4Root(neighbours=True, **kw):
    """Started root with one Gthe4Channel over an emulated GT; returns (root, gt, model)."""
    return _makeRoot('Gthe4Channel', Gthe4EyeModel(**kw), neighbours)


# JESD204b lane roots: a JesdRx core and one GT channel behind a LaneMemory,
# the RX reset hook on the shared ResetGTs and the DataValid bit of the lane.
# GTHE3 is the AMC carrier (KU040) case; GTHE4 the UltraScale+ (KU15P) carrier.
JESD_FAMILIES = {
    'GTHE3': ('Gthe3Channel', Gthe3EyeModel),
    'GTHE4': ('Gthe4Channel', Gthe4EyeModel),
}


def makeJesdLaneRoot(family='GTHE3', numRxLanes=4, lane=0, neighbours=True, riseReads=2, seed=None, **kw):
    """Started root with a JesdRx and one GT channel of ``family`` behind LaneMemory.

    ``seed(mem)``, when given, fills the JesdRx words before the fake's ready
    bit is registered, so a seed may set every lane's status word and the
    chosen lane still starts ready. The reset hook of the EyeScan child is
    registered through ``JesdRxEyeScanLink.connectRxReset`` on ``ResetGTs``
    and the ``DataValid`` bit of ``lane``, with short timings.
    Returns (root, gt, jesdRx, model, mem).
    """
    import surf.protocols.jesd204b as jesd
    import surf.xilinx as xil
    from tests.xilinx.eyescan.gthe3_eye_model import LaneMemory
    cls, modelCls = JESD_FAMILIES[family]
    model = modelCls(**kw)
    mem = LaneMemory(model, riseReads=riseReads)
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    jesdRx = jesd.JesdRx(name='JesdRx', offset=0x0, memBase=mem, numRxLanes=numRxLanes)
    gt = getattr(xil, cls)(name='Gt', offset=LaneMemory.GT_BASE, memBase=mem)
    root.add(jesdRx)
    root.add(gt)
    model.seedHardwareLike(gt)
    if neighbours:
        model.seedNeighbours(gt)
    root.start()
    if seed is not None:
        seed(mem)
    # DataValid spans every lane: the ready bit of this lane is bit 1 of the lane's status word
    mem.attachBits(jesdRx.ResetGTs, int(jesdRx.DataValid.address) + 4 * lane, jesdRx.DataValid.bitOffset[0])
    jesd.JesdRxEyeScanLink.connectRxReset(gt, jesdRx, lane, settle=0.0, fallWait=0.05, timeout=0.5)
    return root, gt, jesdRx, model, mem
