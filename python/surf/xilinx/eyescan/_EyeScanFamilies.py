#-----------------------------------------------------------------------------
# Title      : Eye-scan transceiver families
#-----------------------------------------------------------------------------
# Description:
# Per-family descriptors (register roles, width tables, horizontal range) for
# the statistical eye scan. Families are keyed by string so no module needs to
# import the surf.xilinx package namespace.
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

from dataclasses import dataclass
from typing import Mapping

from surf.xilinx.eyescan._EyeScanTypes import EyeScanError

__all__ = [
    'PHASE_RULES',
    'CLK_PHASE_ROLES',
    'EyeScanFamily',
    'GTHE3',
    'GTHE4',
    'GTYE3',
    'GTYE4',
    'FAMILIES',
    'UNSUPPORTED_FAMILIES',
    'getFamily',
]

# Phase-unification rules for bit 11 of ES_HORZ_OFFSET: 'sign' sets it for negative counts only,
# 'rate' sets it for every count when the line rate is above the family's rateThresholdGbps
PHASE_RULES = ('sign', 'rate')

# Optional roles of the eye-scan 4T clock phase bits (DRP word 0x094 of the UltraScale+ GTH):
# 'usePcsClkPhaseSel' forces the phase, 'esClkPhaseSel' selects it. UG576 v1.7.1 Table 4-20: without the
# force the deserializer phase detector picks the phase of the eye-scan 4T clock, which can leave the offset
# sampler two UI from the data sampler (a full error counter at the eye centre) or switch inside a scan, and
# the remedy is to assert USE_PCS_CLK_PHASE_SEL and determine which value of ES_CLK_PHASE_SEL provides an eye
CLK_PHASE_ROLES = ('usePcsClkPhaseSel', 'esClkPhaseSel')


@dataclass(frozen=True)
class EyeScanFamily:
    """Register roles and decode tables of one transceiver family.

    Parameters
    ----------
    name : str
        Family name, for example ``GTHE3``.
    hwVerified : bool
        True once the descriptor has been proven on hardware.
    regs : Mapping[str, str]
        Role to driver variable name. The roles of ``CLK_PHASE_ROLES`` are
        optional: a family that declares both has its eye-scan 4T clock phase
        forced at every activation (see :meth:`hasClkPhase`).
    arrays : Mapping[str, tuple[str, int]]
        Role to (driver variable name, element count) for indexed variables.
        A name containing ``{}`` is formatted with each index 0 to count - 1
        to name one variable per word; a plain name is a list variable indexed
        0 to count - 1.
    busWidth : int
        Raw RX data bus width in bits.
    rxDataWidthCodes : Mapping[int, int]
        Raw RX_DATA_WIDTH code to width in bits.
    widthCombos : frozenset[tuple[int, int]]
        Allowed (RX_DATA_WIDTH bits, RX_INT_DATAWIDTH raw) pairs.
    rxOutDivCodes : Mapping[int, int]
        Raw RXOUT_DIV code to divider.
    horzBits : int
        Width of the horizontal offset field.
    countsPerHalfUiPerDiv : int
        Horizontal counts spanning half a UI at RXOUT_DIV of 1.
    phaseUnification : str
        Rule for the phase-unification bit (bit 11 of ES_HORZ_OFFSET), one of
        ``PHASE_RULES``. ``sign``: bit 11 is 1 only for negative counts;
        ``rate``: bit 11 is 1 for every count when the line rate is above
        ``rateThresholdGbps``.
    rateThresholdGbps : float
        Line rate above which the ``rate`` rule sets the phase-unification
        bit 11 of ES_HORZ_OFFSET; at or below it the bit is 0.
    vsCodeMax : int
        Largest vertical-offset code.
    defaultWidth : int
        Internal data width in bits that the scan time estimate assumes
        before a scan has read the lane.
    defaultDivider : int
        RXOUT_DIV divider that the scan time estimate assumes before a scan
        has read the lane.
    """

    name: str
    hwVerified: bool
    regs: Mapping[str, str]
    arrays: Mapping[str, tuple[str, int]]
    busWidth: int
    rxDataWidthCodes: Mapping[int, int]
    widthCombos: frozenset[tuple[int, int]]
    rxOutDivCodes: Mapping[int, int]
    horzBits: int
    countsPerHalfUiPerDiv: int
    phaseUnification: str
    rateThresholdGbps: float
    vsCodeMax: int
    defaultWidth: int
    defaultDivider: int

    def hasClkPhase(self) -> bool:
        """True when the family declares both eye-scan 4T clock phase roles of ``CLK_PHASE_ROLES``."""
        return all(role in self.regs for role in CLK_PHASE_ROLES)


