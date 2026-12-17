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
# - Purpose: Verify receive-side RSSI header screening, payload buffering, and
#   application delivery at the `RssiRxFsm` boundary.  This is the directed
#   decode/drop/accept layer below `RssiCore`; connection negotiation and TX
#   retransmission policy are tested elsewhere.
# - DUT shape: Run `RssiRxFsm` through a thin wrapper with small receive and
#   transmit windows, optional header checksum validation, and an internal
#   production synchronous segment RAM. The wrapper flattens SSI records,
#   RX/TX sequence inputs, decoded flag outputs, and SYN parameter outputs so tests can assert
#   leaf-FSM behavior directly.
# - Stimulus: Drive flattened transport-side SSI frames containing encoded RSSI
#   ACK, DATA, NULL, RST, and SYN headers plus payload words where applicable.
#   Tests vary checksum validity, unsupported flag combinations, SYN length,
#   payload continuation, sequence numbers, and duplicate/out-of-order DATA.
#   Real-checksum cases send adjacent ACKs, split/truncate SYN frames, inject
#   continuation SOF, short TKEEP or EOFE, then follow with a valid SYN and DATA.
#   Payload bounds cover 1/3/4 full words plus 0/1/5/7 bytes in a four-word
#   RAM, partial final TKEEP, and excess bytes on new and duplicate DATA.
# - Checks: Valid in-order DATA must pulse `rxValidSeg_o`, update visible
#   sequence/ack/flag fields, and deliver exactly the expected application
#   frame, including DATA+BUSY. Duplicates validate their ACK without RAM
#   writes or a second delivery. Only delivered duplicates request replacement
#   ACKs. Malformed/truncated duplicates cannot request a response, and a new
#   SOF after a truncated DATA frame is preserved. Invalid headers and out-of-order DATA drop.
#   Malformed SYNs never publish parameters or initialize sequence state;
#   recovery preserves the following frame. Oversized DATA neither validates
#   its ACK nor writes beyond the negotiated bound, and valid retry recovers.
#   Closure while paused cancels old delivery, and states match PyRogue. With
#   `HEADER_CHKSUM_EN_G=false`, `chksumOk_i` is ignored while the checksum
#   valid pulse still supplies timing.
# - Timing: Transport input waits for sampled ready before changing beats.
#   Status checks wait past the default `TPD_G` output delay, and app-output
#   checks account for the registered segment RAM read latency used by the real
#   `RssiCore` path. A separate pytest case connects the real checksum block
#   and drives contiguous SYN/DATA frames; ordinary leaf cases inject checksum
#   status explicitly to isolate acceptance and error policy.

import ast
from dataclasses import replace
from pathlib import Path

import cocotb
import pytest
from cocotb.triggers import Timer

from tests.common.regression_utils import cocotb_filtered_env, run_surf_vhdl_test, sample_after_tpd
from tests.protocols.rssi.rssi_test_utils import (
    RssiParams,
    RSSI_FLAG_BUSY,
    RSSI_FLAG_EACK,
    RSSI_FLAG_NULL,
    RSSI_FLAG_RST,
    build_ack_header,
    build_null_header,
    build_data_header,
    build_syn_header,
    header_words,
    stream_words_from_header,
    stream_word_from_header_word,
)
from tests.protocols.ssi.ssi_test_utils import (
    cycle as ssi_cycle,
    expect_no_output,
    recv_frame_and_check,
    setup_flat_ssi_testbench,
    reset_dut,
    send_contiguous_frame,
    SsiBeat,
)


