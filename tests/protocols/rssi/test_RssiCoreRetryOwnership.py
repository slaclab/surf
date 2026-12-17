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
# - Purpose: A retired transmit credit must not free RAM still read by a retry.
# - DUT: Production server core, registered segment RAM, checksum, and real
#   application/transport FIFOs; independent peer and stable-wire checker.
# - Stimulus: Fill four retained DATA slots, block the transport and fill its
#   FIFO with duplicate-NULL replacement ACKs, then hold the first retry header.
#   A cumulative ACK retires all slots while new application DATA awaits reuse.
# - Checks: The stalled wire beat remains stable; the original retry and new
#   DATA have their exact payloads, sequence numbers and SSI sidebands. Header
#   checksums and continuous connection are checked by the shared peer bench.
# - Timing: R=1024 clocks leaves time to fill the FIFO before the first retry;
#   N=8192 avoids unrelated keepalives. All traffic loops are bounded, finite
#   producers are awaited, and lifetime agents are cancelled in cleanup.

import cocotb

from tests.common.regression_utils import cancel_and_join_tasks, run_surf_vhdl_test
from tests.protocols.rssi.rssi_test_utils import build_ack_header, build_null_header
from tests.protocols.rssi.test_RssiCoreAckAccounting import AccountingTB, check_data
from tests.protocols.rssi.test_RssiCoreBusy import CLIENT_SEQUENCE, PARAMETERS
from tests.protocols.rssi.test_RssiCoreRetryBudget import data_frames, send_data
from tests.protocols.ssi.ssi_test_utils import FlatSsiEndpoint, SsiBeat


OWNERSHIP_PARAMETERS = {**PARAMETERS, "SEGMENT_ADDR_SIZE_G": 4, "RETRANS_TOUT_G": 1024}


@cocotb.test(timeout_time=100, timeout_unit="us")
async def retired_retry_keeps_ram_with_real_transport_fifo(dut):
    tb = AccountingTB(dut)
    tb.retrans_timeout = OWNERSHIP_PARAMETERS["RETRANS_TOUT_G"]
    producer = None
    try:
        await tb.start()
        first = await tb.connect()
        for i in range(4):
            assert await send_data(tb, 0xAA000000 + i) == (first + i) & 255
        original = data_frames(tb)[0]
        dut.srvMTspTReady.value = 0
        peer_sequence = CLIENT_SEQUENCE + 1
        for _ in range(24):
            await tb.send_header(build_null_header(
                sequence=peer_sequence, acknowledge=(first - 1) & 255))
            await tb.cycle(40)
            if int(dut.u_server.tspfifoout_inst.fifopfull.value):
                break
        else:
            raise AssertionError("Replacement ACKs did not fill transport FIFO")
        assert len(data_frames(tb)) == 4, "Retry escaped before transport stall"
        held = 0
        for _ in range(1280):
            await tb.cycle()
            held = held + 1 if int(dut.u_server.s_dataheadst.value) else 0
            if held == 16:
                break
        else:
            raise AssertionError("First retry header was not held by real FIFO pause")
        assert int(dut.u_server.s_txseqn.value) == first, "Pressure held a later retry slot"
        await tb.send_header(build_ack_header(
            sequence=peer_sequence + 1, acknowledge=(first + 3) & 255))
        await tb.cycle(24)
        assert int(dut.u_server.s_rxlastackn.value) == (first + 3) & 255, (
            "Retirement ACK was not processed", int(dut.u_server.s_rxlastackn.value),
            int(dut.u_server.s_rxackn.value), int(dut.u_server.s_rxtspstate.value))
        fresh = [SsiBeat(data=0xBEEF1234, keep=255, sof=1, last=1)]
        producer = cocotb.start_soon(tb.send(FlatSsiEndpoint(dut, prefix="srvSApp"), fresh))
        await tb.cycle(64)
        assert int(dut.u_server.s_dataheadst.value), "Retry header escaped the held FIFO"
        dut.srvMTspTReady.value = 1
        await producer
        for _ in range(256):
            await tb.cycle()
            if len(data_frames(tb)) == 6:
                break
        else:
            raise AssertionError("Retry/new DATA failed to finish after FIFO release")
        frames = data_frames(tb)
        assert frames[4][1].sequence == first
        assert frames[4][2][1:] == original[2][1:], "Retired slot overwrote retry payload/SSI fields"
        check_data(frames[5], (first + 4) & 255, fresh)
    finally:
        await cancel_and_join_tasks(tb.tasks + ([] if producer is None else [producer]))


def test_RssiCoreRetryOwnership():
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.RssiCoreIntegrationWrapper",
        parameters=OWNERSHIP_PARAMETERS,
    )
