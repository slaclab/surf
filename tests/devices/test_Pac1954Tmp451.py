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
# - Sweep: PAC polarity/range modes, SLOW status bits and TMP temperature ranges.
# - Stimulus: Actual Rogue transactions against independent register memory,
#   including changing read-only SLOW bits and rejected writable-bit updates.
# - Checks: Snapshot conversions and P = V * I for consistent synthetic samples,
#   byte pairing, aliases, masked write verification, bulk-operation exclusions,
#   disabled channels, shared native polling, concurrent reads and error recovery.
# - Timing: REFRESH settling is at least 1 ms; each TMP byte pair is consecutive.
#   This is not a sensor conversion/thermal model.
import math
import time
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

pr = pytest.importorskip('pyrogue')
rogue = pytest.importorskip('rogue')
rim = pytest.importorskip('rogue.interfaces.memory')

from surf.devices.microchip import Pac1954  # noqa: E402
from surf.devices.ti import Tmp451  # noqa: E402


class MonitorMemory(rim.Slave):
    def __init__(self, *, tmp=False):
        super().__init__(4, 4)
        self.values = {}
        self.accesses = []
        self.fail = None
        self.failed = threading.Event()
        self.tmp = tmp
        self.slow_status_on_write = 0
        self.slow_write_mask = 0x1E

    def _doTransaction(self, transaction):
        with transaction.lock():
            reg = transaction.address() // 4
            writing = transaction.type() in (rim.Write, rim.Post)
            self.accesses.append((writing, reg, time.monotonic()))
            if reg == self.fail:
                self.failed.set()
                transaction.error('Injected monitor failure')
                return
            if transaction.size() != 4:
                transaction.error('Expected one AXI word')
                return
            if writing:
                data = bytearray(4)
                transaction.getData(data, 0)
                self.values[reg] = int.from_bytes(data, 'little')
                if not self.tmp and reg == 0x20:
                    # DS20006539F: bits 7:5 are asynchronous pin status, bits
                    # 4:1 are writable and bit 0 always reads zero.
                    self.values[reg] = ((self.values[reg] & self.slow_write_mask)
                                        | self.slow_status_on_write)
                if self.tmp and 0x09 <= reg <= 0x0E:
                    self.values[reg-6] = self.values[reg]
            else:
                transaction.setData(self.values.get(reg, 0).to_bytes(4, 'little'), 0)
            transaction.done()


@pytest.fixture
def monitor_root():
    roots = []

    def make(cls, **kwargs):
        memory = MonitorMemory(tmp=cls is Tmp451)
        root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
        sensor = cls(name='Sensor', memBase=memory, **kwargs)
        root.add(sensor)
        roots.append(root)
        root.start()
        assert memory.accesses == []
        return sensor, memory

    yield make
    for root in roots:
        root.stop()