class TB:
    def __init__(self, dut, bench):
        self.dut = dut
        self.clk = bench.clk
        self.source = bench.source
        self.sink = bench.sink
        assert self.source is not None
        assert self.sink is not None

    @classmethod
    async def create(cls, dut, *, connected: bool = True):
        # Reuse the SSI test infrastructure now that the RSSI wrapper exposes
        # the same flattened `sAxis`/`mAxis` names as the SSI wrappers.  The
        # RSSI-specific class only needs to add connection state and checksum
        # timing around those generic frame helpers.
        bench = await setup_flat_ssi_testbench(
            dut,
            source_prefix="sAxis",
            sink_prefix="mAxis",
            initial_values={
                "connActive_i": int(connected),
                "rxWindowSize_i": 4,
                "rxBufferSize_i": 4,
                "rxTailBytes_i": 0,
                "txWindowSize_i": 4,
                "lastAckN_i": 0,
                "mAxisTReady": 0,
                "chksumValid_i": 0,
                "chksumOk_i": 1,
            },
        )
        return cls(dut, bench)

    async def cycle(self, count: int = 1) -> None:
        await ssi_cycle(self.clk, count=count)

    async def send_transport_word(
        self,
        *,
        data: int,
        sof: int,
        last: int,
        keep: int = 0xFF,
        eofe: int = 0,
    ) -> None:
        # `FlatSsiEndpoint.send()` owns the ready/valid handshake and returns
        # the source to idle.  RSSI still controls the protocol-level SOF/LAST
        # placement, so the header is the only beat with `sof=1`.
        await self.source.send(
            SsiBeat(data=data, keep=keep, last=last, sof=sof, eofe=eofe),
            clk=self.clk,
        )
        await self.cycle()

    async def send_data_segment(
        self,
        *,
        sequence: int,
        acknowledge: int,
        payload_words: list[int],
        ack: bool = True,
        busy: bool = False,
        extra_flags: int = 0,
        checksum_ok: bool = True,
        send_payload_after_bad_checksum: bool = False,
    ) -> None:
        header = bytearray(
            build_data_header(
                sequence=sequence,
                acknowledge=acknowledge,
                ack=ack,
                busy=busy,
                enable_checksum=False,
            )
        )
        header[0] |= extra_flags
        header_word = stream_word_from_header_word(header_words(header)[0])

        # `RssiRxFsm` receives checksum status from the core-level checksum
        # block after the header word has been strobed.  Keep valid low while
        # the header is accepted so CHECK sees registered header fields before
        # making the pass/drop decision.
        self.dut.chksumValid_i.value = 0
        self.dut.chksumOk_i.value = int(checksum_ok)

        await self.send_transport_word(data=header_word, sof=1, last=0)
        self.dut.chksumValid_i.value = 1
        await self.cycle()
        self.dut.chksumValid_i.value = 0

        if not checksum_ok and not send_payload_after_bad_checksum:
            return

        for index, payload_word in enumerate(payload_words):
            await self.send_transport_word(
                data=payload_word,
                sof=0,
                last=int(index == len(payload_words) - 1),
            )

    async def send_single_word_header(
        self,
        header: bytes,
        *,
        checksum_ok: bool = True,
        eofe: int = 0,
    ) -> None:
        # Non-DATA control segments are one RSSI header word.  The receive FSM
        # still waits for the core checksum result before accepting or dropping
        # the segment.
        header_word = stream_word_from_header_word(header_words(header)[0])
        self.dut.chksumValid_i.value = 0
        self.dut.chksumOk_i.value = int(checksum_ok)

        await self.send_transport_word(data=header_word, sof=1, last=1, eofe=eofe)
        self.dut.chksumValid_i.value = 1
        await self.cycle()
        self.dut.chksumValid_i.value = 0

    async def send_syn_segment(
        self,
        *,
        sequence: int,
        acknowledge: int,
        ack: bool = False,
        extra_flags: int = 0,
        extra_payload_words: list[int] | None = None,
        checksum_ok: bool = True,
    ) -> None:
        params = RssiParams(connection_id=0xA5A5_1234)
        header = bytearray(
            build_syn_header(
                sequence=sequence,
                acknowledge=acknowledge,
                ack=ack,
                params=params,
                enable_checksum=False,
            )
        )
        header[0] |= extra_flags
        words = stream_words_from_header(bytes(header))
        payload_words = extra_payload_words or []

        self.dut.chksumValid_i.value = 0
        self.dut.chksumOk_i.value = int(checksum_ok)

        for index, word in enumerate(words):
            is_last = index == len(words) - 1 and not payload_words
            await self.send_transport_word(
                data=word,
                sof=int(index == 0),
                last=int(is_last),
            )

        self.dut.chksumValid_i.value = 1
        await self.cycle()
        self.dut.chksumValid_i.value = 0

        for index, payload_word in enumerate(payload_words):
            await self.send_transport_word(
                data=payload_word,
                sof=0,
                last=int(index == len(payload_words) - 1),
            )

    async def wait_status_pulse(self, signal_name: str, *, cycles: int = 32) -> None:
        signal = getattr(self.dut, signal_name)
        await Timer(1, unit="ns")
        if int(signal.value) == 1:
            return
        for _ in range(cycles):
            await self.cycle()
            if int(signal.value) == 1:
                return
        raise AssertionError(f"Timed out waiting for {signal_name}")

    async def expect_no_app_output(self, *, cycles: int = 16) -> None:
        # Dropped segments may take a few cycles to unwind back to WAIT_SOF, so
        # check a bounded quiet window rather than only the immediate cycle.
        self.dut.mAxisTReady.value = 1
        await expect_no_output(self.sink, clk=self.clk, cycles=cycles)
        self.dut.mAxisTReady.value = 0


@cocotb.test()
async def valid_in_order_data_segment_is_accepted_test(dut):
    tb = await TB.create(dut)

    payload = 0x8877_6655_4433_2211
    tail_payload = 0x0123_4567_89AB_CDEF
    await tb.send_data_segment(
        sequence=1,
        acknowledge=0,
        payload_words=[payload, tail_payload],
    )
    await tb.wait_status_pulse("rxValidSeg_o")

    # The RX FSM records the accepted RSSI header fields when the header screen
    # and sequence-window checks pass.
    assert int(dut.rxSeqN_o.value) == 1
    assert int(dut.rxAckN_o.value) == 0
    assert int(dut.rxFlagAck_o.value) == 1
    assert int(dut.rxFlagData_o.value) == 1

    await recv_frame_and_check(
        tb.sink,
        clk=tb.clk,
        ready_signal=dut.mAxisTReady,
        fields=("data", "keep", "last", "sof", "eofe"),
        expected=[
            (payload, 0xFF, 0, 1, 0),
            (tail_payload, 0xFF, 1, 0, 0),
        ],
    )


@cocotb.test()
async def checksum_failure_drops_without_application_output_test(dut):
    tb = await TB.create(dut)

    await tb.send_data_segment(
        sequence=1,
        acknowledge=0,
        payload_words=[0xDEAD_BEEF_CAFE_1234],
        checksum_ok=False,
    )
    await tb.wait_status_pulse("rxDropSeg_o")
    await tb.expect_no_app_output()


@cocotb.test()
async def checksum_failed_data_payload_is_flushed_before_retransmit_test(dut):
    tb = await TB.create(dut)

    bad_payload = 0xDEAD_BEEF_CAFE_1234
    retransmit_payload = 0x1234_5678_9ABC_DEF0

    drop_wait = cocotb.start_soon(tb.wait_status_pulse("rxDropSeg_o"))
    await tb.send_data_segment(
        sequence=1,
        acknowledge=0,
        payload_words=[bad_payload],
        checksum_ok=False,
        send_payload_after_bad_checksum=True,
    )
    await drop_wait
    await tb.expect_no_app_output()

    await tb.send_data_segment(
        sequence=1,
        acknowledge=0,
        payload_words=[retransmit_payload],
    )
    await tb.wait_status_pulse("rxValidSeg_o")
    await recv_frame_and_check(
        tb.sink,
        clk=tb.clk,
        ready_signal=dut.mAxisTReady,
        fields=("data", "keep", "last", "sof", "eofe"),
        expected=[(retransmit_payload, 0xFF, 1, 1, 0)],
    )


