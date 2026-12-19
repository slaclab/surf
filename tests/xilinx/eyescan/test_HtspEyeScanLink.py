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
# - Sweep: the HTSP link adapter of the command-line runner (HtspEyeScanLink)
#   and the HtspCaui4GtyGt device: link counters, raw Ctrl word, Status fields,
#   loopback, the two RX reset hooks (Ctrl.RxReset shared by the link, the
#   per-lane EYESCANRESET bit), the reset and loopback groups, the read-only
#   loopback of a writeEn=False core, and Status and Bathtub runs through
#   runEyeScan.
# - Stimulus: real Rogue transactions against an HtspAxiL and one emulated
#   GTYE4 channel behind LaneMemory (HtspAxiL window at 0x0000, GT at 0x1000),
#   the HtspAxiL words seeded before the fake's ready bit is registered.
# - Checks: counters, raw words and Status fields are reads only; the hooks
#   keep the adapter's timings and pulse their own bit, leaving the neighbour
#   bits as they were; resetGroup names the HtspAxiL only for the shared
#   reset, so two lanes of one link are refused --parallel true before any
#   write; resetDomain names the HtspAxiL under either hook, so a shared-reset
#   lane next to a per-lane-reset lane of the same link is refused too, in
#   either lane order, while two per-lane-reset lanes scan in parallel;
#   loopbackGroup names the HtspAxiL, so a parallel --loopback run of
#   two lanes of one link is refused before any write even with per-lane
#   resets, while a sequential one sets and restores the mode around each
#   lane in turn; a read-only Ctrl.Loopback is not advertised, so --loopback
#   is refused before any write; a Bathtub run ends OK under either hook,
#   records the HTSP evidence and leaves the Ctrl word unchanged.
# - Timing: countReads=1, a zero settle and a reduced floor and grid keep each
#   run to a few seconds.

import os

import pytest

pr = pytest.importorskip('pyrogue', reason='Eye-scan tests require Rogue/PyRogue')
rogue = pytest.importorskip('rogue', reason='Eye-scan tests require Rogue/PyRogue')

import surf.protocols.htsp as htsp  # noqa: E402
import surf.xilinx as xil  # noqa: E402
import surf.xilinx.eyescan as es  # noqa: E402

from tests.xilinx.eyescan.gthe3_eye_model import LaneMemory, fieldOf32  # noqa: E402
from tests.xilinx.eyescan.gtye4_eye_model import Gtye4EyeModel  # noqa: E402
from tests.xilinx.eyescan.test_EyeScanBathtub import gauss  # noqa: E402
from tests.xilinx.eyescan.test_EyeScanRunner import BATHTUB, run, writes  # noqa: E402

# HtspAxiL words (byte addresses) of the emulated link
CTRL_WORD       = 0x030     # Loopback[2:0], TxDisable[8], TxFlowCntlDis[9], RxReset[10]
PHY_ACTIVE_CNT  = 0x600
LINK_DOWN_CNT   = 0x610
FEC_COR_CNT     = 0x614
FEC_UNCOR_CNT   = 0x618
STATUS_WORD     = 0x710     # PhyRxActive[0], LinkReady[1], RemRxLinkReady[2]

# Ctrl word neighbours of RxReset: Loopback = 2 and TxFlowCntlDis
CTRL_SEED = 0x2 | (1 << 9)

# A spare word inside the LaneMemory window that stands in for the HtspCaui4GtyGt EyeScanReset word
EYE_RESET_WORD = 0xF00

COUNTERS = {'LinkReady', 'PhyRxActiveCnt', 'LinkDownCnt', 'FecCorrectedCodeWordCnt', 'FecUncorrectedCodeWordCnt'}


def seedHtsp(mem):
    mem.words[CTRL_WORD] = CTRL_SEED
    mem.words[STATUS_WORD] = 0x3            # PhyRxActive and LinkReady, RemRxLinkReady low
    mem.words[PHY_ACTIVE_CNT] = 5
    mem.words[LINK_DOWN_CNT] = 4
    mem.words[FEC_COR_CNT] = 1234
    mem.words[FEC_UNCOR_CNT] = 0


