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
# - Purpose: Recover lost BUSY-clear with four retained sender credits and ACK
#   keepalives only. Duplicate-triggered replies cannot repair this exchange.
# - DUT: Production server core, checksum, monitor, RX/TX, RAM and real FIFOs;
#   the independent peer tracks its ACK frontier, BUSY and outstanding credit
#   only from delivered wire headers. It deliberately drops clear advertisements.
# - Sweep: Ordinary/wrapping SEQ, loss of the initial clear burst, an additional
#   periodic clear loss, a missing DATA segment in the retained window, and
#   delayed old BUSY after clear while the actual RTL sender retains DATA.
# - Checks: No DATA/NULL against retained BUSY/full credit, periodic recovery,
#   no ACK-for-ACK bursts, exact SSI payload delivery after drain/retry, fresh
#   sequence credit only after accepted ACKs, and silence closure despite sends.
# - Timing: R=64, N=384 clocks; clear refresh N/3=128. The test's bounded
#   pipeline/drain allowance is 96 clocks, so 2*128+96 < 384. These are local
#   simulation bounds, not a hardware service-time claim. The TB owns lifetime
#   tasks; all peer operations and observations are explicitly bounded.

import cocotb
import pytest

from tests.common.regression_utils import cancel_and_join_tasks, cocotb_filtered_env, run_surf_vhdl_test
from tests.protocols.rssi.rssi_test_utils import build_ack_header, build_null_header
from tests.protocols.rssi.test_RssiCoreBusy import TB, PARAMETERS as BUSY_PARAMETERS
from tests.protocols.rssi.test_RssiCoreRxWindow import segment
from tests.protocols.rssi.test_RssiCoreRetryBudget import data_frames, send_data
from tests.protocols.ssi.ssi_test_utils import SsiBeat

PARAMETERS = {**BUSY_PARAMETERS, "NULL_TOUT_G": 384, "RETRANS_TOUT_G": 64}
PERIOD = PARAMETERS["NULL_TOUT_G"] // 3


class Peer:
    def __init__(self, tb, base, reverse_ack):
        self.tb = tb
        self.reverse_ack = reverse_ack
        self.next_seq = base
        self.last_ack = (base - 1) & 255
        self.pending = []
        self.busy = False
        self.last_receive = tb.tick
        self.next_keepalive = tb.tick
        self.accepted = []

    def accept(self, header):
        assert header.ack and not header.syn and not header.rst and not header.nul
        distance = (header.acknowledge - self.last_ack) & 255
        assert distance <= len(self.pending), (header, self.last_ack, self.pending)
        if distance:
            assert self.pending[distance - 1] == header.acknowledge
            self.pending = self.pending[distance:]
            self.last_ack = header.acknowledge
        self.busy = header.busy
        self.last_receive = self.tb.tick
        self.accepted.append(header)

    async def poll(self, *, drop=None):
        # ACK-only does not consume a sender slot or change next-send SEQ.
        if self.tb.tick >= self.next_keepalive:
            await self.tb.send_header(build_ack_header(
                sequence=self.next_seq, acknowledge=self.reverse_ack))
            self.next_keepalive = self.tb.tick + 16
        await self.tb.cycle(4)
        while self.tb.frames:
            header, beats = self.tb.frames.popleft()
            assert len(beats) == 1, "Unexpected server DATA"
            if drop is None or not drop(header):
                self.accept(header)
        assert self.tb.tick - self.last_receive < PARAMETERS["NULL_TOUT_G"], "Peer receive silence exceeded N"

    async def send_new(self, *, lost=False):
        assert len(self.pending) < 4 and not self.busy, "Spent unavailable sender credit"
        seq = self.next_seq
        self.pending.append(seq)
        self.next_seq = (seq + 1) & 255
        if not lost:
            await self.tb.send(self.tb.peer, segment(seq, self.reverse_ack, 4))
        return seq