GTHE3 = EyeScanFamily(
    name                  = 'GTHE3',
    hwVerified            = True,
    regs                  = {
        'eyeScanEn':      'ES_EYE_SCAN_EN',
        'errDetEn':       'ES_ERRDET_EN',
        'control':        'ES_CONTROL',
        'prescale':       'ES_PRESCALE',
        'horzOffset':     'ES_HORZ_OFFSET',
        'vsCode':         'RX_EYESCAN_VS_CODE',
        'vsRange':        'RX_EYESCAN_VS_RANGE',
        'vsNegDir':       'RX_EYESCAN_VS_NEG_DIR',
        'vsUtSign':       'RX_EYESCAN_VS_UT_SIGN',
        'errorCount':     'es_error_count',
        'sampleCount':    'es_sample_count',
        'controlStatus':  'es_control_status',
        'rxDataWidth':    'RX_DATA_WIDTH',
        'rxIntDataWidth': 'RX_INT_DATAWIDTH',
        'rxOutDiv':       'RXOUT_DIV',
    },
    arrays                = {
        'sdataMask':      ('ES_SDATA_MASK', 5),
        'qualMask':       ('ES_QUAL_MASK',  5),
        'qualifier':      ('ES_QUALIFIER',  5),
    },
    busWidth              = 40,
    rxDataWidthCodes      = {2: 16, 3: 20, 4: 32, 5: 40, 6: 64, 7: 80},
    widthCombos           = frozenset({(16, 0), (20, 0), (32, 0), (32, 1), (40, 0), (40, 1), (64, 1), (80, 1)}),
    rxOutDivCodes         = {0: 1, 1: 2, 2: 4, 3: 8, 4: 16},
    horzBits              = 12,
    countsPerHalfUiPerDiv = 32,
    # Bit 11 is 0 for counts >= 0 and 1 for negative counts, which `x & 0xFFF` produces
    phaseUnification      = 'sign',
    # UG578 v1.3 Table 4-20: at or below 10 Gb/s the rate rule sets bit 11 to 0
    rateThresholdGbps     = 10.0,
    vsCodeMax             = 127,
    # The shipped KCU1500 GTH lanes
    defaultWidth          = 32,
    defaultDivider        = 2,
)

# UG578: 160-bit sdata, qualifier and qualifier-mask words, RX_DATA_WIDTH codes up to 160 bits and the Table 4-49 width pairs
GTYE4 = EyeScanFamily(
    name                  = 'GTYE4',
    # Varium C1100 lanes 4-7 at 6.25 Gb/s: the battery passed on the first run (one card, one image)
    hwVerified            = True,
    regs                  = dict(GTHE3.regs),
    arrays                = {
        'sdataMask':      ('ES_SDATA_MASK{}', 10),
        'qualMask':       ('ES_QUAL_MASK{}',  10),
        'qualifier':      ('ES_QUALIFIER{}',  10),
    },
    busWidth              = 80,
    rxDataWidthCodes      = {2: 16, 3: 20, 4: 32, 5: 40, 6: 64, 7: 80, 8: 128, 9: 160},
    widthCombos           = frozenset({(16, 0), (20, 0), (32, 0), (32, 1), (40, 0), (40, 1),
                                       (64, 1), (64, 2), (80, 1), (80, 2), (128, 2), (160, 2)}),
    # RXOUT_DIV raw 5 (divider 32) stays out: +-0.5 UI would be +-1024 counts, past the 11-bit offset
    rxOutDivCodes         = {0: 1, 1: 2, 2: 4, 3: 8, 4: 16},
    horzBits              = 12,
    countsPerHalfUiPerDiv = 32,
    # Kept at 'sign': Varium C1100 lanes 4-7 at 6.25, 10.3125, 15.46875 and 25 Gb/s did not separate the rules, and at 6.25 Gb/s 'rate' ran 4-7 counts narrower
    phaseUnification      = 'sign',
    rateThresholdGbps     = 10.0,
    vsCodeMax             = 127,
    # The shipped GTY IPs use a 64-bit internal width; divider 2 is the 6.25 Gb/s QPLL0 setting
    defaultWidth          = 64,
    defaultDivider        = 2,
)