@cocotb.test()
async def checksum_disabled_accepts_data_when_checksum_status_is_bad_test(dut):
    tb = await TB.create(dut)

    payload = 0xCAFE_0000_0000_BEEF
    await tb.send_data_segment(
        sequence=1,
        acknowledge=0,
        payload_words=[payload],
        checksum_ok=False,
        send_payload_after_bad_checksum=True,
    )
    await tb.wait_status_pulse("rxValidSeg_o", cycles=128)

    await recv_frame_and_check(
        tb.sink,
        clk=tb.clk,
        ready_signal=dut.mAxisTReady,
        fields=("data", "keep", "last", "sof", "eofe"),
        expected=[(payload, 0xFF, 1, 1, 0)],
    )


@cocotb.test()
async def null_segment_is_accepted_without_application_output_test(dut):
    tb = await TB.create(dut)

    await tb.send_single_word_header(
        build_null_header(sequence=1, acknowledge=0, enable_checksum=False)
    )
    await tb.wait_status_pulse("rxValidSeg_o")

    assert int(dut.rxSeqN_o.value) == 1
    assert int(dut.rxAckN_o.value) == 0
    assert int(dut.rxFlagAck_o.value) == 1
    assert int(dut.rxFlagNull_o.value) == 1
    assert int(dut.rxFlagData_o.value) == 0
    await tb.expect_no_app_output()


@cocotb.test()
async def valid_data_payload_delivery_test(dut):
    tb = await TB.create(dut)

    payload = 0x8877_6655_4433_2211
    tail_payload = 0x0123_4567_89AB_CDEF
    await tb.send_data_segment(
        sequence=1,
        acknowledge=0,
        payload_words=[payload, tail_payload],
    )
    await tb.wait_status_pulse("rxValidSeg_o")

    await recv_frame_and_check(
        tb.sink,
        clk=tb.clk,
        ready_signal=dut.mAxisTReady,
        fields=("data", "keep", "last", "sof", "eofe"),
        expected=[
            (payload, 0xFF, 0, 1, 0),
            (tail_payload, 0xFF, 1, 0, 0),
        ],
    )


@cocotb.test()
async def illegal_data_flag_combinations_drop_test(dut):
    tb = await TB.create(dut)

    # DATA must carry ACK and must not contain NULL, RST, or unsupported EACK.
    for ack, busy, extra_flags in (
        (False, False, 0),
        (True, False, RSSI_FLAG_NULL),
        (True, False, RSSI_FLAG_RST),
        (True, False, RSSI_FLAG_EACK),
    ):
        drop_wait = cocotb.start_soon(tb.wait_status_pulse("rxDropSeg_o"))
        await tb.send_data_segment(
            sequence=1,
            acknowledge=0,
            payload_words=[0x0102_0304_0506_0708],
            ack=ack,
            busy=busy,
            extra_flags=extra_flags,
        )
        await drop_wait
        await tb.expect_no_app_output()


@cocotb.test()
async def standalone_eack_segment_drops_test(dut):
    tb = await TB.create(dut)

    # EACK is reserved by the SURF RSSI v1 profile.  Even when combined with
    # ACK as in the RUDP lineage, hardware should reject it rather than treat
    # it as a supported extended acknowledgment.
    header = bytearray(
        build_ack_header(sequence=1, acknowledge=0, enable_checksum=False)
    )
    header[0] |= RSSI_FLAG_EACK

    drop_wait = cocotb.start_soon(tb.wait_status_pulse("rxDropSeg_o"))
    await tb.send_single_word_header(bytes(header))
    await drop_wait
    await tb.expect_no_app_output()


@cocotb.test()
async def malformed_header_and_ack_window_violations_drop_test(dut):
    tb = await TB.create(dut)

    malformed_header = bytearray(
        build_null_header(sequence=1, acknowledge=0, enable_checksum=False)
    )
    malformed_header[1] = 9
    drop_wait = cocotb.start_soon(tb.wait_status_pulse("rxDropSeg_o"))
    await tb.send_single_word_header(bytes(malformed_header))
    await drop_wait
    await tb.expect_no_app_output()

    drop_wait = cocotb.start_soon(tb.wait_status_pulse("rxDropSeg_o"))
    await tb.send_data_segment(
        sequence=1,
        acknowledge=5,
        payload_words=[0x0102_0304_0506_0708],
    )
    await drop_wait
    await tb.expect_no_app_output()


@cocotb.test()
async def valid_syn_segment_is_accepted_and_captures_parameters_test(dut):
    tb = await TB.create(dut, connected=False)

    await tb.send_syn_segment(sequence=0x22, acknowledge=0x00)
    await tb.wait_status_pulse("rxValidSeg_o")

    assert int(dut.rxSeqN_o.value) == 0x22
    assert int(dut.rxFlagSyn_o.value) == 1
    assert int(dut.rxFlagNull_o.value) == 0
    assert int(dut.rxFlagBusy_o.value) == 0
    assert int(dut.paramVersion_o.value) == 1
    assert int(dut.paramChksumEn_o.value) == 1
    assert int(dut.paramConnId_o.value) == 0xA5A5_1234


@cocotb.test()
async def illegal_syn_flag_combinations_drop_test(dut):
    tb = await TB.create(dut, connected=False)

    # The RSSI profile keeps SYN separate from extended ACK, RST, BUSY, and NUL
    # semantics.
    for extra_flags in (
        RSSI_FLAG_EACK,
        RSSI_FLAG_BUSY,
        RSSI_FLAG_RST,
        RSSI_FLAG_NULL,
    ):
        drop_wait = cocotb.start_soon(tb.wait_status_pulse("rxDropSeg_o"))
        await tb.send_syn_segment(
            sequence=0x31,
            acknowledge=0x00,
            extra_flags=extra_flags,
        )
        await drop_wait
        assert int(dut.rxValidSeg_o.value) == 0
        assert int(dut.paramConnId_o.value) == 0


