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
# - Sweep: Dump with BufferLength below, at and just above 512 samples, at the
#   1023-sample maximum of the default RAM_ADDR_WIDTH_G = 10, with an argument
#   below and above BufferLength, and with a BufferLength beyond the sample
#   words the PyRogue model maps.
# - Stimulus: Real Rogue reads through the PyRogue AxiLiteRingBuffer against a
#   simulated register window: the control word at 0x00 and the samples,
#   oldest first, from 0x04.
# - Checks: Dump prints every sample oldest first and reads sample words
#   1..BufferLength only; a nonzero argument keeps that many of the oldest
#   samples; a BufferLength beyond the mapped words is bounded to them with a
#   warning instead of an out-of-range read.
# - Timing: Synchronous memory transactions with a bounded Rogue timeout.

import logging

import pytest

pr = pytest.importorskip('pyrogue', reason='AxiLiteRingBuffer tests require Rogue/PyRogue')
rogue = pytest.importorskip('rogue', reason='AxiLiteRingBuffer tests require Rogue/PyRogue')
rim = pytest.importorskip('rogue.interfaces.memory')

from surf.axi import AxiLiteRingBuffer  # noqa: E402


class RingBufferMemory(rim.Slave):
    """AxiLiteRingBuffer window: control word at 0x00, samples from 0x04."""

    def __init__(self):
        super().__init__(4, 4)
        self.ramAddrWidth = 10
        self.samples = []
        self.reads = []

    def _doTransaction(self, transaction):
        with transaction.lock():
            word = transaction.address() // 4
            if (transaction.type() != rim.Read or transaction.size() != 4
                    or word > len(self.samples)):
                transaction.error('Unexpected ring buffer access')
                return
            self.reads.append(word)
            if word == 0:
                # RAM_ADDR_WIDTH_G in bits [27:20], buffer length in the low bits
                value = (self.ramAddrWidth << 20) | len(self.samples)
            else:
                value = self.samples[word - 1]
            transaction.setData(value.to_bytes(4, 'little'), 0)
            transaction.done()


@pytest.fixture
def ring_root():
    memory = RingBufferMemory()
    root = pr.Root(pollEn=False, initRead=False, initWrite=False, timeout=1.0)
    ring = AxiLiteRingBuffer(name='Ring', memBase=memory)
    root.add(ring)
    try:
        root.start()
        yield ring, memory
    finally:
        root.stop()


def fill(memory, length):
    memory.samples = [0x1000_0000 + index for index in range(length)]


def dump(ring, memory, capsys, *arg):
    """Run Dump and return the samples it printed."""
    memory.reads.clear()
    capsys.readouterr()
    ring.Dump(*arg)
    return [int(token, 16) for token in capsys.readouterr().out.split()]


@pytest.mark.parametrize('length', [6, 512, 513, 1023])
def test_dump_prints_every_sample(ring_root, capsys, length):
    ring, memory = ring_root
    fill(memory, length)

    assert dump(ring, memory, capsys) == memory.samples
    assert memory.reads == list(range(length + 1))


def test_dump_argument_limits_the_dump(ring_root, capsys):
    ring, memory = ring_root
    fill(memory, 600)

    assert dump(ring, memory, capsys, 16) == memory.samples[:16]
    assert memory.reads == list(range(17))

    # A limit above BufferLength prints BufferLength samples; 0 removes it
    assert dump(ring, memory, capsys, 700) == memory.samples
    assert dump(ring, memory, capsys, 0) == memory.samples


def test_dump_is_bounded_by_the_mapped_sample_words(ring_root, capsys, caplog):
    ring, memory = ring_root
    memory.ramAddrWidth = 11
    fill(memory, 2047)

    with caplog.at_level(logging.WARNING):
        assert dump(ring, memory, capsys) == memory.samples[:ring.data.numValues]
    assert memory.reads == list(range(ring.data.numValues + 1))
    assert any(record.levelno == logging.WARNING and 'BufferLength' in record.getMessage()
               for record in caplog.records)
