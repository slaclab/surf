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
# - Sweep: Both legacy FPGA families, direct and bulk reads, and failures
#   on the freeze, channel read and release transactions.
# - Stimulus: A Rogue memory slave models the debug latch at 0xA0 and
#   changes the channel sample only while the latch is released.
# - Checks: Propagate bus errors, stop at the failed read with per-block
#   waits, release the latch and observe a fresh sample on the next get.
# - Timing: Synchronous transaction completions with a bounded Rogue timeout.

import pytest

pr = pytest.importorskip('pyrogue', reason='Legacy AD9249 tests require Rogue/PyRogue')
rim = pytest.importorskip('rogue.interfaces.memory')

from surf.devices.analog_devices import Ad9249ReadoutGroup  # noqa: E402


class DebugMemory(rim.Slave):
    """Model the two legacy channel registers and their shared freeze bit."""

    def __init__(self):
        super().__init__(4, 4)
        self.frozen = False
        self.sample = 0x12345678
        self.writes = []
        self.reads = []
        self.fail_read = None
        self.fail_write = None

    def capture(self, sample):
        if not self.frozen:
            self.sample = sample

    def _doTransaction(self, transaction):
        with transaction.lock():
            address = transaction.address()
            if transaction.type() == rim.Write and address == 0xA0:
                data = bytearray(4)
                transaction.getData(data, 0)
                value = int.from_bytes(data, 'little')
                self.writes.append(value)
                # A write may reach the latch even if its response is lost.
                self.frozen = bool(value)
                if value == self.fail_write:
                    transaction.error('FreezeDebug write failed')
                    return
            elif transaction.type() == rim.Read:
                self.reads.append(address)
                if address == self.fail_read:
                    transaction.error('ADC channel read failed')
                    return
                value = self.sample if address in (0x80, 0x84) else 0
                transaction.setData(value.to_bytes(4, 'little'), 0)
            else:
                transaction.error('Unexpected ADC transaction')
                return
            transaction.done()


@pytest.fixture(params=['7series', 'ultrascale'])
def readout(request):
    memory = DebugMemory()
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    adc = Ad9249ReadoutGroup(memBase=memory, channels=2, fpga=request.param)
    root.add(adc)
    try:
        root.start()
        yield adc, memory
    finally:
        root.stop()


@pytest.mark.filterwarnings('error:.*forceCheckEach.*:DeprecationWarning')
def test_bulk_and_direct_reads(readout):
    adc, memory = readout
    adc.ReadDevice()
    assert memory.writes == [1, 0]
    assert adc.AdcChannel[1].value() == memory.sample
    memory.capture(0x12340001)
    assert adc.AdcChannel[1].get() == 0x12340001
    assert memory.writes == [1, 0]


requires_wait_each = pytest.mark.skipif(
    not hasattr(pr.Device, 'waitBlocks'), reason='waitEach requires Rogue 6.14')


@pytest.mark.parametrize('mode', [
    'ReadDevice',
    pytest.param('waitEach', marks=requires_wait_each),
    pytest.param('forceWaitEach', marks=requires_wait_each),
])
def test_read_error_releases_debug(readout, mode):
    adc, memory = readout
    memory.fail_read = 0x80
    with pytest.raises(Exception, match='ADC channel read failed'):
        if mode == 'ReadDevice':
            adc.ReadDevice()
        elif mode == 'waitEach':
            adc.readBlocks(waitEach=True)
        else:
            adc.forceWaitEach = True
            adc.readBlocks()
    if mode != 'ReadDevice':
        assert 0x84 not in memory.reads
    assert memory.writes == [1, 0]

    memory.fail_read = None
    memory.capture(0x12340002)
    assert adc.AdcChannel[0].get() == 0x12340002


@pytest.mark.parametrize('value', [1, 0], ids=['freeze', 'release'])
def test_freeze_command_error(readout, value):
    adc, memory = readout
    memory.fail_write = value
    with pytest.raises(Exception, match='FreezeDebug write failed'):
        adc.readBlocks()
    assert memory.writes == [1, 0]
    if value == 1:
        assert not memory.reads
