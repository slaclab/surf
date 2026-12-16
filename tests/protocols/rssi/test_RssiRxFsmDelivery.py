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
# - Purpose: Preserve synchronous-RAM payload integrity while draining queued
#   RSSI DATA with one inter-frame idle clock (three clocks per two-word frame).
# - DUT: RssiRxFsmWrapper with production checksum and synchronous payload RAM;
#   eight physical slots of four words, and negotiated windows of one/two/four.
# - Stimulus: Queue one/two/four-word frames with partial final keep, reuse the
#   receive ring, pause between frames, and time a new slot's publication around
#   the preceding frame's release. Exercise single-slot reuse and close/reopen
#   while advancing directly to the next queued frame.
# - Checks: Exact payload and SOF/EOF/EOFE/keep, no extra delivery, sequence
#   progress, and queued frame cadence. Never substitute a cadence-only check
#   for payload checking; a stale first RAM word must fail the same scenario.
# - Timing: Shared bounded SSI handshakes and post-TPD sampling. Application
#   output uses registered pause, so collect every valid beat rather than
#   qualifying it with the wrapper's current mAxisTReady. Finite tasks awaited.

import cocotb

from tests.common.regression_utils import cocotb_filtered_env, run_surf_vhdl_test, sample_after_tpd
from tests.protocols.rssi.rssi_test_utils import (
    RssiParams, build_data_header, build_syn_header, stream_words_from_header,
)
from tests.protocols.rssi.test_RssiRxFsm import TB, capture_rx_activity
from tests.protocols.ssi.ssi_test_utils import SsiBeat, send_contiguous_frame


APP_FIELDS = ("mAxisTData", "mAxisTKeep", "mAxisSof", "mAxisTLast", "mAxisEofe")


def payload_beats(sequence, words):
    header = stream_words_from_header(build_data_header(sequence=sequence, acknowledge=0))[0]
    return [SsiBeat(data=header, keep=0xFF, sof=1, last=0), *[
        SsiBeat(data=(sequence << 32) | index, keep=0x1F if index == words - 1 else 0xFF,
                sof=0, last=int(index == words - 1)) for index in range(words)]]


def expected_payload(sequence, words):
    return [((sequence << 32) | index, 0x1F if index == words - 1 else 0xFF,
             int(index == 0), int(index == words - 1), 0) for index in range(words)]


@cocotb.test(timeout_time=20, timeout_unit="us")
@cocotb.parametrize(words=[1, 2, 4], window=[2, 4], pause_between=[False, True])
async def queued_payload_cadence_and_pause_test(dut, words, window, pause_between):
    tb = await TB.create(dut)
    dut.rxWindowSize_i.value = window
    sequence = 0
    for _ in range(3):
        expected = []
        for _ in range(window):
            sequence += 1
            await send_contiguous_frame(tb.source, payload_beats(sequence, words), clk=tb.clk)
            await tb.wait_status_pulse("rxValidSeg_o")
            await tb.cycle(3)
            assert int(dut.mAxisTValid.value) == 0
            expected.extend(expected_payload(sequence, words))

        dut.mAxisTReady.value = 1
        received, starts = [], []
        for tick in range(80):
            await sample_after_tpd(tb.clk, propagation_time=2)
            if int(dut.mAxisTValid.value):
                beat = tuple(int(getattr(dut, name).value) for name in APP_FIELDS)
                received.append(beat)
                if beat[2]:
                    starts.append(tick)
                if pause_between and beat[3]:
                    dut.mAxisTReady.value = 0
                    for _ in range(3):
                        await sample_after_tpd(tb.clk, propagation_time=2)
                        assert int(dut.mAxisTValid.value) == 0
                    dut.mAxisTReady.value = 1
        assert received == expected
        assert int(dut.rxLastSeqN_o.value) == sequence
        if not pause_between:
            assert [b - a for a, b in zip(starts, starts[1:])] == [words + 1] * (window - 1)
        dut.mAxisTReady.value = 0


