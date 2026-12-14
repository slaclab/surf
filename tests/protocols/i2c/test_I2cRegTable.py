#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------
# Test methodology:
# - Real AXI bridge, I2cRegMaster and OpenCores byte/bit engines.
# - Independent wire peer records address/pointer/payload bytes and ACK/NACK.
# - Check 1/2/3/4-byte reads/writes, commands, device selection and legacy access.
# - Exercise rejected registers/strobes, simultaneous AXI directions, response
#   backpressure, absent devices, stuck SCL timeout and reset/recovery.
# - Sweep single-device 8/16-bit legacy and 8-bit table maps at nonzero bases;
#   a three-device map checks invalid-index DECERR with no wire activity.
# - No analog model, PAC conversion engine, FPGA I/O primitives or hardware timing.
import itertools
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import Timer, with_timeout
from cocotbext.axi import AxiLiteBus, AxiLiteMaster, AxiResp

from tests.common.regression_utils import (
    cocotb_filtered_env, cocotb_test_filter, env_int,
    run_surf_vhdl_test, sample_after_tpd,
)


class WirePeer:
    """A pin-level I2C peer; register values supplied independently by the test."""
    def __init__(self, dut):
        self.dut = dut
        self.devices = {0x6F, 0x6A, 0x10, 0x11}
        self.reply = [0x12, 0x34, 0x56, 0x78]
        self.nack_payload = False
        self.transactions = []
        self.stops = 0
        self.state = 'idle'
        self.prev = (1, 1)
        self.task = cocotb.start_soon(self.run())  # lifetime pin peer

    async def run(self):
        """Lifetime agent: model the I2C peer until the owning test cancels self.task."""
        drive = 1
        while True:
            # SCL/SDA come from registered engine outputs with the default TPD_G.
            await sample_after_tpd(self.dut.s_axi_aclk, propagation_time=2)
            assert self.dut.sda.value.is_resolvable, (
                str(self.dut.peersda.value), str(self.dut.sda.value), self.state, self.transactions)
            scl, sda = int(self.dut.scl.value), int(self.dut.sda.value)
            if not int(self.dut.s_axi_aresetn.value):
                self.state, drive = 'idle', 1
                self.prev = scl, sda
                self.dut.peersda.value = 1
                continue
            old_scl, old_sda = self.prev
            self.prev = scl, sda
            if scl and old_scl and old_sda and not sda:
                self.state, self.bits, self.byte = 'receive', 0, 0
                self.address_phase = True
                self.transaction = dict(write=[], read=[], acks=[])
                self.transactions.append(self.transaction)
            elif scl and old_scl and not old_sda and sda:
                self.state = 'idle'
                self.stops += 1
            elif not old_scl and scl:
                if self.state == 'receive':
                    self.byte = (self.byte << 1) | sda
                    self.bits += 1
                    if self.bits == 8:
                        self.transaction['write'].append(self.byte)
                        if self.address_phase:
                            self.selected = (self.byte >> 1) in self.devices
                            self.reading = bool(self.byte & 1)
                        self.ack = self.selected and not (self.nack_payload and not self.address_phase)
                        self.state = 'ack_prepare'
                elif self.state == 'ack_hold':
                    self.state = 'ack_release'
                elif self.state == 'send':
                    self.bits += 1
                    if self.bits == 8:
                        self.transaction['read'].append(self.tx_byte)
                        self.state = 'master_ack_prepare'
                elif self.state == 'master_ack':
                    self.transaction['acks'].append(sda)
                    self.state = 'next_byte' if sda == 0 else 'done'
            elif old_scl and not scl:
                if self.state == 'ack_prepare':
                    drive = 0 if self.ack else 1
                    self.state = 'ack_hold'
                elif self.state == 'ack_release':
                    drive = 1
                    if not self.ack:
                        self.state = 'idle'
                    elif self.address_phase and self.reading:
                        self.tx_index, self.bits = 0, 0
                        self.tx_byte = self.reply[0]
                        drive = (self.tx_byte >> 7) & 1
                        self.state = 'send'
                    else:
                        self.state, self.bits, self.byte = 'receive', 0, 0
                    self.address_phase = False
                elif self.state == 'send':
                    drive = (self.tx_byte >> (7-self.bits)) & 1
                elif self.state == 'master_ack_prepare':
                    drive, self.state = 1, 'master_ack'
                elif self.state == 'next_byte':
                    self.tx_index += 1
                    self.tx_byte = self.reply[self.tx_index % len(self.reply)]
                    self.bits, self.state = 0, 'send'
                    drive = (self.tx_byte >> 7) & 1
                elif self.state == 'done':
                    drive = 1
            self.dut.peersda.value = drive


async def read(bus, address, expected=AxiResp.OKAY):
    result = await with_timeout(bus.read(address, 4), 10, 'ms')
    assert result.resp == expected, (hex(address), result)
    return int.from_bytes(result.data, 'little')


