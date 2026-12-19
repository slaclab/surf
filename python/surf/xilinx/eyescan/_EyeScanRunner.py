#-----------------------------------------------------------------------------
# Title      : Eye-scan lane runner
#-----------------------------------------------------------------------------
# Description:
# Command-line runner shared by the application scripts: the scan argument set,
# argument and lane checks made before any lane is written, the per-lane
# Status, Probe, Bathtub, Eye and Margin runs, the text summaries, the result
# files and the Ctrl-C handling. The application builds its own root and hands
# the runner one EyeScanLane per lane (the GT channel and an optional link
# adapter); nothing here knows the device tree of an application. Bathtub, Eye
# and Margin scan every selected lane at the same time by default, one worker
# thread per lane under one combined progress bar.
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

import argparse
import contextlib
import dataclasses
import datetime
import io
import json
import math
import os
import re
import shutil
import signal
import socket
import sys
import threading
from typing import Any, Callable, Iterable, Mapping

import click
import numpy as np

import rogue.interfaces.memory as rim

from surf.xilinx.eyescan._EyeScanTypes    import (
    BathtubResult,
    EyeResult,
    EyeScanAborted,
    EyeScanError,
    EyeScanNotActive,
    EyeScanTimeout,
    EyeScanUnlocked,
    MarginResult,
    ResetPolicy,
    ScanStatus,
)
from surf.xilinx.eyescan._EyeScanEngine   import ScanControl
from surf.xilinx.eyescan._EyeScanFamilies import getFamily
from surf.xilinx.eyescan._EyeScanOutput   import SaveOutcome, formatBer, metaJson, surfVersion

__all__ = [
    'EyeScanLink',
    'EyeScanLane',
    'EyeScanPlan',
    'RawWordReader',
    'addEyeScanArguments',
    'prepareEyeScan',
    'runEyeScan',
]

# GT DRP words shared with the sampler, read as evidence before and after a run
# 0x94 holds the eye-scan 4T clock phase bits a GTHE4 scan forces and restores
GT_WORDS = (0x3C, 0x4F, 0x93, 0x94, 0x97)

# Bits of GT word 0x3C that a run leaves set (ES_ERRDET_EN and ES_EYE_SCAN_EN)
ENABLE_BITS = 0x0300

# Status values that end a lane without failing the run
GOOD_STATUS = ('OK', 'CLOSED')

# Modes that can scan their lanes in parallel
SCAN_MODES = ('Bathtub', 'Eye', 'Margin')

# Steps of the combined progress bar of a parallel run and its redraw period in seconds
PARALLEL_BAR_STEPS = 1000
PARALLEL_POLL      = 0.25

# Columns of the parallel bar line kept for the label padding, the bar, the percent and the ETA
PARALLEL_BAR_RESERVED = 34

# Serializes the result saves of parallel lanes: the free file name of a save is found by a check then a create,
# so two lanes with the same device path saving in the same second would race for it
_SAVE_LOCK = threading.Lock()

# Allowed characters of the file name tag
TAG_PATTERN = re.compile(r'[A-Za-z0-9_.-]{0,40}')

# Columns of the cross-lane table: result key and header
TABLE_COLUMNS = (
    ('lane',   'Lane'),
    ('mode',   'Mode'),
    ('status', 'Status'),
    ('horz',   'Horz UI'),
    ('vert',   'Vert codes'),
    ('area',   'Open area'),
    ('offset', 'Offset UI/codes'),
    ('lr',     'LR asym'),
    ('tb',     'TB asym'),
    ('ber',    'BER at centre'),
    ('file',   'File'),
)
TABLE_KEYS = tuple(key for key, _ in TABLE_COLUMNS)

#################################################################

class EyeScanLink:
    """Link adapter of one lane: the link evidence recorded around a run.

    The base class has no counters, no raw words, no status fields and no
    loopback, so a lane without a link adapter still scans. A subclass for a
    protocol core (for example ``surf.protocols.pgp.Pgp4EyeScanLink``) returns
    the values of that core.
    """

    # True when getLoopback and setLoopback drive a GT loopback control
    hasLoopback = False

    def counters(self) -> dict:
        """Return the link counters, read before and after a run.

        A ``LinkReady`` key, when present, makes the runner warn when it is
        False at the start of a run.
        """
        return {}

    def rawWords(self) -> dict:
        """Return raw link words as hex strings, read without any write (see ``RawWordReader``)."""
        return {}

    def statusFields(self) -> dict:
        """Return the name and value pairs printed on the Status line of the lane."""
        return {}

    def resetGroup(self) -> Any:
        """Return the key of the RX reset this lane shares with other lanes, or ``None`` when the reset is its own.

        Two selected lanes whose keys compare equal reset each other's GT
        through their RX reset hooks, so the runner refuses to scan them in
        parallel. The key is typically the device that owns the reset; its
        ``path`` names it in the refusal. See also :meth:`resetDomain`.
        """
        return None

    def resetDomain(self) -> Any:
        """Return the key of the shared RX reset that reaches this lane's GT, whether or not its own hook uses it.

        The runner refuses to scan two selected lanes in parallel when the
        ``resetGroup`` key of one equals the ``resetDomain`` key of the other,
        so a lane on a per-lane reset (``resetGroup`` ``None``) is still kept
        out of a parallel run with a lane whose hook resets the whole core.
        The default is :meth:`resetGroup`.
        """
        return self.resetGroup()

    def loopbackGroup(self) -> Any:
        """Return the key of the loopback control this lane shares with other lanes, or ``None`` when it is its own.

        Every lane saves, sets and restores the loopback around its own scan,
        so two selected lanes whose keys compare equal would overwrite each
        other's mode mid-scan when run in parallel; the runner refuses
        ``--parallel true`` with ``--loopback`` for them.
        """
        return None

    def getLoopback(self) -> int:
        """Return the GT loopback mode."""
        raise NotImplementedError

    def setLoopback(self, value: int) -> None:
        """Write the GT loopback mode."""
        raise NotImplementedError


@dataclasses.dataclass
class EyeScanLane:
    """One lane handed to the runner.

    Attributes
    ----------
    lane : int
        Lane number used by ``--lanes``, the printed lines and the Probe file name.
    gt : pyrogue.Device
        Transceiver channel driver with an ``EyeScan`` child.
    link : EyeScanLink, optional
        Link adapter of the lane; ``None`` records no link evidence.
    """
    lane: int
    gt:   Any
    link: EyeScanLink | None = None


@dataclasses.dataclass
class EyeScanPlan:
    """Checked arguments of a run, made before the hardware is touched.

    Attributes
    ----------
    lanes : list of int
        Sorted lane numbers to run.
    folder : str or None
        Run folder created for the result files; ``None`` in Status mode.
    """
    lanes:  list
    folder: str | None

#################################################################

# Convert str to bool, refusing every value except true, t, yes, 1, false, f, no and 0
def argBool(s):
    text = s.lower()
    if text in ('true', 't', 'yes', '1'):
        return True
    if text in ('false', 'f', 'no', '0'):
        return False
    raise argparse.ArgumentTypeError(f'expected true or false, got {s!r}')

# Convert a lane list such as 4-7, 4,6 or 5 into a sorted list of lane numbers; None selects every lane
def parseLanes(text, numLane):
    if text is None:
        if numLane < 1:
            raise ValueError(f'Invalid numLane ({numLane})')
        return list(range(numLane))
    lanes = set()
    for item in text.split(','):
        item = item.strip()
        if not item.isdigit():
            lo, sep, hi = item.partition('-')
            if not (sep and lo.strip().isdigit() and hi.strip().isdigit()):
                raise ValueError(f'Invalid lane list ({text})')
            first, last = int(lo), int(hi)
            if first > last:
                raise ValueError(f'Invalid lane list ({text})')
        else:
            first = last = int(item)
        lanes.update(range(first, last + 1))
    if not lanes or max(lanes) >= numLane:
        raise ValueError(f'Invalid lane list ({text})')
    return sorted(lanes)


