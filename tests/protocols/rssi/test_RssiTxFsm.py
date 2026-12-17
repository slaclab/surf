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
# - Purpose: Verify transmit-side RSSI segment generation, sequence
#   consumption, ACK processing, window release, retransmission, and checksum
#   insertion at the `RssiTxFsm` boundary.  This file proves the TX leaf logic
#   before it is paired with the RX FSM and monitor in `RssiCore`.
# - DUT shape: Run `RssiTxFsm` through a thin wrapper with a small transmit
#   window, deterministic checksum provider, a real `RssiHeaderReg`, and a
#   behavioral segment RAM whose read timing matches the registered RAM path
#   used by `RssiCore`.  The wrapper exposes flattened SSI application and
#   transport streams plus control/status signals for directed checks.
# - Stimulus: Start from an active connection, issue ACK, DATA, NULL, RST, SYN,
#   resend, and close requests, drive application payload beats, and return
#   checksum-valid strobes only after the DUT asks for a header checksum.
#   Separate cases drive peer ACK numbers to release one or multiple
#   outstanding segments, change `ackN_i` mid-walk, repeat stale or
#   duplicate ACKs, extend a walk with a newer ACK, and acknowledge a
#   segment that was never sent. Invalid ACK timing covers every cycle of a
#   three-entry walk and the following idle cycle, including sequence rollover.
# - Checks: Standalone ACK emits exactly one RSSI ACK segment, preserves the
#   current TX sequence, and carries the expected checksum.  DATA, NULL, RST,
#   and SYN emit the expected headers and consume sequence numbers where the
#   RSSI profile requires it.  Multi-word DATA preserves payload/TKEEP/TLAST
#   across the segment RAM and resend path.  Cumulative ACK frees multiple
#   buffered segments.  A walk finishes on the ACK number that started it,
#   stale or duplicate ACKs neither raise `ackErr` nor move `lastAckN_o`
#   backwards (slaclab/surf#1542), and an ACK of an unsent segment still
#   raises `ackErr`, including on the walk's final cycle. Stale/duplicate ACKs
#   during a walk must still drain the valid target without an error.
#   Checksum injection corrupts ACK, NULL, and DATA header
#   checksums without corrupting payload. Retry budgets count emitted retries
#   per retained DATA/NULL entry, survive partial ACKs and BUSY, and reset on
#   disconnect or slot reuse. Limits one and two include the final legal retry.
#   A header already committed before BUSY/ACK still carries its piggyback ACK.
#   ACK retirement cannot release RAM/metadata still owned by a stalled retry:
#   cover header/payload stalls, sequence wrap, final keep, and reset/disconnect.
# - Timing: Output checks start with `TREADY` asserted, then present checksum
#   valid after the DUT's checksum request so the header RAM path is sampled
#   after its registered update.  Tests observe complete accepted transport
#   frames rather than peeking at internal state-machine cycles.

import cocotb
import pytest
from cocotb.triggers import FallingEdge, Timer

from tests.common.regression_utils import sample_after_tpd

from tests.common.regression_utils import cancel_and_join_tasks, run_surf_vhdl_test
from tests.protocols.rssi.rssi_test_utils import (
    RssiParams,
    build_ack_header,
    build_data_header,
    build_null_header,
    build_rst_header,
    build_syn_header,
    checksum_is_valid,
    parse_header,
    protocol_bytes_from_stream_word,
    stream_word_from_protocol_bytes,
    stream_words_from_header,
)
from tests.protocols.ssi.ssi_test_utils import (
    SsiBeat,
    cycle as ssi_cycle,
    expect_no_output,
    recv_frame_and_check,
    send_contiguous_frame,
    setup_flat_ssi_testbench,
    wait_signal_pulse,
)


def _header_with_test_checksum(header: bytes) -> bytes:
    return header[:-2] + bytes.fromhex("beef")


def _header_with_corrupted_test_checksum(header: bytes) -> bytes:
    checksum = int.from_bytes(header[-2:], "big") ^ 0xFFFF
    return header[:-2] + checksum.to_bytes(2, "big")


async def _send_contiguous_frame_after_tpd(endpoint, beats: list[SsiBeat], *, clk) -> None:
    # `RssiTxFsm` drives its application buffer controls with the default
    # 1 ns `TPD_G`.  Hold each accepted beat beyond that delay before advancing
    # to the next beat so the wrapper RAM samples the same stable value a real
    # registered SSI source would present after the clock edge.
    for beat in beats:
        endpoint.drive(beat)
        for _ in range(1024):
            await sample_after_tpd(clk, propagation_time=2)
            if int(endpoint._sig("TReady").value) == 1:
                break
        else:
            raise AssertionError(f"Timed out waiting for sampled handshake on {endpoint.prefix}TReady")
    endpoint.set_idle()