async def write(bus, address, value, expected=AxiResp.OKAY, size=4):
    result = await with_timeout(bus.write(address, value.to_bytes(size, 'little')), 10, 'ms')
    assert result.resp == expected, (hex(address), result)


@cocotb.test(timeout_time=100, timeout_unit='ms')
async def wire_contract(dut):
    dut.s_axi_aresetn.value = 0
    dut.peerscl.value = dut.peersda.value = 1
    clock = cocotb.start_soon(Clock(dut.s_axi_aclk, 100, unit='ns').start())
    bus = AxiLiteMaster(AxiLiteBus.from_prefix(dut, 's_axi'), dut.s_axi_aclk,
                        dut.s_axi_aresetn, reset_active_level=False)
    await Timer(2, unit='us')
    peer = WirePeer(dut)
    dut.s_axi_aresetn.value = 1
    await Timer(2, unit='us')
    try:
        # Nominal read lengths and byte order, both PAC addresses plus legacy.
        for base, address, device, size in (
            (0, 0x02, 0x6F, 1), (0x400, 0x03, 0x6A, 1),
            (0x800, 0xFD, 0x10, 1), (0x800, 0x07, 0x10, 2),
            (0x800, 0x26, 0x10, 3), (0xC00, 0x17, 0x11, 4),
            (0x800, 0xFD, 0x10, 1), (0, 0x02, 0x6F, 1),
        ):
            before = len(peer.transactions)
            stops = peer.stops
            value = await read(bus, base+4*address)
            assert value == int.from_bytes(bytes(peer.reply[:size]), 'big')
            tx = peer.transactions[before:]
            assert len(tx) == 2, tx
            assert tx[0]['write'] == [device*2, address]
            assert tx[1]['write'] == [device*2+1]
            assert tx[1]['read'] == peer.reply[:size]
            assert tx[1]['acks'] == [0]*(size-1)+[1]
            assert peer.stops == stops+1, 'Register read must use repeated START'

        # Payload widths, including three-byte alert routing; command has no data.
        for base, address, device, data in (
            (0, 0x04, 0x6F, [0xAB]), (0x400, 0x05, 0x6A, [0xCD]),
            (0x800, 0x20, 0x10, [0x12]), (0xC00, 0x01, 0x11, [0x12, 0x34]),
            (0x800, 0x27, 0x10, [0x12, 0x34, 0x56]),
            (0xC00, 0x70, 0x11, [0x12, 0x34, 0x56, 0x78]),
        ):
            before = len(peer.transactions)
            await write(bus, base+address*4, int.from_bytes(bytes(data), 'big'))
            assert peer.transactions[before:][0]['write'] == [device*2, address, *data]
        for command in (0x00, 0x1F):
            before = len(peer.transactions)
            await write(bus, 0x800+command*4, 0xDEADBEEF)
            assert peer.transactions[before:][0]['write'] == [0x20, command]

        # Rejected accesses must not toggle the physical bus.
        before = len(peer.transactions)
        for reg in (0x03, 0x04, 0x05, 0x06, 0x1B, 0x1E, 0x80):
            await read(bus, 0x800+reg*4, AxiResp.DECERR)
            await write(bus, 0x800+reg*4, 0, AxiResp.DECERR)
        await read(bus, 0x800, AxiResp.DECERR)
        await write(bus, 0x800+0x07*4, 0, AxiResp.DECERR)
        await write(bus, 0x800+0x01*4, 0x12, AxiResp.SLVERR, size=1)
        assert len(peer.transactions) == before

        # Simultaneous AXI directions and stalled response consumption.
        bus.read_if.r_channel.set_pause_generator(itertools.cycle([1, 1, 1, 0]))
        bus.write_if.b_channel.set_pause_generator(itertools.cycle([1, 1, 0]))
        before = len(peer.transactions)
        reader = cocotb.start_soon(read(bus, 0xC00+0x07*4))
        writer = cocotb.start_soon(write(bus, 0x800+0x20*4, 0xAB))
        assert await reader == 0x1234
        await writer
        assert len(peer.transactions) == before+3
        bus.read_if.r_channel.clear_pause_generator()
        bus.write_if.b_channel.clear_pause_generator()
        bus.read_if.r_channel.pause = False
        bus.write_if.b_channel.pause = False

        # Address and data NACK propagate, then a valid request recovers.
        peer.devices.remove(0x10)
        assert await read(bus, 0x800+0x07*4, AxiResp.SLVERR) == 1
        peer.devices.add(0x10)
        peer.nack_payload = True
        await write(bus, 0x800+0x20*4, 0, AxiResp.SLVERR)
        peer.nack_payload = False
        assert await read(bus, 0x800+0x07*4) == 0x1234

        # Reset aborts an active wire transfer and clears pending AXI state.
        aborted = cocotb.start_soon(bus.read(0xC00+0x17*4, 4))
        await Timer(30, unit='us')
        dut.s_axi_aresetn.value = 0
        aborted.cancel()
        await Timer(2, unit='us')
        dut.s_axi_aresetn.value = 1
        await Timer(20, unit='us')
        assert await read(bus, 0x800+0x07*4) == 0x1234

        # Clock held low exercises the real engine's timeout, not a fixture ACK.
        dut.peerscl.value = 0
        assert await read(bus, 0x800+0x07*4, AxiResp.SLVERR) == 4
        dut.peerscl.value = 1
        await Timer(20, unit='us')
        dut.s_axi_aresetn.value = 0
        await Timer(2, unit='us')
        dut.s_axi_aresetn.value = 1
        await Timer(20, unit='us')
        assert await read(bus, 0x800+0x07*4) == 0x1234
    finally:
        peer.task.cancel()
        clock.cancel()


