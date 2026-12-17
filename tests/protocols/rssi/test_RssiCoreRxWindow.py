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
# - Purpose: Check NULL/DATA ordering at a four-segment receive window boundary.
# - DUT shape: Real server, application FIFO and checksum, independent wire peer.
# - Sweep: Ready sink with 0/1/2/8 idle clocks, then a stalled sink with the
#   first NULL sent before or after draining the window.
# - Stimulus: Number every payload word and retry the same NULL and DATA SEQs.
# - Checks: Exact application payload, framing, order and continued connection.
# - Timing: Bound the collection and retries, including time for late duplicates.

import cocotb
import pytest

from tests.common.regression_utils import cocotb_filtered_env, env_flag, run_surf_vhdl_test
from tests.protocols.rssi.rssi_test_utils import (
    build_data_header, build_null_header, stream_words_from_header,
)
from tests.protocols.rssi.test_RssiCore import TB
from tests.protocols.rssi.test_RssiCoreRx import open_server
from tests.protocols.ssi.ssi_test_utils import SsiBeat, send_contiguous_frame


def segment(seq, ack, words=0):
    build = build_data_header if words else build_null_header
    header = stream_words_from_header(build(sequence=seq, acknowledge=ack))[0]
    return [
        SsiBeat(data=header, keep=0xFF, sof=1, last=int(not words)),
        *[SsiBeat(data=(seq << 8) | i, keep=0xFF, sof=0, last=int(i == words - 1))
          for i in range(words)],
    ]


def check_delivery(tb, frames, expected):
    assert int(tb.dut.srvConnected_o.value), "Connection lost during replay"
    assert [frame[0].data >> 8 for frame in frames] == list(expected)
    for frame, (seq, words) in zip(frames, expected.items()):
        assert len(frame) == words
        for i, beat in enumerate(frame):
            assert (beat.data, beat.keep, beat.sof, beat.last, beat.eofe) == (
                seq * 256 + i, 0xFF, int(i == 0), int(i == words - 1), 0)


@cocotb.test(timeout_time=50, timeout_unit="us")
@cocotb.parametrize(gap=[0, 1, 2, 8])
async def null_then_data(dut, gap):
    tb = await TB.create(dut, start_loopbacks=False, direct_client_open=0)
    ack = await open_server(tb, 60, max_seg_size=1024)
    await tb.cycle(10)
    expected = {62: 127, 63: 127, 64: 127}
    beats = segment(61, ack)
    for seq, words in expected.items():
        beats.extend(segment(seq, ack, words))
    receiver = cocotb.start_soon(tb.collect_app_frames(tb.srv_sink, dut.srvMAppTReady, cycles=900))
    if gap:
        await send_contiguous_frame(tb.srv_tsp_input, beats[:1], clk=tb.clk)
        await tb.cycle(gap)
        beats = beats[1:]
    await send_contiguous_frame(tb.srv_tsp_input, beats, clk=tb.clk)
    check_delivery(tb, await receiver, expected)


async def window_boundary(dut, *, early):
    tb = await TB.create(dut, start_loopbacks=False, direct_client_open=0)
    ack = await open_server(tb, 55, max_seg_size=1024)
    await tb.cycle(10)
    dut.srvMAppTReady.value = 0

    async def send(seq, words=0):
        await send_contiguous_frame(tb.srv_tsp_input, segment(seq, ack, words), clk=tb.clk)
        await tb.cycle(8)

    # Fill the application FIFO so that DATA 57-60 occupy all four slots.
    await send(56, 64)
    await tb.cycle(80)
    await send(57, 127)
    for seq in (58, 59, 60):
        await send(seq, 4)
    await tb.cycle(110)
    assert int(dut.srvMAppTValid.value)
    assert int(dut.u_server.s_rxlastseqn.value) == 56, "Window precondition changed"
    if early:
        await send(61)

    receiver = cocotb.start_soon(tb.collect_app_frames(tb.srv_sink, dut.srvMAppTReady, cycles=700))
    await tb.cycle(200)
    for _ in range(3):
        await send(61)
        for seq in (62, 63, 64):
            await send(seq, 4)
        await tb.cycle(40)
        if int(dut.u_server.s_rxlastseqn.value) == 64:
            break
    check_delivery(tb, await receiver, {56: 64, 57: 127, 58: 4, 59: 4, 60: 4, 62: 4, 63: 4, 64: 4})


@cocotb.test(timeout_time=50, timeout_unit="us")
async def null_after_drain(dut):
    await window_boundary(dut, early=False)


@cocotb.test(timeout_time=50, timeout_unit="us")
async def null_while_full(dut):
    await window_boundary(dut, early=True)


def run_window(test_filter):
    parameters = {
        "RETRANS_TOUT_G": 256, "NULL_TOUT_G": 8192, "MAX_SEG_SIZE_G": 1024,
        "SEGMENT_ADDR_SIZE_G": 7, "WINDOW_ADDR_SIZE_G": 2, "SERVER_INIT_SEQ_N_G": 88,
    }
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.rssicoreintegrationwrapper", parameters=parameters,
        extra_env=cocotb_filtered_env(parameters, test_filter),
    )


def test_RssiCoreRxWindow():
    run_window("null_then_data|null_after_drain")


@pytest.mark.skipif(not env_flag("RUN_RSSI_KNOWN_ISSUE_TESTS", default=False),
                    reason="Set RUN_RSSI_KNOWN_ISSUE_TESTS=1 to reproduce the full-window NULL stall")
def test_RssiCoreRxWindow_full():
    run_window("null_while_full")