class TB:
    def __init__(self, dut, bench):
        self.dut = dut
        self.clk = bench.clk
        self.source = bench.source
        self.sink = bench.sink
        assert self.source is not None
        assert self.sink is not None

    @classmethod
    async def create(
        cls,
        dut,
        *,
        connected: bool = True,
        tx_ack_flag: int = 1,
        buffer_size: int = 4,
        init_sequence: int = 0x12,
    ):
        bench = await setup_flat_ssi_testbench(
            dut,
            source_prefix="sAxis",
            sink_prefix="mAxis",
            initial_values={
                "connActive_i": int(connected),
                "closed_i": 0,
                "injectFault_i": 0,
                "sndSyn_i": 0,
                "sndAck_i": 0,
                "sndRst_i": 0,
                "sndResend_i": 0,
                "maxRetrans_i": 16,
                "remoteBusy_i": 0,
                "sndNull_i": 0,
                "windowSize_i": 4,
                "bufferSize_i": buffer_size,
                "initSeqN_i": init_sequence,
                "txAckFlag_i": tx_ack_flag,
                "rxAckN_i": 0x34,
                "localBusy_i": 0,
                "ack_i": 0,
                "ackN_i": 0,
                "mAxisTReady": 0,
                "chksumValid_i": 0,
                "chksum_i": 0xBEEF,
            },
        )
        tb = cls(dut, bench)
        # Let INIT -> DISS_CONN -> CONN settle after reset so the first request
        # is accepted from the connected-state request decoder.
        await tb.cycle(4)
        return tb

    async def cycle(self, count: int = 1) -> None:
        await ssi_cycle(self.clk, count=count)

    async def pulse(self, signal_name: str) -> None:
        signal = getattr(self.dut, signal_name)
        signal.value = 1
        await self.cycle()
        signal.value = 0

    async def provide_checksum_after_strobe(self) -> None:
        await wait_signal_pulse(self.dut.chksumStrobe_o, clk=self.clk)
        self.dut.chksumValid_i.value = 1

    async def finish_checksum(self) -> None:
        self.dut.chksumValid_i.value = 0
        await self.cycle()

    async def recv_frame_selected_fields(
        self,
        *,
        fields: tuple[str, ...],
        timeout_cycles: int = 128,
    ) -> list[dict[str, int]]:
        self.dut.mAxisTReady.value = 1
        beats = []
        try:
            for _ in range(timeout_cycles):
                await FallingEdge(self.clk)
                await Timer(1, unit="ns")
                if int(self.dut.mAxisTValid.value) == 1:
                    beat = {}
                    for field in fields:
                        beat[field] = int(getattr(self.dut, field).value)
                    beats.append(beat)
                    await sample_after_tpd(self.clk)
                    if beat.get("mAxisTLast", 0) == 1:
                        return beats
                else:
                    await sample_after_tpd(self.clk)
        finally:
            self.dut.mAxisTReady.value = 0
        raise AssertionError("Timed out waiting for selected mAxis frame fields")


def _assert_non_syn_header(
    beat,
    *,
    sequence: int,
    acknowledge: int,
    ack: bool,
    rst: bool = False,
    nul: bool = False,
) -> None:
    parsed = parse_header(protocol_bytes_from_stream_word(beat.data))
    assert parsed.ack is ack
    assert not parsed.syn
    assert parsed.rst is rst
    assert parsed.nul is nul
    assert parsed.sequence == sequence
    assert parsed.acknowledge == acknowledge
    assert parsed.checksum == 0xBEEF


@cocotb.test()
async def standalone_ack_emits_one_header_without_sequence_consumption_test(dut):
    tb = await TB.create(dut)

    initial_seq = int(dut.txSeqN_o.value)
    expected_header = _header_with_test_checksum(
        build_ack_header(
            sequence=initial_seq,
            acknowledge=0x34,
            enable_checksum=False,
        )
    )
    expected_stream_word = stream_word_from_protocol_bytes(expected_header)

    recv_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[
                (expected_stream_word, 0xFF, 1, 1, 0),
            ],
        )
    )

    await tb.pulse("sndAck_i")
    await tb.provide_checksum_after_strobe()

    [beat] = await recv_task
    assert beat.data == expected_stream_word
    await tb.finish_checksum()

    _assert_non_syn_header(beat, sequence=initial_seq, acknowledge=0x34, ack=True)

    # ACK-only segments acknowledge peer traffic but do not allocate a local
    # sequence number in the RSSI profile.
    await tb.cycle(2)
    assert int(dut.txSeqN_o.value) == initial_seq


@cocotb.test()
async def syn_emits_three_word_header_and_consumes_sequence_test(dut):
    tb = await TB.create(dut, connected=False, tx_ack_flag=0)

    initial_seq = int(dut.txSeqN_o.value)
    expected_header = _header_with_test_checksum(
        build_syn_header(
            sequence=initial_seq,
            acknowledge=0x34,
            ack=False,
            params=RssiParams(
                version=0,
                chksum_en=0,
                max_outs_seg=0,
                max_seg_size=0,
                retrans_tout=0,
                cumul_ack_tout=0,
                null_seg_tout=0,
                max_retrans=0,
                max_cum_ack=0,
                max_outofseq=0,
                timeout_unit=0,
                connection_id=0,
            ),
            enable_checksum=False,
        )
    )
    expected_words = stream_words_from_header(expected_header)

    recv_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[
                (expected_words[0], 0xFF, 0, 1, 0),
                (expected_words[1], 0xFF, 0, 0, 0),
                (expected_words[2], 0xFF, 1, 0, 0),
            ],
        )
    )

    await tb.pulse("sndSyn_i")
    await tb.provide_checksum_after_strobe()

    beats = await recv_task
    await tb.finish_checksum()

    parsed = parse_header(b"".join(protocol_bytes_from_stream_word(beat.data) for beat in beats))
    assert parsed.syn
    assert not parsed.ack
    assert parsed.sequence == initial_seq
    assert parsed.acknowledge == 0x34
    assert parsed.checksum == 0xBEEF
    assert parsed.params == RssiParams(
        version=0,
        chksum_en=0,
        max_outs_seg=0,
        max_seg_size=0,
        retrans_tout=0,
        cumul_ack_tout=0,
        null_seg_tout=0,
        max_retrans=0,
        max_cum_ack=0,
        max_outofseq=0,
        timeout_unit=0,
        connection_id=0,
    )

    await tb.cycle(2)
    assert int(dut.txSeqN_o.value) == (initial_seq + 1) & 0xFF


