#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------
"""TMP451, SBOS686A register map. Byte-wide I2C, AXI offset = pointer * 4.

Temperature reads explicitly sequence configuration, high byte, low byte. The
high-byte read locks its fraction only until the next register read. Raw nodes
are excluded from bulk operations. Temperature links share one acquisition
sequence in readBlocks for explicit reads, ReadTemperatures and bulk reads.
Native polling uses the Rogue pollWithReadBlocks hook to run that sequence.
Configuration changes require a subsequent conversion before temperatures use
the new range. No startup writes change thermal limits.
Raw configuration aliases also remain excluded from bulk operations and
standard NoConfig-filtered saves. Use the named configuration/limit setters
explicitly; generic bulk restore does not sequence the read/write aliases.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import threading

import pyrogue as pr

# Keep the vendor package importable until this device is instantiated.
_pollWithReadBlocks = getattr(pr, 'pollWithReadBlocks', lambda method: method)


class Tmp451(pr.Device):
    def __init__(self, **kwargs):
        if not hasattr(pr, 'pollWithReadBlocks'):
            # Update the release guidance when the decorator ships.
            version = getattr(pr, '__version__', 'unknown')
            raise RuntimeError(
                f'Tmp451 requires pyrogue.pollWithReadBlocks. Detected Rogue {version}. '
                'Rogue releases through 6.17.0 lack this decorator. '
                'Install a development build or later release that includes it.')

        super().__init__(**kwargs)

        self._temperatureLock = threading.RLock()
        self._validTemperatures = set()

        # Temperature bytes, status and identification.

        self.add(pr.RemoteVariable(
            name         = 'LocalHighByte',
            description  = 'Local temperature integer byte; read immediately before LocalLowByte.',
            offset       = (0x00 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteHighByte',
            description  = 'Remote temperature integer byte; read immediately before RemoteLowByte.',
            offset       = (0x01 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'Status',
            description  = 'Conversion busy, temperature-limit and remote-diode fault flags.',
            offset       = (0x02 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteLowByte',
            description  = 'Remote temperature fraction in bits 7:4 (0.0625 degC/LSB).',
            offset       = (0x10 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'LocalLowByte',
            description  = 'Local temperature fraction in bits 7:4 (0.0625 degC/LSB).',
            offset       = (0x15 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ManufacturerId',
            description  = 'Texas Instruments identification code (0x55).',
            offset       = (0xFE << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        # Separate read/write addresses for configuration and limits.

        self.add(pr.RemoteVariable(
            name         = 'ConfigurationRead',
            description  = 'Alert masking, shutdown, THERM2 and temperature-range selection readback.',
            offset       = (0x03 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ConfigurationWrite',
            description  = 'Alert masking, shutdown, THERM2 and temperature-range selection write alias.',
            offset       = (0x09 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'WO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
            verify       = False,
        ))

        self.add(pr.LinkVariable(
            name         = 'Configuration',
            description  = 'Configuration readback (0x03) and write alias (0x09): ALERT mask, shutdown, THERM2 mode and extended temperature range.',
            mode         = 'RW',
            dependencies = [self.ConfigurationRead],
            linkedGet    = self._reader(self.ConfigurationRead),
            linkedSet    = self._writer(self.ConfigurationWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'ConversionRateRead',
            description  = 'Continuous conversion-rate selection readback.',
            offset       = (0x04 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ConversionRateWrite',
            description  = 'Continuous conversion-rate selection write alias.',
            offset       = (0x0A << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'WO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
            verify       = False,
        ))

        self.add(pr.LinkVariable(
            name         = 'ConversionRate',
            description  = 'Continuous conversion-rate code, read at 0x04 and written through the 0x0A alias.',
            mode         = 'RW',
            dependencies = [self.ConversionRateRead],
            linkedGet    = self._reader(self.ConversionRateRead),
            linkedSet    = self._writer(self.ConversionRateWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'LocalHighLimitRead',
            description  = 'Local high-temperature alert threshold readback.',
            offset       = (0x05 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'LocalHighLimitWrite',
            description  = 'Local high-temperature alert threshold write alias.',
            offset       = (0x0B << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'WO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
            verify       = False,
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalHighLimit',
            description  = 'Local high-temperature threshold integer code, read at 0x05 and written at 0x0B; encoding follows the configured range.',
            mode         = 'RW',
            dependencies = [self.LocalHighLimitRead],
            linkedGet    = self._reader(self.LocalHighLimitRead),
            linkedSet    = self._writer(self.LocalHighLimitWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'LocalLowLimitRead',
            description  = 'Local low-temperature alert threshold readback.',
            offset       = (0x06 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'LocalLowLimitWrite',
            description  = 'Local low-temperature alert threshold write alias.',
            offset       = (0x0C << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'WO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
            verify       = False,
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalLowLimit',
            description  = 'Local low-temperature threshold integer code, read at 0x06 and written at 0x0C; encoding follows the configured range.',
            mode         = 'RW',
            dependencies = [self.LocalLowLimitRead],
            linkedGet    = self._reader(self.LocalLowLimitRead),
            linkedSet    = self._writer(self.LocalLowLimitWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteHighLimitHighByteRead',
            description  = 'Remote high-temperature threshold integer byte readback.',
            offset       = (0x07 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteHighLimitHighByteWrite',
            description  = 'Remote high-temperature threshold integer byte write alias.',
            offset       = (0x0D << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'WO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
            verify       = False,
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteHighLimitHighByte',
            description  = 'Remote high-temperature threshold integer code, read at 0x07 and written at 0x0D; fraction is in RemoteHighLimitLowByte.',
            mode         = 'RW',
            dependencies = [self.RemoteHighLimitHighByteRead],
            linkedGet    = self._reader(self.RemoteHighLimitHighByteRead),
            linkedSet    = self._writer(self.RemoteHighLimitHighByteWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteLowLimitHighByteRead',
            description  = 'Remote low-temperature threshold integer byte readback.',
            offset       = (0x08 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteLowLimitHighByteWrite',
            description  = 'Remote low-temperature threshold integer byte write alias.',
            offset       = (0x0E << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'WO',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
            verify       = False,
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteLowLimitHighByte',
            description  = 'Remote low-temperature threshold integer code, read at 0x08 and written at 0x0E; fraction is in RemoteLowLimitLowByte.',
            mode         = 'RW',
            dependencies = [self.RemoteLowLimitHighByteRead],
            linkedGet    = self._reader(self.RemoteLowLimitHighByteRead),
            linkedSet    = self._writer(self.RemoteLowLimitHighByteWrite),
        ))

        # Offset correction, fractional limits and thermal controls.

        self.add(pr.RemoteVariable(
            name         = 'RemoteOffsetHighByte',
            description  = 'Remote-diode temperature correction integer byte.',
            offset       = (0x11 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteOffsetLowByte',
            description  = 'Remote-diode temperature correction fractional byte.',
            offset       = (0x12 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteHighLimitLowByte',
            description  = 'Remote high-temperature alert threshold fractional byte.',
            offset       = (0x13 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteLowLimitLowByte',
            description  = 'Remote low-temperature alert threshold fractional byte.',
            offset       = (0x14 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteThermLimit',
            description  = 'Remote THERM trip temperature.',
            offset       = (0x19 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'LocalThermLimit',
            description  = 'Local THERM trip temperature.',
            offset       = (0x20 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ThermHysteresis',
            description  = 'Temperature drop required to release THERM.',
            offset       = (0x21 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'ConsecutiveAlert',
            description  = 'Consecutive out-of-limit conversions required for alert assertion.',
            offset       = (0x22 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'NFactorCorrection',
            description  = 'Remote-diode nonideality-factor correction code.',
            offset       = (0x23 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteVariable(
            name         = 'DigitalFilter',
            description  = 'Remote temperature digital-filter selection.',
            offset       = (0x24 << 2),
            bitSize      = 8,
            bitOffset    = 0,
            base         = pr.UInt,
            mode         = 'RW',
            bulkOpEn     = False,
            groups       = ['NoConfig'],
        ))

        self.add(pr.RemoteCommand(
            name         = 'OneShot',
            description  = 'Writing any value to 0x0F starts one temperature conversion while the device is in shutdown.',
            offset       = (0x0F << 2),
            bitSize      = 8,
            function     = pr.RemoteCommand.touchOne,
        ))

        # Cached status flags.

        self.add(pr.LinkVariable(
            name         = 'Busy',
            description  = 'Cached Status bit 7: a temperature conversion is in progress; read Status to update.',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x80),
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalHigh',
            description  = 'Cached Status bit 6: local temperature exceeds its high alert limit; read Status to update.',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x40),
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalLow',
            description  = 'Cached Status bit 5: local temperature is below its low alert limit; read Status to update.',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x20),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteHigh',
            description  = 'Cached Status bit 4: remote temperature exceeds its high alert limit; read Status to update.',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x10),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteLow',
            description  = 'Cached Status bit 3: remote temperature is below its low alert limit; read Status to update.',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x08),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteOpen',
            description  = 'Cached Status bit 2: the remote diode connection is open; read Status to update.',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x04),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteTherm',
            description  = 'Cached Status bit 1: remote temperature exceeds its THERM limit; read Status to update.',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x02),
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalTherm',
            description  = 'Cached Status bit 0: local temperature exceeds its THERM limit; read Status to update.',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x01),
        ))

        # Coherent high-byte/fractional-byte temperature reads.

        self.add(pr.LinkVariable(
            name         = 'LocalTemperature',
            description  = 'Local die temperature. Reads and polls acquire the high and low bytes consecutively.',
            mode         = 'RO',
            units        = 'degC',
            disp         = '{:0.4f}',
            dependencies = [self.LocalHighByte, self.LocalLowByte],
            linkedGet    = self._temperature_getter(self.LocalHighByte, self.LocalLowByte),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteTemperature',
            description  = 'Remote diode temperature. Reads and polls acquire the high and low bytes consecutively.',
            mode         = 'RO',
            units        = 'degC',
            disp         = '{:0.4f}',
            dependencies = [self.RemoteHighByte, self.RemoteLowByte],
            linkedGet    = self._temperature_getter(self.RemoteHighByte, self.RemoteLowByte),
        ))

        self._temperaturePairs = (
            (self.LocalHighByte, self.LocalLowByte),
            (self.RemoteHighByte, self.RemoteLowByte))
        self._temperatureVariables = {self.ConfigurationRead}
        for pair in self._temperaturePairs:
            self._temperatureVariables.update(pair)

        @self.command()
        def ReadTemperatures():
            with self._temperatureLock:
                self.readBlocks(recurse=False)

                return dict(
                    local=self.LocalTemperature.get(read=False),
                    remote=self.RemoteTemperature.get(read=False))

    def _reader(self, node):
        def get(read):
            with self._temperatureLock:
                return node.get(read=read)
        return get

    def _writer(self, node):
        def set(value, write):
            with self._temperatureLock:
                node.set(value, write=write)
        return set

    @staticmethod
    def temperature(high, low, configuration):
        return high + (low >> 4) / 16.0 - (64.0 if configuration & 4 else 0.0)

    def _temperature_getter(self, high: pr.RemoteVariable, low: pr.RemoteVariable) -> Callable[[bool], float]:
        def get(read: bool) -> float:
            with self._temperatureLock:
                if read:
                    self.readBlocks(recurse=False, variable=high)

                if high not in self._validTemperatures:
                    return float('nan')

                return self.temperature(
                    high.get(read=False), low.get(read=False),
                    self.ConfigurationRead.get(read=False))

        return get

    def _read_temperatures(self, requested):
        pairs = [pair for pair in self._temperaturePairs if not requested.isdisjoint(pair)]
        previous = self._validTemperatures.copy()
        self._validTemperatures.difference_update(high for high, _ in pairs)

        try:
            oldConfig = self.ConfigurationRead.value()
            super().readBlocks(recurse=False, variable=self.ConfigurationRead, waitEach=True)
            if (oldConfig ^ self.ConfigurationRead.value()) & 4:
                self._validTemperatures.clear()

            for high, low in pairs:
                # Reading any other register between these releases the fraction.
                super().readBlocks(recurse=False, variable=high, waitEach=True)
                super().readBlocks(recurse=False, variable=low, waitEach=True)

            self._validTemperatures.update(high for high, _ in pairs)
        finally:
            for high in previous - self._validTemperatures:
                high._queueUpdate()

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
            requested = self._temperatureVariables
            selected = ()
        else:
            selected = (variable._block,) if variable is not None else tuple(blocks)
            if not selected:
                return

            requested = {node for block in selected for node in block.variables
                         if node in self._temperatureVariables}

        with self._temperatureLock, self.root.updateGroup():
            if self.enable.value() is not True:
                raise RuntimeError(f'{self.path} is disabled; cannot read measurements')

            if requested:
                self._read_temperatures(requested)

            # Keep explicitly selected status/configuration reads at Block
            # granularity. Multiple fields can share a single register.
            for block in selected:
                if not requested.isdisjoint(block.variables):
                    continue

                super().readBlocks(recurse=False, blocks=[block], waitEach=True)

        if recurse and bulk:
            for child in self.devices.values():
                child.readBlocks(recurse=True, **kwargs)