@cocotb.test()
async def syn_with_extra_payload_drops_test(dut):
    tb = await TB.create(dut, connected=False)

    drop_wait = cocotb.start_soon(tb.wait_status_pulse("rxDropSeg_o"))
    await tb.send_syn_segment(
        sequence=0x42,
        acknowledge=0x00,
        extra_payload_words=[0x1122_3344_5566_7788],
    )
    await drop_wait
    assert int(dut.rxValidSeg_o.value) == 0
    assert int(dut.paramConnId_o.value) == 0
    await tb.expect_no_app_output()


@cocotb.test()
async def out_of_order_data_drops_then_in_order_retransmit_accepts_test(dut):
    tb = await TB.create(dut)

    out_of_order_payload = 0x2222_2222_2222_2222
    in_order_payload = 0x1111_1111_1111_1111

    drop_wait = cocotb.start_soon(tb.wait_status_pulse("rxDropSeg_o"))
    await tb.send_data_segment(
        sequence=2,
        acknowledge=0,
        payload_words=[out_of_order_payload],
    )
    await drop_wait
    assert int(dut.rxValidSeg_o.value) == 0
    assert int(dut.rxSeqN_o.value) == 2
    await tb.expect_no_app_output()

    await tb.send_data_segment(
        sequence=1,
        acknowledge=0,
        payload_words=[in_order_payload],
    )
    await tb.wait_status_pulse("rxValidSeg_o")
    assert int(dut.rxSeqN_o.value) == 1


@cocotb.test()
async def duplicate_data_after_delivery_preserves_ack_without_second_output_test(dut):
    tb = await TB.create(dut)

    payload = 0x1357_9BDF_2468_ACE0
    await tb.send_data_segment(
        sequence=1,
        acknowledge=0,
        payload_words=[payload],
    )
    await tb.wait_status_pulse("rxValidSeg_o")
    await recv_frame_and_check(
        tb.sink,
        clk=tb.clk,
        ready_signal=dut.mAxisTReady,
        fields=("data", "keep", "last", "sof", "eofe"),
        expected=[(payload, 0xFF, 1, 1, 0)],
    )

    valid_wait = cocotb.start_soon(tb.wait_status_pulse("rxValidSeg_o"))
    write_check = cocotb.start_soon(assert_no_payload_writes(tb, cycles=32))
    await tb.send_data_segment(
        sequence=1,
        acknowledge=1,
        payload_words=[payload ^ 0xFFFF],
    )
    await valid_wait
    assert int(dut.rxFlagAck_o.value) == 1
    assert int(dut.rxAckN_o.value) == 1
    await write_check
    await tb.expect_no_app_output()


async def assert_no_payload_writes(tb, *, cycles):
    for _ in range(cycles):
        await tb.cycle()
        assert int(tb.dut.payloadWrite_o.value) == 0, "Duplicate rewrote payload RAM"


def rx_app_state_enum():
    # Read the actual PyRogue map without requiring a PyRogue installation.
    model = Path(__file__).resolve().parents[3] / "python/surf/protocols/rssi/_RssiCore.py"
    for node in ast.walk(ast.parse(model.read_text())):
        if isinstance(node, ast.Call):
            keywords = {item.arg: item.value for item in node.keywords}
            name = keywords.get("name")
            if isinstance(name, ast.Constant) and name.value == "RxAppState":
                return ast.literal_eval(keywords["enum"])
    raise AssertionError("Missing PyRogue RxAppState enum")


@cocotb.test()
async def data_busy_payload_and_partial_keep_test(dut):
    tb = await TB.create(dut)
    for sequence, length in enumerate((1, 2, 4), start=1):
        payload = [0x1234000000000000 + sequence * 256 + i for i in range(length)]
        header = build_data_header(sequence=sequence, acknowledge=0, busy=True,
                                   enable_checksum=False)
        await tb.send_transport_word(data=stream_words_from_header(header)[0], sof=1, last=0)
        dut.chksumValid_i.value = 1
        await tb.cycle()
        dut.chksumValid_i.value = 0
        for i, word in enumerate(payload):
            await tb.send_transport_word(data=word, sof=0, last=int(i == length - 1),
                                         keep=0x1F if i == length - 1 else 0xFF)
        await tb.wait_status_pulse("rxValidSeg_o")
        assert int(dut.rxFlagBusy_o.value) == 1
        assert int(dut.rxFlagAck_o.value) == 1
        await recv_frame_and_check(
            tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[(word, 0x1F if i == length - 1 else 0xFF,
                       int(i == length - 1), int(i == 0), 0)
                      for i, word in enumerate(payload)],
        )
        await tb.cycle(4)


@cocotb.test()
async def duplicate_pending_window_preserves_payload_and_ack_test(dut):
    tb = await TB.create(dut)
    # Fill the window while the application is paused. The duplicate arrives
    # at the wrapped write pointer, where the oldest payload is still pending.
    for seq in range(1, 5):
        await tb.send_data_segment(sequence=seq, acknowledge=0,
                                   payload_words=[0x100 + seq, 0x200 + seq])
        await tb.wait_status_pulse("rxValidSeg_o")
        await tb.cycle(4)
    valid_wait = cocotb.start_soon(tb.wait_status_pulse("rxValidSeg_o"))
    writes = cocotb.start_soon(assert_no_payload_writes(tb, cycles=32))
    await tb.send_data_segment(sequence=4, acknowledge=1, busy=True,
                               payload_words=[0xBAD, 0xBAD, 0xBAD])
    await valid_wait
    assert int(dut.rxAckN_o.value) == 1
    await writes
    for seq in range(1, 5):
        await recv_frame_and_check(
            tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[(0x100 + seq, 0xFF, 0, 1, 0), (0x200 + seq, 0xFF, 1, 0, 0)],
        )
    await tb.expect_no_app_output()