@cocotb.test()
async def one_word_data_ack_and_resend_sequence_test(dut):
    tb = await TB.create(dut)

    initial_seq = int(dut.txSeqN_o.value)
    expected_header = _header_with_test_checksum(
        build_data_header(
            sequence=initial_seq,
            acknowledge=0x34,
            enable_checksum=False,
        )
    )
    expected_stream_word = stream_word_from_protocol_bytes(expected_header)
    payload_word = 0x1122_3344_5566_7788

    recv_task = cocotb.start_soon(
        tb.recv_frame_selected_fields(
            fields=("mAxisTData", "mAxisTLast", "mAxisSof", "mAxisEofe"),
        )
    )

    await send_contiguous_frame(
        tb.source,
        [SsiBeat(data=payload_word, keep=0xFF, last=1, sof=1, eofe=0)],
        clk=tb.clk,
    )
    await tb.provide_checksum_after_strobe()

    header_beat, payload_beat = await recv_task
    await tb.finish_checksum()

    assert header_beat == {
        "mAxisTData": expected_stream_word,
        "mAxisTLast": 0,
        "mAxisSof": 1,
        "mAxisEofe": 0,
    }
    assert payload_beat == {
        "mAxisTData": payload_word,
        "mAxisTLast": 1,
        "mAxisSof": 0,
        "mAxisEofe": 0,
    }

    parsed = parse_header(protocol_bytes_from_stream_word(header_beat["mAxisTData"]))
    assert parsed.ack
    assert not parsed.syn
    assert not parsed.rst
    assert not parsed.nul
    assert parsed.sequence == initial_seq
    assert parsed.acknowledge == 0x34
    assert parsed.checksum == 0xBEEF

    await tb.cycle(2)
    assert int(dut.txSeqN_o.value) == (initial_seq + 1) & 0xFF
    assert int(dut.bufferEmpty_o.value) == 0

    resend_task = cocotb.start_soon(
        tb.recv_frame_selected_fields(
            fields=("mAxisTData", "mAxisTLast", "mAxisSof", "mAxisEofe"),
        )
    )

    await tb.pulse("sndResend_i")
    await tb.provide_checksum_after_strobe()

    resend_header_beat, resend_payload_beat = await resend_task
    await tb.finish_checksum()

    assert resend_header_beat == {
        "mAxisTData": expected_stream_word,
        "mAxisTLast": 0,
        "mAxisSof": 1,
        "mAxisEofe": 0,
    }
    assert resend_payload_beat == {
        "mAxisTData": payload_word,
        "mAxisTLast": 1,
        "mAxisSof": 0,
        "mAxisEofe": 0,
    }

    await tb.cycle(2)
    assert int(dut.txSeqN_o.value) == (initial_seq + 1) & 0xFF
    assert int(dut.bufferEmpty_o.value) == 0

    dut.ackN_i.value = initial_seq
    await tb.pulse("ack_i")
    await tb.cycle(4)
    assert int(dut.lastAckN_o.value) == initial_seq
    assert int(dut.bufferEmpty_o.value) == 1


@cocotb.test()
async def null_request_is_ignored_while_data_is_unacknowledged_test(dut):
    tb = await TB.create(dut)

    payload_word = 0x1122_3344_5566_7788
    data_task = cocotb.start_soon(
        tb.recv_frame_selected_fields(
            fields=("mAxisTData", "mAxisTLast", "mAxisSof", "mAxisEofe"),
        )
    )

    await send_contiguous_frame(
        tb.source,
        [SsiBeat(data=payload_word, keep=0xFF, last=1, sof=1, eofe=0)],
        clk=tb.clk,
    )
    await tb.provide_checksum_after_strobe()
    await data_task
    await tb.finish_checksum()

    await tb.cycle(2)
    assert int(dut.bufferEmpty_o.value) == 0

    await tb.pulse("sndNull_i")
    dut.mAxisTReady.value = 1
    for _ in range(16):
        await Timer(1, unit="ns")
        assert int(dut.chksumStrobe_o.value) == 0
        assert int(dut.mAxisTValid.value) == 0
        await tb.cycle()
    dut.mAxisTReady.value = 0


@cocotb.test()
async def cumulative_ack_releases_multiple_outstanding_segments_test(dut):
    tb = await TB.create(dut)

    initial_seq = int(dut.txSeqN_o.value)
    payloads = [
        0x0101_0101_0101_0101,
        0x0202_0202_0202_0202,
        0x0303_0303_0303_0303,
    ]

    for index, payload_word in enumerate(payloads):
        seq = (initial_seq + index) & 0xFF
        expected_header = _header_with_test_checksum(
            build_data_header(
                sequence=seq,
                acknowledge=0x34,
                enable_checksum=False,
            )
        )
        recv_task = cocotb.start_soon(
            recv_frame_and_check(
                tb.sink,
                clk=tb.clk,
                ready_signal=dut.mAxisTReady,
                fields=("data", "keep", "last", "sof", "eofe"),
                expected=[
                    (stream_word_from_protocol_bytes(expected_header), 0xFF, 0, 1, 0),
                    (payload_word, 0xFF, 1, 0, 0),
                ],
            )
        )
        await send_contiguous_frame(
            tb.source,
            [SsiBeat(data=payload_word, keep=0xFF, last=1, sof=1, eofe=0)],
            clk=tb.clk,
        )
        await tb.provide_checksum_after_strobe()
        await recv_task
        await tb.finish_checksum()
        await tb.cycle(2)
        assert int(dut.bufferEmpty_o.value) == 0

    assert int(dut.txSeqN_o.value) == (initial_seq + len(payloads)) & 0xFF

    dut.ackN_i.value = (initial_seq + len(payloads) - 1) & 0xFF
    await tb.pulse("ack_i")
    await tb.cycle(8)
    assert int(dut.lastAckN_o.value) == (initial_seq + len(payloads) - 1) & 0xFF
    assert int(dut.bufferEmpty_o.value) == 1