class EyeResetStandIn(pr.Device):
    """EyeScanReset[i] bits laid out as in HtspCaui4GtyGt, at a word the fake can watch."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        for i in range(4):
            self.add(pr.RemoteVariable(
                name=f'EyeScanReset[{i}]', offset=0x0, bitOffset=i, bitSize=1, base=pr.Bool, mode='RW'))


@pytest.fixture
def htspLanes():
    roots = []

    def make(eyeScanReset=False, riseReads=2, writeEn=True, **kw):
        kw.setdefault('countReads', 1)
        kw.setdefault('berFn', gauss)
        model = Gtye4EyeModel(**kw)
        mem = LaneMemory(model, riseReads=riseReads)
        root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
        dev = htsp.HtspAxiL(name='Htsp', offset=0x0, memBase=mem, writeEn=writeEn)
        gt = xil.Gtye4Channel(name='Gt', offset=LaneMemory.GT_BASE, memBase=mem)
        ctrl = EyeResetStandIn(name='GtCtrl', offset=EYE_RESET_WORD, memBase=mem)
        root.add(dev)
        root.add(gt)
        root.add(ctrl)
        model.seedHardwareLike(gt)
        model.seedNeighbours(gt)
        root.start()
        seedHtsp(mem)
        statusAddr, phyLsb, _ = fieldOf32(dev.RxStatus.PhyRxActive)
        if eyeScanReset:
            mem.attachBits(ctrl.EyeScanReset[1], statusAddr, phyLsb)
            htsp.HtspEyeScanLink.connectEyeScanReset(gt, ctrl.EyeScanReset[1], dev, settle=0.0, fallWait=0.05, timeout=0.5)
        else:
            mem.attachBits(dev.Ctrl.RxReset, statusAddr, phyLsb)
            htsp.HtspEyeScanLink.connectRxReset(gt, dev, settle=0.0, fallWait=0.05, timeout=0.5)
        roots.append(root)
        return gt, dev, ctrl, model, mem

    yield make
    for root in roots:
        root.stop()


def target(gt, dev, number=0, sharedReset=True):
    return es.EyeScanLane(lane=number, gt=gt, link=htsp.HtspEyeScanLink(dev, sharedReset=sharedReset))

#################################################################


def test_counters_raw_words_and_status_fields_are_reads_only(htspLanes):
    gt, dev, ctrl, model, mem = htspLanes()
    before = writes(model, mem)
    link = htsp.HtspEyeScanLink(dev)
    counters = link.counters()
    assert set(counters) == COUNTERS
    assert all(type(value) is int for value in counters.values())
    assert counters == {'LinkReady': 1, 'PhyRxActiveCnt': 5, 'LinkDownCnt': 4,
                        'FecCorrectedCodeWordCnt': 1234, 'FecUncorrectedCodeWordCnt': 0}
    assert link.rawWords() == {'Ctrl': f'0x{CTRL_SEED:08X}'}
    assert link.statusFields() == {'PhyRxActive': True, 'LinkReady': True, 'RemRxLinkReady': False}
    assert writes(model, mem) == before


def test_loopback_reads_and_writes_the_link_loopback_field(htspLanes):
    gt, dev, ctrl, model, mem = htspLanes()
    link = htsp.HtspEyeScanLink(dev)
    assert link.hasLoopback is True
    assert link.getLoopback() == 2
    link.setLoopback(0)
    assert mem.words[CTRL_WORD] == CTRL_SEED & ~0x7
    link.setLoopback(2)
    assert mem.words[CTRL_WORD] == CTRL_SEED


def test_connect_rx_reset_keeps_the_htsp_timings_and_pulses_rx_reset_cleanly(htspLanes):
    gt, dev, ctrl, model, mem = htspLanes()
    gt.EyeScan.clearRxReset()
    htsp.HtspEyeScanLink.connectRxReset(gt, dev)
    hook = gt.EyeScan._hook
    assert (hook.settle, hook.timeout, hook.fallWait, hook.hold) == (1.0, 10.0, 0.5, 0.05)
    assert gt.EyeScan.RxResetHook.get() == f'{dev.Ctrl.RxReset.path} / {dev.RxStatus.PhyRxActive.path}'
    count = len(mem.writes)
    hook.pulse()
    # Bit 10 set then cleared, the neighbour bits kept through the read-modify-write
    assert mem.writes[count:] == [(CTRL_WORD, CTRL_SEED | (1 << 10)), (CTRL_WORD, CTRL_SEED)]


def test_connect_eye_scan_reset_pulses_only_the_lane_bit(htspLanes):
    gt, dev, ctrl, model, mem = htspLanes(eyeScanReset=True)
    mem.words[EYE_RESET_WORD] = 0
    hook = gt.EyeScan._hook
    assert gt.EyeScan.RxResetHook.get() == f'{ctrl.EyeScanReset[1].path} / {dev.RxStatus.PhyRxActive.path}'
    count = len(mem.writes)
    hook.pulse()
    assert mem.writes[count:] == [(EYE_RESET_WORD, 1 << 1), (EYE_RESET_WORD, 0)]


def test_reset_group_names_the_htsp_core_only_for_the_shared_reset(htspLanes):
    gt, dev, ctrl, model, mem = htspLanes()
    assert htsp.HtspEyeScanLink(dev).resetGroup() is dev
    assert htsp.HtspEyeScanLink(dev, sharedReset=False).resetGroup() is None


def test_reset_domain_names_the_htsp_core_for_either_hook_and_the_base_link_has_none(htspLanes):
    gt, dev, ctrl, model, mem = htspLanes()
    assert htsp.HtspEyeScanLink(dev).resetDomain() is dev
    assert htsp.HtspEyeScanLink(dev, sharedReset=False).resetDomain() is dev
    assert es.EyeScanLink().resetDomain() is None


def test_loopback_group_names_the_htsp_core_and_the_base_link_has_none(htspLanes):
    gt, dev, ctrl, model, mem = htspLanes()
    assert htsp.HtspEyeScanLink(dev).loopbackGroup() is dev
    assert htsp.HtspEyeScanLink(dev, sharedReset=False).loopbackGroup() is dev
    assert es.EyeScanLink().loopbackGroup() is None


def test_a_read_only_loopback_is_not_advertised_and_loopback_is_refused_before_any_write(htspLanes, tmp_path):
    # writeEn=False makes Ctrl.RxReset read-only too, so the lane uses the per-lane EYESCANRESET hook
    gt, dev, ctrl, model, mem = htspLanes(eyeScanReset=True, writeEn=False)
    assert dev.Ctrl.Loopback.mode == 'RO'
    link = htsp.HtspEyeScanLink(dev, sharedReset=False)
    assert link.hasLoopback is False
    before = writes(model, mem)
    with pytest.raises(ValueError, match='no loopback control'):
        run([*BATHTUB, '--loopback', '0'], [es.EyeScanLane(lane=0, gt=gt, link=link)], tmp_path)
    assert os.listdir(tmp_path) == []
    assert writes(model, mem) == before
    assert mem.words[CTRL_WORD] == CTRL_SEED


def test_a_parallel_loopback_run_of_two_lanes_of_one_link_is_refused_before_any_write(htspLanes, tmp_path):
    # Per-lane resets would allow the parallel scan, the shared loopback control must still refuse it
    gt, dev, ctrl, model, mem = htspLanes(eyeScanReset=True)
    targets = [target(gt, dev, number=0, sharedReset=False), target(gt, dev, number=1, sharedReset=False)]
    before = writes(model, mem)
    with pytest.raises(ValueError, match=f'Invalid lanes 0 and 1: one loopback control \\({dev.path}\\) covers both'):
        run([*BATHTUB, '--numLane', '2', '--loopback', '0'], targets, tmp_path)
    assert os.listdir(tmp_path) == []
    assert writes(model, mem) == before
    assert mem.words[CTRL_WORD] == CTRL_SEED


def test_a_sequential_loopback_run_sets_and_restores_the_mode_around_each_lane(htspLanes, tmp_path, capsys):
    gt, dev, ctrl, model, mem = htspLanes(eyeScanReset=True)
    targets = [target(gt, dev, number=0, sharedReset=False), target(gt, dev, number=1, sharedReset=False)]
    count = len(mem.writes)
    code, plan = run([*BATHTUB, '--numLane', '2', '--loopback', '0', '--parallel', 'false'], targets, tmp_path)
    assert code == 0
    out = capsys.readouterr().out
    assert 'Lane[0] bathtub status=OK' in out and 'Lane[1] bathtub status=OK' in out
    # Each lane scans in mode 0 and puts mode 2 back before the next lane starts: set, restore, set, restore
    loops = [value & 0x7 for addr, value in mem.writes[count:] if addr == CTRL_WORD]
    assert loops == [0, 2, 0, 2]
    assert mem.words[CTRL_WORD] == CTRL_SEED


def test_two_lanes_of_one_link_are_refused_a_parallel_scan_before_any_write(htspLanes, tmp_path):
    gt, dev, ctrl, model, mem = htspLanes()
    targets = [target(gt, dev, number=0), target(gt, dev, number=1)]
    before = writes(model, mem)
    with pytest.raises(ValueError, match=f'Invalid lanes 0 and 1: one RX reset \\({dev.path}\\) covers both'):
        run([*BATHTUB, '--numLane', '2'], targets, tmp_path)
    assert os.listdir(tmp_path) == []
    assert writes(model, mem) == before


@pytest.mark.parametrize('sharedLane', [0, 1])
def test_a_shared_reset_lane_and_a_per_lane_reset_lane_of_one_link_are_refused_a_parallel_scan_before_any_write(
        htspLanes, sharedLane, tmp_path):
    # Ctrl.RxReset of the shared-reset lane also resets the GT of the per-lane-reset lane, in either lane order
    gt, dev, ctrl, model, mem = htspLanes()
    targets = [target(gt, dev, number=n, sharedReset=(n == sharedLane)) for n in (0, 1)]
    before = writes(model, mem)
    with pytest.raises(ValueError, match=f'Invalid lanes 0 and 1: one RX reset \\({dev.path}\\) covers both'):
        run([*BATHTUB, '--numLane', '2'], targets, tmp_path)
    assert os.listdir(tmp_path) == []
    assert writes(model, mem) == before
    assert mem.words[CTRL_WORD] == CTRL_SEED


def test_two_per_lane_reset_lanes_of_one_link_scan_in_parallel(htspLanes, tmp_path, capsys):
    # Two emulated GTs, each on its own EYESCANRESET hook, both adapters on the first HtspAxiL
    gt0, dev, ctrl0, model0, mem0 = htspLanes(eyeScanReset=True)
    gt1, _, ctrl1, model1, mem1 = htspLanes(eyeScanReset=True)
    targets = [target(gt0, dev, number=0, sharedReset=False), target(gt1, dev, number=1, sharedReset=False)]
    code, plan = run([*BATHTUB, '--numLane', '2'], targets, tmp_path)
    assert code == 0
    out = capsys.readouterr().out
    assert 'Lane[0] bathtub status=OK' in out and 'Lane[1] bathtub status=OK' in out
    assert mem0.words[CTRL_WORD] == CTRL_SEED


@pytest.mark.parametrize('eyeScanReset', [False, True])
def test_bathtub_ends_ok_and_records_the_htsp_evidence(htspLanes, eyeScanReset, tmp_path, capsys):
    gt, dev, ctrl, model, mem = htspLanes(eyeScanReset=eyeScanReset)
    code, plan = run([*BATHTUB, '--parallel', 'false'],
                     [target(gt, dev, sharedReset=not eyeScanReset)], tmp_path, extraMeta={'link': 0})
    assert code == 0
    npz = [name for name in os.listdir(plan.folder) if name.endswith('.npz')]
    assert len(npz) == 1
    _, meta = es.loadResult(os.path.join(plan.folder, npz[0]))
    extra = meta['application']
    assert extra['link'] == 0
    assert set(extra['countersBefore']) == COUNTERS
    assert 'Ctrl' in extra['rawBefore']
    assert meta['engine']['family'] == 'GTYE4'
    assert 'Lane[0] bathtub status=OK' in capsys.readouterr().out
    assert mem.words[CTRL_WORD] == CTRL_SEED


def test_status_mode_prints_the_htsp_fields_and_writes_nothing(htspLanes, tmp_path, capsys):
    gt, dev, ctrl, model, mem = htspLanes()
    before = writes(model, mem)
    code, plan = run([], [target(gt, dev)], tmp_path)
    assert code == 0
    assert plan.folder is None
    assert writes(model, mem) == before
    line = next(text for text in capsys.readouterr().out.splitlines() if text.startswith('Lane[0] '))
    for field in ('PhyRxActive=True', 'LinkReady=True', 'RemRxLinkReady=False', f'Hook={dev.Ctrl.RxReset.path}'):
        assert field in line


def test_gt_device_places_the_eye_scan_reset_bits_and_four_gtye4_channels():
    dev = htsp.HtspCaui4GtyGt(name='Gt', offset=0x1000)
    for i in range(4):
        assert dev.EyeScanReset[i].offset == 0x100
        assert dev.EyeScanReset[i].bitOffset[0] == i
        assert 'NoConfig' in dev.EyeScanReset[i].groups
        assert isinstance(dev.GtDrp[i], xil.Gtye4Channel)
        assert dev.GtDrp[i].offset == 0x3000 + 0x1000 * i
        assert hasattr(dev.GtDrp[i], 'EyeScan')
    assert not hasattr(htsp.HtspCaui4GtyGt(name='Gt', eyeScan=False).GtDrp[0], 'EyeScan')
