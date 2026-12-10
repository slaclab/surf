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
# - Sweep: the PyRogue LldpEngine device on a fresh Root (initRead=False,
#   the Rogue default): SendNow and UserFrame writes, configure(),
#   loadFrame() with Enable on and off, the config export.
# - Stimulus: real Rogue transactions against a register model of
#   LldpEngine.vhd (Enable reset 1, SendNow write only) that records every
#   write.
# - Checks: SendNow and UserFrame never write the Enable word, so a stale
#   shadow cannot disable the engine; configure() leaves every register at
#   its RTL offset (Enable, PeriodMs, Length, UserFrame, buffer words);
#   loadFrame() writes Enable off, buffer, Length, UserFrame, Enable back,
#   in that order; Enable, UserFrame, Length and Buffer are not in the config;
#   the description can be passed like any surf device.
# - Timing: synchronous memory transactions with a bounded Rogue timeout.

import pytest

pr = pytest.importorskip('pyrogue', reason='LldpEngine device tests require Rogue/PyRogue')
rim = pytest.importorskip('rogue.interfaces.memory')

from surf.ethernet.lldp import LldpEngine, frameWords, lldpFrame  # noqa: E402

MAC = '02:00:00:00:00:10'
ENABLE, PERIOD, LENGTH, SEND_NOW, USER_FRAME, BUFFER = 0x000, 0x004, 0x008, 0x010, 0x014, 0x200


class LldpRegisters(rim.Slave):
    """LldpEngine.vhd register map as plain memory: Enable resets to 1,
    SendNow reads 0; every write is recorded as (address, first word)."""

    def __init__(self):
        super().__init__(4, 4096)
        self.mem = bytearray(0x1000)
        self.mem[ENABLE] = 1
        self.writes = []

    def word(self, addr):
        return int.from_bytes(self.mem[addr:addr + 4], 'little')

    def _doTransaction(self, transaction):
        with transaction.lock():
            addr, size = transaction.address(), transaction.size()
            if transaction.type() in (rim.Write, rim.Post):
                data = bytearray(size)
                transaction.getData(data, 0)
                self.mem[addr:addr + size] = data
                self.writes.append((addr, int.from_bytes(data[:4], 'little')))
                if addr <= SEND_NOW < addr + size:
                    self.mem[SEND_NOW:SEND_NOW + 4] = bytes(4)   # strobe, reads 0
            else:
                transaction.setData(bytes(self.mem[addr:addr + size]), 0)
            transaction.done()


@pytest.fixture
def lldp_root():
    regs = LldpRegisters()
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    root.add(LldpEngine(name='Lldp', memBase=regs))
    root.start()
    try:
        yield root, root.Lldp, regs
    finally:
        root.stop()


def test_send_now_and_user_frame_keep_enable(lldp_root):
    _, lldp, regs = lldp_root
    lldp.SendNow()
    assert regs.writes == [(SEND_NOW, 1), (SEND_NOW, 0)]
    lldp.UserFrame.set(True)
    assert regs.writes[2:] == [(USER_FRAME, 1)]
    assert regs.word(ENABLE) == 1, 'Enable cleared by a write from a stale shadow'


def test_configure(lldp_root):
    _, lldp, regs = lldp_root
    lldp.configure(MAC, 'qsfp0', systemName='lldp-test', periodMs=1000)
    frame = lldpFrame(MAC, 'qsfp0', systemName='lldp-test')
    words = frameWords(frame)
    assert [regs.word(BUFFER + 4 * k) for k in range(len(words))] == words
    assert [regs.word(a) for a in (ENABLE, PERIOD, LENGTH, USER_FRAME)] == [1, 1000, len(frame), 1]
    assert lldp.Enable.get() and lldp.UserFrame.get() and lldp.PeriodMs.get() == 1000
    assert lldp.Length.get() == len(frame)


@pytest.mark.parametrize('enable', [True, False])
def test_load_frame_pauses_enable(lldp_root, enable):
    _, lldp, regs = lldp_root
    lldp.Enable.set(enable)
    regs.writes.clear()
    frame = lldpFrame(MAC, 'p0')
    lldp.loadFrame(frame)
    order = [a for a, _ in regs.writes]
    assert order == [ENABLE, BUFFER, LENGTH, USER_FRAME, ENABLE], [hex(a) for a in order]
    assert regs.writes[0] == (ENABLE, 0) and regs.writes[-1] == (ENABLE, int(enable))
    assert regs.word(LENGTH) == len(frame) and regs.word(USER_FRAME) == 1


def test_description_can_be_overridden():
    assert LldpEngine(name='A').description == 'LLDP transmitter (IEEE 802.1AB)'
    assert LldpEngine(name='B', description='LLDP on sfp0').description == 'LLDP on sfp0'


def test_config_leaves_out_frame_registers(lldp_root):
    root, _, _ = lldp_root
    cfg = root.getYaml(readFirst=False, modes=['RW', 'WO'], incGroups=None, excGroups=['NoConfig'])
    for name in ('Enable', 'UserFrame', 'Length', 'Buffer'):
        assert f'{name}:' not in cfg, name
    assert 'PeriodMs:' in cfg
