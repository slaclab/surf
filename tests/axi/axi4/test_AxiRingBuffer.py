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
# - Sweep: Three common-clock cases on the 32-bit IP Integrator wrapper. The
#   legacy case keeps a 1024-word ring with 256-byte (64-beat) bursts. The
#   second case configures 2048-byte (512-beat) bursts on a 512-word ring,
#   more than the 256 beats an AXI4 AWLEN/ARLEN field can describe, so the DUT
#   must clamp the burst to 1024 bytes (256 beats) on both AXI channels.
#   The 32-word ring uses one-beat bursts to check the minimum capture length.
# - Stimulus: Drive a sample ramp with dataValid held high. The burst
#   scenario only streams writes; the capture scenario also pulses the
#   external trigger after the ring has been primed and lets the DUT fetch the
#   frame from an AXI RAM model. The finite-source scenarios trigger on the
#   first or last beat of a burst, then stop the ramp one burst after the
#   trigger burst, the last sample the post-trigger BRAM capture consumes. The
#   last-beat case also throttles the AXI-Stream sink.
# - Checks: For every accepted AW burst, AWLEN+1 must equal the number of W
#   handshakes until WLAST, and consecutive AW addresses must advance by
#   exactly one burst, wrapping at the ring size. During readout every AR must
#   carry the same clamped ARLEN and step by one burst until a full ring has
#   been requested. The exported AXI-Stream frame must be exactly one ring of
#   consecutive samples ending one effective burst after the trigger sample.
#   With a finite source the frame must still arrive, so the BRAM capture
#   cannot wait for more valid samples than one burst of beats.
# - Timing: AXI handshakes are sampled at the falling edge, after the DUT's
#   registered TPD update and the RAM model's ready update, so a VALID/READY
#   pair seen there is the transfer accepted on the next rising edge and the
#   bench checks it before the RAM model consumes it. The bench allows tens of
#   microseconds for the trigger-to-stream turnaround because the DUT captures
#   a post-trigger BRAM window and then drains the ring through AXI.

import itertools

import cocotb
import pytest
from cocotb.triggers import FallingEdge, with_timeout

from cocotbext.axi import AxiBus, AxiRam, AxiStreamBus, AxiStreamSink

from tests.common.regression_utils import (
    env_int,
    hdl_parameters_from,
    parameter_case,
    run_surf_vhdl_test,
    sample_after_tpd,
    start_lockstep_clocks,
)

# The IP Integrator wrapper fixes the data path at 32 bits.
DATA_BYTES = 4

# An AXI4 INCR burst is at most 2**8 beats; AWLEN/ARLEN cannot describe more.
AXI_MAX_BURST_BEATS = 256


def logic_int(value) -> int:
    try:
        return int(value)
    except ValueError:
        return 0