@cocotb.test()
async def duplicate_bad_checksum_and_eofe_do_not_validate_ack_test(dut):
    tb = await TB.create(dut)
    await tb.send_data_segment(sequence=1, acknowledge=0, payload_words=[123])
    await tb.wait_status_pulse("rxValidSeg_o")
    await tb.cycle(4)
    for checksum_ok in (False, True):
        async def reject_monitor():
            dropped = False
            for _ in range(40):
                await tb.cycle()
                assert int(dut.rxValidSeg_o.value) == 0, "Malformed duplicate validated ACK"
                dropped |= bool(int(dut.rxDropSeg_o.value))
                assert int(dut.payloadWrite_o.value) == 0
            assert dropped
        monitor = cocotb.start_soon(reject_monitor())
        header = build_data_header(sequence=1, acknowledge=1, enable_checksum=False)
        dut.chksumOk_i.value = int(checksum_ok)
        await tb.send_transport_word(data=stream_words_from_header(header)[0], sof=1, last=0)
        dut.chksumValid_i.value = 1
        await tb.cycle()
        dut.chksumValid_i.value = 0
        await tb.send_transport_word(data=456, sof=0, last=1, eofe=int(checksum_ok))
        await monitor


@cocotb.test()
async def close_at_each_payload_stage_cancels_old_connection_test(dut):
    tb = await TB.create(dut)
    states = rx_app_state_enum()
    assert states == {0: "CHECK_BUFFER_S", 1: "DATA_S", 2: "SENT_S", 3: "READ_S"}
    observed = set()
    paused_read_codes = []
    # Before the first beat, after the first beat, before the final beat, and
    # after the final beat. Exercise closure with pause both asserted and clear.
    for close_after, pause in ((0, True), (1, True), (3, True), (4, False), (1, False)):
        dut.mAxisTReady.value = 0
        dut.connActive_i.value = 1
        await reset_dut(dut)
        await tb.send_data_segment(sequence=1, acknowledge=0,
                                   payload_words=[0xBAD000 + i for i in range(4)])
        await tb.wait_status_pulse("rxValidSeg_o")
        await tb.cycle(8)
        paused_read_codes.append(int(dut.rxAppState_o.value))
        observed.add(int(dut.rxAppState_o.value))
        if close_after:
            dut.mAxisTReady.value = 1
            seen = 0
            for _ in range(20):
                await tb.cycle()
                observed.add(int(dut.rxAppState_o.value))
                if int(dut.mAxisTValid.value):
                    assert int(dut.mAxisTData.value) == 0xBAD000 + seen
                    seen += 1
                    if seen == close_after:
                        break
            assert seen == close_after
        dut.mAxisTReady.value = int(not pause)
        dut.connActive_i.value = 0
        await tb.cycle(8)
        assert int(dut.mAxisTValid.value) == 0
        await tb.send_syn_segment(sequence=0x40, acknowledge=0)
        await tb.wait_status_pulse("rxValidSeg_o")
        await tb.cycle(8)
        dut.connActive_i.value = 1
        await tb.expect_no_app_output()
        assert int(dut.rxLastSeqN_o.value) == 0x40
        await tb.send_data_segment(sequence=0x41, acknowledge=0, payload_words=[0xCAFE])
        await tb.wait_status_pulse("rxValidSeg_o")
        await recv_frame_and_check(
            tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[(0xCAFE, 0xFF, 1, 1, 0)],
        )
        for _ in range(5):
            await tb.cycle()
            observed.add(int(dut.rxAppState_o.value))
    assert all(states[code] == "READ_S" for code in paused_read_codes)
    assert {states[code] for code in observed} == {"READ_S", "DATA_S", "SENT_S", "CHECK_BUFFER_S"}


async def real_checksum_syn_case(dut, *, contiguous):
    tb = await TB.create(dut, connected=False)
    params = RssiParams(connection_id=0xA5B6C7D8, timeout_unit=3, max_outofseq=2)
    words = stream_words_from_header(build_syn_header(
        sequence=0x40, acknowledge=0, ack=True, params=params))
    beats = [SsiBeat(data=word, keep=0xFF, sof=int(i == 0), last=int(i == 2))
             for i, word in enumerate(words)]
    if contiguous:
        next_header = stream_words_from_header(build_data_header(sequence=0x41, acknowledge=0))[0]
        beats += [SsiBeat(data=next_header, keep=0xFF, sof=1, last=0),
                  SsiBeat(data=0x123456789ABCDEF0, keep=0x1F, sof=0, last=1)]

    async def accept_syn():
        await tb.wait_status_pulse("rxValidSeg_o", cycles=64)
        assert int(dut.rxFlagSyn_o.value) == 1
        assert int(dut.paramConnId_o.value) == params.connection_id
        assert int(dut.paramTimeoutUnit_o.value) == params.timeout_unit
        assert int(dut.paramMaxOutofseq_o.value) == params.max_outofseq
        dut.connActive_i.value = 1

    accepted = cocotb.start_soon(accept_syn())
    await send_contiguous_frame(tb.source, beats, clk=tb.clk)
    await accepted
    if contiguous:
        await tb.wait_status_pulse("rxValidSeg_o")
        assert int(dut.rxFlagData_o.value) == 1
        await recv_frame_and_check(
            tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
            fields=("data", "keep", "last", "sof", "eofe"),
            expected=[(0x123456789ABCDEF0, 0x1F, 1, 1, 0)],
        )
    else:
        await tb.expect_no_app_output()


@cocotb.test()
async def standalone_syn_real_checksum_wire_test(dut):
    await real_checksum_syn_case(dut, contiguous=False)


@cocotb.test()
async def syn_followed_by_data_real_checksum_wire_test(dut):
    await real_checksum_syn_case(dut, contiguous=True)


