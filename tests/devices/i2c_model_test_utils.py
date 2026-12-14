#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------
"""Shared pin-level I2C stimulus for device simulation model regressions."""

from cocotb.triggers import Timer


class Bus:
    """Finite open-drain master transfers, independent of SURF's I2C master."""

    def __init__(self, dut):
        self.dut = dut

    async def phase(self, scl=None, sda=None):
        if scl is not None:
            self.dut.scldrive.value = scl
        if sda is not None:
            self.dut.sdadrive.value = sda
        await Timer(1, unit='us')

    async def start(self):
        await self.phase(0, 1)
        await self.phase(1)
        await self.phase(sda=0)
        await self.phase(0)

    async def stop(self):
        await self.phase(0, 0)
        await self.phase(1)
        await self.phase(sda=1)
        assert int(self.dut.sclsense.value) == int(self.dut.sdasense.value) == 1

    async def write_byte(self, value, ack=True):
        for bit in range(7, -1, -1):
            await self.phase(sda=(value >> bit) & 1)
            await self.phase(1)
            await self.phase(0)
        await self.phase(sda=1)
        await self.phase(1)
        assert (int(self.dut.sdasense.value) == 0) == ack, hex(value)
        await self.phase(0)

    async def read_byte(self, last):
        value = 0
        for _ in range(8):
            await self.phase(sda=1)
            await self.phase(1)
            value = (value << 1) | int(self.dut.sdasense.value)
            await self.phase(0)
        await self.phase(sda=int(last))
        await self.phase(1)
        await self.phase(0)
        self.dut.sdadrive.value = 1
        return value

    async def write(self, device, reg, value=0, size=0):
        await self.start()
        await self.write_byte(device << 1)
        await self.write_byte(reg)
        for byte in value.to_bytes(size, 'big'):
            await self.write_byte(byte)
        await self.stop()

    async def read(self, device, reg, size=1):
        await self.start()
        await self.write_byte(device << 1)
        await self.write_byte(reg)
        await self.start()
        await self.write_byte((device << 1) | 1)
        data = [await self.read_byte(i == size-1) for i in range(size)]
        await self.stop()
        return int.from_bytes(bytes(data), 'big')