def addEyeScanArguments(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add the eye-scan options to an application argument parser.

    The application adds its own device options (``--dev``, the board type,
    the lane count) and may change any default here with
    ``parser.set_defaults``, for example the line rate of its image.

    Parameters
    ----------
    parser : argparse.ArgumentParser
        Parser that receives the options.

    Returns
    -------
    argparse.ArgumentParser
        The same parser.
    """
    parser.add_argument(
        "--lanes",
        type     = str,
        required = False,
        default  = None,
        help     = "lanes to scan, for example 4-7, 4,6 or 5 (default: every lane)",
    )

    parser.add_argument(
        "--mode",
        type     = str,
        required = False,
        default  = 'Status',
        choices  = ['Status', 'Probe', 'Bathtub', 'Eye', 'Margin'],
        help     = "Status: read the eye-scan state of each lane (read only). Probe: activate the sampler and report whether it came alive. Bathtub: two-sided horizontal bathtub. Eye: 2D statistical eye. Margin: 2D eye plus the horizontal and vertical bathtubs through its centre, with the margin summary",
    )

    parser.add_argument(
        "--softCold",
        type     = argBool,
        required = False,
        default  = False,
        help     = "return the sampler to the cold state (enables 0 and an RX reset) before the run",
    )

    parser.add_argument(
        "--resetPolicy",
        type     = str,
        required = False,
        default  = 'Auto',
        choices  = ['Auto', 'Always', 'Never'],
        help     = "when the run resets the RX: Auto and Always reset on every activation (no hook refuses the run), Never only sets the enables (and, on UltraScale+ GTH, forces the eye-scan clock phase)",
    )

    parser.add_argument(
        "--noResetHook",
        type     = argBool,
        required = False,
        default  = False,
        help     = "drop the RX reset hook before the run (negative check for a missing hook)",
    )

    parser.add_argument(
        "--repeat",
        type     = int,
        required = False,
        default  = 1,
        help     = "Probe mode: number of repetitions per lane (>= 1)",
    )

    parser.add_argument(
        "--berFloor",
        type     = float,
        required = False,
        default  = None,
        help     = "BER floor every point must prove, in (0, 1); defaults to 1e-9 for Bathtub and to the 1e-6 eye floor for Eye and Margin",
    )

    parser.add_argument(
        "--bathtubFloor",
        type     = float,
        required = False,
        default  = 1e-9,
        help     = "Margin mode: BER floor of the horizontal and vertical bathtubs through the eye centre, in (0, 1)",
    )

    parser.add_argument(
        "--targetBer",
        type     = float,
        required = False,
        default  = 1e-12,
        help     = "BER the opening is extrapolated to, in (0, 1)",
    )

    parser.add_argument(
        "--confidence",
        type     = float,
        required = False,
        default  = 0.95,
        help     = "confidence of the zero-error bound, in (0, 1)",
    )

    parser.add_argument(
        "--step",
        type     = int,
        required = False,
        default  = 1,
        help     = "Bathtub mode: spacing of the swept horizontal counts (>= 1, 1 measures every count)",
    )

    parser.add_argument(
        "--horzStep",
        type     = int,
        required = False,
        default  = 2,
        help     = "Eye and Margin modes: spacing of the horizontal counts of the eye (>= 1)",
    )

    parser.add_argument(
        "--vertStep",
        type     = int,
        required = False,
        default  = 4,
        help     = "Eye and Margin modes: spacing of the vertical codes of the eye (>= 1)",
    )

    parser.add_argument(
        "--horzRange",
        type     = int,
        required = False,
        default  = 0,
        help     = "Eye and Margin modes: largest horizontal offset of the eye in counts (0 = the full range of the lane)",
    )

    parser.add_argument(
        "--vertRange",
        type     = int,
        required = False,
        default  = 0,
        help     = "Eye and Margin modes: largest vertical offset of the eye in codes (0 = the full range of the family)",
    )

    parser.add_argument(
        "--prescale",
        type     = int,
        required = False,
        default  = None,
        help     = "fixed ES_PRESCALE (0 to 31) for every point instead of the adaptive ladder",
    )

    parser.add_argument(
        "--equalizer",
        type     = str,
        required = False,
        default  = 'dfe',
        choices  = ['dfe', 'lpm'],
        help     = "equalizer mode of the lane: dfe sums both UT_SIGN accumulations, lpm uses UT_SIGN 0",
    )

    parser.add_argument(
        "--lineRate",
        type     = float,
        required = False,
        default  = 0.0,
        help     = "line rate in Gb/s of the image for the time estimate and metadata, written to EyeScan.LineRateGbps of each lane when above 0; 0 = keep LineRateGbps, which when also 0 makes the scan measure the rate with a warning",
    )

    parser.add_argument(
        "--outDir",
        type     = str,
        required = False,
        default  = '.',
        help     = "directory that receives the run folder eyescan_<yyyymmdd_hhmmss>[_<tag>] with the per-lane files",
    )

    parser.add_argument(
        "--tag",
        type     = str,
        required = False,
        default  = '',
        help     = "label appended to the run folder name ([A-Za-z0-9_.-], up to 40 characters)",
    )

    parser.add_argument(
        "--traffic",
        type     = str,
        required = False,
        default  = 'idle',
        help     = "traffic state of the link, recorded as metadata only",
    )

    parser.add_argument(
        "--loopback",
        type     = int,
        required = False,
        default  = None,
        help     = "write this GT loopback mode (0 to 7) through the link adapter before the scan of each lane and restore the previous value afterwards; without it the loopback is never written; applies to Bathtub, Eye and Margin and is refused in Status and Probe and on a lane whose link has no loopback",
    )

    parser.add_argument(
        "--noPng",
        type     = argBool,
        required = False,
        default  = False,
        help     = "do not render the PNG plots (Bathtub, Eye and Margin)",
    )

    parser.add_argument(
        "--parallel",
        type     = argBool,
        required = False,
        default  = True,
        help     = "Bathtub, Eye and Margin: scan every selected lane at the same time under one combined progress bar and print the per-lane lines once every lane ended; false scans one lane at a time with a bar per lane. Status and Probe always run one lane at a time. Refused when the RX reset of one selected lane reaches another (see EyeScanLink.resetGroup and resetDomain), or one loopback control with --loopback (see EyeScanLink.loopbackGroup)",
    )

    return parser

# Set the BER floor default of the mode: 1e-9 for Bathtub, the 1e-6 eye floor for Eye and Margin
def resolveFloors(args):
    if args.berFloor is None:
        args.berFloor = 1e-6 if args.mode in ('Eye', 'Margin') else 1e-9

# Refuse an argument value the run cannot use before touching the hardware
def checkArgs(args):
    resolveFloors(args)
    if args.repeat < 1:
        raise ValueError(f'Invalid repeat ({args.repeat})')
    for name in ('berFloor', 'bathtubFloor', 'targetBer', 'confidence'):
        value = getattr(args, name)
        if not 0.0 < value < 1.0:
            raise ValueError(f'Invalid {name} ({value})')
    # 32 counts per RXOUT_DIV unit times the largest RXOUT_DIV (16)
    if not 1 <= args.step <= 512:
        raise ValueError(f'Invalid step ({args.step})')
    for name in ('horzStep', 'vertStep'):
        if getattr(args, name) < 1:
            raise ValueError(f'Invalid {name} ({getattr(args, name)})')
    for name in ('horzRange', 'vertRange'):
        if getattr(args, name) < 0:
            raise ValueError(f'Invalid {name} ({getattr(args, name)})')
    if args.loopback is not None and not 0 <= args.loopback <= 7:
        raise ValueError(f'Invalid loopback ({args.loopback})')
    if args.loopback is not None and args.mode in ('Status', 'Probe'):
        raise ValueError('Invalid combination (loopback applies to Bathtub, Eye and Margin)')
    if args.prescale is not None and not 0 <= args.prescale <= 31:
        raise ValueError(f'Invalid prescale ({args.prescale})')
    if args.lineRate < 0.0:
        raise ValueError(f'Invalid lineRate ({args.lineRate})')
    if TAG_PATTERN.fullmatch(args.tag) is None:
        raise ValueError(f'Invalid tag ({args.tag})')
    if args.softCold and args.noResetHook:
        raise ValueError('Invalid combination (softCold needs the RX reset hook, noResetHook removes it)')

# Create the output directory and prove it is a writable directory before the card is touched
def prepareOutDir(path):
    try:
        os.makedirs(path, exist_ok = True)
    except OSError as exc:
        raise ValueError(f'Invalid outDir ({path})') from exc
    if not os.path.isdir(path) or not os.access(path, os.W_OK | os.X_OK):
        raise ValueError(f'Invalid outDir ({path})')

# Create the run folder {outDir}/eyescan_{stamp}[_{tag}] exclusively, before the card is touched
def prepareRunFolder(args, now):
    name   = f'eyescan_{now.strftime("%Y%m%d_%H%M%S")}' + (f'_{args.tag}' if args.tag else '')
    folder = os.path.join(args.outDir, name)
    try:
        os.makedirs(folder, exist_ok = False)
    except OSError as exc:
        raise ValueError(f'Invalid run folder ({folder})') from exc
    return folder


def prepareEyeScan(args: argparse.Namespace, numLane: int) -> EyeScanPlan:
    """Check the arguments and create the run folder, before the hardware is touched.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed arguments of a parser built with ``addEyeScanArguments``.
        ``berFloor`` is resolved in place to the default of the mode.
    numLane : int
        Number of lanes of the application; ``--lanes`` must stay below it.

    Returns
    -------
    EyeScanPlan
        The selected lanes and the run folder (``None`` in Status mode).

    Raises
    ------
    ValueError
        On an invalid argument, lane list, output directory or run folder.
    """
    lanes = parseLanes(args.lanes, numLane)
    checkArgs(args)
    folder = None
    if args.mode != 'Status':
        prepareOutDir(args.outDir)
        folder = prepareRunFolder(args, datetime.datetime.now().astimezone())
    return EyeScanPlan(lanes = lanes, folder = folder)

# Refuse a run a lane cannot take, with reads only, before any lane is written
def checkLanes(targets, args):
    # A lane whose RX reset hook also reaches another lane's GT would reset it mid-scan when run in parallel
    if args.parallel and args.mode in SCAN_MODES and len(targets) > 1:
        keys = [(t.lane, t.link.resetGroup(), t.link.resetDomain()) for t in targets if t.link is not None]
        for i, (lane, group, domain) in enumerate(keys):
            for otherLane, otherGroup, otherDomain in keys[i + 1:]:
                for reset, reached in ((group, otherDomain), (otherGroup, domain)):
                    if reset is not None and reset == reached:
                        raise ValueError(
                            f'Invalid lanes {lane} and {otherLane}: one RX reset ({getattr(reset, "path", reset)}) '
                            'covers both, so they cannot scan in parallel; use --parallel false')
    # Lanes on one shared loopback control would overwrite each other's mode mid-scan when run in parallel
    if args.loopback is not None and args.parallel and args.mode in SCAN_MODES and len(targets) > 1:
        owners = []
        for target in targets:
            group = None if target.link is None else target.link.loopbackGroup()
            if group is None:
                continue
            for seenGroup, seenLane in owners:
                if seenGroup == group:
                    raise ValueError(
                        f'Invalid lanes {seenLane} and {target.lane}: one loopback control ({getattr(group, "path", group)}) '
                        'covers both, so --loopback cannot be used with a parallel scan; use --parallel false')
            owners.append((group, target.lane))
    for target in targets:
        lane, gt = target.lane, target.gt
        if 'EyeScan' not in gt.nodes:
            raise ValueError(f'Invalid lane {lane}: no EyeScan device')
        if args.loopback is not None and (target.link is None or not target.link.hasLoopback):
            raise ValueError(f'Invalid lane {lane}: loopback requested but the link has no loopback control')
        if args.mode not in ('Bathtub', 'Eye', 'Margin'):
            continue
        half = gt.EyeScan.readState().horzHalfRange
        if args.mode == 'Bathtub':
            if half is None or half < args.step:
                raise ValueError(f'Invalid step ({args.step}) for lane {lane}: half range is {half} counts')
            continue
        vertMax   = getFamily(gt.EyeScan.Family.value()).vsCodeMax
        horzRange = args.horzRange or half
        vertRange = args.vertRange or vertMax
        if half is None:
            raise ValueError(f'Invalid lane {lane}: the half range is not known')
        if horzRange > half:
            raise ValueError(f'Invalid horzRange ({args.horzRange}) for lane {lane}: half range is {half} counts')
        if vertRange > vertMax:
            raise ValueError(f'Invalid vertRange ({args.vertRange}) for lane {lane}: largest code is {vertMax}')
        if args.horzStep > horzRange:
            raise ValueError(f'Invalid horzStep ({args.horzStep}) for lane {lane}: range is {horzRange} counts')
        if args.vertStep > vertRange:
            raise ValueError(f'Invalid vertStep ({args.vertStep}) for lane {lane}: range is {vertRange} codes')

# Lane status text of an eye-scan error
def statusOf(exc):
    if isinstance(exc, EyeScanAborted):
        return ScanStatus.ABORTED.value
    if isinstance(exc, EyeScanTimeout):
        return ScanStatus.TIMEOUT.value
    if isinstance(exc, EyeScanNotActive):
        return ScanStatus.NOT_ENABLED.value
    if isinstance(exc, EyeScanUnlocked):
        return ScanStatus.UNLOCKED.value
    return ScanStatus.ERROR.value

#################################################################

class RawWordReader(rim.Master):
    """Read-only memory master for raw evidence words.

    Connected to a device, it reads through the memory path of that device, so
    addresses are offsets within the device. It never writes.

    Parameters
    ----------
    slave : pyrogue.Device or rogue.interfaces.memory.Slave
        Device (or memory slave) the reads go through.
    """

    def __init__(self, slave: Any) -> None:
        super().__init__()
        self._setSlave(slave)

    def read32(self, address: int) -> int:
        """Read one little-endian 32-bit word at ``address``."""
        data = bytearray(4)
        tid  = self._reqTransaction(address, data, 4, 0, rim.Read)
        self._waitTransaction(tid)
        error = self._getError()
        if error:
            raise RuntimeError(f'Read of 0x{address:08X} failed ({error})')
        return int.from_bytes(data, 'little')

# Raw GT words 0x3C, 0x4F, 0x93, 0x94, 0x97 (low 16 bits, read through the GT device) and the raw words of the link, as hex strings
def readRawWords(reader, target):
    words = {f'0x{word:02X}': f'0x{reader.read32(word << 2) & 0xFFFF:04X}' for word in GT_WORDS}
    if target.link is not None:
        words.update(target.link.rawWords())
    return words

# Link counters of one lane, empty without a link adapter
def linkCounters(target):
    return {} if target.link is None else dict(target.link.counters())

# Firmware image information of the card, None without an AxiVersion device
def cardInfo(version):
    if version is None:
        return None
    for var in (version.BuildStamp, version.GitHash, version.FpgaVersion, version.UpTimeCnt):
        var.get()
    return {
        'buildStamp'  : version.BuildStamp.valueDisp(),
        'gitHash'     : version.GitHash.valueDisp(),
        'fpgaVersion' : version.FpgaVersion.valueDisp(),
        'upTimeCnt'   : int(version.UpTimeCnt.value()),
    }

#################################################################

# Print the card information
def printCard(version):
    if version is None:
        return
    for var in (version.BuildStamp, version.GitHash, version.UpTimeCnt):
        var.get()
    print(f'Card: {version.BuildStamp.valueDisp()}')
    print(f'GitHash={version.GitHash.valueDisp()} UpTimeCnt={version.UpTimeCnt.valueDisp()}')

# Read-only eye-scan state line of one lane
def runStatusLane(target):
    eyeScan = target.gt.EyeScan
    state   = eyeScan.readState()
    width   = f'REFUSED({state.widthError})' if state.widthError is not None else str(state.bitsPerSample)
    rxDiv   = 'None' if state.rxOutDiv is None else str(state.rxOutDiv)
    rangeUi = 'None' if state.horzHalfRange is None else f'+-{state.horzHalfRange}'
    if state.usePcsClkPhaseSel is None:
        phase = 'n/a'
    elif state.usePcsClkPhaseSel:
        phase = f'forced:{state.esClkPhaseSel}'
    else:
        phase = 'auto'
    fields  = {} if target.link is None else target.link.statusFields()
    return (
        f'Lane[{target.lane}] '
        f'EyeScanEn={state.eyeScanEn} '
        f'ErrDetEn={state.errDetEn} '
        f'EsControl=0x{state.control:02X} '
        f'Status=0x{state.controlStatus:X}({state.controlStatusName}) '
        f'Samples={state.sampleCount} '
        f'Errors={state.errorCount} '
        f'W={width} '
        f'RxOutDiv={rxDiv} '
        f'Range={rangeUi} '
        f'ClkPhase={phase} '
        + ''.join(f'{key}={value} ' for key, value in fields.items())
        + f'Hook={eyeScan.RxResetHook.get()} '
        f'LineRate={eyeScan.LineRateGbps.value():g}'
    )

# Progress bar with the ETA for the Status and Probe modes, in the style of the surf scan bars
def makeBar(length, label):
    return click.progressbar(
        length       = length,
        label        = click.style(label, fg='green'),
        width        = 0,
        show_eta     = True,
        show_percent = True,
    )

# Format an optional time in seconds
def fmtTime(value):
    return 'n/a' if value is None else f'{value:.3f}s'

# Plain dict of a result dataclass
def asRecord(result):
    return None if result is None else json.loads(json.dumps(dataclasses.asdict(result), default=str))

# Record the state of a lane before a run
def beginLane(target, reader, meta):
    state = target.gt.EyeScan.readState()
    meta['W']              = state.bitsPerSample
    meta['RXOUT_DIV']      = state.rxOutDiv
    meta['softCold']       = []
    meta['rawBefore']      = readRawWords(reader, target)
    meta['countersBefore'] = linkCounters(target)
    if not meta['countersBefore'].get('LinkReady', True):
        print(f'Lane[{meta["lane"]}] WARNING: LinkReady is False, scanning anyway')

# Record the state of a lane after a run
def endLane(target, reader, meta):
    meta['rawAfter']      = readRawWords(reader, target)
    meta['countersAfter'] = linkCounters(target)

# Run the optional soft re-cold and keep its record
def runSoftCold(gt, args, meta, control):
    if not args.softCold:
        return None
    try:
        record = asRecord(gt.EyeScan.softCold(control = control))
    except EyeScanError as exc:
        record = {'status': statusOf(exc), 'message': str(exc), 'stopped': None}
    meta['softCold'].append(record)
    return record

# Probe one lane args.repeat times and print one row per repetition
def runProbeLane(target, reader, args, meta, state):
    gt      = target.gt
    lane    = meta['lane']
    control = state.control()
    beginLane(target, reader, meta)
    rows  = []
    lines = []
    try:
        with makeBar(args.repeat, f'{gt.name} Probe:') as bar:
            for rep in range(1, args.repeat + 1):
                # A stop ends the lane before its next repetition writes anything
                if control.aborted:
                    break
                before = readRawWords(reader, target)
                soft   = runSoftCold(gt, args, meta, control)
                if soft is not None and 'status' in soft:
                    after = readRawWords(reader, target)
                    rows.append({
                        'lane'       : lane,
                        'rep'        : rep,
                        'softCold'   : 'failed',
                        'policy'     : args.resetPolicy,
                        'status'     : soft['status'],
                        'eyeScanEn'  : 0,
                        'errDetEn'   : 0,
                        'statusBefore': 0,
                        'statusAfter': 0,
                        'samples'    : 0,
                        'reset'      : False,
                        'sawFall'    : False,
                        'tFall'      : None,
                        'tReady'     : None,
                        'elapsed'    : 0.0,
                        'message'    : soft['message'],
                        'rawBefore'  : before,
                        'rawAfter'   : after,
                    })
                    lines.append(f'Lane[{lane}] rep={rep} soft re-cold failed: status={soft["status"]} msg={soft["message"]}')
                    break
                result = gt.EyeScan.probe(resetPolicy = ResetPolicy(args.resetPolicy), control = control)
                after  = readRawWords(reader, target)
                if soft is None:
                    softText = 'off'
                else:
                    softText = 'stopped' if soft['stopped'] else 'still_active'
                row = {
                    'lane'       : lane,
                    'rep'        : rep,
                    'softCold'   : softText,
                    'policy'     : result.policy.value,
                    'status'     : result.status.value,
                    'eyeScanEn'  : result.eyeScanEnReadback,
                    'errDetEn'   : result.errDetEnReadback,
                    'statusBefore': result.statusBefore,
                    'statusAfter': result.statusAfter,
                    'samples'    : result.sampleCount,
                    'reset'      : result.resetCalled,
                    'sawFall'    : result.sawFall,
                    'tFall'      : result.tFall,
                    'tReady'     : result.tReady,
                    'elapsed'    : result.elapsed,
                    'message'    : result.message,
                    'rawBefore'  : before,
                    'rawAfter'   : after,
                }
                rows.append(row)
                lines.append(
                    f'Lane[{lane}] rep={rep} softCold={softText} policy={row["policy"]} status={row["status"]} '
                    f'enables={result.eyeScanEnReadback}/{result.errDetEnReadback} '
                    f'statusBefore=0x{result.statusBefore:X} statusAfter=0x{result.statusAfter:X} '
                    f'samples={result.sampleCount} reset={"yes" if result.resetCalled else "no"} '
                    f'sawFall={result.sawFall} tFall={fmtTime(result.tFall)} tReady={fmtTime(result.tReady)} '
                    f'elapsed={result.elapsed:.3f}s msg={result.message}'
                )
                bar.update(1)
    finally:
        # The rows print once the bar is closed, so they never mix with its redraw
        for line in lines:
            print(line)
    endLane(target, reader, meta)
    meta['activation'] = rows
    return rows

# Run the engine call of the mode on one lane; progressBar False leaves the progress to the callback of control
def measureLane(gt, args, control, progressBar=True):
    common = dict(
        confidence    = args.confidence,
        equalizer     = args.equalizer,
        resetPolicy   = ResetPolicy(args.resetPolicy),
        fixedPrescale = args.prescale,
        control       = control,
        progressBar   = progressBar,
    )
    grid = dict(
        horzStep  = args.horzStep,
        vertStep  = args.vertStep,
        horzRange = args.horzRange or None,
        vertRange = args.vertRange or None,
    )
    if args.mode == 'Bathtub':
        return gt.EyeScan.runBathtub(floor = args.berFloor, step = args.step, targetBer = args.targetBer, **common)
    if args.mode == 'Eye':
        return gt.EyeScan.runEye(floor = args.berFloor, **grid, **common)
    return gt.EyeScan.runMargin(floor = args.berFloor, bathtubFloor = args.bathtubFloor, targetBer = args.targetBer, **grid, **common)

# Scan one lane in Bathtub, Eye or Margin mode, save the result in finally and print its summary; returns (outcome, saved).
# With onProgress the lane draws no bar of its own and reports its progress as onProgress(done, total)
def runScanLane(target, reader, args, meta, folder, state, onProgress=None):
    gt       = target.gt
    lane     = meta['lane']
    control  = state.control(onProgress)
    previous = None
    outcome  = None
    saved    = None
    try:
        beginLane(target, reader, meta)
        # A stop before the lane starts ends it before the soft re-cold, the loopback or the scan writes anything
        if control.aborted:
            print(f'Lane[{lane}] stop requested before the scan started')
            outcome = {'status': ScanStatus.ABORTED.value, 'message': 'stop requested before the scan started'}
        else:
            soft = runSoftCold(gt, args, meta, control)
            if soft is not None and 'status' in soft:
                print(f'Lane[{lane}] soft re-cold failed: status={soft["status"]} msg={soft["message"]}')
                outcome = {'status': soft['status'], 'message': soft['message']}
            else:
                # Loopback is only written on request and the previous value is written back in finally
                if args.loopback is not None:
                    previous = int(target.link.getLoopback())
                    meta['loopback'] = {'requested': args.loopback, 'previous': previous}
                    target.link.setLoopback(args.loopback)
                outcome = measureLane(gt, args, control, progressBar = onProgress is None)
    finally:
        try:
            if previous is not None:
                target.link.setLoopback(previous)
        finally:
            try:
                endLane(target, reader, meta)
            finally:
                # The result is saved before anything is printed and while a Ctrl-C only requests a stop
                if isinstance(outcome, (BathtubResult, EyeResult, MarginResult)):
                    with _SAVE_LOCK:
                        saved = gt.EyeScan.save(
                            outcome,
                            outDir      = folder,
                            png         = (not args.noPng) and outcome.status is not ScanStatus.ABORTED,
                            extraMeta   = meta,
                            surfVersion = meta['surfVersion'],
                        )
    printSaved(lane, saved)
    if isinstance(outcome, BathtubResult):
        printBathtubSummary(lane, outcome)
    elif isinstance(outcome, EyeResult):
        printEyeSummary(lane, outcome)
    elif isinstance(outcome, MarginResult):
        printMarginSummary(lane, outcome)
    if not isinstance(outcome, dict):
        printRawWords(lane, meta)
        for text in outcome.meta.get('warnings', []):
            print(f'Lane[{lane}] WARNING: {text}')
    return outcome, saved

# Print the files a lane saved and the failures of the save
def printSaved(lane, saved):
    if saved is None:
        return
    for path in (saved.npzPath, saved.csvPath, *saved.pngPaths):
        if path:
            print(f'Lane[{lane}] saved {path}')
    for text in saved.errors:
        print(f'Lane[{lane}] ERROR save failed: {text}')
    for text in saved.pngErrors:
        print(f'Lane[{lane}] WARNING {text}')

# Text of a BER: a zero-error point is a bound, never zero
def fmtBer(ber, bound):
    if not math.isnan(ber):
        return f'{ber:.3e}'
    if not math.isnan(bound):
        return f'< {bound:.2g}'
    return 'n/a'

# Text of one tail fit
def fmtFit(lane, fit):
    if fit.sigma is None:
        return f'Lane[{lane}] {fit.side} fit: ok={fit.ok} points={fit.nPoints} decades={fit.decades:.2f} reason={fit.reason}'
    return (
        f'Lane[{lane}] {fit.side} fit: ok={fit.ok} sigma={fit.sigma:.4f} UI mu={fit.mu:.4f} UI '
        f'r2={fit.r2:.3f} points={fit.nPoints} decades={fit.decades:.2f}' + (f' reason={fit.reason}' if fit.reason else '')
    )

# Print the bathtub text summary of one lane
def printBathtubSummary(lane, result):
    meta       = result.meta
    confidence = meta['confidence']
    points     = int(result.horzCounts.size)
    print(
        f'Lane[{lane}] bathtub status={result.status.value} W={meta["bitsPerSample"]} RxOutDiv={meta["rxOutDiv"]} '
        f'points={points} linkDrops={result.linkDrops} elapsed={meta["elapsed"]:.1f}s msg={result.message}'
    )

    if result.openingAtFloorUI is None:
        print(f'Lane[{lane}] opening at floor {meta["floor"]:g}: none (no position meets the floor) (measured)')
    else:
        print(f'Lane[{lane}] opening at floor {meta["floor"]:g}: {result.openingAtFloorUI:.4f} UI (measured)')

    if result.extrapolated:
        print(f'Lane[{lane}] opening at {result.targetBer:g}: {result.openingAtTargetUI:.4f} UI (extrapolated)')
    else:
        reasons = '; '.join(f'{fit.side}: {fit.reason}' for fit in (result.leftFit, result.rightFit) if not fit.ok and fit.reason)
        print(f'Lane[{lane}] opening at {result.targetBer:g}: insufficient_data ({reasons})')
    print(fmtFit(lane, result.leftFit))
    print(fmtFit(lane, result.rightFit))

    if points:
        centre = int(np.argmin(np.abs(result.horzCounts)))
        print(
            f'Lane[{lane}] centre count {int(result.horzCounts[centre])}: BER '
            f'{fmtBer(result.ber[centre], result.berUpper[centre])}'
            + (f' at {confidence * 100:g}%' if result.isBound[centre] else '')
        )
    else:
        print(f'Lane[{lane}] centre: no points measured')

    cmp = result.utComparison
    if cmp is None:
        print(f'Lane[{lane}] UT_SIGN comparison: not available')
    else:
        print(
            f'Lane[{lane}] UT_SIGN comparison at count {cmp["horz"]} prescale {cmp["prescale"]}: '
            f'UT0 errors={cmp["errors0"]} bits={cmp["bits0"]} BER={cmp["ber0"]:.3e}, '
            f'UT1 errors={cmp["errors1"]} bits={cmp["bits1"]} BER={cmp["ber1"]:.3e}'
        )

    print(f'Lane[{lane}] count   errUT0   errUT1           bits pre BER')
    for i in range(points):
        print(
            f'Lane[{lane}] {int(result.horzCounts[i]):5d} {int(result.errors[0, i]):8d} {int(result.errors[1, i]):8d} '
            f'{int(result.bits[:, i].sum()):14d} {int(result.prescale[i]):3d} '
            f'{fmtBer(result.ber[i], result.berUpper[i])}'
        )

# Print whether the raw GT words and the raw link words kept their values over the run of a lane
def printRawWords(lane, meta):
    before, after = meta.get('rawBefore'), meta.get('rawAfter')
    if before is None or after is None:
        return
    shared = all(before[key] == after[key] for key in ('0x4F', '0x93', '0x94', '0x97'))
    word3c = (int(before['0x3C'], 16) & ~ENABLE_BITS) == (int(after['0x3C'], 16) & ~ENABLE_BITS)
    gtKeys = {f'0x{word:02X}' for word in GT_WORDS}
    link   = ''.join(
        f', {key} {"unchanged" if before[key] == after.get(key) else "CHANGED"}'
        for key in before if key not in gtKeys
    )
    print(
        f'Lane[{lane}] raw words: 0x4F/0x93/0x94/0x97 {"unchanged" if shared else "CHANGED"}, '
        f'0x3C {"unchanged except bits 9:8" if word3c else "CHANGED"}{link}'
    )

# Text of a number that may be missing
def fmtNum(value, spec):
    return '-' if value is None else format(value, spec)

# Text of one reported opening: its value, how it was obtained and whether it is only a lower bound
def fmtOpening(value, source, clipped, insufficient, digits, unit, floor, target):
    if value is None and source == 'closed':
        return f'none (no position meets BER {floor:g})'
    if value is None:
        return 'insufficient_data' if insufficient else 'none (no position meets the floor)'
    text = f'{value:.{digits}f} {unit} at BER {(target if source == "extrapolated" else floor):g} ({source})'
    if clipped:
        text += ', clipped at the scan range (lower bound)'
    if insufficient:
        text += ', extrapolation insufficient_data'
    return text

# Print the common first line of an Eye or Margin lane
def printGridHeader(lane, kind, eye, result):
    meta = eye.meta
    print(
        f'Lane[{lane}] {kind} status={result.status.value} W={meta["bitsPerSample"]} RxOutDiv={meta["rxOutDiv"]} '
        f'grid={eye.horzAxis.size}x{eye.vertAxis.size} measured={int(eye.measured.sum())}/{eye.measured.size} '
        f'linkDrops={result.linkDrops} elapsed={result.meta["elapsed"]:.1f}s msg={result.message}'
    )

# Print the eye text summary of one lane
def printEyeSummary(lane, result):
    meta       = result.meta
    centre     = result.centre
    confidence = meta['confidence']
    printGridHeader(lane, 'eye', result, result)
    if centre is None:
        print(f'Lane[{lane}] opening at floor {meta["floor"]:g}: none (no position on the vertical-0 row meets the floor) (measured)')
        return
    print(
        f'Lane[{lane}] opening at floor {meta["floor"]:g}: {centre.horzOpeningUI:.4f} UI'
        + (' (clipped, lower bound)' if centre.clippedH else '')
        + f' by {centre.vertOpeningCodes:.1f} codes'
        + (' (clipped, lower bound)' if centre.clippedV else '')
        + ' (measured)'
    )
    print(f'Lane[{lane}] centre offset: {centre.offsetUI:+.4f} UI ({centre.horz:+.1f} counts), {centre.offsetCodes:+.1f} codes')
    at = (centre.row, centre.column)
    print(f'Lane[{lane}] centre point: ' + formatBer(float(result.ber[at]), float(result.berUpper[at]), bool(result.isBound[at]), confidence))

# Print the margin text summary of one lane
def printMarginSummary(lane, result):
    summary = result.summary
    printGridHeader(lane, 'margin', result.eye, result)
    print(f'Lane[{lane}] {summary.text}')
    print(
        f'Lane[{lane}] horizontal opening: '
        + fmtOpening(summary.horzOpeningUI, summary.horzOpeningSource, summary.clippedH, summary.insufficientDataH,
                     4, 'UI', summary.bathtubFloor, summary.targetBer)
    )
    print(
        f'Lane[{lane}] vertical opening: '
        + fmtOpening(summary.vertOpeningCodes, summary.vertOpeningSource, summary.clippedV, summary.insufficientDataV,
                     1, 'codes', summary.bathtubFloor, summary.targetBer)
    )
    print(f'Lane[{lane}] centre offset: {fmtNum(summary.offsetUI, "+.4f")} UI, {fmtNum(summary.offsetCodes, "+.1f")} codes')
    print(
        f'Lane[{lane}] open area at BER {summary.eyeFloor:g}: {fmtNum(summary.openAreaUiCodes, ".4f")} UI x codes '
        f'({fmtNum(summary.openPoints, "d")} points), asymmetry LR {fmtNum(summary.asymmetryLR, "+.3f")} TB {fmtNum(summary.asymmetryTB, "+.3f")}'
    )
    print(f'Lane[{lane}] centre point: {summary.berAtCenterText}')

# Text of a reported value with its flags: E extrapolated, C clipped, I insufficient_data
def fmtFlagged(value, digits, extrapolated, clipped, insufficient):
    flags = ('E' if extrapolated else '') + ('C' if clipped else '') + ('I' if insufficient else '')
    text  = fmtNum(value, f'.{digits}f')
    return f'{text} [{flags}]' if flags else text

# Text of the BER at the bathtub count nearest 0
def bathtubCentreBer(result):
    if not result.horzCounts.size:
        return '-'
    centre = int(np.argmin(np.abs(result.horzCounts)))
    return formatBer(float(result.ber[centre]), float(result.berUpper[centre]), bool(result.isBound[centre]), result.meta['confidence'])

# One row of the cross-lane table
def summaryRow(lane, mode, outcome, saved):
    row = dict.fromkeys(TABLE_KEYS, '-')
    row['lane'] = str(lane)
    row['mode'] = mode
    statuses    = outcomeStatuses(outcome)
    bad         = [status for status in statuses if status not in GOOD_STATUS]
    row['status'] = (bad or statuses)[0]
    if isinstance(outcome, BathtubResult):
        opening = outcome.openingAtTargetUI if outcome.extrapolated else outcome.openingAtFloorUI
        row['horz'] = fmtFlagged(opening, 3, outcome.extrapolated, False, outcome.insufficientData)
        row['ber']  = bathtubCentreBer(outcome)
    elif isinstance(outcome, EyeResult) and outcome.centre is not None:
        centre = outcome.centre
        at     = (centre.row, centre.column)
        row['horz']   = fmtFlagged(centre.horzOpeningUI, 3, False, centre.clippedH, False)
        row['vert']   = fmtFlagged(centre.vertOpeningCodes, 1, False, centre.clippedV, False)
        row['offset'] = f'{centre.offsetUI:+.3f}/{centre.offsetCodes:+.1f}'
        row['ber']    = formatBer(float(outcome.ber[at]), float(outcome.berUpper[at]), bool(outcome.isBound[at]), outcome.meta['confidence'])
    elif isinstance(outcome, MarginResult):
        summary = outcome.summary
        row['horz']   = fmtFlagged(summary.horzOpeningUI, 3, summary.extrapolatedH, summary.clippedH, summary.insufficientDataH)
        row['vert']   = fmtFlagged(summary.vertOpeningCodes, 1, summary.extrapolatedV, summary.clippedV, summary.insufficientDataV)
        row['area']   = fmtNum(summary.openAreaUiCodes, '.3f')
        row['offset'] = '-' if summary.offsetUI is None else f'{summary.offsetUI:+.3f}/{summary.offsetCodes:+.1f}'
        row['lr']     = fmtNum(summary.asymmetryLR, '+.3f')
        row['tb']     = fmtNum(summary.asymmetryTB, '+.3f')
        row['ber']    = summary.berAtCenterText
    if saved is not None and saved.npzPath:
        row['file'] = os.path.basename(saved.npzPath)
    return row

# Print one row per lane with the flags E (extrapolated), C (clipped) and I (insufficient_data)
def printSummaryTable(rows):
    widths = {key: max(len(title), *(len(row[key]) for row in rows)) for key, title in TABLE_COLUMNS}
    print('Summary (E extrapolated, C clipped so a lower bound, I insufficient_data):')
    print('  '.join(title.ljust(widths[key]) for key, title in TABLE_COLUMNS).rstrip())
    for row in rows:
        print('  '.join(row[key].ljust(widths[key]) for key, _ in TABLE_COLUMNS).rstrip())

#################################################################

# Arrays of a Probe run: one per row field across the repetitions
def probeArrays(rows):
    def numbers(key):
        return np.array([math.nan if row[key] is None else row[key] for row in rows], dtype=float)
    return {
        'rep'          : np.array([row['rep'] for row in rows], dtype=np.int64),
        'softCold'     : np.array([row['softCold'] for row in rows], dtype=str),
        'policy'       : np.array([row['policy'] for row in rows], dtype=str),
        'status'       : np.array([row['status'] for row in rows], dtype=str),
        'eyeScanEn'    : np.array([row['eyeScanEn'] for row in rows], dtype=np.int64),
        'errDetEn'     : np.array([row['errDetEn'] for row in rows], dtype=np.int64),
        'statusBefore' : np.array([row['statusBefore'] for row in rows], dtype=np.int64),
        'statusAfter'  : np.array([row['statusAfter'] for row in rows], dtype=np.int64),
        'samples'      : np.array([row['samples'] for row in rows], dtype=np.int64),
        'reset'        : np.array([row['reset'] for row in rows], dtype=bool),
        'sawFall'      : np.array([row['sawFall'] for row in rows], dtype=bool),
        'tFall'        : numbers('tFall'),
        'tReady'       : numbers('tReady'),
        'elapsed'      : numbers('elapsed'),
        'message'      : np.array([row['message'] for row in rows], dtype=str),
    }

# File name of one lane of one run, built only from validated values
def npzPath(outDir, stamp, mode, lane, tag):
    name = f'eyescan_{stamp}_{mode.lower()}_lane{int(lane)}' + (f'_{tag}' if tag else '') + '.npz'
    return os.path.join(outDir, name)

# Base metadata of one lane of one run
def laneMeta(args, lane, info, version, now, extraMeta):
    meta = {
        'lane'         : lane,
        'mode'         : args.mode,
        'tag'          : args.tag,
        'timestamp'    : now.isoformat(timespec = 'seconds'),
        'stamp'        : now.strftime('%Y%m%d_%H%M%S'),
        'host'         : socket.gethostname(),
        'equalizer'    : args.equalizer,
        'resetPolicy'  : args.resetPolicy,
        'noResetHook'  : args.noResetHook,
        'repeat'       : args.repeat,
        'floor'        : args.berFloor,
        'bathtubFloor' : args.bathtubFloor,
        'confidence'   : args.confidence,
        'targetBer'    : args.targetBer,
        'step'         : args.step,
        'horzStep'     : args.horzStep,
        'vertStep'     : args.vertStep,
        'horzRange'    : args.horzRange,
        'vertRange'    : args.vertRange,
        'fixedPrescale': args.prescale,
        'lineRate'     : args.lineRate,
        'loopback'     : None,
        'traffic'      : args.traffic,
        'firmware'     : info,
        'surfVersion'  : version,
    }
    if extraMeta:
        meta.update(extraMeta)
    return meta

# Write the npz of a Probe lane into the run folder; the numbers of the metadata stay numbers
def saveProbeLane(folder, args, meta, rows):
    saved = SaveOutcome()
    path  = npzPath(folder, meta['stamp'], args.mode, meta['lane'], args.tag)
    try:
        np.savez(path, **probeArrays(rows), meta = metaJson(meta))
        saved.npzPath = path
    except OSError as exc:
        saved.errors.append(f'npz: {type(exc).__name__}: {exc}')
    return saved

# Final status texts of a lane outcome: Probe rows, a lane failure or a result
def outcomeStatuses(outcome):
    if isinstance(outcome, list):
        # A Probe stopped before its first repetition has no row
        return [row['status'] for row in outcome] or [ScanStatus.ABORTED.value]
    if isinstance(outcome, dict):
        return [outcome['status']]
    return [outcome.status.value]

#################################################################

# Stop request of the run, read by the control of every lane, so a Ctrl-C ends the run at any moment: a lane
# that is scanning aborts at its next check and a lane that starts later ends ABORTED before it writes anything
class _RunState:

    # isAborted is the second stop source besides Ctrl-C: a callable a caller without a terminal (a server's
    # Stop command) hands over, polled wherever the stop flag is read
    def __init__(self, isAborted=None):
        self.stop       = False
        self._noticed   = False
        self._isAborted = isAborted

    # Control of a lane: its abort source is the stop flag, whenever the lane starts
    def control(self, onProgress=None):
        return ScanControl(isAborted = self.aborted, onProgress = onProgress)

    # True once a stop was requested, by Ctrl-C or by the callable (a stop is kept once seen). The main thread
    # prints the notice when it first sees the stop from normal code (a sequential lane checks its control; a
    # parallel run polls in its bar loop)
    def aborted(self):
        if not self.stop and self._isAborted is not None and self._isAborted():
            self.stop = True
        if self.stop and threading.current_thread() is threading.main_thread():
            self.notice()
        return self.stop

    # Print the stop notice once
    def notice(self):
        if not self._noticed:
            self._noticed = True
            print('Stop requested: restoring the registers (Ctrl-C again to force)')

    # True when a stop was requested or a lane ended ABORTED, so the run ends after the lane
    def stopAfterLane(self, statuses):
        return self.aborted() or any(status == ScanStatus.ABORTED.value for status in statuses)

    # Record the stop request; a second Ctrl-C raises KeyboardInterrupt. The handler runs on the main thread
    # between two of its bytecodes, so it takes no lock and prints nothing: the lanes observe the flag
    def onSigint(self, signum, frame):
        if self.stop:
            raise KeyboardInterrupt
        self.stop = True

# Lanes of the plan in its order, refusing a lane the application did not hand over
def selectTargets(plan, targets):
    byLane = {}
    for target in targets:
        if target.lane in byLane:
            raise ValueError(f'Invalid targets: lane {target.lane} given twice')
        byLane[target.lane] = target
    missing = [lane for lane in plan.lanes if lane not in byLane]
    if missing:
        raise ValueError(f'Invalid lane {missing[0]}: no GT device')
    return [byLane[lane] for lane in plan.lanes]


# Set up one lane and run the mode on it; returns (outcome, saved). onProgress goes to runScanLane
def runLane(target, args, info, surfText, extraMeta, folder, state, onProgress=None):
    gt     = target.gt
    lane   = target.lane
    reader = RawWordReader(gt)
    meta   = laneMeta(args, lane, info, surfText, datetime.datetime.now().astimezone(), extraMeta)
    if args.noResetHook:
        gt.EyeScan.clearRxReset()
    if args.mode == 'Probe':
        outcome = runProbeLane(target, reader, args, meta, state)
        # A Probe stopped before its first repetition has no row and saves nothing
        saved   = saveProbeLane(folder, args, meta, outcome) if outcome else None
        printSaved(lane, saved)
        return outcome, saved
    return runScanLane(target, reader, args, meta, folder, state, onProgress)

# sys.stdout while lanes scan in parallel: what a lane thread prints goes to the buffer of that lane, every other
# thread (the bar, the Ctrl-C handler) writes through
class _LaneOutput:

    def __init__(self, stream):
        self._stream = stream
        self._local  = threading.local()

    @contextlib.contextmanager
    def capture(self):
        buffer = io.StringIO()
        self._local.buffer = buffer
        try:
            yield buffer
        finally:
            self._local.buffer = None

    def _target(self):
        buffer = getattr(self._local, 'buffer', None)
        return self._stream if buffer is None else buffer

    def write(self, text):
        return self._target().write(text)

    def flush(self):
        self._target().flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)

# Scan every target at the same time, one daemon thread per lane, under one combined progress bar.
# Returns {lane: (outcome, saved, text)} with the lines each lane printed; a lane that raises ends ERROR
# and never stops the others
def runParallelLanes(targets, args, folder, state, info, surfText, extraMeta):
    lanes     = [target.lane for target in targets]
    fractions = dict.fromkeys(lanes, 0.0)
    results   = {}
    output    = _LaneOutput(sys.stdout)

    def work(target):
        lane = target.lane

        def onProgress(done, total):
            if total > 0:
                fractions[lane] = min(1.0, done / total)

        with output.capture() as buffer:
            outcome, saved = None, None
            try:
                outcome, saved = runLane(target, args, info, surfText, extraMeta, folder, state, onProgress)
            except Exception as exc:
                print(f'Lane[{lane}] ERROR {type(exc).__name__}: {exc}')
                outcome = {'status': ScanStatus.ERROR.value, 'message': f'{type(exc).__name__}: {exc}'}
        fractions[lane] = 1.0
        results[lane]   = (outcome, saved, buffer.getvalue())

    label = f'{args.mode} {len(lanes)} lanes:'

    def laneText():
        text = ' '.join(f'{lane}:' + ('done' if lane in results else f'{fractions[lane] * 100:.0f}%') for lane in lanes)
        # Trimmed so the line never wraps, a wrapped line would leave a copy behind on every redraw
        return text[:max(0, shutil.get_terminal_size().columns - len(label) - PARALLEL_BAR_RESERVED)]

    threads = [threading.Thread(target=work, args=(target,), name=f'EyeScanLane{target.lane}', daemon=True) for target in targets]
    sys.stdout = output
    try:
        with click.progressbar(
                length           = PARALLEL_BAR_STEPS,
                label            = click.style(label, fg='green'),
                width            = 0,
                show_eta         = True,
                show_percent     = True,
                update_min_steps = 0,
                item_show_func   = lambda text: text) as bar:
            for thread in threads:
                thread.start()
            while True:
                if state.aborted():
                    state.notice()
                alive  = [thread for thread in threads if thread.is_alive()]
                target = int(PARALLEL_BAR_STEPS * sum(fractions.values()) / len(lanes))
                bar.update(max(0, target - bar.pos), laneText())
                if not alive:
                    break
                alive[0].join(PARALLEL_POLL)
    finally:
        sys.stdout = output._stream
    return results


def runEyeScan(
        args: argparse.Namespace,
        plan: EyeScanPlan,
        targets: Iterable[EyeScanLane],
        version: Any = None,
        extraMeta: Mapping | None = None,
        isAborted: Callable[[], bool] | None = None) -> int:
    """Run the selected mode on every lane of the plan.

    Call it with the root started, after ``prepareEyeScan``. A Bathtub, Eye or
    Margin run is refused with reads only before any lane is written; a refused
    run removes the empty run folder.

    With ``args.parallel`` (the default) and more than one lane, Bathtub, Eye
    and Margin scan every lane at the same time, one thread per lane, under one
    combined progress bar; the lines of each lane print in lane order once
    every lane ended, and a lane that raises ends ``ERROR`` without stopping
    the others. Otherwise, and always in Status and Probe, the lanes run one at
    a time. A parallel run of two lanes is refused when the RX reset of one
    (its ``EyeScanLink.resetGroup``) reaches the other (its
    ``EyeScanLink.resetDomain``), as that hook would reset the other GT
    mid-scan, and so is a parallel ``--loopback`` run of two
    lanes that share one loopback control (``EyeScanLink.loopbackGroup``).

    A Ctrl-C aborts every running scan, which restores its registers and saves
    its partial result, and a lane that has not started yet ends ``ABORTED``
    without a write; the run then ends and the table of the finished lanes is
    printed. A second Ctrl-C raises ``KeyboardInterrupt``. The handler only
    records the stop request, is only installed from the main thread and the
    previous handler is restored at the end.

    ``isAborted`` is a second stop source for a caller without a terminal, a
    server's Stop command for example: every lane polls it at every point and
    every 50 ms wait slice, the parallel bar loop polls it too, and once it
    returns True the run ends as a Ctrl-C ends it (the lane in progress
    restores its registers and ends ``ABORTED``, later lanes end ``ABORTED``
    before a write, exit code 2).

    Parameters
    ----------
    args : argparse.Namespace
        Arguments checked by ``prepareEyeScan``.
    plan : EyeScanPlan
        Result of ``prepareEyeScan``.
    targets : iterable of EyeScanLane
        Lanes of the application; every lane of the plan must be present.
    version : surf.axi.AxiVersion, optional
        Version device of the firmware image, printed and recorded as card
        information when given.
    extraMeta : mapping, optional
        Extra metadata merged into the metadata of every lane.
    isAborted : callable, optional
        Returns True when the run must stop; polled while the lanes run.

    Returns
    -------
    int
        0 when every lane ended OK or CLOSED; 2 when a lane failed, a save
        failed or a stop was requested.

    Raises
    ------
    ValueError
        When a lane is missing or cannot take the requested run.
    """
    folder = plan.folder
    failed = False

    # Reads only: a refused run writes nothing to any lane and removes its empty run folder
    try:
        targets = selectTargets(plan, targets)
        checkLanes(targets, args)
    except ValueError:
        if folder is not None:
            os.rmdir(folder)
        raise

    # Line rate of the image for every lane, set only on request
    if args.lineRate > 0.0:
        for target in targets:
            if 'EyeScan' in target.gt.nodes:
                target.gt.EyeScan.LineRateGbps.set(args.lineRate)

    printCard(version)

    if args.mode == 'Status':
        lines = []
        with makeBar(len(targets), 'Status:') as bar:
            for target in targets:
                lines.append(runStatusLane(target))
                bar.update(1)
        for line in lines:
            print(line)
        return 0

    print(f'Run folder: {folder}')
    info     = cardInfo(version)
    surfText = surfVersion()
    state    = _RunState(isAborted)
    install  = threading.current_thread() is threading.main_thread()
    if install:
        handler = signal.signal(signal.SIGINT, state.onSigint)

    # Parallel lanes all start at once; otherwise lanes run one at a time. The table of the lanes that finished
    # prints even after an abort
    parallel = args.parallel and args.mode in SCAN_MODES and len(targets) > 1
    rows     = []
    try:
        results = runParallelLanes(targets, args, folder, state, info, surfText, extraMeta) if parallel else None
        for target in targets:
            lane = target.lane
            if parallel:
                outcome, saved, text = results[lane]
                sys.stdout.write(text)
            else:
                outcome, saved = runLane(target, args, info, surfText, extraMeta, folder, state)

            rows.append(summaryRow(lane, args.mode, outcome, saved))
            statuses = outcomeStatuses(outcome)
            failed   = failed or (saved is not None and bool(saved.errors)) or any(status not in GOOD_STATUS for status in statuses)

            # A stop request ends a sequential run, the lane above already restored its registers
            if not parallel and state.stopAfterLane(statuses):
                break
    finally:
        if install:
            signal.signal(signal.SIGINT, handler)
        if rows:
            printSummaryTable(rows)

    # A stop request always ends the run with the interrupted status, whether it skipped or aborted lanes or came
    # after the last lane ended
    return 2 if failed or state.aborted() else 0