@cocotb.test(timeout_time=100, timeout_unit="us")
@cocotb.parametrize(case=["ordinary", "loss", "missing"])
async def lost_busy_release_recovers_full_sender(dut, case):
    base = 32 if case == "ordinary" else 250
    lost = case == "missing"
    extra_loss = case != "ordinary"
    tb = TB(dut, null_timeout=PARAMETERS["NULL_TOUT_G"],
            retrans_timeout=PARAMETERS["RETRANS_TOUT_G"])
    try:
        await tb.start()
        reverse_ack = ((await tb.connect(client_sequence=(base - 1) & 255)) - 1) & 255
        peer = Peer(tb, base, reverse_ack)
        dut.srvMAppTReady.value = 0
        # Five acknowledged frames fill the output FIFO before pause. A burst
        # of four further segments is committed before BUSY reaches this peer.
        for _ in range(5):
            seq = await peer.send_new()
            for _ in range(32):
                await peer.poll()
                if peer.last_ack == seq:
                    break
            else:
                raise AssertionError("Initial DATA did not return credit")
        for index in range(4):
            await peer.send_new(lost=lost and index == 1)
        for _ in range(32):
            await peer.poll()
            if peer.busy:
                break
        assert peer.busy and len(peer.pending) == 4
        assert peer.last_ack == (base + 4) & 255
        assert not tb.received_app
        # With only ACK keepalives coming in, outgoing status follows its own
        # timer. Each incoming ACK must not create another immediate reply.
        history = len(tb.wire_history)
        start = tb.tick
        while tb.tick - start < 3 * (PARAMETERS["RETRANS_TOUT_G"] // 2):
            await peer.poll()
            assert peer.busy and len(peer.pending) == 4
        repeats = tb.wire_history[history:]
        assert len(repeats) >= 2
        assert all(header.busy for _, header, _ in repeats)
        assert all(b[0] - a[0] >= PARAMETERS["RETRANS_TOUT_G"] // 2
                   for a, b in zip(repeats, repeats[1:])), "ACK-for-ACK feedback"
        # Start release immediately after a fresh accepted BUSY advertisement.
        prior = len(peer.accepted)
        for _ in range(32):
            await peer.poll()
            if len(peer.accepted) > prior:
                break
        release = tb.tick
        dut.srvMAppTReady.value = 1
        dropped = []
        periodic_dropped = False

        def lose_clear(header):
            nonlocal periodic_dropped
            if header.busy:
                return False
            if tb.tick - release < PERIOD:
                dropped.append(header)
                return True
            if extra_loss and not periodic_dropped:
                periodic_dropped = True
                dropped.append(header)
                return True
            return False

        for _ in range(96):
            await peer.poll(drop=lose_clear)
            if not peer.busy:
                break
            assert len(peer.pending) == 4, "Dropped clear secretly returned credit"
            assert tb.tick - release < 2 * PERIOD + 96, "No periodic BUSY-clear recovery"
        else:
            raise AssertionError("Sender remained blocked after lost release")
        assert dropped and (periodic_dropped or not extra_loss)
        assert peer.last_ack == (base + (5 if lost else 8)) & 255
        if lost:
            # Repeated clear advertisements must not restart this interval.
            clear = tb.tick
            while tb.tick - clear < PARAMETERS["RETRANS_TOUT_G"]:
                await peer.poll()
            for seq in list(peer.pending):
                await tb.send(tb.peer, segment(seq, peer.reverse_ack, 4))
                for _ in range(16):
                    await peer.poll()
                    if seq not in peer.pending:
                        break
        assert not peer.pending and not peer.busy
        # Only now may a new sequenced NULL use the recovered credit.
        seq = peer.next_seq
        peer.pending.append(seq)
        peer.next_seq = (seq + 1) & 255
        await tb.send_header(build_null_header(sequence=seq, acknowledge=reverse_ack))
        for _ in range(24):
            await peer.poll()
            if not peer.pending:
                break
        assert not peer.pending
        expected = [SsiBeat(data=(((base + index) & 255) << 8) | word, keep=255,
                            sof=int(word == 0), last=int(word == 3))
                    for index in range(9) for word in range(4)]
        assert tb.received_app == expected
        # Our own periodic updates cannot keep an absent peer alive.
        tb.require_connected = False
        start = tb.tick
        history = len(tb.wire_history)
        for _ in range(PARAMETERS["NULL_TOUT_G"] + 64):
            await tb.cycle()
            if not int(dut.srvConnected_o.value):
                break
        assert not int(dut.srvConnected_o.value)
        assert int(dut.srvStatusReg_o.value) & 4
        assert not int(dut.srvStatusReg_o.value) & (2 | 8 | 16)
        assert tb.tick - start >= PARAMETERS["NULL_TOUT_G"] - 32
        assert sum(not header.rst for _, header, _ in tb.wire_history[history:]) >= 2
    finally:
        await cancel_and_join_tasks(tb.tasks)


@pytest.mark.parametrize("case", ["ordinary", "loss", "missing"])
def test_RssiCoreBusyRecovery(case):
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.RssiCoreIntegrationWrapper", parameters=PARAMETERS,
        extra_env=cocotb_filtered_env(PARAMETERS, "lost_busy_release_recovers_full_sender/case=" + case),
    )


@cocotb.test(timeout_time=100, timeout_unit="us")
async def delayed_busy_then_current_clear_resumes_retry(dut):
    tb = TB(dut, null_timeout=PARAMETERS["NULL_TOUT_G"],
            retrans_timeout=PARAMETERS["RETRANS_TOUT_G"], max_retrans=2)
    try:
        await tb.start()
        seq = await tb.connect()
        await send_data(tb, 0xB0511234)
        original = data_frames(tb)[0][2]

        async def status(busy):
            # No ACK progress: both reordered status headers are admissible.
            await tb.send_header(build_ack_header(
                sequence=33, acknowledge=(seq - 1) & 255, busy=busy))

        await status(True)
        for _ in range(8):
            await tb.cycle(24)
            await status(True)
        assert len(data_frames(tb)) == 1
        # A first clear is lost. A later current clear arrives, followed by
        # one old BUSY before the fresh retransmission interval expires.
        await tb.cycle(PERIOD)
        await status(False)
        await tb.cycle(16)
        await status(True)
        for _ in range(4):
            await tb.cycle(24)
            await status(True)
        assert len(data_frames(tb)) == 1
        await status(False)
        clear = tb.tick
        for _ in range(12):
            await tb.cycle(16)
            await status(False)
            if len(data_frames(tb)) > 1:
                break
        else:
            raise AssertionError("Repeated current clear postponed retry")
        frames = data_frames(tb)
        assert len(frames) == 2 and frames[-1][2] == original
        assert frames[-1][0] - clear >= PARAMETERS["RETRANS_TOUT_G"] - 4
        await tb.send_header(build_ack_header(sequence=33, acknowledge=seq))
        for _ in range(8):
            await tb.cycle(24)
            await tb.send_header(build_ack_header(sequence=33, acknowledge=seq))
        assert len(data_frames(tb)) == 2
        assert int(dut.srvConnected_o.value)
    finally:
        await cancel_and_join_tasks(tb.tasks)


def test_RssiCoreBusyRecovery_reordered():
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.RssiCoreIntegrationWrapper", parameters=PARAMETERS,
        extra_env=cocotb_filtered_env(PARAMETERS, "delayed_busy_then_current_clear_resumes_retry"),
    )
