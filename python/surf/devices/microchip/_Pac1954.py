#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------
"""PAC1954 with the SURF Pac1954Pkg per-register access table.

Offsets are four times the device register number; values are right justified
by the big-endian I2cRegMaster. No seven-byte accumulator registers are exposed.
Engineering-value reads, measurement-register reads, bulk reads and polling
use the device readBlocks sequence. BYTE_COUNT and I2C_HISPEED must remain
disabled. Native polling requires Rogue pollWithReadBlocks support.
Raw registers, including configuration, intentionally remain excluded from
bulk operations and standard NoConfig-filtered saves. Configure explicitly,
then use Refresh to apply pending settings; generic restore does not do this.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import math
import threading
import time

import pyrogue as pr

# Keep the vendor package importable until this device is instantiated.
_pollWithReadBlocks = getattr(pr, 'pollWithReadBlocks', lambda method: method)


class Pac1954(pr.Device):
    def __init__(self, *, shuntResistors=None, channelNames=None, **kwargs):
        if not hasattr(pr, 'pollWithReadBlocks'):
            # Update the release guidance when the decorator ships.
            version = getattr(pr, '__version__', 'unknown')
            raise RuntimeError(
                f'Pac1954 requires pyrogue.pollWithReadBlocks. Detected Rogue {version}. '
                'Rogue releases through 6.17.0 lack this decorator. '
                'Install a development build or later release that includes it.')

        super().__init__(**kwargs)

        self._monitorLock = threading.RLock()
        self._validMeasurements = set()
        shunts = tuple(shuntResistors) if shuntResistors is not None else (None,) * 4
        names = tuple(channelNames) if channelNames is not None else tuple(f'Channel{i+1}' for i in range(4))
        if len(shunts) != 4 or len(names) != 4:
            raise ValueError('PAC1954 needs four shunt values and four channel names')
        if any(x is not None and (not math.isfinite(x) or x <= 0) for x in shunts):
            raise ValueError('Shunt resistances must be positive ohms, or None')
        self.shuntResistors = shunts

        # Configuration, latched state and identification.

        self.add(pr.RemoteVariable(
            name         = 'Control',
            description  = 'Sample mode, ALERT/GPIO functions and channel disables; applied by REFRESH.',
            offset       = (0x01 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'AccumulatorCount',
            description  = 'Conversion count latched by REFRESH or REFRESH_V; REFRESH resets the running count.',
            offset       = (0x02 << 2),
            bitSize      = 32,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SmbusSettings',
            description  = 'SMBus and GPIO status/configuration; BYTE_COUNT and I2C_HISPEED must remain disabled.',
            offset       = (0x1C << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RangeConfig',
            description  = 'Per-channel VSENSE and VBUS polarity/full-scale selection; applied by REFRESH.',
            offset       = (0x1D << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SlowStatus',
            description  = 'SLOW pin status: bit 2 current level, bit 1 rising edge, bit 0 falling edge since REFRESH.',
            offset       = (0x20 << 2),
            bitSize      = 3,
            bitOffset    = 5,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SlowRefreshEnable',
            description  = 'Limited refresh enables: bits 3:0 select R_RISE, R_V_RISE, R_FALL, R_V_FALL.',
            offset       = (0x20 << 2),
            bitSize      = 4,
            bitOffset    = 1,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ControlActive',
            description  = 'Currently active sample mode, pin functions and channel disables.',
            offset       = (0x21 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RangeActive',
            description  = 'Currently active per-channel VSENSE and VBUS ranges.',
            offset       = (0x22 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ControlLatched',
            description  = 'Control settings associated with the latched measurement snapshot.',
            offset       = (0x23 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RangeLatched',
            description  = 'Range settings used to interpret the latched raw measurements.',
            offset       = (0x24 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'AccumulatorConfig',
            description  = 'Per-channel selection of power, sense-voltage or bus-voltage accumulation.',
            offset       = (0x25 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'AlertStatus',
            description  = 'Latched alert causes; reading clears status, so excluded from bulk reads.',
            offset       = (0x26 << 2),
            bitSize      = 24,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SlowAlert1',
            description  = 'Routes enabled alert sources to the SLOW/ALERT1 pin.',
            offset       = (0x27 << 2),
            bitSize      = 24,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'GpioAlert2',
            description  = 'Routes enabled alert sources to the GPIO/ALERT2 pin.',
            offset       = (0x28 << 2),
            bitSize      = 24,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'AccumulatorFullnessLimits',
            description  = 'Per-channel accumulator and sample-count fullness alert thresholds.',
            offset       = (0x29 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'AlertEnable',
            description  = 'Enables individual voltage, current, power and accumulator alert sources.',
            offset       = (0x49 << 2),
            bitSize      = 24,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'AccumulatorConfigActive',
            description  = 'Currently active per-channel accumulation source selections.',
            offset       = (0x4A << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'AccumulatorConfigLatched',
            description  = 'Accumulation source selections associated with the latched snapshot.',
            offset       = (0x4B << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ProductId',
            description  = 'Device-family/product identification code.',
            offset       = (0xFD << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ManufacturerId',
            description  = 'Microchip manufacturer identification code.',
            offset       = (0xFE << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RevisionId',
            description  = 'Device silicon revision code.',
            offset       = (0xFF << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteCommand(
            name         = 'RefreshCommand',
            description  = 'REFRESH send-byte (0x00): applies configuration, latches results and resets accumulators/count. Allow 1 ms before the next access.',
            offset       = (0x00 << 2),
            bitSize      = 8,
            hidden       = True,
            function     = pr.RemoteCommand.touchOne,
        ))

        self.add(pr.RemoteCommand(
            name         = 'RefreshVCommand',
            description  = 'REFRESH_V send-byte (0x1F): latches results without resetting accumulators/count. Allow 1 ms before reading.',
            offset       = (0x1F << 2),
            bitSize      = 8,
            hidden       = True,
            function     = pr.RemoteCommand.touchOne,
        ))

        # Per-channel alert thresholds and sample counts.

        self.add(pr.RemoteVariable(
            name         = 'OverCurrentLimit[0]',
            description  = 'Channel 1 raw overcurrent threshold; disable the alert before changing it.',
            offset       = (0x30 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverCurrentLimit[1]',
            description  = 'Channel 2 raw overcurrent threshold; disable the alert before changing it.',
            offset       = (0x31 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverCurrentLimit[2]',
            description  = 'Channel 3 raw overcurrent threshold; disable the alert before changing it.',
            offset       = (0x32 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverCurrentLimit[3]',
            description  = 'Channel 4 raw overcurrent threshold; disable the alert before changing it.',
            offset       = (0x33 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderCurrentLimit[0]',
            description  = 'Channel 1 raw undercurrent threshold; disable the alert before changing it.',
            offset       = (0x34 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderCurrentLimit[1]',
            description  = 'Channel 2 raw undercurrent threshold; disable the alert before changing it.',
            offset       = (0x35 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderCurrentLimit[2]',
            description  = 'Channel 3 raw undercurrent threshold; disable the alert before changing it.',
            offset       = (0x36 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderCurrentLimit[3]',
            description  = 'Channel 4 raw undercurrent threshold; disable the alert before changing it.',
            offset       = (0x37 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverPowerLimit[0]',
            description  = 'Channel 1 raw overpower threshold; disable the alert before changing it.',
            offset       = (0x38 << 2),
            bitSize      = 24,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverPowerLimit[1]',
            description  = 'Channel 2 raw overpower threshold; disable the alert before changing it.',
            offset       = (0x39 << 2),
            bitSize      = 24,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverPowerLimit[2]',
            description  = 'Channel 3 raw overpower threshold; disable the alert before changing it.',
            offset       = (0x3A << 2),
            bitSize      = 24,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverPowerLimit[3]',
            description  = 'Channel 4 raw overpower threshold; disable the alert before changing it.',
            offset       = (0x3B << 2),
            bitSize      = 24,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverVoltageLimit[0]',
            description  = 'Channel 1 raw overvoltage threshold; disable the alert before changing it.',
            offset       = (0x3C << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverVoltageLimit[1]',
            description  = 'Channel 2 raw overvoltage threshold; disable the alert before changing it.',
            offset       = (0x3D << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverVoltageLimit[2]',
            description  = 'Channel 3 raw overvoltage threshold; disable the alert before changing it.',
            offset       = (0x3E << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverVoltageLimit[3]',
            description  = 'Channel 4 raw overvoltage threshold; disable the alert before changing it.',
            offset       = (0x3F << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderVoltageLimit[0]',
            description  = 'Channel 1 raw undervoltage threshold; disable the alert before changing it.',
            offset       = (0x40 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderVoltageLimit[1]',
            description  = 'Channel 2 raw undervoltage threshold; disable the alert before changing it.',
            offset       = (0x41 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderVoltageLimit[2]',
            description  = 'Channel 3 raw undervoltage threshold; disable the alert before changing it.',
            offset       = (0x42 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderVoltageLimit[3]',
            description  = 'Channel 4 raw undervoltage threshold; disable the alert before changing it.',
            offset       = (0x43 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverCurrentSamples',
            description  = 'Per-channel consecutive-sample codes for overcurrent alerts: 1, 4, 8 or 16 samples.',
            offset       = (0x44 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderCurrentSamples',
            description  = 'Per-channel consecutive-sample codes for undercurrent alerts: 1, 4, 8 or 16 samples.',
            offset       = (0x45 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverPowerSamples',
            description  = 'Per-channel consecutive-sample codes for overpower alerts: 1, 4, 8 or 16 samples.',
            offset       = (0x46 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'OverVoltageSamples',
            description  = 'Per-channel consecutive-sample codes for overvoltage alerts: 1, 4, 8 or 16 samples.',
            offset       = (0x47 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'UnderVoltageSamples',
            description  = 'Per-channel consecutive-sample codes for undervoltage alerts: 1, 4, 8 or 16 samples.',
            offset       = (0x48 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        # Channel 1: raw measurements and cached engineering values.

        self.add(pr.LocalVariable(
            name         = 'RailName[0]',
            value        = names[0],
            mode         = 'RO',
        ))

        self.add(pr.RemoteVariable(
            name         = 'BusVoltageRaw[0]',
            description  = 'Channel 1 latched VBUS code; updated by chip acquisition.',
            offset       = (0x07 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SenseVoltageRaw[0]',
            description  = 'Channel 1 latched VSENSE code; updated by chip acquisition.',
            offset       = (0x0B << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'BusVoltageAverageRaw[0]',
            description  = 'Channel 1 latched eight-sample VBUS average code; updated by chip acquisition.',
            offset       = (0x0F << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SenseVoltageAverageRaw[0]',
            description  = 'Channel 1 latched eight-sample VSENSE average code; updated by chip acquisition.',
            offset       = (0x13 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'PowerRaw[0]',
            description  = 'Channel 1 latched VPOWER code; updated by chip acquisition.',
            offset       = (0x17 << 2),
            bitSize      = 32,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.LinkVariable(
            name         = 'BusVoltage[0]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.BusVoltageRaw[0]],
            linkedGet    = self._measurement_getter(self.BusVoltageRaw[0], 0, 'bus'),
        ))

        self.add(pr.LinkVariable(
            name         = 'SenseVoltage[0]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageRaw[0]],
            linkedGet    = self._measurement_getter(self.SenseVoltageRaw[0], 0, 'sense'),
        ))

        self.add(pr.LinkVariable(
            name         = 'BusVoltageAverage[0]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.BusVoltageAverageRaw[0]],
            linkedGet    = self._measurement_getter(self.BusVoltageAverageRaw[0], 0, 'bus'),
        ))

        self.add(pr.LinkVariable(
            name         = 'SenseVoltageAverage[0]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageAverageRaw[0]],
            linkedGet    = self._measurement_getter(self.SenseVoltageAverageRaw[0], 0, 'sense'),
        ))

        self.add(pr.LinkVariable(
            name         = 'Current[0]',
            mode         = 'RO',
            units        = 'A',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageRaw[0]],
            linkedGet    = self._measurement_getter(self.SenseVoltageRaw[0], 0, 'current'),
        ))

        self.add(pr.LinkVariable(
            name         = 'CurrentAverage[0]',
            mode         = 'RO',
            units        = 'A',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageAverageRaw[0]],
            linkedGet    = self._measurement_getter(self.SenseVoltageAverageRaw[0], 0, 'current'),
        ))

        self.add(pr.LinkVariable(
            name         = 'Power[0]',
            mode         = 'RO',
            units        = 'W',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.PowerRaw[0]],
            linkedGet    = self._measurement_getter(self.PowerRaw[0], 0, 'power'),
        ))

        # Channel 2: raw measurements and cached engineering values.

        self.add(pr.LocalVariable(
            name         = 'RailName[1]',
            value        = names[1],
            mode         = 'RO',
        ))

        self.add(pr.RemoteVariable(
            name         = 'BusVoltageRaw[1]',
            description  = 'Channel 2 latched VBUS code; updated by chip acquisition.',
            offset       = (0x08 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SenseVoltageRaw[1]',
            description  = 'Channel 2 latched VSENSE code; updated by chip acquisition.',
            offset       = (0x0C << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'BusVoltageAverageRaw[1]',
            description  = 'Channel 2 latched eight-sample VBUS average code; updated by chip acquisition.',
            offset       = (0x10 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SenseVoltageAverageRaw[1]',
            description  = 'Channel 2 latched eight-sample VSENSE average code; updated by chip acquisition.',
            offset       = (0x14 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'PowerRaw[1]',
            description  = 'Channel 2 latched VPOWER code; updated by chip acquisition.',
            offset       = (0x18 << 2),
            bitSize      = 32,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.LinkVariable(
            name         = 'BusVoltage[1]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.BusVoltageRaw[1]],
            linkedGet    = self._measurement_getter(self.BusVoltageRaw[1], 1, 'bus'),
        ))

        self.add(pr.LinkVariable(
            name         = 'SenseVoltage[1]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageRaw[1]],
            linkedGet    = self._measurement_getter(self.SenseVoltageRaw[1], 1, 'sense'),
        ))

        self.add(pr.LinkVariable(
            name         = 'BusVoltageAverage[1]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.BusVoltageAverageRaw[1]],
            linkedGet    = self._measurement_getter(self.BusVoltageAverageRaw[1], 1, 'bus'),
        ))

        self.add(pr.LinkVariable(
            name         = 'SenseVoltageAverage[1]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageAverageRaw[1]],
            linkedGet    = self._measurement_getter(self.SenseVoltageAverageRaw[1], 1, 'sense'),
        ))

        self.add(pr.LinkVariable(
            name         = 'Current[1]',
            mode         = 'RO',
            units        = 'A',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageRaw[1]],
            linkedGet    = self._measurement_getter(self.SenseVoltageRaw[1], 1, 'current'),
        ))

        self.add(pr.LinkVariable(
            name         = 'CurrentAverage[1]',
            mode         = 'RO',
            units        = 'A',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageAverageRaw[1]],
            linkedGet    = self._measurement_getter(self.SenseVoltageAverageRaw[1], 1, 'current'),
        ))

        self.add(pr.LinkVariable(
            name         = 'Power[1]',
            mode         = 'RO',
            units        = 'W',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.PowerRaw[1]],
            linkedGet    = self._measurement_getter(self.PowerRaw[1], 1, 'power'),
        ))

        # Channel 3: raw measurements and cached engineering values.

        self.add(pr.LocalVariable(
            name         = 'RailName[2]',
            value        = names[2],
            mode         = 'RO',
        ))

        self.add(pr.RemoteVariable(
            name         = 'BusVoltageRaw[2]',
            description  = 'Channel 3 latched VBUS code; updated by chip acquisition.',
            offset       = (0x09 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SenseVoltageRaw[2]',
            description  = 'Channel 3 latched VSENSE code; updated by chip acquisition.',
            offset       = (0x0D << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'BusVoltageAverageRaw[2]',
            description  = 'Channel 3 latched eight-sample VBUS average code; updated by chip acquisition.',
            offset       = (0x11 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SenseVoltageAverageRaw[2]',
            description  = 'Channel 3 latched eight-sample VSENSE average code; updated by chip acquisition.',
            offset       = (0x15 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'PowerRaw[2]',
            description  = 'Channel 3 latched VPOWER code; updated by chip acquisition.',
            offset       = (0x19 << 2),
            bitSize      = 32,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.LinkVariable(
            name         = 'BusVoltage[2]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.BusVoltageRaw[2]],
            linkedGet    = self._measurement_getter(self.BusVoltageRaw[2], 2, 'bus'),
        ))

        self.add(pr.LinkVariable(
            name         = 'SenseVoltage[2]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageRaw[2]],
            linkedGet    = self._measurement_getter(self.SenseVoltageRaw[2], 2, 'sense'),
        ))

        self.add(pr.LinkVariable(
            name         = 'BusVoltageAverage[2]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.BusVoltageAverageRaw[2]],
            linkedGet    = self._measurement_getter(self.BusVoltageAverageRaw[2], 2, 'bus'),
        ))

        self.add(pr.LinkVariable(
            name         = 'SenseVoltageAverage[2]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageAverageRaw[2]],
            linkedGet    = self._measurement_getter(self.SenseVoltageAverageRaw[2], 2, 'sense'),
        ))

        self.add(pr.LinkVariable(
            name         = 'Current[2]',
            mode         = 'RO',
            units        = 'A',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageRaw[2]],
            linkedGet    = self._measurement_getter(self.SenseVoltageRaw[2], 2, 'current'),
        ))

        self.add(pr.LinkVariable(
            name         = 'CurrentAverage[2]',
            mode         = 'RO',
            units        = 'A',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageAverageRaw[2]],
            linkedGet    = self._measurement_getter(self.SenseVoltageAverageRaw[2], 2, 'current'),
        ))

        self.add(pr.LinkVariable(
            name         = 'Power[2]',
            mode         = 'RO',
            units        = 'W',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.PowerRaw[2]],
            linkedGet    = self._measurement_getter(self.PowerRaw[2], 2, 'power'),
        ))

        # Channel 4: raw measurements and cached engineering values.

        self.add(pr.LocalVariable(
            name         = 'RailName[3]',
            value        = names[3],
            mode         = 'RO',
        ))

        self.add(pr.RemoteVariable(
            name         = 'BusVoltageRaw[3]',
            description  = 'Channel 4 latched VBUS code; updated by chip acquisition.',
            offset       = (0x0A << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SenseVoltageRaw[3]',
            description  = 'Channel 4 latched VSENSE code; updated by chip acquisition.',
            offset       = (0x0E << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'BusVoltageAverageRaw[3]',
            description  = 'Channel 4 latched eight-sample VBUS average code; updated by chip acquisition.',
            offset       = (0x12 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'SenseVoltageAverageRaw[3]',
            description  = 'Channel 4 latched eight-sample VSENSE average code; updated by chip acquisition.',
            offset       = (0x16 << 2),
            bitSize      = 16,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'PowerRaw[3]',
            description  = 'Channel 4 latched VPOWER code; updated by chip acquisition.',
            offset       = (0x1A << 2),
            bitSize      = 32,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.LinkVariable(
            name         = 'BusVoltage[3]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.BusVoltageRaw[3]],
            linkedGet    = self._measurement_getter(self.BusVoltageRaw[3], 3, 'bus'),
        ))

        self.add(pr.LinkVariable(
            name         = 'SenseVoltage[3]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageRaw[3]],
            linkedGet    = self._measurement_getter(self.SenseVoltageRaw[3], 3, 'sense'),
        ))

        self.add(pr.LinkVariable(
            name         = 'BusVoltageAverage[3]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.BusVoltageAverageRaw[3]],
            linkedGet    = self._measurement_getter(self.BusVoltageAverageRaw[3], 3, 'bus'),
        ))

        self.add(pr.LinkVariable(
            name         = 'SenseVoltageAverage[3]',
            mode         = 'RO',
            units        = 'V',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageAverageRaw[3]],
            linkedGet    = self._measurement_getter(self.SenseVoltageAverageRaw[3], 3, 'sense'),
        ))

        self.add(pr.LinkVariable(
            name         = 'Current[3]',
            mode         = 'RO',
            units        = 'A',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageRaw[3]],
            linkedGet    = self._measurement_getter(self.SenseVoltageRaw[3], 3, 'current'),
        ))

        self.add(pr.LinkVariable(
            name         = 'CurrentAverage[3]',
            mode         = 'RO',
            units        = 'A',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.SenseVoltageAverageRaw[3]],
            linkedGet    = self._measurement_getter(self.SenseVoltageAverageRaw[3], 3, 'current'),
        ))

        self.add(pr.LinkVariable(
            name         = 'Power[3]',
            mode         = 'RO',
            units        = 'W',
            disp         = '{:0.6g}',
            description  = 'Reads and polls refresh the chip and fetch this register. Unknown shunts yield NaN current/power.',
            dependencies = [self.PowerRaw[3]],
            linkedGet    = self._measurement_getter(self.PowerRaw[3], 3, 'power'),
        ))

        self._channelRegisters = [
            (self.BusVoltageRaw[i], self.SenseVoltageRaw[i], self.BusVoltageAverageRaw[i],
             self.SenseVoltageAverageRaw[i], self.PowerRaw[i])
            for i in range(4)]
        self._measurementVariables = {self.ControlLatched, self.RangeLatched}
        for registers in self._channelRegisters:
            self._measurementVariables.update(registers)

        @self.command()
        def ReadMeasurements():
            """Refresh without resetting accumulators, wait, then read the snapshot."""
            return self.readMeasurements()

        @self.command()
        def Refresh():
            """Apply pending configuration and latch/reset accumulators; wait for settling."""
            with self._monitorLock:
                self.RefreshCommand()
                time.sleep(0.001)

    @staticmethod
    def voltage(raw, mode, fullScale):
        if mode == 3:
            return float('nan')
        if mode == 0:
            return raw * fullScale / 65536.0
        signed = raw - 65536 if raw & 0x8000 else raw
        return signed * fullScale / (32768.0 if mode == 1 else 65536.0)

    def _measurement_getter(self, node: pr.RemoteVariable, index: int, quantity: str) -> Callable[[bool], float]:
        def get(read: bool) -> float:
            with self._monitorLock:
                if read:
                    self.readBlocks(recurse=False, variable=node)

                if node not in self._validMeasurements:
                    return float('nan')

                return self._convert_measurement(node, index, quantity)

        return get

    def _convert_measurement(self, node: pr.RemoteVariable, index: int, quantity: str) -> float:
        ranges = self.RangeLatched.get(read=False)
        control = self.ControlLatched.get(read=False)
        if control & (1 << (7-index)):
            return float('nan')
        senseMode = (ranges >> (14-2*index)) & 3
        busMode = (ranges >> (6-2*index)) & 3
        raw = node.get(read=False)
        if quantity == 'bus':
            return self.voltage(raw, busMode, 32.0)
        if quantity == 'sense':
            return self.voltage(raw, senseMode, 0.1)
        shunt = self.shuntResistors[index]
        if shunt is None:
            return float('nan')
        if quantity == 'current':
            return self.voltage(raw, senseMode, 0.1) / shunt
        if 3 in (senseMode, busMode):
            return float('nan')
        code = raw >> 2  # VPOWER's low two wire bits are padding.
        if senseMode or busMode:
            if code & (1 << 29):
                code -= 1 << 30
            # DS20006539F Eq. 5-6: full bipolar range uses 2**29;
            # unipolar and FSR/2 use 2**30. The chip scales its product.
            denominator = 1 << (29 if 1 in (senseMode, busMode) else 30)
            return code * 3.2 / (denominator * shunt)
        return code * 3.2 / ((1 << 30) * shunt)

    def readMeasurements(self) -> dict[str, float]:
        with self._monitorLock:
            self.readBlocks(recurse=False)

            return {name: self.nodes[name].get(read=False) for i in range(4)
                    for name in (f'BusVoltage[{i}]', f'Current[{i}]', f'Power[{i}]')}

    def _read_register(self, variable: pr.RemoteVariable) -> int:
        # Bypass this device's sequencing override for individual transfers.
        super().readBlocks(recurse=False, variable=variable, waitEach=True)
        return variable.get(read=False)

    def _read_measurements(self, requested):
        # Published values are valid only after the entire selected batch succeeds.
        previous = self._validMeasurements.copy()
        self._validMeasurements.difference_update(requested)
        acquired = set()

        try:
            if self._read_register(self.SmbusSettings) & 0x05:
                raise RuntimeError('PAC1954 BYTE_COUNT/I2C_HISPEED must be disabled')

            oldRanges = self.RangeLatched.value()
            self.RefreshVCommand()
            time.sleep(0.001)
            control = self._read_register(self.ControlLatched)
            ranges = self._read_register(self.RangeLatched)

            # A new range must never reinterpret cached data from an older read.
            for i, registers in enumerate(self._channelRegisters):
                mask = (3 << (14-2*i)) | (3 << (6-2*i))
                if control & (1 << (7-i)) or (oldRanges ^ ranges) & mask:
                    self._validMeasurements.difference_update(registers)

            for i, registers in enumerate(self._channelRegisters):
                if control & (1 << (7-i)) or requested.isdisjoint(registers):
                    continue

                if 3 in ((ranges >> (14-2*i)) & 3, (ranges >> (6-2*i)) & 3):
                    raise ValueError('Reserved PAC1954 range mode')

                for node in registers:
                    if node in requested:
                        self._read_register(node)
                        acquired.add(node)

            self._validMeasurements.update(acquired)
        finally:
            # Notify links whose register was skipped or failed, including
            # unselected channels invalidated by a configuration change.
            for node in previous - self._validMeasurements:
                node._queueUpdate()

    @_pollWithReadBlocks
    def readBlocks(
        self, *, recurse: bool = True, variable: Any = None,
        blocks: Iterable[Any] | None = None, **kwargs: Any,
    ) -> None:
        """Acquire the selected measurements together under the device lock."""
        if variable is not None and blocks is not None:
            raise ValueError('Specify either blocks or variable')

        bulk = variable is None and blocks is None
        if bulk:
            requested = self._measurementVariables
            selected = ()
        else:
            selected = (variable._block,) if variable is not None else tuple(blocks)
            if not selected:
                return

            requested = {node for block in selected for node in block.variables
                         if node in self._measurementVariables}

        with self._monitorLock, self.root.updateGroup():
            if self.enable.value() is not True:
                raise RuntimeError(f'{self.path} is disabled; cannot read measurements')

            if requested:
                self._read_measurements(requested)

            # Keep explicitly selected status/configuration reads at Block
            # granularity. Multiple fields can share a single register.
            for block in selected:
                if not requested.isdisjoint(block.variables):
                    continue
                if requested and block is self.SmbusSettings._block:
                    continue

                super().readBlocks(recurse=False, blocks=[block], waitEach=True)

        if recurse and bulk:
            for child in self.devices.values():
                child.readBlocks(recurse=True, **kwargs)