@cocotb.test()
async def one_word_data_tkeep_test(dut):
    tb = await TB.create(dut)

    initial_seq = int(dut.txSeqN_o.value)
    expected_header = _header_with_test_checksum(
        build_data_header(
            sequence=initial_seq,
            acknowledge=0x34,
            enable_checksum=False,
        )
    )
    expected_stream_word = stream_word_from_protocol_bytes(expected_header)
    payload_word = 0x1122_3344_5566_7788

    recv_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[
                (expected_stream_word, 0xFF, 0, 1, 0),
                (payload_word, 0xFF, 1, 0, 0),
            ],
        )
    )

    await send_contiguous_frame(
        tb.source,
        [SsiBeat(data=payload_word, keep=0xFF, last=1, sof=1, eofe=0)],
        clk=tb.clk,
    )
    await tb.provide_checksum_after_strobe()

    await recv_task


@cocotb.test()
async def multi_word_data_preserves_payload_keep_and_resend_test(dut):
    tb = await TB.create(dut)

    initial_seq = int(dut.txSeqN_o.value)
    expected_header = _header_with_test_checksum(
        build_data_header(
            sequence=initial_seq,
            acknowledge=0x34,
            enable_checksum=False,
        )
    )
    expected_stream_word = stream_word_from_protocol_bytes(expected_header)
    payload = [
        SsiBeat(data=0x0102_0304_0506_0708, keep=0xFF, last=0, sof=1, eofe=0),
        SsiBeat(data=0x1112_1314_1516_1718, keep=0xFF, last=0, sof=0, eofe=0),
        SsiBeat(data=0x2122_2324_0000_0000, keep=0x0F, last=1, sof=0, eofe=0),
    ]
    expected = [
        (expected_stream_word, 0xFF, 0, 1, 0),
        (payload[0].data, 0xFF, 0, 0, 0),
        (payload[1].data, 0xFF, 0, 0, 0),
        (payload[2].data, 0x0F, 1, 0, 0),
    ]

    recv_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=expected,
        )
    )

    await _send_contiguous_frame_after_tpd(tb.source, payload, clk=tb.clk)
    await tb.provide_checksum_after_strobe()
    await recv_task
    await tb.finish_checksum()

    await tb.cycle(2)
    assert int(dut.txSeqN_o.value) == (initial_seq + 1) & 0xFF
    assert int(dut.bufferEmpty_o.value) == 0

    resend_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=expected,
        )
    )

    await tb.pulse("sndResend_i")
    await tb.provide_checksum_after_strobe()
    await resend_task
    await tb.finish_checksum()

    await tb.cycle(2)
    assert int(dut.txSeqN_o.value) == (initial_seq + 1) & 0xFF


@cocotb.test()
async def oversized_application_frame_reports_len_error_without_transport_output_test(dut):
    tb = await TB.create(dut, buffer_size=1)

    await send_contiguous_frame(
        tb.source,
        [
            SsiBeat(data=0x0000_0000_0000_0001, keep=0xFF, last=0, sof=1, eofe=0),
            SsiBeat(data=0x0000_0000_0000_0002, keep=0xFF, last=0, sof=0, eofe=0),
            SsiBeat(data=0x0000_0000_0000_0003, keep=0xFF, last=0, sof=0, eofe=0),
            SsiBeat(data=0x0000_0000_0000_0004, keep=0xFF, last=0, sof=0, eofe=0),
        ],
        clk=tb.clk,
    )

    await wait_signal_pulse(dut.lenErr_o, clk=tb.clk)
    await expect_no_output(tb.sink, clk=tb.clk, cycles=16)
    assert int(dut.bufferEmpty_o.value) == 1


@cocotb.test()
async def checksum_fault_injection_corrupts_ack_null_and_data_headers_test(dut):
    tb = await TB.create(dut)

    initial_seq = int(dut.txSeqN_o.value)

    ack_header = _header_with_corrupted_test_checksum(
        _header_with_test_checksum(
            build_ack_header(
                sequence=initial_seq,
                acknowledge=0x34,
                enable_checksum=False,
            )
        )
    )
    ack_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[(stream_word_from_protocol_bytes(ack_header), 0xFF, 1, 1, 0)],
        )
    )

    await tb.pulse("injectFault_i")
    await tb.pulse("sndAck_i")
    await tb.provide_checksum_after_strobe()
    [ack_beat] = await ack_task
    await tb.finish_checksum()

    parsed_ack = parse_header(protocol_bytes_from_stream_word(ack_beat.data))
    assert parsed_ack.ack
    assert parsed_ack.sequence == initial_seq
    assert parsed_ack.acknowledge == 0x34
    assert parsed_ack.checksum == 0x4110
    assert not checksum_is_valid(protocol_bytes_from_stream_word(ack_beat.data))

    await tb.cycle(2)
    null_seq = int(dut.txSeqN_o.value)
    null_header = _header_with_corrupted_test_checksum(
        _header_with_test_checksum(
            build_null_header(
                sequence=null_seq,
                acknowledge=0x34,
                enable_checksum=False,
            )
        )
    )
    null_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[(stream_word_from_protocol_bytes(null_header), 0xFF, 1, 1, 0)],
        )
    )

    await tb.pulse("injectFault_i")
    await tb.pulse("sndNull_i")
    await tb.provide_checksum_after_strobe()
    [null_beat] = await null_task
    await tb.finish_checksum()

    parsed_null = parse_header(protocol_bytes_from_stream_word(null_beat.data))
    assert parsed_null.ack
    assert parsed_null.nul
    assert parsed_null.sequence == null_seq
    assert parsed_null.acknowledge == 0x34
    assert parsed_null.checksum == 0x4110
    assert not checksum_is_valid(protocol_bytes_from_stream_word(null_beat.data))

    await tb.cycle(2)
    data_seq = int(dut.txSeqN_o.value)
    data_header = _header_with_corrupted_test_checksum(
        _header_with_test_checksum(
            build_data_header(
                sequence=data_seq,
                acknowledge=0x34,
                enable_checksum=False,
            )
        )
    )
    payload_word = 0xA1A2_A3A4_A5A6_A7A8
    data_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[
                (stream_word_from_protocol_bytes(data_header), 0xFF, 0, 1, 0),
                (payload_word, 0xFF, 1, 0, 0),
            ],
        )
    )

    await tb.pulse("injectFault_i")
    await send_contiguous_frame(
        tb.source,
        [SsiBeat(data=payload_word, keep=0xFF, last=1, sof=1, eofe=0)],
        clk=tb.clk,
    )
    await tb.provide_checksum_after_strobe()
    beats = await data_task
    await tb.finish_checksum()

    parsed_data = parse_header(protocol_bytes_from_stream_word(beats[0].data))
    assert parsed_data.ack
    assert parsed_data.sequence == data_seq
    assert parsed_data.acknowledge == 0x34
    assert parsed_data.checksum == 0x4110
    assert not checksum_is_valid(protocol_bytes_from_stream_word(beats[0].data))


