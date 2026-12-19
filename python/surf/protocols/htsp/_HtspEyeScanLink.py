#-----------------------------------------------------------------------------
# Title      : HTSP link adapter of the eye-scan runner
#-----------------------------------------------------------------------------
# Description:
# Link evidence of one GT lane of an HtspCaui4Gty for
# surf.xilinx.eyescan.runEyeScan: the HtspAxiL link counters, the raw Ctrl
# word, the Status line fields and the GT loopback, plus the RX reset hook
# registration of the lane's EyeScan child.
#
# A CAUI-4 HTSP link has four GT lanes behind one HtspAxiL, so every value
# here is link-wide. Two RX reset hooks are offered:
#  - connectRxReset: HtspAxiL Ctrl.RxReset, which resets the whole CAUI-4
#    core (RX and TX of all four GT lanes); the four lanes share it, so
#    resetGroup() names the HtspAxiL and the runner refuses --parallel true.
#  - connectEyeScanReset: the per-lane GT EYESCANRESET bit of
#    HtspCaui4GtyGt; it resets only that lane's eye-scan logic, so the lanes
#    can scan in parallel, but the CAUI-4 link still drops briefly at each
#    reset or re-arm (measured as LinkDownCnt steps on a Varium C1100).
#    resetDomain() always names the HtspAxiL, so a lane on this hook is still
#    refused --parallel true next to a lane of the same link on RxReset.
# Ctrl.Loopback is also one register for the four GT lanes (loopbackGroup()
# names the HtspAxiL, so the runner refuses a parallel --loopback run), and
# it is only advertised when it is writable (HtspAxiL writeEn=True).
#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------

from __future__ import annotations

from typing import Any

from surf.xilinx.eyescan import EyeScanLink, RawWordReader

__all__ = ['HtspEyeScanLink']


class HtspEyeScanLink(EyeScanLink):
    """Link adapter of one GT lane of an ``HtspCaui4Gty``.

    Parameters
    ----------
    htsp : surf.protocols.htsp.HtspAxiL
        HTSP core of the link that owns the lane.
    sharedReset : bool, optional
        True when the lane's RX reset hook is ``HtspAxiL`` ``Ctrl.RxReset``
        (see :meth:`connectRxReset`), False when it is the per-lane
        EYESCANRESET (see :meth:`connectEyeScanReset`).
    """

    def __init__(self, htsp: Any, sharedReset: bool = True) -> None:
        self.htsp        = htsp
        self.sharedReset = sharedReset
        self._reader     = None

    @staticmethod
    def connectRxReset(
            gt: Any,
            htsp: Any,
            *,
            settle: float = 1.0,
            timeout: float = 10.0,
            **kwargs: Any) -> None:
        """Register ``htsp.Ctrl.RxReset`` and ``htsp.RxStatus.PhyRxActive`` as the RX reset hook of ``gt.EyeScan``.

        ``RxReset`` resets the whole CAUI-4 core, so the lane returns through
        the core's lane alignment, which takes longer than the GT relock the
        ``setRxReset`` defaults are tuned for; hence the longer ``settle`` and
        ``timeout``. Registration only stores the hook, it never accesses
        hardware. Extra keyword arguments go to ``EyeScan.setRxReset``.
        """
        gt.EyeScan.setRxReset(
            reset   = htsp.Ctrl.RxReset,
            ready   = htsp.RxStatus.PhyRxActive,
            settle  = settle,
            timeout = timeout,
            **kwargs)

    @staticmethod
    def connectEyeScanReset(gt: Any, eyeScanReset: Any, htsp: Any, **kwargs: Any) -> None:
        """Register the lane's EYESCANRESET bit and ``htsp.RxStatus.PhyRxActive`` as the RX reset hook of ``gt.EyeScan``.

        ``eyeScanReset`` is the ``HtspCaui4GtyGt.EyeScanReset[i]`` variable of
        the lane. The link drop it causes is shorter than the ready polling,
        so the fall is usually not seen. Registration only stores the hook, it never
        accesses hardware. Extra keyword arguments go to ``EyeScan.setRxReset``.
        """
        gt.EyeScan.setRxReset(
            reset = eyeScanReset,
            ready = htsp.RxStatus.PhyRxActive,
            **kwargs)

    def counters(self) -> dict:
        rx = self.htsp.RxStatus
        return {
            'LinkReady'                 : int(rx.LinkReady.get()),
            'PhyRxActiveCnt'            : int(rx.PhyRxActiveCnt.get()),
            'LinkDownCnt'               : int(rx.LinkDownCnt.get()),
            'FecCorrectedCodeWordCnt'   : int(rx.FecCorrectedCodeWordCnt.get()),
            'FecUncorrectedCodeWordCnt' : int(rx.FecUncorrectedCodeWordCnt.get()),
        }

    def rawWords(self) -> dict:
        # The Ctrl word that holds Loopback, TxDisable, TxFlowCntlDis and RxReset, read through the Ctrl device
        ctrl = self.htsp.Ctrl
        if self._reader is None:
            self._reader = RawWordReader(ctrl)
        return {'Ctrl': f'0x{self._reader.read32(ctrl.RxReset.offset):08X}'}

    def statusFields(self) -> dict:
        rx = self.htsp.RxStatus
        return {
            'PhyRxActive'    : rx.PhyRxActive.get(),
            'LinkReady'      : rx.LinkReady.get(),
            'RemRxLinkReady' : rx.RemRxLinkReady.get(),
        }

    @property
    def hasLoopback(self) -> bool:
        # Ctrl.Loopback is read-only when the HtspAxiL is built with writeEn=False
        return self.htsp.Ctrl.Loopback.mode == 'RW'

    def resetGroup(self) -> Any:
        # Ctrl.RxReset resets every GT lane of the link, so those lanes share the HtspAxiL as key
        return self.htsp if self.sharedReset else None

    def resetDomain(self) -> Any:
        # Ctrl.RxReset reaches every GT lane of the link, whichever hook this lane uses
        return self.htsp

    def loopbackGroup(self) -> Any:
        # Ctrl.Loopback is one register for every GT lane of the link
        return self.htsp

    def getLoopback(self) -> int:
        return int(self.htsp.Ctrl.Loopback.get())

    def setLoopback(self, value: int) -> None:
        self.htsp.Ctrl.Loopback.set(value)
