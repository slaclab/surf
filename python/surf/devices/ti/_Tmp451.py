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
are excluded from bulk operations/polling; ReadTemperatures is the coherent
readout entry point. Configuration changes require a subsequent conversion
before temperatures use the new range. No startup writes change thermal limits.
"""
import threading

import pyrogue as pr


class Tmp451(pr.Device):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._temperatureLock = threading.RLock()

        # Temperature bytes, status and identification.

        self.add(pr.RemoteVariable(
            name         = 'LocalHighByte',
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
            mode         = 'RW',
            dependencies = [self.ConfigurationRead],
            linkedGet    = self._reader(self.ConfigurationRead),
            linkedSet    = self._writer(self.ConfigurationWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'ConversionRateRead',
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
            mode         = 'RW',
            dependencies = [self.ConversionRateRead],
            linkedGet    = self._reader(self.ConversionRateRead),
            linkedSet    = self._writer(self.ConversionRateWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'LocalHighLimitRead',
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
            mode         = 'RW',
            dependencies = [self.LocalHighLimitRead],
            linkedGet    = self._reader(self.LocalHighLimitRead),
            linkedSet    = self._writer(self.LocalHighLimitWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'LocalLowLimitRead',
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
            mode         = 'RW',
            dependencies = [self.LocalLowLimitRead],
            linkedGet    = self._reader(self.LocalLowLimitRead),
            linkedSet    = self._writer(self.LocalLowLimitWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteHighLimitHighByteRead',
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
            mode         = 'RW',
            dependencies = [self.RemoteHighLimitHighByteRead],
            linkedGet    = self._reader(self.RemoteHighLimitHighByteRead),
            linkedSet    = self._writer(self.RemoteHighLimitHighByteWrite),
        ))

        self.add(pr.RemoteVariable(
            name         = 'RemoteLowLimitHighByteRead',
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
            mode         = 'RW',
            dependencies = [self.RemoteLowLimitHighByteRead],
            linkedGet    = self._reader(self.RemoteLowLimitHighByteRead),
            linkedSet    = self._writer(self.RemoteLowLimitHighByteWrite),
        ))

        # Offset correction, fractional limits and thermal controls.

        self.add(pr.RemoteVariable(
            name         = 'RemoteOffsetHighByte',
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
            offset       = (0x0F << 2),
            bitSize      = 8,
            function     = pr.RemoteCommand.touchOne,
        ))

        # Cached status flags.

        self.add(pr.LinkVariable(
            name         = 'Busy',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x80),
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalHigh',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x40),
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalLow',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x20),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteHigh',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x10),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteLow',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x08),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteOpen',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x04),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteTherm',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x02),
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalTherm',
            mode         = 'RO',
            dependencies = [self.Status],
            linkedGet    = lambda: bool(self.Status.get(read=False) & 0x01),
        ))

        # Coherent high-byte/fractional-byte temperature reads.

        self.add(pr.LinkVariable(
            name         = 'LocalTemperature',
            mode         = 'RO',
            units        = 'degC',
            disp         = '{:0.4f}',
            dependencies = [self.ConfigurationRead, self.LocalHighByte, self.LocalLowByte],
            linkedGet    = self._temperature_getter(self.LocalHighByte, self.LocalLowByte),
        ))

        self.add(pr.LinkVariable(
            name         = 'RemoteTemperature',
            mode         = 'RO',
            units        = 'degC',
            disp         = '{:0.4f}',
            dependencies = [self.ConfigurationRead, self.RemoteHighByte, self.RemoteLowByte],
            linkedGet    = self._temperature_getter(self.RemoteHighByte, self.RemoteLowByte),
        ))

        @self.command()
        def ReadTemperatures():
            with self._temperatureLock:
                return dict(local=self.LocalTemperature.get(read=True),
                            remote=self.RemoteTemperature.get(read=True))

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

    def _temperature_getter(self, high, low):
        def get(read):
            with self._temperatureLock:
                config = self.ConfigurationRead.get(read=read)
                msb = high.get(read=read)
                lsb = low.get(read=read)
                return self.temperature(msb, lsb, config)
        return get