@cocotb.test()
async def null_segment_emits_ack_header_and_consumes_sequence_test(dut):
    tb = await TB.create(dut)

    initial_seq = int(dut.txSeqN_o.value)
    expected_header = _header_with_test_checksum(
        build_null_header(
            sequence=initial_seq,
            acknowledge=0x34,
            enable_checksum=False,
        )
    )
    expected_stream_word = stream_word_from_protocol_bytes(expected_header)

    recv_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[
                (expected_stream_word, 0xFF, 1, 1, 0),
            ],
        )
    )

    await tb.pulse("sndNull_i")
    await tb.provide_checksum_after_strobe()

    [beat] = await recv_task
    await tb.finish_checksum()

    _assert_non_syn_header(beat, sequence=initial_seq, acknowledge=0x34, ack=True, nul=True)

    await tb.cycle(2)
    assert int(dut.txSeqN_o.value) == (initial_seq + 1) & 0xFF
    assert int(dut.bufferEmpty_o.value) == 0


@cocotb.test()
async def rst_segment_emits_header_and_consumes_sequence_without_buffering_test(dut):
    tb = await TB.create(dut)

    initial_seq = int(dut.txSeqN_o.value)
    expected_header = _header_with_test_checksum(
        build_rst_header(
            sequence=initial_seq,
            acknowledge=0x34,
            enable_checksum=False,
        )
    )
    expected_stream_word = stream_word_from_protocol_bytes(expected_header)

    recv_task = cocotb.start_soon(
        recv_frame_and_check(
            tb.sink,
            clk=tb.clk,
            ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[
                (expected_stream_word, 0xFF, 1, 1, 0),
            ],
        )
    )

    await tb.pulse("sndRst_i")
    await tb.provide_checksum_after_strobe()

    [beat] = await recv_task
    await tb.finish_checksum()

    _assert_non_syn_header(beat, sequence=initial_seq, acknowledge=0x34, ack=False, rst=True)

    await tb.cycle(2)
    assert int(dut.txSeqN_o.value) == (initial_seq + 1) & 0xFF
    assert int(dut.bufferEmpty_o.value) == 1


async def _send_one_word_segments(tb, count: int) -> list[int]:
    # Buffer `count` one-word DATA segments and return their sequence numbers.
    sequences = []
    for index in range(count):
        seq = int(tb.dut.txSeqN_o.value)
        payload_word = 0x0101_0101_0101_0101 * (index + 1)
        expected_header = _header_with_test_checksum(
            build_data_header(sequence=seq, acknowledge=0x34, enable_checksum=False)
        )
        recv_task = cocotb.start_soon(
            recv_frame_and_check(
                tb.sink,
                clk=tb.clk,
                ready_signal=tb.dut.mAxisTReady,
                fields=("data", "keep", "last", "sof", "eofe"),
                expected=[
                    (stream_word_from_protocol_bytes(expected_header), 0xFF, 0, 1, 0),
                    (payload_word, 0xFF, 1, 0, 0),
                ],
            )
        )
        await send_contiguous_frame(
            tb.source,
            [SsiBeat(data=payload_word, keep=0xFF, last=1, sof=1, eofe=0)],
            clk=tb.clk,
        )
        await tb.provide_checksum_after_strobe()
        await recv_task
        await tb.finish_checksum()
        await tb.cycle(2)
        sequences.append(seq)
    return sequences


async def _pulse_ack(tb, ack_number: int, *, then_ack_number: int | None = None) -> None:
    # `ackN_i` follows the RX FSM's most recently parsed header, so it may
    # change on the cycle after the ACK strobe while the window walk runs.
    tb.dut.ackN_i.value = ack_number & 0xFF
    await tb.pulse("ack_i")
    if then_ack_number is not None:
        tb.dut.ackN_i.value = then_ack_number & 0xFF


async def _ack_err_seen(tb, cycles: int) -> bool:
    seen = False
    for _ in range(cycles):
        await tb.cycle()
        seen |= int(tb.dut.ackErr_o.value) == 1
    return seen


@cocotb.test()
async def ack_number_change_during_window_walk_does_not_raise_ack_error_test(dut):
    # slaclab/surf#1542: a header parsed during the walk changes ackN_i to a
    # stale value. The walk must finish on the ACK number that started it.
    tb = await TB.create(dut)
    seq = await _send_one_word_segments(tb, 4)
    await _pulse_ack(tb, seq[0])
    assert not await _ack_err_seen(tb, 4)
    assert int(dut.lastAckN_o.value) == seq[0]

    await _pulse_ack(tb, seq[3], then_ack_number=seq[0] - 1)
    assert not await _ack_err_seen(tb, 16), "Stale ackN_i during the walk raised ackErr"
    assert int(dut.lastAckN_o.value) == seq[3]
    assert int(dut.bufferEmpty_o.value) == 1