@cocotb.test(timeout_time=20, timeout_unit="us")
@cocotb.parametrize(arrival_delay=list(range(7)), next_words=[1, 2])
async def publication_near_previous_frame_release_test(dut, arrival_delay, next_words):
    tb = await TB.create(dut)
    await send_contiguous_frame(tb.source, payload_beats(1, 2), clk=tb.clk)
    await tb.wait_status_pulse("rxValidSeg_o")
    second = payload_beats(2, next_words)
    await send_contiguous_frame(tb.source, second[:1], clk=tb.clk)
    await tb.cycle(8)

    monitor = cocotb.start_soon(capture_rx_activity(tb, ("mAxisTValid", *APP_FIELDS), cycles=64))
    dut.mAxisTReady.value = 1
    if arrival_delay:
        await tb.cycle(arrival_delay)
    await send_contiguous_frame(tb.source, second[1:], clk=tb.clk)
    samples = await monitor
    received = [tuple(sample[name] for name in APP_FIELDS) for sample in samples if sample["mAxisTValid"]]
    assert received == expected_payload(1, 2) + expected_payload(2, next_words)
    assert int(dut.rxLastSeqN_o.value) == 2


@cocotb.test(timeout_time=20, timeout_unit="us")
async def single_slot_reuse_does_not_repeat_frame_test(dut):
    tb = await TB.create(dut)
    dut.rxWindowSize_i.value = 1
    for sequence, words in enumerate([1, 2, 4] * 3, start=1):
        await send_contiguous_frame(tb.source, payload_beats(sequence, words), clk=tb.clk)
        await tb.wait_status_pulse("rxValidSeg_o")
        dut.mAxisTReady.value = 1
        samples = await capture_rx_activity(tb, ("mAxisTValid", *APP_FIELDS), cycles=32)
        received = [tuple(sample[name] for name in APP_FIELDS) for sample in samples if sample["mAxisTValid"]]
        assert received == expected_payload(sequence, words)
        assert int(dut.rxLastSeqN_o.value) == sequence
        dut.mAxisTReady.value = 0


@cocotb.test(timeout_time=20, timeout_unit="us")
@cocotb.parametrize(close_delay=[0, 1], pause_on_close=[False, True])
async def close_during_queued_frame_handoff_test(dut, close_delay, pause_on_close):
    tb = await TB.create(dut)
    for sequence in (1, 2):
        await send_contiguous_frame(tb.source, payload_beats(sequence, 2), clk=tb.clk)
        await tb.wait_status_pulse("rxValidSeg_o")
        await tb.cycle(3)
    dut.mAxisTReady.value = 1
    received = []
    for _ in range(16):
        await sample_after_tpd(tb.clk, propagation_time=2)
        if int(dut.mAxisTValid.value):
            beat = tuple(int(getattr(dut, name).value) for name in APP_FIELDS)
            received.append(beat)
            if beat[3]:
                break
    assert received == expected_payload(1, 2)
    if close_delay:
        await sample_after_tpd(tb.clk, propagation_time=2)
        assert int(dut.mAxisTValid.value) == 0
    dut.connActive_i.value = 0
    dut.mAxisTReady.value = int(not pause_on_close)
    for _ in range(8):
        await sample_after_tpd(tb.clk, propagation_time=2)
        assert int(dut.mAxisTValid.value) == 0

    dut.mAxisTReady.value = 0
    words = stream_words_from_header(build_syn_header(
        sequence=0x40, acknowledge=0, params=RssiParams()))
    await send_contiguous_frame(tb.source, [
        SsiBeat(data=word, keep=0xFF, sof=int(index == 0), last=int(index == 2))
        for index, word in enumerate(words)], clk=tb.clk)
    await tb.wait_status_pulse("rxValidSeg_o")
    await tb.cycle(4)
    dut.connActive_i.value = 1
    await send_contiguous_frame(tb.source, payload_beats(0x41, 1), clk=tb.clk)
    await tb.wait_status_pulse("rxValidSeg_o")
    dut.mAxisTReady.value = 1
    samples = await capture_rx_activity(tb, ("mAxisTValid", *APP_FIELDS), cycles=32)
    received = [tuple(sample[name] for name in APP_FIELDS) for sample in samples if sample["mAxisTValid"]]
    assert received == expected_payload(0x41, 1)
    assert int(dut.rxLastSeqN_o.value) == 0x41


def test_RssiRxFsmDelivery():
    parameters = {"EXTERNAL_CHKSUM_G": False}
    run_surf_vhdl_test(
        test_file=__file__, toplevel="surf.rssirxfsmwrapper", parameters=parameters,
        extra_env=cocotb_filtered_env(parameters, "_test(?:/.*)?$"),
    )
