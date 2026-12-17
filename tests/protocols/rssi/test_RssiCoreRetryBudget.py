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
# - Purpose: Bound actual retries despite valid ACK keepalives, partial ACK
#   progress and BUSY pauses; let the last legal retry receive a response.
# - DUT: Production server core, monitor, TX/RX, checksum, FIFOs and RAM in
#   RssiCoreIntegrationWrapper. The independent wire peer negotiates limits
#   one and two. The unused RTL client remains closed.
# - Stimulus: Retain one or two DATA segments, send unchanged ACKs every 32
#   clocks, optionally ACK just the first entry or pause with accepted BUSY.
# - Checks: Exact retry payload/framing and counts, checksum via shared TB,
#   retry-exhaustion closure (not silence/ACK error), and success when the final
#   legal retry is acknowledged. Partial progress must not replenish survivors.
# - Timing: R=256 clocks; NULL=8192. Require a response interval after the last
#   retry, allowing 32 clocks for header/checksum/FIFO latency at the wire.
#   This is simulation timing, not a hardware service-bound qualification.
#   The shared TB owns and cancels all lifetime tasks; traffic loops are finite.

import cocotb

from tests.common.regression_utils import cancel_and_join_tasks, run_surf_vhdl_test
from tests.protocols.rssi.rssi_test_utils import build_ack_header
from tests.protocols.rssi.test_RssiCoreBusy import TB, CLIENT_SEQUENCE, PARAMETERS
from tests.protocols.ssi.ssi_test_utils import FlatSsiEndpoint, SsiBeat


RETRY_CLOCKS = PARAMETERS["RETRANS_TOUT_G"]


def data_frames(tb):
    return [(tick, header, beats) for tick, header, beats in tb.wire_history
            if not header.syn and len(beats) > 1]


async def send_data(tb, value):
    await tb.send(FlatSsiEndpoint(tb.dut, prefix="srvSApp"),
                  [SsiBeat(data=value, keep=255, sof=1, last=1)])
    header, beats = await tb.receive()
    assert len(beats) == 2 and beats[1].data == value and not header.syn
    return header.sequence


async def refresh(tb, ack, *, busy=False):
    await tb.send_header(build_ack_header(
        sequence=CLIENT_SEQUENCE + 1, acknowledge=ack, busy=busy))


async def observe(tb, ack, cycles, *, busy=False):
    for _ in range((cycles + 31) // 32):
        await refresh(tb, ack, busy=busy)
        await tb.cycle(32)


def check_frames(tb, originals, expected_counts):
    frames = data_frames(tb)
    for seq, original in originals.items():
        matching = [(tick, beats) for tick, header, beats in frames if header.sequence == seq]
        assert len(matching) == expected_counts[seq], (seq, len(matching), expected_counts)
        assert all(beats == original for _, beats in matching), "Retry changed DATA or SSI fields"
    assert all(header.sequence in originals for _, header, _ in frames)


async def wait_exhaustion(tb, ack):
    tb.require_connected = False
    for _ in range(96):
        if not int(tb.dut.srvConnected_o.value):
            break
        await refresh(tb, ack)
        await tb.cycle(32)
    else:
        raise AssertionError("Unchanged ACKs prevented retry-budget exhaustion")
    status = int(tb.dut.srvStatusReg_o.value)
    assert status & 2, f"Closure lacked retransmission exhaustion: {status:#x}"
    assert not status & (4 | 8 | 16), f"Closure used NULL/ACK/length error: {status:#x}"
    assert tb.tick - data_frames(tb)[-1][0] >= RETRY_CLOCKS - 32, "Last retry got no response interval"


@cocotb.test(timeout_time=100, timeout_unit="us")
@cocotb.parametrize(limit=[1, 2], final_ack=[False, True])
async def unchanged_ack_does_not_replenish_budget(dut, limit, final_ack):
    tb = TB(dut, max_retrans=limit)
    try:
        await tb.start()
        seq = await tb.connect()
        assert await send_data(tb, 0x1234_5678) == seq
        original = data_frames(tb)[0][2]
        for _ in range(64):
            await refresh(tb, (seq - 1) & 255)
            await tb.cycle(32)
            if len(data_frames(tb)) == limit + 1:
                break
        else:
            raise AssertionError("Missing permitted retry")
        assert int(dut.srvConnected_o.value), "Closed on last permitted retry"
        if final_ack:
            await observe(tb, seq, 3 * RETRY_CLOCKS)
            assert int(dut.srvConnected_o.value)
            assert not int(dut.srvStatusReg_o.value) & 2
        else:
            await wait_exhaustion(tb, (seq - 1) & 255)
        check_frames(tb, {seq: original}, {seq: limit + 1})
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=100, timeout_unit="us")
async def partial_ack_keeps_survivor_budget(dut):
    tb = TB(dut, max_retrans=1)
    try:
        await tb.start()
        first = await tb.connect()
        assert await send_data(tb, 0x1111) == first
        second = await send_data(tb, 0x2222)
        originals = {h.sequence: beats for _, h, beats in data_frames(tb)}
        for _ in range(32):
            await refresh(tb, (first - 1) & 255)
            await tb.cycle(32)
            if len(data_frames(tb)) == 4:
                break
        else:
            raise AssertionError("Missing go-back-N retry batch")
        await refresh(tb, first)
        await wait_exhaustion(tb, first)
        check_frames(tb, originals, {first: 2, second: 2})
    finally:
        await cancel_and_join_tasks(tb.tasks)


@cocotb.test(timeout_time=100, timeout_unit="us")
@cocotb.parametrize(limit=[1, 2])
async def busy_pause_preserves_budget(dut, limit):
    tb = TB(dut, max_retrans=limit)
    try:
        await tb.start()
        seq = await tb.connect()
        await send_data(tb, 0xB051)
        original = data_frames(tb)[0][2]
        for _ in range(32):
            await refresh(tb, (seq - 1) & 255)
            await tb.cycle(32)
            if len(data_frames(tb)) == 2:
                break
        else:
            raise AssertionError("Missing first retry")
        await observe(tb, (seq - 1) & 255, 3 * RETRY_CLOCKS, busy=True)
        check_frames(tb, {seq: original}, {seq: 2})
        assert not int(dut.srvStatusReg_o.value) & 2
        release = tb.tick
        await refresh(tb, (seq - 1) & 255)
        await tb.cycle(RETRY_CLOCKS - 32)
        assert int(dut.srvConnected_o.value), "BUSY release did not grant a fresh interval"
        check_frames(tb, {seq: original}, {seq: 2})
        await wait_exhaustion(tb, (seq - 1) & 255)
        check_frames(tb, {seq: original}, {seq: limit + 1})
        if limit == 2:
            assert data_frames(tb)[-1][0] - release >= RETRY_CLOCKS - 32
    finally:
        await cancel_and_join_tasks(tb.tasks)


def test_RssiCoreRetryBudget():
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.RssiCoreIntegrationWrapper",
        parameters=PARAMETERS,
    )
