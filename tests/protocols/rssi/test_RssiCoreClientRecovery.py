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
# - Purpose: A real RTL client with a full retained window and peer BUSY must
#   emit ACK-only status, recover credit after a lost release, then detect
#   one-way receive silence despite its own NULL/retry/status transmissions.
# - DUT: Production client RssiCore inside the existing integration wrapper.
#   Reuse the wire TB through a mechanical client/server signal-name swap;
#   negotiation and all policy assertions use independently decoded wire data.
# - Stimulus: SYN/SYN+ACK/ACK, four DATA, BUSY with no ACK progress for two
#   receive deadlines, one dropped release, then accepted cumulative release.
# - Checks: Exact DATA and SSI payload, ACK-only next-send SEQ without credit
#   consumption, NULL reuse of the recovered next SEQ, continuous connection
#   under accepted keepalives, and receive-silence rather than retry closure.
# - Timing: R=64, N=384 clocks, periodic status N/3. Shared TB tasks are owned
#   and canceled; every peer operation/observation is bounded.

import cocotb

from tests.common.regression_utils import cancel_and_join_tasks, run_surf_vhdl_test
from tests.protocols.rssi.rssi_test_utils import build_ack_header, build_syn_header
from tests.protocols.rssi.test_RssiCoreBusy import TB
from tests.protocols.rssi.test_RssiCoreBusyRecovery import PARAMETERS, PERIOD
from tests.protocols.ssi.ssi_test_utils import FlatSsiEndpoint, SsiBeat


class ClientSignals:
    """Mechanical port aliases let the shared wire driver observe the client."""
    def __init__(self, dut):
        self.dut = dut

    def __getattr__(self, name):
        if name.startswith("srv"):
            name = "clt" + name[3:]
        elif name.startswith("clt"):
            name = "srv" + name[3:]
        return getattr(self.dut, name)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def client_full_window_status_and_receive_silence(dut):
    view = ClientSignals(dut)
    tb = TB(view, null_timeout=PARAMETERS["NULL_TOUT_G"],
            retrans_timeout=PARAMETERS["RETRANS_TOUT_G"])
    peer_seq = 32
    try:
        await tb.start()
        syn, beats = await tb.receive()
        assert syn.syn and not syn.ack and len(beats) == 3
        await tb.send_header(build_syn_header(
            sequence=peer_seq, acknowledge=syn.sequence, ack=True, params=syn.params))
        ack, beats = await tb.receive()
        assert ack.ack and not ack.syn and ack.acknowledge == peer_seq and len(beats) == 1
        for _ in range(64):
            await tb.cycle()
            if int(view.srvConnected_o.value):
                break
        assert int(view.srvConnected_o.value)
        tb.require_connected = True
        first = (syn.sequence + 1) & 255
        # Commit all four credits before delivering the peer's BUSY update.
        for index in range(4):
            await tb.send(FlatSsiEndpoint(view, prefix="srvSApp"),
                          [SsiBeat(data=0xABCD0000 + index, keep=255, sof=1, last=1)])
            header, beats = await tb.receive()
            assert header.sequence == (first + index) & 255
            assert len(beats) == 2 and beats[1].data == 0xABCD0000 + index
        next_seq = (first + 4) & 255

        async def status(busy, frontier):
            await tb.send_header(build_ack_header(
                sequence=peer_seq + 1, acknowledge=frontier, busy=busy))

        await status(True, syn.sequence)
        await tb.cycle(16)
        tb.frames.clear()
        history = len(tb.wire_history)
        for _ in range(16):
            await status(True, syn.sequence)
            await tb.cycle(48)
        held = tb.wire_history[history:]
        assert len(held) >= 4, "Full client window emitted no ACK-only keepalives"
        for _, header, beats in held:
            assert header.ack and not header.nul and not header.syn and not header.rst
            assert len(beats) == 1 and header.sequence == next_seq
            assert header.acknowledge == peer_seq
        assert sum(len(beats) > 1 and not h.syn for _, h, beats in tb.wire_history) == 4
        # Lose the first clear advertisement: do not inject it at the receiver.
        await tb.cycle(PERIOD)
        assert int(view.srvConnected_o.value)
        tb.frames.clear()
        await status(False, (next_seq - 1) & 255)
        for _ in range(PERIOD + 64):
            await tb.cycle()
            if any(h.nul for h, _ in tb.frames):
                break
        nulls = [(h, b) for h, b in tb.frames if h.nul]
        assert nulls, "Client did not use recovered credit for NULL"
        assert all(h.sequence == next_seq and len(b) == 1 for h, b in nulls)
        await status(False, next_seq)
        await tb.cycle(16)
        # Stop reverse traffic. Locally emitted frames cannot refresh RX life.
        tb.require_connected = False
        start = tb.tick
        history = len(tb.wire_history)
        for _ in range(PARAMETERS["NULL_TOUT_G"] + 64):
            await tb.cycle()
            if not int(view.srvConnected_o.value):
                break
        assert not int(view.srvConnected_o.value), "Client stayed alive on local transmissions"
        assert tb.tick - start >= PARAMETERS["NULL_TOUT_G"] - 32
        flags = int(view.srvStatusReg_o.value)
        assert flags & 4 and not flags & (2 | 8 | 16), flags
        assert any(not h.rst for _, h, _ in tb.wire_history[history:])
    finally:
        await cancel_and_join_tasks(tb.tasks)


def test_RssiCoreClientRecovery():
    run_surf_vhdl_test(test_file=__file__, toplevel="surf.RssiCoreIntegrationWrapper", parameters=PARAMETERS)