@pytest.mark.parametrize('ranges,raw_v,raw_s,raw_p,voltage,current,power', [
    (0x0000, 0x8000, 0x8000, 0x40000000, 16, 5, 80),
    (0x4000, 0x8000, 0xC000, 0xE0000000, 16, -5, -80),
    (0x8000, 0x8000, 0xC000, 0xE0000000, 16, -2.5, -40),
    (0x0040, 0xC000, 0x8000, 0xE0000000, -16, 5, -80),
    (0x0080, 0xC000, 0x8000, 0xE0000000, -8, 5, -40),
])
def test_pac_snapshot(monitor_root, ranges, raw_v, raw_s, raw_p, voltage, current, power):
    sensor, memory = monitor_root(Pac1954, shuntResistors=[0.01, None, None, None])
    memory.values.update({0x24: ranges, 0x07: raw_v, 0x0B: raw_s, 0x17: raw_p})
    result = sensor.ReadMeasurements()
    assert result['BusVoltage[0]'] == pytest.approx(voltage)
    assert result['Current[0]'] == pytest.approx(current)
    assert result['Power[0]'] == pytest.approx(power)
    # These synthetic samples represent the same voltage/current operating point.
    assert result['Power[0]'] == pytest.approx(result['BusVoltage[0]'] * result['Current[0]'])
    assert math.isnan(result['Current[1]'])
    assert [(w, r) for w, r, _ in memory.accesses[:4]] == [
        (False, 0x1C), (True, 0x1F), (False, 0x23), (False, 0x24)]
    assert memory.accesses[2][2] - memory.accesses[1][2] >= 0.001
    assert not any(r in (0x02, 0x03, 0x04, 0x05, 0x06, 0x26) for _, r, _ in memory.accesses)
    memory.accesses.clear()
    assert sensor.BusVoltage[0].get(read=False) == pytest.approx(voltage)
    assert memory.accesses == []
    assert sensor.BusVoltage[0].get(read=True) == pytest.approx(voltage)
    assert [(w, r) for w, r, _ in memory.accesses[:4]] == [
        (False, 0x1C), (True, 0x1F), (False, 0x23), (False, 0x24)]
    memory.accesses.clear()
    sensor.readAndWaitBlocks()
    assert [r for w, r, _ in memory.accesses if w] == [0x1F]
    memory.accesses.clear()
    sensor.writeAndVerifyBlocks(force=True)
    assert memory.accesses == []


@pytest.mark.parametrize('status', [0x00, 0x80, 0xE0])
def test_pac_slow_write_verification(monitor_root, status):
    sensor, memory = monitor_root(Pac1954)
    assert sensor.SlowStatus.get() == 0
    memory.slow_status_on_write = status
    sensor.SlowRefreshEnable.set(0xF)
    assert memory.values[0x20] == status | 0x1E
    assert sensor.SlowStatus.get() == status >> 5
    assert sensor.SlowRefreshEnable.get() == 0xF
    sensor.SlowRefreshEnable.set(0x5)
    assert memory.values[0x20] == status | 0x0A


def test_pac_slow_writable_bits_still_verify(monitor_root):
    sensor, memory = monitor_root(Pac1954)
    memory.slow_status_on_write = 0xE0
    memory.slow_write_mask = 0x0E  # Simulate a device rejecting R_RISE.
    with pytest.raises(rogue.GeneralError, match='Verify error'):
        sensor.SlowRefreshEnable.set(0xF)


def test_pac_controls_and_errors(monitor_root):
    sensor, memory = monitor_root(Pac1954)
    memory.values[0x23] = 0x80  # Channel one disabled in latched configuration.
    assert math.isnan(sensor.ReadMeasurements()['BusVoltage[0]'])
    assert not any(r in (0x07, 0x0B, 0x0F, 0x13, 0x17) for _, r, _ in memory.accesses)
    sensor.Control.set(0x1234)
    sensor.SlowAlert1.set(0x123456)
    assert memory.values[0x01] == 0x1234
    assert memory.values[0x27] == 0x123456
    memory.accesses.clear()
    sensor.Refresh()
    assert [(w, r) for w, r, _ in memory.accesses] == [(True, 0x00)]
    for bit in (1, 4):
        memory.values[0x1C] = bit
        with pytest.raises(RuntimeError, match='must be disabled'):
            sensor.readMeasurements()
    memory.values[0x1C] = 0
    memory.fail = 0x1F
    with pytest.raises(rogue.GeneralError, match='Injected monitor failure'):
        sensor.readMeasurements()
    memory.fail = None
    memory.values.update({0x23: 0, 0x24: 0xC000})
    with pytest.raises(ValueError, match='Reserved PAC1954 range mode'):
        sensor.readMeasurements()
    # Cached display updates remain safe even with an invalid hardware range.
    assert math.isnan(sensor.SenseVoltage[0].get(read=False))