@cocotb.test()
async def malformed_syn_then_valid_syn_real_checksum_wire_test(dut):
    tb = await TB.create(dut, connected=False)
    for bad_checksum in (True, False):
        await reset_dut(dut)
        bad_header = bytearray(build_syn_header(
            sequence=0x20, acknowledge=0, params=RssiParams(connection_id=0xBAD)))
        if bad_checksum:
            bad_header[-1] ^= 1
        words = stream_words_from_header(bytes(bad_header))
        beats = [SsiBeat(data=word, keep=0xFF, sof=int(i == 0),
                         last=int(i == 2 and bad_checksum))
                 for i, word in enumerate(words)]
        if not bad_checksum:
            beats.append(SsiBeat(data=0xBAD, keep=0xFF, sof=0, last=1))
        good = RssiParams(connection_id=0x1234ABCD, timeout_unit=4, max_outofseq=1)
        words = stream_words_from_header(build_syn_header(sequence=0x40, acknowledge=0, params=good))
        beats += [SsiBeat(data=word, keep=0xFF, sof=int(i == 0), last=int(i == 2))
                  for i, word in enumerate(words)]

        async def watch_publication():
            valid_count = 0
            drops = 0
            for _ in range(80):
                await tb.cycle()
                drops += int(dut.rxDropSeg_o.value)
                if int(dut.rxValidSeg_o.value):
                    valid_count += 1
                    assert int(dut.rxSeqN_o.value) == 0x40
                    assert int(dut.paramConnId_o.value) == good.connection_id
                    assert int(dut.paramTimeoutUnit_o.value) == good.timeout_unit
                else:
                    assert int(dut.paramConnId_o.value) in (0, good.connection_id)
            assert drops == 1
            assert valid_count == 1

        monitor = cocotb.start_soon(watch_publication())
        await send_contiguous_frame(tb.source, beats, clk=tb.clk)
        await monitor


async def capture_rx_activity(tb, fields, *, cycles=96):
    """Capture a finite receive interval, including one-cycle status/write strobes."""
    samples = []
    for _ in range(cycles):
        await sample_after_tpd(tb.clk, propagation_time=2)
        samples.append({name: int(getattr(tb.dut, name).value) for name in fields})
    return samples


@cocotb.test(timeout_time=20, timeout_unit="us")
@cocotb.parametrize(corrupt_second=[False, True])
async def adjacent_ack_headers_wire_test(dut, corrupt_second):
    tb = await TB.create(dut)
    beats = [SsiBeat(data=stream_words_from_header(build_ack_header(sequence=0, acknowledge=n))[0],
                     keep=0xFF, sof=1, last=1) for n in (1, 2)]
    if corrupt_second:
        beats[1].data ^= 1 << 56
    monitor = cocotb.start_soon(capture_rx_activity(tb, (
        "rxValidSeg_o", "rxDropSeg_o", "rxFlagAck_o", "rxAckN_o"), cycles=32))
    await send_contiguous_frame(tb.source, beats, clk=tb.clk)
    samples = await monitor
    acks = [(s["rxFlagAck_o"], s["rxAckN_o"]) for s in samples if s["rxValidSeg_o"]]
    assert acks == ([(1, 1)] if corrupt_second else [(1, 1), (1, 2)])
    assert sum(s["rxDropSeg_o"] for s in samples) == int(corrupt_second)


@cocotb.test(timeout_time=20, timeout_unit="us")
@cocotb.parametrize(boundary=[
    "split1", "split2", "truncate1", "truncate2", "restart1", "restart2",
    "sof1", "sof2", "eofe0", "eofe1", "eofe2", "keep0", "keep1", "keep2",
])
async def syn_boundary_rejects_and_preserves_next_frame_wire_test(dut, boundary):
    tb = await TB.create(dut, connected=False)
    bad = RssiParams(connection_id=0xBAD12345, timeout_unit=3, max_outofseq=2)
    words = stream_words_from_header(build_syn_header(sequence=0x20, acknowledge=0, params=bad))
    beats = [SsiBeat(data=word, keep=0xFF, sof=int(i == 0), last=int(i == 2))
             for i, word in enumerate(words)]
    index = int(boundary[-1])
    if boundary.startswith("split"):
        # Same checksum-valid bytes, illegally divided across two SSI frames.
        beats[index - 1].last = 1
        beats[index].sof = 1
    elif boundary.startswith("truncate"):
        beats = beats[:index]
        beats[-1].last = 1
    elif boundary.startswith("restart"):
        # Missing EOF: a new SOF must restart parsing without being swallowed.
        beats = beats[:index]
    elif boundary.startswith("sof"):
        beats[index].sof = 1
    elif boundary.startswith("keep"):
        # Leave the checksum-valid bytes on the bus even in the masked lanes.
        beats[index].keep = 0x3F
    else:
        beats[index].eofe = 1

    good = RssiParams(connection_id=0x1234ABCD, timeout_unit=4, max_outofseq=1)
    words = stream_words_from_header(build_syn_header(sequence=0x40, acknowledge=0, params=good))
    beats += [SsiBeat(data=word, keep=0xFF, sof=int(i == 0), last=int(i == 2))
              for i, word in enumerate(words)]
    parameter_fields = ("paramConnId_o", "paramTimeoutUnit_o", "paramMaxOutofseq_o")
    initial = tuple(int(getattr(dut, name).value) for name in parameter_fields)
    expected = (good.connection_id, good.timeout_unit, good.max_outofseq)
    monitor = cocotb.start_soon(capture_rx_activity(tb, (
        "rxValidSeg_o", "rxDropSeg_o", "rxSeqN_o", "rxLastSeqN_o", "payloadWrite_o",
        *parameter_fields)))
    await send_contiguous_frame(tb.source, beats, clk=tb.clk)
    samples = await monitor
    valid = [s for s in samples if s["rxValidSeg_o"]]
    assert [s["rxSeqN_o"] for s in valid] == [0x40], f"{boundary}: accepted malformed/lost valid SYN"
    assert any(s["rxDropSeg_o"] for s in samples), f"{boundary}: no malformed-SYN drop"
    assert all(tuple(s[name] for name in parameter_fields) in (initial, expected) for s in samples)
    assert all(s["rxLastSeqN_o"] in (0, 0x40) for s in samples), "Malformed SYN initialized sequence"
    assert not any(s["payloadWrite_o"] for s in samples)
    assert tuple(int(getattr(dut, name).value) for name in parameter_fields) == expected

    # Recovery must initialize the window from the good SYN, then deliver DATA.
    dut.connActive_i.value = 1
    await tb.cycle(4)
    word = stream_words_from_header(build_data_header(sequence=0x41, acknowledge=0))[0]
    await send_contiguous_frame(tb.source, [
        SsiBeat(data=word, keep=0xFF, sof=1, last=0),
        SsiBeat(data=0xCAFE1234, keep=0x0F, last=1),
    ], clk=tb.clk)
    await tb.wait_status_pulse("rxValidSeg_o")
    await recv_frame_and_check(
        tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
        fields=("data", "keep", "last", "sof", "eofe"),
        expected=[(0xCAFE1234, 0x0F, 1, 1, 0)])
    await tb.expect_no_app_output()