@cocotb.test()
async def stale_ack_after_window_walk_is_ignored_test(dut):
    # slaclab/surf#1542: the RX FSM range-checks a header against lastAckN
    # while a walk is still running, then strobes it after the walk ends.
    tb = await TB.create(dut)
    seq = await _send_one_word_segments(tb, 4)
    await _pulse_ack(tb, seq[2])
    assert not await _ack_err_seen(tb, 8)
    assert int(dut.lastAckN_o.value) == seq[2]
    assert int(dut.bufferEmpty_o.value) == 0

    await _pulse_ack(tb, seq[1])
    assert not await _ack_err_seen(tb, 8), "Stale ACK raised ackErr"
    assert int(dut.lastAckN_o.value) == seq[2], "Stale ACK moved lastAckN backwards"
    assert int(dut.bufferEmpty_o.value) == 0

    # Duplicate of the current ACK is also ignored.
    await _pulse_ack(tb, seq[2])
    assert not await _ack_err_seen(tb, 8), "Duplicate ACK raised ackErr"
    assert int(dut.lastAckN_o.value) == seq[2]

    await _pulse_ack(tb, seq[3])
    assert not await _ack_err_seen(tb, 8)
    assert int(dut.lastAckN_o.value) == seq[3]
    assert int(dut.bufferEmpty_o.value) == 1


@cocotb.test()
async def newer_ack_during_window_walk_extends_release_test(dut):
    tb = await TB.create(dut)
    seq = await _send_one_word_segments(tb, 4)
    await _pulse_ack(tb, seq[1])
    await _pulse_ack(tb, seq[3])
    assert not await _ack_err_seen(tb, 16)
    assert int(dut.lastAckN_o.value) == seq[3]
    assert int(dut.bufferEmpty_o.value) == 1


@cocotb.test()
async def ack_for_unsent_segment_raises_ack_error_test(dut):
    # Ignoring stale ACKs must not hide a peer that acknowledges data the
    # transmitter never sent.
    tb = await TB.create(dut)
    seq = await _send_one_word_segments(tb, 2)
    await _pulse_ack(tb, seq[0])
    assert not await _ack_err_seen(tb, 4)

    await _pulse_ack(tb, seq[1] + 1)
    assert await _ack_err_seen(tb, 16), "ACK of an unsent segment did not raise ackErr"


@cocotb.test()
@cocotb.parametrize(ack_delay=[0, 1, 2, 3], init_sequence=[0x12, 0xFE])
async def unsent_ack_during_window_walk_raises_ack_error_test(dut, ack_delay, init_sequence):
    tb = await TB.create(dut, init_sequence=init_sequence)
    seq = await _send_one_word_segments(tb, 1)
    # Establish the ACK base before sending across sequence rollover.
    await _pulse_ack(tb, seq[0])
    assert not await _ack_err_seen(tb, 4)
    assert int(dut.lastAckN_o.value) == seq[0]
    seq.extend(await _send_one_word_segments(tb, 3))

    await _pulse_ack(tb, seq[3])
    # Delays 0/1/2 hit the first/middle/final release; 3 reaches idle.
    await tb.cycle(ack_delay)
    unsent = (seq[3] + 1) & 0xFF
    await _pulse_ack(tb, unsent)
    assert await _ack_err_seen(tb, 8), "Unsent ACK was ignored during/after the walk"
    assert int(dut.lastAckN_o.value) != unsent, "Unsent ACK advanced the ACK base"


@cocotb.test()
@cocotb.parametrize(ack_delay=[0, 2], stale_offset=[0, 1])
async def stale_ack_during_window_walk_is_ignored_test(dut, ack_delay, stale_offset):
    tb = await TB.create(dut)
    seq = await _send_one_word_segments(tb, 4)
    await _pulse_ack(tb, seq[0])
    assert not await _ack_err_seen(tb, 4)

    await _pulse_ack(tb, seq[3])
    await tb.cycle(ack_delay)
    # A duplicate of the completed ACK base, or an older recent ACK, must
    # not abort the valid walk even when it coincides with completion.
    await _pulse_ack(tb, seq[0] - stale_offset)
    assert not await _ack_err_seen(tb, 8), "Stale/duplicate ACK aborted the walk"
    assert int(dut.lastAckN_o.value) == seq[3]
    assert int(dut.bufferEmpty_o.value) == 1


PARAMETER_SWEEP = [pytest.param({}, id="small_window")]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_RssiTxFsm(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.rssitxfsmwrapper",
        parameters=parameters,
        extra_env=parameters,
    )


async def budget_frame(tb, *, payload=None, retry=False):
    task = cocotb.start_soon(tb.recv_frame_selected_fields(
        fields=("mAxisTData", "mAxisTLast", "mAxisSof", "mAxisEofe")))
    if retry:
        await tb.pulse("sndResend_i")
    elif payload is not None:
        await send_contiguous_frame(tb.source, [SsiBeat(data=payload, keep=255, sof=1, last=1)], clk=tb.clk)
    else:
        await tb.pulse("sndNull_i")
    await tb.provide_checksum_after_strobe()
    frame = await task
    await tb.finish_checksum()
    await tb.cycle(3)
    return frame


async def budget_exhaust(tb):
    await tb.pulse("sndResend_i")
    tb.dut.mAxisTReady.value = 1
    for _ in range(24):
        await tb.cycle()
        assert not int(tb.dut.mAxisTValid.value), "Budget allowed an extra retry"
        assert not int(tb.dut.dataHeadSt_o.value), "Exhaustion retired an unsent ACK snapshot"
        assert not int(tb.dut.nullHeadSt_o.value), "Exhaustion built an unsent NULL header"
    assert int(tb.dut.retryExhausted_o.value)
    await tb.finish_checksum()