@cocotb.test(timeout_time=100, timeout_unit='ms')
async def address_contract(dut):
    dut.s_axi_aresetn.value = 0
    dut.peerscl.value = dut.peersda.value = 1
    clock = cocotb.start_soon(Clock(dut.s_axi_aclk, 100, unit='ns').start())
    bus = AxiLiteMaster(AxiLiteBus.from_prefix(dut, 's_axi'), dut.s_axi_aclk,
                        dut.s_axi_aresetn, reset_active_level=False)
    await Timer(2, unit='us')
    peer = WirePeer(dut)
    dut.s_axi_aresetn.value = 1
    await Timer(2, unit='us')
    try:
        # Exercise both response channels under backpressure at every base.
        bus.read_if.r_channel.set_pause_generator(itertools.cycle([1, 1, 1, 0]))
        bus.write_if.b_channel.set_pause_generator(itertools.cycle([1, 1, 0]))
        count = env_int('DEVICE_COUNT_G', default=1)
        address_bits = env_int('SINGLE_ADDR_SIZE_G', default=8)
        if count == 1:
            # The crossbar forwards the full address, including base bits above
            # the register span. None of those bits selects another device.
            register = 0x20 if address_bits == 8 else 0x1234
            pointer = list(register.to_bytes(address_bits // 8, 'big'))
            for base in (0, 1 << (address_bits+2), 0xA0000000 | (1 << (address_bits+2))):
                before = len(peer.transactions)
                await write(bus, base+4*register, 0xAB)
                assert peer.transactions[before:][0]['write'] == [0x20, *pointer, 0xAB]
                assert len(peer.transactions) == before+1
                before = len(peer.transactions)
                assert await read(bus, base+4*register) == 0x12
                tx = peer.transactions[before:]
                assert len(tx) == 2
                assert tx[0]['write'] == [0x20, *pointer]
                assert tx[1]['write'] == [0x21]
                assert tx[1]['read'] == [0x12]
                assert tx[1]['acks'] == [1]
            recovery_address = (1 << (address_bits+2)) + 4*register
            recovery_value = 0x12
        else:
            # Three entries leave decoded index 3 invalid. It must neither
            # wrap onto another device nor issue any physical I2C transfer.
            before = len(peer.transactions)
            assert await read(bus, 0xC00, AxiResp.DECERR) == 0
            await write(bus, 0xC00, 0xAB, AxiResp.DECERR)
            await Timer(20, unit='us')
            assert len(peer.transactions) == before
            assert int(dut.scl.value) == int(dut.sda.value) == 1
            recovery_address = 0x800+4*0x07
            recovery_value = 0x1234

        # The next valid access succeeds both after rejection and after reset.
        assert await read(bus, recovery_address) == recovery_value
        dut.s_axi_aresetn.value = 0
        await Timer(2, unit='us')
        dut.s_axi_aresetn.value = 1
        await Timer(20, unit='us')
        assert await read(bus, recovery_address) == recovery_value
    finally:
        peer.task.cancel()
        clock.cancel()


def test_i2c_register_table():
    run_surf_vhdl_test(
        test_file=__file__, toplevel='surf.i2cregtabletb',
        extra_env=cocotb_filtered_env({}, cocotb_test_filter('wire_contract')),
        extra_vhdl_sources={'surf': [str(Path(__file__).parent/'tb/I2cRegTableTb.vhd')]})


@pytest.mark.parametrize('count,address_bits,table', [
    pytest.param(1, 8, False, id='single-legacy-8'),
    pytest.param(1, 16, False, id='single-legacy-16'),
    pytest.param(1, 8, True, id='single-table-8'),
    pytest.param(3, 8, False, id='three-device'),
])
def test_i2c_device_addressing(count, address_bits, table):
    parameters = dict(DEVICE_COUNT_G=count, SINGLE_ADDR_SIZE_G=address_bits, SINGLE_TABLE_G=table)
    run_surf_vhdl_test(
        test_file=__file__, toplevel='surf.i2cregtabletb', parameters=parameters,
        extra_env=cocotb_filtered_env(parameters, cocotb_test_filter('address_contract')),
        extra_vhdl_sources={'surf': [str(Path(__file__).parent/'tb/I2cRegTableTb.vhd')]})