# UG576 v1.7.1 Table 4-20, the UltraScale+ entry: the GTHE4 ES_SDATA_MASK, ES_QUAL_MASK and ES_QUALIFIER are
# ten 16-bit words each, 160 bits over two cycles of an 80-bit Sdata bus, and the statistical eye counts the
# current cycle on bits [79:0], so the 40-bit width is {80'b1, 40'b0, 40'b1}: the GTYE4 layout. Note 1 of
# that table ("ES_SDATA_MASK5 through ES_SDATA_MASK9 are for GTY transceivers only") contradicts the entry
# and the silicon. On a KU15P (MicrowaveMuxBpEthGen2, 12.285 Gb/s, W 40) the qualifier words 5 to 9 are
# evaluated, so left at the wizard's 0 no sample ever qualifies and a run parks in COUNT, and the data of
# the 40-bit lane sits at bits 79:40 while bits 39:0 count no errors at any offset. The GTH width pairs and
# dividers (UG576 Tables 4-20 and 4-46) stay. The two clock phase roles are the passive remedy for a sampler
# out of step with the data (CLK_PHASE_ROLES): on that KU15P one lane came out of the configuration's reset
# two UI off and only a forced phase, not a mask, can put it back. The GTYE4 C1100 lanes showed the same
# two-UI offset, but UG578 lists the bits as reserved, so GTYE4 keeps the reset retries until a card
# confirms them.
GTHE4 = EyeScanFamily(
    name                  = 'GTHE4',
    # ZCU102 PGPv4 lanes at 10.3125 Gb/s in PMA loopback (activation, bathtub, eye, margin) and the KU15P
    # JESD204b lanes at 12.285 Gb/s on their links, passive: Eye on three lanes, Margin on eight, no link drop
    hwVerified            = True,
    regs                  = {**GTHE3.regs,
                             'usePcsClkPhaseSel': 'USE_PCS_CLK_PHASE_SEL',
                             'esClkPhaseSel':     'ES_CLK_PHASE_SEL'},
    arrays                = dict(GTYE4.arrays),
    busWidth              = 80,
    rxDataWidthCodes      = dict(GTHE3.rxDataWidthCodes),
    widthCombos           = GTHE3.widthCombos,
    # UG576 Table 4-20: valid RXOUT_DIV settings are 1, 2, 4, 8 and 16
    rxOutDivCodes         = dict(GTHE3.rxOutDivCodes),
    horzBits              = 12,
    countsPerHalfUiPerDiv = 32,
    # UG576 keeps the sign rule for GTH: bit 11 is 0 for positive counts and 1 for negative counts
    phaseUnification      = 'sign',
    rateThresholdGbps     = 10.0,
    vsCodeMax             = 127,
    # The SURF UltraScale+ GTH IP cores (Pgp3GthUsIp*, PgpGthCore) use a 32-bit internal width
    defaultWidth          = 32,
    defaultDivider        = 2,
)

# UG578 Table B-2: the UltraScale GTY shares the GTYE4 eye-scan register layout (160-bit mask arrays,
# RX_DATA_WIDTH codes up to 160 bits, RX_INT_DATAWIDTH up to 2). Not verified on hardware.
GTYE3 = EyeScanFamily(
    name                  = 'GTYE3',
    hwVerified            = False,
    regs                  = dict(GTHE3.regs),
    arrays                = dict(GTYE4.arrays),
    busWidth              = 80,
    rxDataWidthCodes      = dict(GTYE4.rxDataWidthCodes),
    widthCombos           = GTYE4.widthCombos,
    rxOutDivCodes         = dict(GTYE4.rxOutDivCodes),
    horzBits              = 12,
    countsPerHalfUiPerDiv = 32,
    # UG578 Table 4-20 reads bit 11 as 0 at or below 10 Gb/s and 1 above for UltraScale GTY (the
    # 'rate' rule); the descriptor keeps 'sign' like the two hardware-verified families, where the
    # C1100 GTYE4 lanes did not separate the two rules. Pass phaseUnification='rate' per call to
    # follow the user guide text.
    phaseUnification      = 'sign',
    rateThresholdGbps     = 10.0,
    vsCodeMax             = 127,
    defaultWidth          = 64,
    defaultDivider        = 2,
)

FAMILIES = {'GTHE3': GTHE3, 'GTHE4': GTHE4, 'GTYE3': GTYE3, 'GTYE4': GTYE4}

UNSUPPORTED_FAMILIES = ('GTPE2', 'GTXE2')


def getFamily(name: str) -> EyeScanFamily:
    """Return the descriptor of a transceiver family.

    Parameters
    ----------
    name : str
        Family name.

    Returns
    -------
    EyeScanFamily
        The descriptor registered under ``name``.

    Raises
    ------
    EyeScanError
        If the family is not supported yet or the name is unknown.
    """
    if name in FAMILIES:
        return FAMILIES[name]
    if name in UNSUPPORTED_FAMILIES:
        raise EyeScanError(f'{name}: eye scan is not supported for this family yet')
    raise EyeScanError(f'{name}: unknown eye-scan family')