@cocotb.test()
@cocotb.parametrize(limit=[1, 2], null=[False, True])
async def retained_retry_budget(dut, limit, null):
    tb = await TB.create(dut, init_sequence=255)
    dut.maxRetrans_i.value = limit
    first = await budget_frame(tb, payload=None if null else 0x1234)
    for _ in range(limit):
        # A BUSY interval and transport pause cannot spend a slot's budget.
        dut.remoteBusy_i.value = 1
        await tb.pulse("sndResend_i")
        await tb.cycle(20)
        assert not int(dut.retryExhausted_o.value)
        assert not int(dut.mAxisTValid.value)
        dut.remoteBusy_i.value = 0
        assert await budget_frame(tb, retry=True) == first
        assert not int(dut.retryExhausted_o.value)
    await budget_exhaust(tb)
    # Disconnect clears exhaustion and reusable slot history.
    dut.connActive_i.value = 0
    await tb.cycle(12)
    assert not int(dut.retryExhausted_o.value)
    dut.connActive_i.value = 1
    await tb.cycle(12)
    fresh = await budget_frame(tb, payload=0x5678)
    assert await budget_frame(tb, retry=True) == fresh


@cocotb.test()
async def partial_ack_preserves_survivor_retry_budget(dut):
    tb = await TB.create(dut, init_sequence=254)
    dut.maxRetrans_i.value = 1
    # Establish an ACK base before exercising the 255-to-0 wrap.
    await budget_frame(tb, payload=0xAAAA)
    await _pulse_ack(tb, 254)
    await tb.cycle(6)
    assert int(dut.lastAckN_o.value) == 254
    first = await budget_frame(tb, payload=0x1111)
    second = await budget_frame(tb, payload=0x2222)
    assert parse_header(protocol_bytes_from_stream_word(first[0]["mAxisTData"])).sequence == 255
    assert parse_header(protocol_bytes_from_stream_word(second[0]["mAxisTData"])).sequence == 0
    # Start one go-back-N batch; provide each header's checksum separately.
    task = cocotb.start_soon(tb.recv_frame_selected_fields(
        fields=("mAxisTData", "mAxisTLast", "mAxisSof", "mAxisEofe")))
    await tb.pulse("sndResend_i")
    await tb.provide_checksum_after_strobe()
    assert await task == first
    await tb.finish_checksum()
    task = cocotb.start_soon(tb.recv_frame_selected_fields(
        fields=("mAxisTData", "mAxisTLast", "mAxisSof", "mAxisEofe")))
    await tb.provide_checksum_after_strobe()
    assert await task == second
    await tb.finish_checksum()
    await tb.cycle(4)
    dut.ackN_i.value = 255
    await tb.pulse("ack_i")
    await tb.cycle(6)
    assert int(dut.lastAckN_o.value) == 255
    assert not int(dut.bufferEmpty_o.value)
    # Duplicate/stale ACKs cannot replenish the remaining SEQ 0 budget either.
    for ack in (255, 254, 255):
        dut.ackN_i.value = ack
        await tb.pulse("ack_i")
        await tb.cycle(3)
    await budget_exhaust(tb)


@cocotb.test()
async def acknowledged_slots_get_fresh_retry_budget_on_reuse(dut):
    tb = await TB.create(dut, init_sequence=254)
    dut.maxRetrans_i.value = 1
    for index in range(6):
        frame = await budget_frame(tb, payload=index + 1)
        assert await budget_frame(tb, retry=True) == frame
        dut.ackN_i.value = (254 + index) & 255
        await tb.pulse("ack_i")
        await tb.cycle(6)
        assert int(dut.bufferEmpty_o.value)
        assert not int(dut.retryExhausted_o.value)


@cocotb.test()
@cocotb.parametrize(retire_with_ack=[False, True])
async def committed_retry_header_preserves_piggyback_ack(dut, retire_with_ack):
    tb = await TB.create(dut)
    dut.maxRetrans_i.value = 1
    original = await budget_frame(tb, payload=0xABCD)
    # The committed retry must carry this newer ACK even if its slot is retired.
    dut.rxAckN_i.value = 0x35
    # Hold a built header at the pause boundary. No emission means no attempt.
    dut.mAxisTReady.value = 0
    await tb.pulse("sndResend_i")
    await tb.provide_checksum_after_strobe()
    for _ in range(32):
        await tb.cycle()
        assert not int(dut.mAxisTValid.value)
        assert not int(dut.retryExhausted_o.value)
    if retire_with_ack:
        # A later ACK does not cancel the already committed piggyback header.
        await _pulse_ack(tb, 0x12)
    else:
        dut.remoteBusy_i.value = 1
    await tb.cycle(16)
    assert not int(dut.retryExhausted_o.value)
    assert not int(dut.mAxisTValid.value)
    # Finish the committed segment. BUSY prevents starting the next one;
    # it does not withdraw a header the monitor has already accounted for.
    frame = await tb.recv_frame_selected_fields(
        fields=("mAxisTData", "mAxisTLast", "mAxisSof", "mAxisEofe"))
    await tb.finish_checksum()
    assert frame[1:] == original[1:]
    header = parse_header(protocol_bytes_from_stream_word(frame[0]["mAxisTData"]))
    assert header.sequence == 0x12 and header.acknowledge == 0x35
    await tb.cycle(4)
    if retire_with_ack:
        assert int(dut.bufferEmpty_o.value)
        assert not int(dut.retryExhausted_o.value)
    else:
        await tb.pulse("sndResend_i")
        await tb.cycle(16)
        assert not int(dut.mAxisTValid.value)
        assert not int(dut.retryExhausted_o.value)
        dut.remoteBusy_i.value = 0
        await budget_exhaust(tb)