@pytest.mark.parametrize('configuration,local,remote', [(0, 25.625, 80.0625), (4, -38.375, 16.0625)])
def test_tmp_paired_reads_and_aliases(monitor_root, configuration, local, remote):
    sensor, memory = monitor_root(Tmp451)
    memory.values.update({0x03: configuration, 0x00: 25, 0x15: 0xA0,
                          0x01: 80, 0x10: 0x10, 0x02: 0x84})
    result = sensor.ReadTemperatures()
    assert result == {'local': local, 'remote': remote}
    assert [(w, r) for w, r, _ in memory.accesses] == [
        (False, 0x03), (False, 0x00), (False, 0x15),
        (False, 0x01), (False, 0x10)]
    sensor.Status.get()
    assert sensor.Busy.get() is True
    assert sensor.RemoteOpen.get() is True
    assert sensor.LocalHigh.get() is False
    memory.accesses.clear()
    sensor.Configuration.set(4)
    assert [(w, r) for w, r, _ in memory.accesses] == [(True, 0x09)]
    assert sensor.Configuration.get() == 4
    sensor.LocalHighLimit.set(90)
    assert memory.values[0x0B] == memory.values[0x05] == 90
    memory.accesses.clear()
    sensor.OneShot()
    assert [(w, r) for w, r, _ in memory.accesses] == [(True, 0x0F)]
    memory.accesses.clear()
    sensor.readAndWaitBlocks()
    assert [(w, r) for w, r, _ in memory.accesses] == [
        (False, 0x03), (False, 0x00), (False, 0x15),
        (False, 0x01), (False, 0x10)]
    memory.accesses.clear()
    sensor.writeAndVerifyBlocks(force=True)
    assert memory.accesses == []
    memory.fail = 0x15
    with pytest.raises(rogue.GeneralError, match='Injected monitor failure'):
        sensor.LocalTemperature.get()


@pytest.mark.parametrize('sensor_type', [Pac1954, Tmp451])
def test_concurrent_reads_are_complete_acquisitions(monitor_root, sensor_type):
    sensor, memory = monitor_root(sensor_type)
    if sensor_type is Pac1954:
        node = sensor.BusVoltage[0]
        memory.values[0x07] = 2048
        expected = 1.0
        sequence = [(False, 0x1C), (True, 0x1F), (False, 0x23), (False, 0x24)]
        sequence.append((False, 0x07))
    else:
        node = sensor.LocalTemperature
        memory.values.update({0x00: 25, 0x15: 0x80})
        expected = 25.5
        sequence = [(False, reg) for reg in (0x03, 0x00, 0x15)]

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: node.get(read=True), range(8)))

    assert results == [expected] * 8
    assert [(w, r) for w, r, _ in memory.accesses] == sequence * 8
    sensor.enable.set(False)
    memory.accesses.clear()
    with pytest.raises(RuntimeError, match='disabled'):
        node.get(read=True)
    assert node.get(read=False) == expected
    assert memory.accesses == []


