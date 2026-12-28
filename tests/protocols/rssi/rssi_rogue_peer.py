#!/usr/bin/env python3
#-----------------------------------------------------------------------------
# This file is part of 'SLAC Firmware Standard Library'.
# It is subject to the license terms in the LICENSE.txt file found in the
# top-level directory of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of 'SLAC Firmware Standard Library', including this file,
# may be copied, modified, propagated, or distributed except according to
# the terms contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------
# Test methodology:
# - Sweep: Three/four outstanding DATA under BUSY, covered DATA/NULL retries,
#   and corrupt BUSY assertion/release through the installed Rogue library.
# - Stimulus: Independent localhost UDP server, real RSSI client/application
#   threads, negotiated four-slot window and millisecond timeout fields.
# - Checks: Wire checksums, sequence credit, payload identity, ACK repair,
#   exactly-once application delivery, drop/retry/down counters and BUSY.
# - Timing: Bounded socket/queue waits; allow 100 ms for the 5 ms ACK timer,
#   below the 333 ms idle NULL. Each test owns and stops its sockets/threads.
#   Known failures are opt-in; no board, packetizer or FPGA is exercised.
"""Exercise a live Rogue RSSI client against a localhost UDP wire peer."""

import os
import queue
import select
import socket
import time
import unittest

import rogue
import rogue.interfaces.stream as stream
import rogue.protocols.rssi as rssi
import rogue.protocols.udp as udp

from tests.protocols.rssi.rssi_test_utils import (
    RSSI_FLAG_ACK, RSSI_FLAG_NULL, RSSI_FLAG_SYN, RssiParams, build_ack_header,
    build_data_frame, build_null_header, build_syn_header, checksum_is_valid, parse_header,
)

KNOWN_ISSUES = os.environ.get("RUN_RSSI_KNOWN_ISSUE_TESTS", "0") == "1"
ISSUE_RECORD = "docs/plans/rssi-drop-investigation/README.md"


class Capture(stream.Slave):
    def __init__(self):
        super().__init__()
        self.frames = queue.Queue()

    def _acceptFrame(self, frame):
        self.frames.put(bytes(frame.getBa(0, frame.getPayload())))


def send(source, data):
    frame = source._reqFrame(len(data), True)
    frame.write(bytearray(data), 0)
    source._sendFrame(frame)