@cocotb.test(timeout_time=40, timeout_unit="us")
@cocotb.parametrize(base=[18, 254])
async def retired_retry_slot_preserves_payload_until_emission(dut, base):
    tb = await TB.create(dut, init_sequence=base)
    originals = []
    for index in range(4):
        originals.append(await budget_frame(tb, payload=0xA000 + index))
    dut.mAxisTReady.value = 0
    await tb.pulse("sndResend_i")
    await tb.provide_checksum_after_strobe()
    await tb.cycle(12)
    await _pulse_ack(tb, (base + 3) & 255)
    await tb.cycle(12)
    assert int(dut.bufferEmpty_o.value)
    # All credits have retired, but slot zero still owns the held retry's RAM.
    producer = cocotb.start_soon(send_contiguous_frame(
        tb.source, [SsiBeat(data=0xBEEF1234, keep=15, sof=1, last=1)], clk=tb.clk))
    try:
        await tb.cycle(24)
        frame = await tb.recv_frame_selected_fields(
            fields=("mAxisTData", "mAxisTKeep", "mAxisTLast", "mAxisSof", "mAxisEofe"))
        assert frame[1]["mAxisTData"] == originals[0][1]["mAxisTData"], "Retired slot overwrote a committed retry"
        assert frame[1]["mAxisTKeep"] == 255
        assert frame[1]["mAxisTLast"] == 1 and frame[1]["mAxisSof"] == 0
        assert frame[1]["mAxisEofe"] == 0
        assert parse_header(protocol_bytes_from_stream_word(frame[0]["mAxisTData"])).sequence == base
        await producer
        await tb.finish_checksum()
        await tb.provide_checksum_after_strobe()
        fresh = await tb.recv_frame_selected_fields(
            fields=("mAxisTData", "mAxisTKeep", "mAxisTLast", "mAxisSof", "mAxisEofe"))
        assert fresh[1]["mAxisTData"] == 0xBEEF1234 and fresh[1]["mAxisTKeep"] == 15
        assert parse_header(protocol_bytes_from_stream_word(fresh[0]["mAxisTData"])).sequence == (base + 4) & 255
        await tb.finish_checksum()
    finally:
        await cancel_and_join_tasks([producer])


@cocotb.test(timeout_time=40, timeout_unit="us")
@cocotb.parametrize(stage=[0, 1], terminate=[0, 1, 2])
async def retired_retry_multibeat_ownership(dut, stage, terminate):
    tb = await TB.create(dut, init_sequence=254)
    fields = ("mAxisTData", "mAxisTKeep", "mAxisTLast", "mAxisSof", "mAxisEofe")
    expected = [0x1122334400000000 + i for i in range(4)]
    task = cocotb.start_soon(tb.recv_frame_selected_fields(fields=fields))
    await _send_contiguous_frame_after_tpd(tb.source, [
        SsiBeat(data=word, keep=31 if i == 3 else 255, sof=int(i == 0), last=int(i == 3))
        for i, word in enumerate(expected)], clk=tb.clk)
    await tb.provide_checksum_after_strobe()
    original = await task
    await tb.finish_checksum()
    await tb.cycle(4)
    for i in range(3):
        await budget_frame(tb, payload=0xA100 + i)
    captured = []

    async def capture():
        # SSI pause allows already committed beats to finish. Observe every
        # valid pulse, including that bounded pipeline tail after asserting pause.
        for _ in range(256):
            await FallingEdge(tb.clk)
            await Timer(1, unit="ns")
            if int(dut.mAxisTValid.value):
                captured.append({field: int(getattr(dut, field).value) for field in fields})

    watch = cocotb.start_soon(capture())
    producer = None
    try:
        dut.mAxisTReady.value = 0
        await tb.pulse("sndResend_i")
        await tb.provide_checksum_after_strobe()
        if stage:
            dut.mAxisTReady.value = 1
            for _ in range(32):
                await tb.cycle()
                if len(captured) >= 2:
                    dut.mAxisTReady.value = 0
                    break
            else:
                raise AssertionError("Retry payload did not start")
        await tb.cycle(8)
        assert len(captured) < len(original), "Retry finished before ownership overlap"
        await _pulse_ack(tb, 1)
        await tb.cycle(12)
        producer = cocotb.start_soon(send_contiguous_frame(tb.source, [
            SsiBeat(data=0xFFFFFFFF00000000 + i, keep=255, sof=int(i == 0), last=int(i == 3))
            for i in range(4)], clk=tb.clk))
        await tb.cycle(24)
        assert not producer.done(), "Application reused active retry RAM"
        if terminate:
            # Reset/disconnect releases the pin and discards the old frame.
            dut.connActive_i.value = 0
            if terminate == 2:
                dut.axisRst.value = 1
            producer.cancel()
            tb.source.set_idle()
            dut.chksumValid_i.value = 0
            await tb.cycle(12)
            dut.axisRst.value = 0
            await tb.cycle(4)
            dut.connActive_i.value = 1
            await tb.cycle(12)
            assert int(dut.bufferEmpty_o.value)
            watch.cancel()
            fresh = await budget_frame(tb, payload=0xC001)
            assert fresh[1]["mAxisTData"] == 0xC001
        else:
            dut.mAxisTReady.value = 1
            for _ in range(32):
                await tb.cycle()
                if len(captured) >= len(original):
                    break
            assert captured[:len(original)] == original, "Retry payload or framing changed after ACK retirement"
            dut.chksumValid_i.value = 0
            await producer
            watch.cancel()
            await tb.provide_checksum_after_strobe()
            fresh = await tb.recv_frame_selected_fields(fields=fields)
            assert [beat["mAxisTData"] for beat in fresh[1:]] == [0xFFFFFFFF00000000 + i for i in range(4)]
            assert parse_header(protocol_bytes_from_stream_word(fresh[0]["mAxisTData"])).sequence == 2
            await tb.finish_checksum()
    finally:
        await cancel_and_join_tasks([watch] + ([] if producer is None else [producer]))