@pytest.mark.parametrize('sensor_type', [Pac1954, Tmp451])
def test_polling_shares_acquisition_and_recovers(monitor_root, sensor_type):
    sensor, memory = monitor_root(sensor_type)
    if sensor_type is Pac1954:
        first, second = sensor.BusVoltage[0], sensor.BusVoltage[1]
        memory.values.update({0x07: 2048, 0x08: 4096})
        expected = (1.0, 2.0)
        failure_reg = 0x07
        sequence = [(False, 0x1C), (True, 0x1F), (False, 0x23), (False, 0x24)]
        sequence += [(False, 0x07), (False, 0x08)]
    else:
        first, second = sensor.LocalTemperature, sensor.RemoteTemperature
        memory.values.update({0x00: 25, 0x15: 0x80, 0x01: 30, 0x10: 0x40})
        expected = (25.5, 30.25)
        failure_reg = 0x15
        sequence = [(False, reg) for reg in (0x03, 0x00, 0x15, 0x01, 0x10)]

    updated = threading.Event()

    def on_update(path, value):
        if value.value == expected[1]:
            updated.set()

    second.addListener(on_update)
    # A long interval gives an immediate first poll and no second poll while
    # checking the trace. Both links must share that single acquisition.
    first.setPollInterval(30)
    second.setPollInterval(30)
    sensor.root.PollEn.set(True)
    assert updated.wait(3)
    sensor.root.PollEn.set(False)
    with sensor.root.pollBlock():
        assert [(w, r) for w, r, _ in memory.accesses] == sequence
        assert first.get(read=False) == expected[0]
        memory.accesses.clear()
        memory.fail = failure_reg

    # The polling worker logs an acquisition error and continues running.
    sensor.setPollInterval(0.05)
    sensor.root.PollEn.set(True)
    assert memory.failed.wait(3)
    sensor.root.PollEn.set(False)
    with sensor.root.pollBlock():
        assert math.isnan(first.get(read=False))
        assert math.isnan(second.get(read=False))
        memory.fail = None
        memory.accesses.clear()
        updated.clear()

    sensor.root.PollEn.set(True)
    assert updated.wait(3)
    sensor.root.PollEn.set(False)
    with sensor.root.pollBlock():
        accesses = [(w, r) for w, r, _ in memory.accesses]
        assert accesses
        assert accesses == sequence * (len(accesses) // len(sequence))

    # Device-level interval updates stop all active raw dependency polls.
    sensor.setPollInterval(0)
    memory.accesses.clear()
    sensor.root.PollEn.set(True)
    time.sleep(0.12)
    sensor.root.PollEn.set(False)
    assert memory.accesses == []


@pytest.mark.parametrize('sensor_type', [Pac1954, Tmp451])
@pytest.mark.parametrize('version', ['6.15.0', '6.17.0', '6.17.0.dev1'])
def test_legacy_rogue_rejected_at_construction(monkeypatch, sensor_type, version):
    monkeypatch.delattr(pr, 'pollWithReadBlocks', raising=False)
    monkeypatch.setattr(pr, '__version__', version)
    with pytest.raises(RuntimeError, match=rf'{sensor_type.__name__} requires pyrogue\.pollWithReadBlocks') as exc:
        sensor_type()
    assert f'Detected Rogue {version}.' in str(exc.value)
    assert 'development build' in str(exc.value)


@pytest.mark.parametrize('sensor_type', [Pac1954, Tmp451])
def test_engineering_links_convert_cached_raw_registers(monitor_root, sensor_type):
    sensor, memory = monitor_root(sensor_type)
    if sensor_type is Pac1954:
        raw, engineering = sensor.BusVoltageRaw[0], sensor.BusVoltage[0]
        memory.values[0x07] = 2048
        initial, raw_value, converted = 1.0, 4096, 2.0
    else:
        raw, engineering = sensor.LocalHighByte, sensor.LocalTemperature
        memory.values.update({0x00: 25, 0x15: 0x80})
        initial, raw_value, converted = 25.5, 26, 26.5

    assert engineering.get(read=True) == initial
    memory.accesses.clear()
    raw.set(raw_value, write=False)
    assert engineering.get(read=False) == converted
    assert memory.accesses == []

    # A targeted raw-register read uses the same safe device sequence.
    raw.get(read=True)
    assert engineering.get(read=False) == initial
    if sensor_type is Pac1954:
        assert [reg for write, reg, _ in memory.accesses if write] == [0x1F]
    else:
        assert [(write, reg) for write, reg, _ in memory.accesses] == [
            (False, reg) for reg in (0x03, 0x00, 0x15)]


def test_pac_selective_reads_and_range_invalidation(monitor_root):
    sensor, memory = monitor_root(Pac1954, shuntResistors=[0.01]*4)
    memory.values.update({0x0B: 0x8000, 0x0C: 0x4000})
    assert sensor.Current[0].get(read=True) == 5
    assert math.isnan(sensor.Current[1].value())
    assert sensor.Current[1].get(read=True) == 2.5
    assert sensor.Current[0].value() == 5
    assert [reg for _, reg, _ in memory.accesses] == [
        0x1C, 0x1F, 0x23, 0x24, 0x0B, 0x1C, 0x1F, 0x23, 0x24, 0x0C]

    sensor.root.waitOnUpdate()
    updates = []
    sensor.Current[1].addListener(lambda path, value: updates.append(value.value))
    sensor.Current[0].get(read=True)
    sensor.root.waitOnUpdate()
    assert updates == []

    memory.values[0x24] = 0x1000
    sensor.Current[0].get(read=True)
    sensor.root.waitOnUpdate()
    assert len(updates) == 1 and math.isnan(updates[0])
    assert math.isnan(sensor.Current[1].value())
    assert sensor.Current[1].get(read=True) == 5

    memory.fail = 0x0B
    with pytest.raises(rogue.GeneralError, match='Injected monitor failure'):
        sensor.Current[0].get(read=True)
    assert math.isnan(sensor.Current[0].value())
    assert sensor.Current[1].value() == 5


def test_tmp_selected_low_byte_and_range_invalidation(monitor_root):
    sensor, memory = monitor_root(Tmp451)
    memory.values.update({0x00: 25, 0x01: 80, 0x10: 0x40})
    assert sensor.LocalTemperature.get() == 25
    assert math.isnan(sensor.RemoteTemperature.value())
    memory.accesses.clear()
    memory.values[0x03] = 4
    sensor.readAndWaitBlocks(blocks=[sensor.RemoteLowByte._block])
    assert [reg for _, reg, _ in memory.accesses] == [3, 1, 0x10]
    assert sensor.RemoteTemperature.value() == 16.25
    assert math.isnan(sensor.LocalTemperature.value())


def test_pac_mixed_block_selection(monitor_root):
    sensor, memory = monitor_root(Pac1954)
    sensor.readAndWaitBlocks(blocks=[])
    assert memory.accesses == []
    sensor.readAndWaitBlocks(blocks=[
        sensor.BusVoltageRaw[2]._block,
        sensor.ControlLatched._block,
        sensor.SmbusSettings._block,
        sensor.Control._block])
    assert [reg for _, reg, _ in memory.accesses] == [0x1C, 0x1F, 0x23, 0x24, 0x09, 0x01]

    memory.accesses.clear()
    sensor.readAndWaitBlocks(blocks=[sensor.SlowStatus._block])
    assert sensor.SlowStatus._block is sensor.SlowRefreshEnable._block
    assert [reg for _, reg, _ in memory.accesses] == [0x20]


def test_pac_poll_shares_registers_and_preserves_intervals(monitor_root):
    sensor, memory = monitor_root(Pac1954, shuntResistors=[0.01]*4)
    memory.values.update({0x0B: 0x8000, 0x0C: 0x4000})
    updated = threading.Event()
    sensor.Current[0].addListener(lambda path, value: updated.set())
    sensor.Current[0].setPollInterval(30)
    sensor.SenseVoltage[0].setPollInterval(30)
    sensor.Current[1].setPollInterval(60)
    sensor.root.PollEn.set(True)
    assert updated.wait(3)
    sensor.root.PollEn.set(False)
    with sensor.root.pollBlock():
        assert [reg for _, reg, _ in memory.accesses] == [0x1C, 0x1F, 0x23, 0x24, 0x0B, 0x0C]
        assert sensor.Current[0].value() == 5
        assert sensor.Current[1].value() == 2.5
        memory.accesses.clear()
        updated.clear()
        # Changing one interval schedules that Block immediately. No timed sleep.
        sensor.Current[0].setPollInterval(10)

    sensor.root.PollEn.set(True)
    assert updated.wait(3)
    sensor.root.PollEn.set(False)
    with sensor.root.pollBlock():
        assert [reg for _, reg, _ in memory.accesses] == [0x1C, 0x1F, 0x23, 0x24, 0x0B]