class TB:
    def __init__(self, dut):
        self.dut = dut
        self.ram = None
        self.sink = None

        ring_addr_width = env_int("RING_BUFF_ADDR_WIDTH_G", default=10)
        burst_bytes = env_int("BURST_BYTES_G", default=256)
        self.ring_words = 2**ring_addr_width
        self.ring_bytes = self.ring_words * DATA_BYTES
        # The DUT clamps the configured burst to the AXI4 length limit.
        self.burst_words = min(burst_bytes // DATA_BYTES, AXI_MAX_BURST_BEATS)
        self.burst_bytes = self.burst_words * DATA_BYTES

        # Accepted write bursts: (awaddr, awlen) per AW, and W handshakes per
        # WLAST-delimited group. Accepted read requests: (araddr, arlen).
        self.aw_bursts = []
        self.w_beats_per_burst = []
        self.ar_bursts = []
        self.samples_driven = 0

        # The wrapper intentionally ties the clocks together, so drive them
        # from one coroutine to preserve truly aligned edges.
        self._clock_task = start_lockstep_clocks(dut.dataClk, dut.axisClk, dut.axiClk, period_ns=5.0)
        dut.dataRst.setimmediatevalue(1)
        dut.axisRst.setimmediatevalue(1)
        dut.axiRst.setimmediatevalue(1)
        dut.dataValid.setimmediatevalue(0)
        dut.dataValue.setimmediatevalue(0)
        dut.extTrig.setimmediatevalue(0)

        self._monitor_tasks = None
        self._ramp_task = None

    async def cycle(self, count=1):
        for _ in range(count):
            await sample_after_tpd(self.dut.axiClk)

    async def reset(self):
        self.dut.dataRst.value = 1
        self.dut.axisRst.value = 1
        self.dut.axiRst.value = 1
        await self.cycle(4)
        self.dut.dataRst.value = 0
        self.dut.axisRst.value = 0
        self.dut.axiRst.value = 0
        await self.cycle(6)

    def start_agents(self):
        if self.ram is None:
            self.ram = AxiRam(AxiBus.from_prefix(self.dut, "M_AXI"), self.dut.axiClk, self.dut.axiRst, size=2**16)
        if self.sink is None:
            self.sink = AxiStreamSink(AxiStreamBus.from_prefix(self.dut, "M_AXIS"), self.dut.axisClk, self.dut.axisRst)
        if self._monitor_tasks is None:
            # Lifetime monitors retained by the bench until cocotb ends the test.
            self._monitor_tasks = (
                cocotb.start_soon(self._monitor_write_channels()),
                cocotb.start_soon(self._monitor_ar()),
            )

    def start_ramp(self, trigger_index=None, num_samples=None):
        self._ramp_task = cocotb.start_soon(self._drive_ramp(trigger_index, num_samples))

    async def _drive_ramp(self, trigger_index, num_samples):
        """Lifetime agent: sample ramp owned by the bench.

        Keeps dataValid asserted continuously, matching the native VHDL
        testbed, and pulses extTrig together with sample ``trigger_index``.
        With ``num_samples`` set, dataValid drops after that many samples and
        stays low. cocotb cancels the task when the test ends.
        """
        self.dut.dataValid.value = 1
        sample = 0
        while num_samples is None or sample < num_samples:
            self.dut.dataValue.value = sample
            self.dut.extTrig.value = int(sample == trigger_index)
            self.samples_driven = sample + 1
            sample += 1
            await self.cycle(1)
        self.dut.dataValid.value = 0
        self.dut.extTrig.value = 0

    async def wait_for_samples(self, count):
        # Bounded wait: the ramp advances one sample per clock.
        for _ in range(count + 16):
            if self.samples_driven >= count:
                return
            await self.cycle(1)
        raise AssertionError(f"ramp only reached {self.samples_driven} of {count} samples")

    async def _monitor_write_channels(self):
        """Lifetime agent: record accepted AW bursts and W beats per WLAST."""
        dut = self.dut
        beats = 0
        while True:
            # The DUT outputs settle TPD after the rising edge and the RAM model
            # drives its ready signals at the rising edge, so the falling-edge
            # values are exactly the transfer accepted on the next rising edge.
            await FallingEdge(dut.axiClk)
            if logic_int(dut.M_AXI_AWVALID.value) and logic_int(dut.M_AXI_AWREADY.value):
                self.aw_bursts.append((int(dut.M_AXI_AWADDR.value), int(dut.M_AXI_AWLEN.value)))
            if logic_int(dut.M_AXI_WVALID.value) and logic_int(dut.M_AXI_WREADY.value):
                beats += 1
                # Fail at the first beat that disagrees with the AW already
                # accepted for this burst. The AXI RAM model enforces the same
                # rule when it consumes the beat; this message names the
                # DUT-side values.
                index = len(self.w_beats_per_burst)
                if index < len(self.aw_bursts):
                    addr, awlen = self.aw_bursts[index]
                    wlast = logic_int(dut.M_AXI_WLAST.value)
                    assert wlast == int(beats == awlen + 1), (
                        f"burst {index} at 0x{addr:x}: AWLEN+1={awlen + 1} but "
                        f"W beat {beats} has WLAST={wlast}"
                    )
                if logic_int(dut.M_AXI_WLAST.value):
                    self.w_beats_per_burst.append(beats)
                    beats = 0

    async def _monitor_ar(self):
        """Lifetime agent: record accepted AR requests for this test."""
        dut = self.dut
        while True:
            await FallingEdge(dut.axiClk)
            if logic_int(dut.M_AXI_ARVALID.value) and logic_int(dut.M_AXI_ARREADY.value):
                self.ar_bursts.append((int(dut.M_AXI_ARADDR.value), int(dut.M_AXI_ARLEN.value)))

    def check_bursts(self, bursts, channel):
        # Every request advertises the clamped length and the addresses walk
        # the ring one burst at a time.
        expected_len = self.burst_words - 1
        for index, (addr, length) in enumerate(bursts):
            assert length == expected_len, f"{channel} {index} at 0x{addr:x}: LEN={length}, expected {expected_len}"
            assert addr % self.burst_bytes == 0, f"{channel} {index}: address 0x{addr:x} not burst aligned"
        for index in range(1, len(bursts)):
            prev_addr, _ = bursts[index - 1]
            addr, _ = bursts[index]
            expected = (prev_addr + self.burst_bytes) % self.ring_bytes
            assert addr == expected, f"{channel} {index}: address 0x{addr:x}, expected 0x{expected:x} after 0x{prev_addr:x}"


@cocotb.test()
async def write_bursts_match_awlen_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Stream a little more than two rings of samples without triggering so the
    # write engine wraps the ring at least once.
    tb.start_ramp()
    # Allow the registered write path to drain even for a single-beat burst.
    await tb.wait_for_samples(2 * tb.ring_words + max(4, tb.burst_words // 2))

    # Only compare bursts whose WLAST has already been observed.
    completed = len(tb.w_beats_per_burst)
    aw_bursts = list(tb.aw_bursts[:completed])
    assert completed >= 2 * tb.ring_words // tb.burst_words, (
        f"only {completed} bursts completed after {tb.samples_driven} samples"
    )

    for index, ((addr, awlen), beats) in enumerate(zip(aw_bursts, tb.w_beats_per_burst)):
        assert beats == awlen + 1, f"burst {index} at 0x{addr:x}: AWLEN+1={awlen + 1} but {beats} W beats until WLAST"
    tb.check_bursts(aw_bursts, "AW")


@cocotb.test()
async def trigger_exports_captured_window_test(dut):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()

    # Trigger well after the ring has filled so the DUT accepts the trigger,
    # at an offset inside a burst so part of the frame comes from the BRAM.
    trigger_index = 2100
    tb.start_ramp(trigger_index)

    frame = await with_timeout(tb.sink.recv(), 100, "us")
    payload = bytes(frame.tdata)

    # The frame holds one ring of samples: the write engine finishes the burst
    # containing the trigger, so the frame ends one burst after the trigger
    # sample and starts (ring - burst) samples before it. For the legacy
    # 1024-word/64-beat case the first word is 960 samples before the trigger,
    # matching the checked-in VHDL testbench.
    expected_start = trigger_index - (tb.ring_words - tb.burst_words)
    expected = b"".join((expected_start + i).to_bytes(DATA_BYTES, "little") for i in range(tb.ring_words))
    assert len(payload) == len(expected), f"frame has {len(payload)} bytes, expected {len(expected)}"
    assert payload == expected, (
        f"frame mismatch: first word {int.from_bytes(payload[:DATA_BYTES], 'little')}, expected {expected_start}"
    )

    # The readout requested exactly one ring in clamped, contiguous bursts.
    assert len(tb.ar_bursts) == tb.ring_words // tb.burst_words, (
        f"{len(tb.ar_bursts)} AR requests, expected {tb.ring_words // tb.burst_words}"
    )
    tb.check_bursts(tb.ar_bursts, "AR")

    # Every write burst completed before the readout honored its AWLEN.
    for index, ((addr, awlen), beats) in enumerate(zip(tb.aw_bursts, tb.w_beats_per_burst)):
        assert beats == awlen + 1, f"burst {index} at 0x{addr:x}: AWLEN+1={awlen + 1} but {beats} W beats until WLAST"


async def run_finite_source_capture(dut, last_beat, sink_pause=None):
    tb = TB(dut)
    await tb.reset()
    tb.start_agents()
    if sink_pause is not None:
        tb.sink.set_pause_generator(itertools.cycle(sink_pause))

    # Trigger on a burst boundary well after the ring has filled, then supply
    # exactly one burst of samples after the trigger burst and go idle.
    trigger_burst = 2 * tb.ring_words
    trigger_index = trigger_burst + (tb.burst_words - 1 if last_beat else 0)
    num_samples = trigger_burst + 2 * tb.burst_words
    tb.start_ramp(trigger_index, num_samples)

    frame = await with_timeout(tb.sink.recv(), 100, "us")
    payload = bytes(frame.tdata)

    expected_start = trigger_index - (tb.ring_words - tb.burst_words)
    expected = [expected_start + i for i in range(tb.ring_words)]
    words = [int.from_bytes(payload[i : i + DATA_BYTES], "little") for i in range(0, len(payload), DATA_BYTES)]
    assert len(words) == len(expected), f"frame has {len(words)} words, expected {len(expected)}"
    for index, (word, want) in enumerate(zip(words, expected)):
        assert word == want, f"frame word {index}: sample {word}, expected {want}"
    assert expected[-1] < num_samples, f"frame needs sample {expected[-1]} but only {num_samples} were driven"


@cocotb.test()
async def finite_source_trigger_first_beat_test(dut):
    await run_finite_source_capture(dut, last_beat=False)


@cocotb.test()
async def finite_source_trigger_last_beat_test(dut):
    await run_finite_source_capture(dut, last_beat=True, sink_pause=[1, 0, 0])


PARAMETER_SWEEP = [
    parameter_case("triggered_capture_window", RING_BUFF_ADDR_WIDTH_G="10", BURST_BYTES_G="256"),
    parameter_case("burst_over_256_beats", RING_BUFF_ADDR_WIDTH_G="9", BURST_BYTES_G="2048"),
    parameter_case("single_beat", RING_BUFF_ADDR_WIDTH_G="5", BURST_BYTES_G="4"),
]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_AxiRingBuffer(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.axiringbufferipintegrator",
        parameters=hdl_parameters_from(parameters),
        extra_env=parameters,
        extra_vhdl_sources={
            "surf": [
                "axi/axi4/ip_integrator/MasterAxiIpIntegrator.vhd",
                "axi/axi4/ip_integrator/AxiRingBufferIpIntegrator.vhd",
            ],
        },
    )
