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
# - Purpose: Characterize and bound shared-window retry scheduling while new
#   DATA repeatedly restarts the timer. This does not impose per-entry timers.
# - DUT: Production server core and FIFOs with an independent ACK-only wire
#   peer, reusing the BUSY bench and retry-budget payload helpers.
# - Sweep: Ordinary/wrapping transmit SEQ, with/without partial cumulative ACK
#   before refilling. New DATA arrives just before expiry, then another frame
#   remains queued behind exhausted credit. Unchanged peer ACKs continue.
# - Checks: The oldest retained DATA is retried within a four-credit bound;
#   each retry preserves payload/sidebands, no fifth SEQ appears before credit
#   returns, and queued application DATA proceeds after cumulative retirement.
#   The observed delay can exceed R; eventual bounded progress is the contract.
# - Timing: R=256 clocks, four slots, always-ready transport. A 64-clock local
#   service allowance covers this one-word header/checksum/FIFO path only.
#   No hardware latency or unbounded-stall guarantee is inferred. TB owns all
#   lifetime tasks; peer operations and observations have finite bounds.

import cocotb
import pytest

from tests.common.regression_utils import cancel_and_join_tasks, run_surf_vhdl_test
from tests.protocols.rssi.test_RssiCoreBusy import TB, PARAMETERS
from tests.protocols.rssi.test_RssiCoreRetryBudget import data_frames, refresh, send_data
from tests.protocols.ssi.ssi_test_utils import FlatSsiEndpoint, SsiBeat


RETRY_CLOCKS = PARAMETERS["RETRANS_TOUT_G"]
WINDOW = PARAMETERS["MAX_NUM_OUTS_SEG_G"]
SERVICE = 64


async def keepalive_until(tb, acknowledge, deadline):
    for _ in range(max(0, deadline - tb.tick) // 16 + 2):
        if tb.tick >= deadline:
            break
        await refresh(tb, acknowledge)
        await tb.cycle(min(16, max(0, deadline - tb.tick)))
    assert tb.tick >= deadline


@cocotb.test(timeout_time=100, timeout_unit="us")
@cocotb.parametrize(partial=[False, True])
async def finite_credit_bounds_retries_under_new_data(dut, partial):
    tb = TB(dut)
    try:
        await tb.start()
        first = await tb.connect()
        assert await send_data(tb, 0x5C000000) == first
        oldest = first
        frontier = (first - 1) & 255
        if partial:
            oldest = await send_data(tb, 0x5C000001)
            frontier = first
            await refresh(tb, frontier)
            await tb.cycle(24)
        oldest_frame = next(f for f in data_frames(tb) if f[1].sequence == oldest)
        first_tick = oldest_frame[0]
        originals = {oldest: oldest_frame[2]}
        latest = oldest
        for index in range(WINDOW - 1):
            # Keep this gap below R even after application/header service.
            await keepalive_until(tb, frontier, tb.tick + RETRY_CLOCKS - SERVICE)
            latest = await send_data(tb, 0x5C001000 + index)
            assert latest == (oldest + index + 1) & 255
            originals[latest] = data_frames(tb)[-1][2]
            assert sum(h.sequence == oldest for _, h, _ in data_frames(tb)) == 1

        queued = (latest + 1) & 255
        pending = cocotb.start_soon(tb.send(FlatSsiEndpoint(dut, prefix="srvSApp"),
                                          [SsiBeat(data=0x5C00FFFF, keep=255, sof=1, last=1)]))
        tb.tasks.append(pending)
        deadline = first_tick + WINDOW * (RETRY_CLOCKS + SERVICE)
        for _ in range((deadline - tb.tick) // 16 + 2):
            await refresh(tb, frontier)
            await tb.cycle(16)
            assert not any(h.sequence == queued for _, h, _ in data_frames(tb)), "Spent a fifth credit"
            retries = [f for f in data_frames(tb) if f[1].sequence == oldest]
            if len(retries) > 1:
                break
        else:
            raise AssertionError("Queued application DATA starved the oldest retry")
        assert RETRY_CLOCKS < retries[1][0] - first_tick <= WINDOW * (RETRY_CLOCKS + SERVICE)
        dut._log.info("oldest=%d partial=%s first-retry delay=%d clocks (R=%d)",
                      oldest, partial, retries[1][0] - first_tick, RETRY_CLOCKS)

        # Let this bounded go-back-N batch finish without granting new credit.
        await keepalive_until(tb, frontier, tb.tick + SERVICE * WINDOW)
        for seq, original in originals.items():
            matching = [beats for _, h, beats in data_frames(tb) if h.sequence == seq]
            assert len(matching) >= 2 and all(beats == original for beats in matching)
        assert not any(h.sequence == queued for _, h, _ in data_frames(tb))

        await refresh(tb, latest)
        for _ in range(SERVICE):
            await tb.cycle()
            if any(h.sequence == queued for _, h, _ in data_frames(tb)):
                break
        emitted = [beats for _, h, beats in data_frames(tb) if h.sequence == queued]
        assert len(emitted) == 1 and emitted[0][1:] == [
            SsiBeat(data=0x5C00FFFF, keep=255, sof=0, last=1)]
        await pending
        await refresh(tb, queued)
        await tb.cycle(24)
        assert int(dut.srvConnected_o.value)
    finally:
        await cancel_and_join_tasks(tb.tasks)


@pytest.mark.parametrize("initial", [128, 253], ids=["ordinary", "wrap"])
def test_RssiCoreRetryScheduling(initial):
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.RssiCoreIntegrationWrapper",
        parameters={**PARAMETERS, "SERVER_INIT_SEQ_N_G": initial},
    )