@cocotb.test(timeout_time=20, timeout_unit="us")
@cocotb.parametrize(buffer_words=[1, 3, 4], duplicate=[False, True], excess=[1, 2], tail=[0, 1, 5, 7])
async def oversized_payload_rejects_before_write_or_ack_wire_test(dut, buffer_words, duplicate, excess, tail):
    tb = await TB.create(dut)
    dut.rxBufferSize_i.value = buffer_words
    dut.rxTailBytes_i.value = tail
    # A clamped word count at physical depth leaves no space for a tail.
    available_tail = tail if buffer_words < 4 else 0
    header = stream_words_from_header(build_data_header(sequence=1, acknowledge=0))[0]
    await send_contiguous_frame(tb.source, [
        SsiBeat(data=header, keep=0xFF, sof=1, last=0),
        SsiBeat(data=0x11223344, keep=0xFF, last=1),
    ], clk=tb.clk)
    await tb.wait_status_pulse("rxValidSeg_o")
    await tb.cycle(8)

    # Keep the first payload unread to check that a duplicate cannot corrupt it.
    header = stream_words_from_header(build_data_header(sequence=1 if duplicate else 2, acknowledge=1))[0]
    count = buffer_words + excess
    beats = [SsiBeat(data=header, keep=0xFF, sof=1, last=0)]
    beats += [SsiBeat(data=0xBAD00000 + i, keep=0xFF, last=int(i == count - 1))
              for i in range(count)]
    if excess == 1:
        beats[-1].keep = (1 << (available_tail + 1)) - 1
    elif available_tail:
        # Even a fitting partial word must be final to use the tail space.
        beats[-2].keep = (1 << available_tail) - 1
    monitor = cocotb.start_soon(capture_rx_activity(tb, ("rxValidSeg_o", "rxDropSeg_o", "payloadWrite_o")))
    await send_contiguous_frame(tb.source, beats, clk=tb.clk)
    samples = await monitor
    assert not any(s["rxValidSeg_o"] for s in samples), "Oversized DATA validated its ACK"
    assert any(s["rxDropSeg_o"] for s in samples), "Oversized DATA was not dropped"
    writes = sum(s["payloadWrite_o"] for s in samples)
    assert writes == (0 if duplicate else buffer_words), f"Out-of-range payload write: {writes}"
    await recv_frame_and_check(
        tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
        fields=("data", "keep", "last", "sof", "eofe"),
        expected=[(0x11223344, 0xFF, 1, 1, 0)])
    await tb.expect_no_app_output()

    # The next in-order sequence still fits exactly, including a partial tail.
    header = stream_words_from_header(build_data_header(sequence=2, acknowledge=1))[0]
    count = buffer_words + int(available_tail > 0)
    last_keep = (1 << available_tail) - 1 if available_tail else 0x0F
    payload = [SsiBeat(data=0xCAFE0000 + i, keep=last_keep if i == count - 1 else 0xFF,
                       last=int(i == count - 1)) for i in range(count)]
    await send_contiguous_frame(tb.source, [SsiBeat(data=header, keep=0xFF, sof=1, last=0), *payload], clk=tb.clk)
    await tb.wait_status_pulse("rxValidSeg_o")
    await recv_frame_and_check(
        tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
        fields=("data", "keep", "last", "sof", "eofe"),
        expected=[(b.data, b.keep, b.last, int(i == 0), 0) for i, b in enumerate(payload)])
    await tb.expect_no_app_output()


PARAMETER_SWEEP = [pytest.param({}, id="small_window")]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_RssiRxFsm(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.rssirxfsmwrapper",
        parameters=parameters,
        extra_env=cocotb_filtered_env(parameters, "^(?!.*(_wire_test|checksum_disabled_accepts)).*$"),
    )


def test_RssiRxFsm_checksum_disabled():
    parameters = {"HEADER_CHKSUM_EN_G": "false"}
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.rssirxfsmwrapper",
        parameters=parameters,
        extra_env={
            **parameters,
            "COCOTB_TESTCASE": "checksum_disabled_accepts_data_when_checksum_status_is_bad_test",
        },
    )


def test_RssiRxFsm_real_checksum():
    parameters = {"EXTERNAL_CHKSUM_G": "false"}
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.rssirxfsmwrapper",
        parameters=parameters,
        extra_env=cocotb_filtered_env(parameters, "_wire_test(?:/.*)?$"),
    )