class RoguePeer(unittest.TestCase):
    """Keep the real timer, send list and receive queue. No board."""

    def receive(self, timeout=2):
        try:
            self.peer.settimeout(timeout)
            wire, addr = self.peer.recvfrom(2048)
            if self.addr is None:
                self.addr = addr
            self.assertEqual(addr, self.addr)
        except TimeoutError:
            self.fail(f"No Rogue transmission within {timeout} s")
        head = parse_header(wire)
        self.assertTrue(checksum_is_valid(wire[:head.header_length]))
        return head, wire[head.header_length:]

    def setUp(self):
        self.client = rssi.Client(1024)
        self.peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(self.peer.close)
        self.peer.bind(("127.0.0.1", 0))
        self.addr = None
        self.udp = udp.Client(*self.peer.getsockname(), False)
        self.addCleanup(self.udp._stop)
        self.source = stream.Master()
        self.sink = Capture()
        self.udp == self.client.transport()
        self.source >> self.client.application() >> self.sink
        self.client._start()
        self.addCleanup(self.client._stop)
        syn, payload = self.receive()
        self.assertEqual((syn.flags, payload), (RSSI_FLAG_SYN, b""))
        self.base = syn.sequence
        self.params = RssiParams(max_outs_seg=4, max_seg_size=1024, retrans_tout=20,
                                 cumul_ack_tout=5, null_seg_tout=1000, max_retrans=15,
                                 max_cum_ack=2, timeout_unit=3)
        syn_ack = build_syn_header(sequence=88, acknowledge=self.base, ack=True, params=self.params)
        self.peer.sendto(syn_ack, self.addr)
        # A loaded host may queue a legitimate SYN retry before this Python
        # peer runs. Answer the same handshake; do not mistake it for an ACK.
        deadline = time.monotonic() + 2
        for _ in range(32):
            remaining = deadline - time.monotonic()
            self.assertGreater(remaining, 0, "Handshake did not complete")
            ack, payload = self.receive(timeout=remaining)
            if ack.flags == RSSI_FLAG_SYN:
                self.assertEqual((ack.sequence, payload), (self.base, b""))
                self.peer.sendto(syn_ack, self.addr)
            else:
                self.assertEqual((ack.flags, ack.acknowledge, payload), (RSSI_FLAG_ACK, 88, b""))
                break
        else:
            self.fail("Too many SYN retries without final ACK")
        deadline = time.monotonic() + 1
        while not self.client.getOpen() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertTrue(self.client.getOpen())
        self.assertEqual(self.client.curMaxBuffers(), self.params.max_outs_seg)
        self.assertEqual(self.client.curNullTout(), self.params.null_seg_tout)

    def check_idle(self, depth):
        self.peer.sendto(build_ack_header(sequence=89, acknowledge=self.base, busy=True), self.addr)
        deadline = time.monotonic() + 1
        while not self.client.getRemBusy() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertTrue(self.client.getRemBusy())
        for i in range(1, depth + 1):
            data = bytes([i]) * 1016
            send(self.source, data)
            head, payload = self.receive()
            self.assertEqual((head.flags, head.sequence), (RSSI_FLAG_ACK, (self.base + i) & 255))
            self.assertEqual(payload, data)
        start = time.monotonic()
        head, payload = self.receive(timeout=0.9)
        print(f"BUSY, {depth} outstanding, {1000*(time.monotonic()-start):.1f} ms, "
              f"flags={head.flags:#04x}, SEQ={head.sequence}, ACK={head.acknowledge}")
        self.assertEqual(payload, b"")
        self.assertEqual(self.client.getRetranCount(), 0)
        self.assertEqual(self.client.getDownCount(), 0)
        self.assertEqual(head.sequence, (self.base + depth + 1) & 255)
        self.assertEqual(head.acknowledge, 88)
        self.assertIn(head.flags, (RSSI_FLAG_ACK, RSSI_FLAG_ACK | RSSI_FLAG_NULL))
        if depth < self.params.max_outs_seg:
            self.assertTrue(head.nul, "An idle client with credit must send NULL")
        self.assertLessEqual(depth + int(head.nul), self.params.max_outs_seg,
                             "Timer sent a fifth sequenced segment while the peer was BUSY")

    def test_one_slot_free(self):
        self.check_idle(3)

    @unittest.skipUnless(KNOWN_ISSUES, f"Timer exceeds credit; see {ISSUE_RECORD}")
    def test_full(self):
        self.check_idle(4)

    def check_duplicate(self, null):
        data = b"RSSI duplicate recovery"
        if null:
            packet = build_null_header(sequence=89, acknowledge=self.base)
        else:
            packet = build_data_frame(data, sequence=89, acknowledge=self.base)
        self.peer.sendto(packet, self.addr)
        if not null:
            self.assertEqual(self.sink.frames.get(timeout=1), data)
        original, payload = self.receive()
        self.assertEqual((original.flags, original.acknowledge, payload), (RSSI_FLAG_ACK, 89, b""))

        # Pretend the first ACK was lost. No new DATA or remote BUSY can
        # generate a replacement ACK; the receiver must recognize the retry.
        drops = self.client.getDropCount()
        start = time.monotonic()
        # Repeat at the measured 20 ms retry interval. The peer permits 14
        # repeats, matching the report's original-plus-retries count of 15.
        for _ in range(self.params.max_retrans - 1):
            self.peer.sendto(packet, self.addr)
            if select.select([self.peer], [], [], self.params.retrans_tout / 1000)[0]:
                break
        repeated, payload = self.receive(timeout=0.9)
        elapsed = time.monotonic() - start
        self.assertTrue(self.sink.frames.empty(), "Duplicate application delivery")
        self.assertEqual((repeated.acknowledge, payload), (89, b""))
        self.assertEqual(self.client.getDownCount(), 0)
        print(f"duplicate {'NULL' if null else 'DATA'}: response {elapsed*1000:.1f} ms, "
              f"flags={repeated.flags:#04x}, drops={self.client.getDropCount()-drops}")
        self.assertLess(elapsed, 0.1, "Covered duplicate waited for idle NULL instead of ACK repair")

    @unittest.skipUnless(KNOWN_ISSUES, f"Duplicate DATA does not request ACK; see {ISSUE_RECORD}")
    def test_duplicate_data_ack(self):
        self.check_duplicate(False)

    @unittest.skipUnless(KNOWN_ISSUES, f"Duplicate NULL does not request ACK; see {ISSUE_RECORD}")
    def test_duplicate_null_ack(self):
        self.check_duplicate(True)

    def check_corrupt_busy(self, initial):
        self.peer.sendto(build_ack_header(sequence=89, acknowledge=self.base, busy=initial), self.addr)
        deadline = time.monotonic() + 1
        while self.client.getRemBusy() != initial and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertEqual(self.client.getRemBusy(), initial)
        drops = self.client.getDropCount()
        packet = build_ack_header(sequence=89, acknowledge=self.base, busy=not initial)
        self.peer.sendto(packet[:-1] + bytes([packet[-1] ^ 1]), self.addr)
        deadline = time.monotonic() + 0.1
        while self.client.getDropCount() == drops and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertEqual(self.client.getDropCount(), drops + 1)
        self.assertEqual(self.client.getRemBusy(), initial, "Invalid checksum changed remote BUSY")
        self.assertEqual(self.client.getDownCount(), 0)

    def test_corrupt_busy_assertion(self):
        self.check_corrupt_busy(False)

    def test_corrupt_busy_release(self):
        self.check_corrupt_busy(True)


if __name__ == "__main__":
    print("Rogue", rogue.Version.current())
    unittest.main()