@cocotb.test(timeout_time=30, timeout_unit="us")
@cocotb.parametrize(null=[False, True])
async def replacement_ack_requires_delivered_duplicate_wire_test(dut, null):
    tb = await TB.create(dut)
    fields = ("rxValidSeg_o", "rxDropSeg_o", "rxDuplicate_o", "wrbuffwe")
    data = [SsiBeat(data=stream_words_from_header(build_data_header(sequence=1, acknowledge=0))[0],
                    keep=255, sof=1, last=0), SsiBeat(data=0x12345678, keep=255, last=1)]
    watch = cocotb.start_soon(capture_rx_activity(tb, fields, cycles=40))
    await send_contiguous_frame(tb.source, data, clk=tb.clk)
    samples = await watch
    assert sum(s["rxValidSeg_o"] for s in samples) == 1
    assert not any(s["rxDuplicate_o"] for s in samples)
    packet = data
    if null:
        packet = [SsiBeat(data=stream_words_from_header(build_null_header(sequence=2, acknowledge=0))[0],
                          keep=255, sof=1, last=1)]
        watch = cocotb.start_soon(capture_rx_activity(tb, fields, cycles=32))
        await send_contiguous_frame(tb.source, packet, clk=tb.clk)
        assert sum(s["rxValidSeg_o"] for s in await watch) == 1
    watch = cocotb.start_soon(capture_rx_activity(tb, fields, cycles=40))
    await send_contiguous_frame(tb.source, packet, clk=tb.clk)
    samples = await watch
    assert sum(s["rxValidSeg_o"] for s in samples) == 1
    assert not any(s["rxDuplicate_o"] or s["wrbuffwe"] for s in samples), "Undelivered duplicate requested ACK"
    await recv_frame_and_check(tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
                               fields=("data", "keep", "last", "sof", "eofe"),
                               expected=[(0x12345678, 255, 1, 1, 0)])
    await tb.cycle(8)
    assert int(dut.rxLastSeqN_o.value) == (2 if null else 1)
    for _ in range(3):
        watch = cocotb.start_soon(capture_rx_activity(tb, fields, cycles=40))
        await send_contiguous_frame(tb.source, packet, clk=tb.clk)
        samples = await watch
        assert sum(s["rxValidSeg_o"] for s in samples) == 1
        assert sum(s["rxDuplicate_o"] for s in samples) == 1
        assert not any(s["wrbuffwe"] for s in samples)
        assert all(not s["rxDuplicate_o"] or s["rxValidSeg_o"] for s in samples)
    await expect_no_output(tb.sink, clk=tb.clk, cycles=12)


@cocotb.test(timeout_time=30, timeout_unit="us")
async def rejected_duplicate_has_no_replacement_ack_wire_test(dut):
    tb = await TB.create(dut)
    fields = ("rxValidSeg_o", "rxDropSeg_o", "rxDuplicate_o", "wrbuffwe")
    header = SsiBeat(data=stream_words_from_header(build_data_header(sequence=1, acknowledge=0))[0],
                     keep=255, sof=1, last=0)
    payload = SsiBeat(data=0x1234, keep=255, last=1)
    await send_contiguous_frame(tb.source, [header, payload], clk=tb.clk)
    await recv_frame_and_check(tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
                               fields=("data", "keep", "last", "sof", "eofe"),
                               expected=[(0x1234, 255, 1, 1, 0)])
    await tb.cycle(8)
    malformed = [
        [replace(header, data=header.data ^ (1 << 56)), payload],
        [header, replace(payload, eofe=1)],
        [header, *[SsiBeat(data=i, keep=255, last=int(i == 4)) for i in range(5)]],
        [replace(header, keep=127), payload],
        [replace(header, eofe=1), payload],
        [header, replace(payload, keep=15, last=0), payload],
        [header, replace(payload, keep=0x55)],
    ]
    for index, packet in enumerate(malformed):
        watch = cocotb.start_soon(capture_rx_activity(tb, fields, cycles=48))
        await send_contiguous_frame(tb.source, packet, clk=tb.clk)
        samples = await watch
        assert sum(s["rxDropSeg_o"] for s in samples) == 1, index
        assert not any(s["rxValidSeg_o"] or s["rxDuplicate_o"] or s["wrbuffwe"] for s in samples), index
    # The parser must recover and validate the next complete duplicate.
    watch = cocotb.start_soon(capture_rx_activity(tb, fields, cycles=40))
    await send_contiguous_frame(tb.source, [header, payload], clk=tb.clk)
    assert sum(s["rxDuplicate_o"] for s in await watch) == 1
    await expect_no_output(tb.sink, clk=tb.clk, cycles=12)


@cocotb.test(timeout_time=30, timeout_unit="us")
async def truncated_duplicate_preserves_next_sof_wire_test(dut):
    tb = await TB.create(dut)
    header = SsiBeat(data=stream_words_from_header(build_data_header(sequence=1, acknowledge=0))[0],
                     keep=255, sof=1, last=0)
    payload = SsiBeat(data=0x1234, keep=255, last=1)
    await send_contiguous_frame(tb.source, [header, payload], clk=tb.clk)
    await recv_frame_and_check(tb.sink, clk=tb.clk, ready_signal=dut.mAxisTReady,
                              fields=("data", "keep", "last", "sof", "eofe"),
                              expected=[(0x1234, 255, 1, 1, 0)])
    await tb.cycle(8)
    fields = ("rxValidSeg_o", "rxDropSeg_o", "rxDuplicate_o", "wrbuffwe")
    watch = cocotb.start_soon(capture_rx_activity(tb, fields, cycles=64))
    # Missing EOF must not consume the next header as payload. The malformed
    # prefix and complete duplicate have opposite BUSY values.
    bad = replace(header, data=stream_words_from_header(
        build_data_header(sequence=1, acknowledge=0, busy=True))[0])
    await send_contiguous_frame(tb.source, [bad, replace(payload, last=0), header, payload], clk=tb.clk)
    samples = await watch
    assert sum(s["rxDropSeg_o"] for s in samples) == 1
    assert sum(s["rxValidSeg_o"] for s in samples) == 1
    assert sum(s["rxDuplicate_o"] for s in samples) == 1
    assert not any(s["wrbuffwe"] for s in samples)
    await expect_no_output(tb.sink, clk=tb.clk, cycles=12)
