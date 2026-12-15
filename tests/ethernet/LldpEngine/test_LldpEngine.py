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
# - Sweep: LldpEngine through its flat wrapper with beats of 8, 16, 32 and
#   64 bytes, and 16 bytes with EN_INIT_G = '0' (quiet after reset); the
#   LLDPDU builder of the PyRogue device on its own (no simulator).
# - Stimulus: registers only over AXI-Lite: the firmware default frame with
#   no register access after reset (EN_INIT_G = '1') or after Enable
#   (EN_INIT_G = '0'); the buffer loaded with frames of
#   the PyRogue builder (every TLV it supports, an organizationally
#   specific one included) and with random bytes of lengths around every
#   beat boundary, 60 bytes and the 512-byte limit, sent with UserFrame;
#   UserFrame toggled at random times while sending; Enable with short
#   periods and PeriodMs = 0, SendNow, disable, phyReady going down and up,
#   a sink stalling at random.
# - Checks: every frame decoded from IEEE 802.1AB (independent decoder, and
#   scapy's when importable, for the builder): destination 01:80:C2:00:00:0E,
#   source our MAC, EtherType 0x88CC, TLVs equal to the builder's, mandatory
#   TLVs first, zeros after the End TLV and up to 60 bytes, frame length
#   max(Length, 60), buffer bytes past Length zero; the default frame
#   (chassis and port ID our MAC, TTL 120, build string and git hash of
#   the compiled ruckus.BuildInfoPkg) right after reset, every frame either
#   the default or the buffer one, never a mix; frames start PeriodMs
#   ticks apart (exactly, once in step with the ticks), the first one right
#   after Enable; nothing
#   while disabled, with PeriodMs = 0 (SendNow still sends one) or the link
#   down (SendNow dropped), one frame right at link up; TxCount; SOF on the
#   first beat, no gap inside a frame; register reset values (Enable =
#   EN_INIT_G), field widths, buffer read back with byte strobes, DECERR
#   outside the map up to 4 KiB; with EN_INIT_G = '0' nothing until Enable.
# - Timing: CLK_HZ_G = 64 kHz, so the internal 1 ms tick comes every 64
#   cycles; periods of 1 to 3 ms.

from __future__ import annotations

import importlib.util
import logging
import random
import re
import sys
import types
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge
from cocotbext.axi import AxiLiteBus, AxiLiteMaster, AxiResp

from tests.axi.utils import axil_read_u32, axil_write_u32
from tests.common.regression_utils import (
    BUILD_SRC_ROOT,
    env_int,
    env_sl,
    hdl_parameters_from,
    parameter_case,
    run_surf_vhdl_test,
)
from tests.ethernet.LldpEngine.lldp_test_utils import FrameSink, ip_bytes, mac_bytes

WRAPPER_PATH = "ethernet/LldpEngine/wrappers/LldpEngineFlatWrapper.vhd"
RTL_PATH = "ethernet/LldpEngine/rtl/LldpEngine.vhd"

FPGA_MAC = "02:00:00:00:00:10"
NEAREST_BRIDGE = bytes.fromhex("0180C200000E")
ORG_OUI = "08:00:56"
ORG_INFO = "LldpEngine: Vivado v2025.1, Built Thu Dec  3 12:00:00 PST 2026"
TICK = 64                       # cycles per ms (CLK_HZ_G = 64 * 1000)

ENABLE, PERIOD, LENGTH, TX_COUNT, SEND_NOW, USER_FRAME = 0x000, 0x004, 0x008, 0x00C, 0x010, 0x014
BUFFER = 0x200
EN_INIT = env_sl("EN_INIT_G", default=1)    # Enable after reset


def load_builder():
    """The LLDPDU builder of the PyRogue device, without PyRogue when it is
    not installed (only the module level code runs)."""
    path = Path(__file__).resolve().parents[3] / "python/surf/ethernet/lldp/_LldpEngine.py"
    stubbed = False
    if "pyrogue" not in sys.modules:
        try:
            import pyrogue  # noqa: F401
        except ImportError:
            stub = types.ModuleType("pyrogue")
            stub.Device = object
            sys.modules["pyrogue"] = stub
            stubbed = True
    try:
        spec = importlib.util.spec_from_file_location("lldp_builder", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        if stubbed:
            del sys.modules["pyrogue"]   # do not leak the stub to other tests
    return mod


builder = load_builder()


# --------------------------------------------------------------------------
# IEEE 802.1AB decoder (clause 8)
# --------------------------------------------------------------------------
def decode_tlvs(pdu: bytes):
    """TLVs of an LLDPDU up to the End TLV: [(type, value)], end offset."""
    tlvs, k = [], 0
    while k + 2 <= len(pdu):
        head = int.from_bytes(pdu[k:k + 2], "big")
        kind, n = head >> 9, head & 0x1FF
        value = pdu[k + 2:k + 2 + n]
        assert len(value) == n, f"TLV type {kind} of {n} bytes cut at the frame end"
        k += 2 + n
        if kind == 0:
            assert n == 0, "End TLV with a value"
            return tlvs, k
        tlvs.append((kind, value))
    raise AssertionError("LLDPDU without End TLV")


def check_lldpdu(tlvs):
    """Mandatory TLVs first, in order (802.1AB 8.2), each once."""
    kinds = [t for t, _ in tlvs]
    assert kinds[:3] == [1, 2, 3], f"mandatory TLVs {kinds[:3]}"
    assert all(kinds.count(t) == 1 for t in (1, 2, 3)), f"repeated mandatory TLV in {kinds}"
    assert 2 <= len(tlvs[0][1]) <= 256 and 2 <= len(tlvs[1][1]) <= 256 and len(tlvs[2][1]) == 2


def check_frame(frame: bytes, buf: bytes, length: int):
    """A frame as sent for buffer buf and Length length."""
    n = min(length, 512)
    assert len(frame) == max(n, 60), f"{len(frame)} bytes for Length {length}"
    assert frame[0:6] == NEAREST_BRIDGE, f"destination {frame[0:6].hex()}"
    assert frame[6:12] == mac_bytes(FPGA_MAC), f"source {frame[6:12].hex()}"
    assert frame[12:14] == b"\x88\xcc", f"EtherType {frame[12:14].hex()}"
    expect = (buf[14:n] + bytes(max(0, len(frame) - n)))[:len(frame) - 14]
    assert frame[14:] == expect, f"payload of a {n}-byte frame differs"


def check_lldp(frame: bytes, ref: bytes):
    """An LLDP frame of the builder's frame ref: TLVs and padding."""
    check_frame(frame, ref, len(ref))
    tlvs, end = decode_tlvs(frame[14:])
    ref_tlvs, _ = decode_tlvs(ref[14:])
    assert tlvs == ref_tlvs
    check_lldpdu(tlvs)
    assert frame[14 + end:] == bytes(len(frame) - 14 - end), "non-zero bytes after the End TLV"


def build_info():
    """Build string and git hash of the compiled ruckus.BuildInfoPkg."""
    text = (BUILD_SRC_ROOT / "ruckus" / "BuildInfoPkg.vhd").read_text()
    info = bytes.fromhex(re.search(r'BUILD_INFO_C\s*:\s*BuildInfoType\s*:=\s*x"([0-9A-Fa-f]{560})"', text).group(1))
    git_hash, build = info[:20], info[24:]            # git hash, firmware version, build string
    return build.split(b"\0")[0][:255], git_hash


def default_frame():
    """The firmware default frame (header placeholder included)."""
    mac = mac_bytes(FPGA_MAC)
    build, git_hash = build_info()
    return bytes(14) + (bytes([0x02, 0x07, 4]) + mac +                  # chassis ID, MAC address
                        bytes([0x04, 0x07, 3]) + mac +                  # port ID, MAC address
                        bytes([0x06, 0x02, 0, 120]) +                   # TTL
                        bytes([0x0C, len(build)]) + build +             # system description
                        bytes([0xFE, 24, 0x08, 0x00, 0x56, 1]) + git_hash +  # SLAC OUI, git hash
                        bytes([0, 0]))                                  # end


def check_default(frame: bytes):
    """The firmware default frame, build string and git hash included."""
    check_lldp(frame, default_frame())
    build, git_hash = build_info()
    tlvs, _ = decode_tlvs(frame[14:])
    assert build and (6, build) in tlvs, "build string missing"
    assert (127, bytes([0x08, 0x00, 0x56, 1]) + git_hash) in tlvs, "git hash missing"


# --------------------------------------------------------------------------
# Bench
# --------------------------------------------------------------------------
class Bench:
    def __init__(self, dut, p_stall=0.0, seed=1):
        self.dut = dut
        self.width = env_int("MAC_BYTES_G", default=16)
        self.rng = random.Random(seed)
        self.clk = dut.clk
        self.cycle = 0
        self.starts: list[int] = []          # cycle of the first beat of every frame
        cocotb.start_soon(Clock(dut.clk, 6.4, unit="ns").start())
        dut.rst.value = 1
        dut.phyReady.value = 0                # link up after the reset, see start()
        dut.localMac.value = int.from_bytes(mac_bytes(FPGA_MAC), "little")
        dut.mMacTReady.value = 0
        self.p_stall, self.seed = p_stall, seed
        self.sink = None
        self.axil = AxiLiteMaster(AxiLiteBus.from_prefix(dut, "S_AXI"), dut.clk, dut.rst, reset_active_level=True)
        self.axil.write_if.log.setLevel(logging.WARNING)
        self.axil.read_if.log.setLevel(logging.WARNING)
        self.starts_task = cocotb.start_soon(self._starts())

    async def _starts(self):
        """Lifetime agent: cycle count and the frame start cycles."""
        while True:
            await RisingEdge(self.clk)
            self.cycle += 1
            try:
                if int(self.dut.mMacTValid.value) and int(self.dut.mMacTReady.value) and int(self.dut.mMacSof.value):
                    self.starts.append(self.cycle)
            except ValueError:
                pass

    async def start(self, user: bool = True):
        """Reset, then the sink (nothing left over from the previous test).
        user: disable and select the buffer (UserFrame), then the link up;
        otherwise phyReady is left as set before."""
        await ClockCycles(self.clk, 10)
        self.sink = FrameSink(self.dut, self.clk, "mMac", self.width, p_stall=self.p_stall, no_gaps=True,
                              rng=random.Random(self.seed + 1))
        self.dut.rst.value = 0
        self.t_rst = self.cycle
        await ClockCycles(self.clk, 10)
        if user:
            await self.wr(ENABLE, 0)
            await self.wr(USER_FRAME, 1)
            self.dut.phyReady.value = 1

    async def rd(self, addr):
        return await axil_read_u32(self.axil, addr)

    async def wr(self, addr, value):
        await axil_write_u32(self.axil, addr, value)

    async def load(self, buf: bytes, length: int | None = None):
        for k, w in enumerate(builder.frameWords(buf)):
            await self.wr(BUFFER + 4 * k, w)
        await self.wr(LENGTH, len(buf) if length is None else length)

    async def frames(self, n: int, cycles: int = 4000):
        for _ in range(0, cycles, 16):
            if len(self.sink.frames) >= n:
                break
            await ClockCycles(self.clk, 16)
        assert len(self.sink.frames) == n, f"{len(self.sink.frames)} frames, expected {n}"
        assert not self.sink.errors, self.sink.errors[:3]
        return list(self.sink.frames)


def full_frame():
    return builder.lldpFrame(FPGA_MAC, "qsfp0", ttl=120, portDesc="100G port 0", systemName="lldp-test",
                             systemDesc="SURF LldpEngine", mgmtIp="10.0.0.10",
                             orgTlvs=[(ORG_OUI, 1, ORG_INFO)])


# --------------------------------------------------------------------------
# Tests
# --------------------------------------------------------------------------
@cocotb.test()
async def lldp_registers_test(dut):
    bench = Bench(dut)
    await bench.start(user=False)                         # link down: the default frame waits
    regs = (ENABLE, PERIOD, LENGTH, TX_COUNT, SEND_NOW, USER_FRAME)
    assert [await bench.rd(a) for a in regs] == [EN_INIT, 30000, 0, 0, 0, 0]
    await bench.wr(ENABLE, 0)
    dut.phyReady.value = 1
    await bench.wr(PERIOD, 0xFFFFFFFF)
    await bench.wr(LENGTH, 0xFFFFFFFF)
    for a in (ENABLE, SEND_NOW, USER_FRAME):
        await bench.wr(a, 0xFFFFFFFE)                     # bit 0 clear: no other bit exists
    assert [await bench.rd(a) for a in regs if a != TX_COUNT] == [0, 0xFFFF, 0x3FF, 0, 0]
    await bench.wr(USER_FRAME, 1)
    assert [await bench.rd(a) for a in (ENABLE, SEND_NOW, USER_FRAME)] == [0, 0, 1]
    await bench.wr(PERIOD, 30000)
    await bench.wr(LENGTH, 0)
    # buffer: read back, byte strobes, first and last words
    words = {k: bench.rng.getrandbits(32) for k in (0, 1, 2, 3, 17, 64, 126, 127)}
    for k, w in words.items():
        await bench.wr(BUFFER + 4 * k, w)
    for k, w in words.items():
        assert await bench.rd(BUFFER + 4 * k) == w, f"buffer word {k}"
    await bench.axil.write(BUFFER + 4 * 17 + 1, b"\xaa\xbb")      # bytes 1 and 2 only
    w = words[17]
    assert await bench.rd(BUFFER + 4 * 17) == (w & 0xFF0000FF) | 0x00BBAA00
    # write then read on consecutive cycles (port A shared)
    await bench.wr(BUFFER + 4 * 5, 0x12345678)
    assert await bench.rd(BUFFER + 4 * 5) == 0x12345678
    for a in (0x018, 0x0FC, 0x1FC, 0x400, 0x600, 0x7FC, 0xA00, 0xFFC):  # 0x400 up: no alias of the map
        assert (await bench.axil.read(a, 4)).resp == AxiResp.DECERR, f"read {a:#x}"
        assert (await bench.axil.write(a, b"\0\0\0\0")).resp == AxiResp.DECERR, f"write {a:#x}"
    await ClockCycles(dut.clk, 20)
    assert not bench.sink.frames, "a frame sent while disabled"


@cocotb.test()
async def lldp_period_test(dut):
    """The builder's frame every PeriodMs, the first one right after Enable."""
    bench = Bench(dut)
    await bench.start()
    ref = full_frame()
    await bench.load(ref)
    period = 3
    await bench.wr(PERIOD, period)
    t0 = bench.cycle
    await bench.wr(ENABLE, 1)
    frames = await bench.frames(4, cycles=6 * period * TICK)
    for f in frames:
        check_lldp(f, ref)
    assert bench.starts[0] - t0 < 20, f"first frame {bench.starts[0] - t0} cycles after Enable"
    # PeriodMs ticks apart: the first interval starts between two ticks
    gaps = [b - a for a, b in zip(bench.starts, bench.starts[1:])]
    assert (period - 1) * TICK < gaps[0] <= period * TICK, f"first interval {gaps[0]} cycles"
    assert gaps[1:] == [period * TICK] * 2, f"frame spacing {gaps}, expected {period * TICK}"
    await bench.wr(ENABLE, 0)
    n = len(bench.sink.frames)
    await ClockCycles(dut.clk, 3 * period * TICK)
    assert len(bench.sink.frames) == n, "frames after disable"
    assert await bench.rd(TX_COUNT) == n


@cocotb.test()
async def lldp_send_now_test(dut):
    """SendNow while disabled: exactly one frame per request."""
    bench = Bench(dut)
    await bench.start()
    ref = builder.lldpFrame(FPGA_MAC, "p1", ttl=0)        # shutdown LLDPDU, padded to 60 bytes
    assert len(ref) < 60
    await bench.load(ref)
    await bench.wr(PERIOD, 1)
    for k in range(3):
        await bench.wr(SEND_NOW, 1)
        frames = await bench.frames(k + 1)
        check_lldp(frames[-1], ref)
    await ClockCycles(dut.clk, 4 * TICK)
    assert len(bench.sink.frames) == 3
    assert await bench.rd(TX_COUNT) == 3
    assert [await bench.rd(a) for a in (ENABLE, SEND_NOW, USER_FRAME)] == [0, 0, 1]


@cocotb.test()
async def lldp_link_test(dut):
    """Nothing while the link is down, a frame right at link up."""
    bench = Bench(dut)
    await bench.start()
    ref = full_frame()
    await bench.load(ref)
    await bench.wr(PERIOD, 2)
    dut.phyReady.value = 0
    await bench.wr(ENABLE, 1)
    await bench.wr(SEND_NOW, 1)                           # send now, dropped
    await ClockCycles(dut.clk, 5 * TICK)
    assert not bench.sink.frames, "a frame sent with the link down"
    dut.phyReady.value = 1
    t0 = bench.cycle
    frames = await bench.frames(2, cycles=4 * TICK)
    assert bench.starts[0] - t0 < 5, f"first frame {bench.starts[0] - t0} cycles after link up"
    for f in frames:
        check_lldp(f, ref)
    # link lost again: no more frames
    await bench.frames(2)
    dut.phyReady.value = 0
    await ClockCycles(dut.clk, 120)
    n = len(bench.sink.frames)
    await ClockCycles(dut.clk, 4 * TICK)
    assert len(bench.sink.frames) == n
    assert await bench.rd(TX_COUNT) == n


@cocotb.test()
async def lldp_backpressure_test(dut):
    """A sink stalling half the time: frames intact, no gap, SOF."""
    bench = Bench(dut, p_stall=0.5, seed=5)
    await bench.start()
    ref = full_frame()
    await bench.load(ref)
    await bench.wr(PERIOD, 2)
    await bench.wr(ENABLE, 1)
    frames = await bench.frames(3, cycles=8 * TICK)
    await bench.wr(ENABLE, 0)
    for f in frames:
        check_lldp(f, ref)


@cocotb.test()
async def lldp_lengths_test(dut):
    """Random buffer, Length around every beat boundary, 60 and 512 (and
    past it): the frame is the buffer up to Length, zero padded to 60."""
    bench = Bench(dut, seed=7)
    await bench.start()
    w = bench.width
    buf = bytes(bench.rng.getrandbits(8) for _ in range(512))
    await bench.load(buf)
    lengths = [0, 13, 14, 15, 59, 60, 61, 511, 512, 600, 1023]
    for edge in (w * -(-61 // w), 64, 128, 256, 512 - w):     # beat boundaries past 60 bytes
        lengths += [edge - 1, edge, edge + 1]
    lengths = sorted(set(lengths))
    for k, n in enumerate(lengths):
        await bench.wr(LENGTH, n)
        await bench.wr(SEND_NOW, 1)
        frames = await bench.frames(k + 1)
        check_frame(frames[-1], buf, n)
    assert await bench.rd(TX_COUNT) == len(lengths)


@cocotb.test()
async def lldp_default_frame_test(dut):
    """The firmware default frame right after reset with no register access
    (EN_INIT_G = '1'), or nothing until Enable (EN_INIT_G = '0'); then
    every PeriodMs; TxCount counts it."""
    bench = Bench(dut)
    dut.phyReady.value = 1
    await bench.start(user=False)
    if EN_INIT:
        t0, limit = bench.t_rst, 5
    else:
        await ClockCycles(dut.clk, 4 * TICK)
        assert not bench.sink.frames and await bench.rd(TX_COUNT) == 0, "a frame sent with EN_INIT_G = '0'"
        t0, limit = bench.cycle, 20
        await bench.wr(ENABLE, 1)
    frames = await bench.frames(1, cycles=TICK)
    check_default(frames[0])
    assert bench.starts[0] - t0 < limit, f"first frame {bench.starts[0] - t0} cycles after reset or Enable"
    assert await bench.rd(TX_COUNT) == 1
    assert [await bench.rd(a) for a in (ENABLE, USER_FRAME)] == [1, 0]
    # shorter period: restart with Enable
    await bench.wr(PERIOD, 1)
    await bench.wr(ENABLE, 0)
    await bench.wr(ENABLE, 1)
    frames = await bench.frames(4, cycles=5 * TICK)
    for f in frames:
        check_default(f)
    await bench.wr(ENABLE, 0)


@cocotb.test()
async def lldp_user_frame_switch_test(dut):
    """UserFrame toggled at random times while sending: each frame is the
    default or the buffer one, never a mix; the switch takes effect."""
    bench = Bench(dut, seed=11)
    dut.phyReady.value = 1
    await bench.start(user=False)
    if not EN_INIT:
        await bench.wr(ENABLE, 1)
    await bench.frames(1, cycles=TICK)
    dflt = default_frame()
    ref = full_frame()
    assert len(ref) != len(dflt)
    await bench.load(ref)
    await bench.wr(PERIOD, 1)
    await bench.wr(ENABLE, 0)                             # restart: the 30000 ms timer runs
    await bench.wr(ENABLE, 1)
    for k in range(16):
        await bench.wr(USER_FRAME, k % 2)
        await ClockCycles(dut.clk, TICK + bench.rng.randrange(TICK))
    await bench.wr(ENABLE, 0)
    await ClockCycles(dut.clk, TICK)
    assert not bench.sink.errors, bench.sink.errors[:3]
    kinds = []
    for f in bench.sink.frames:
        # port ID subtype: 3 (MAC address) in the default frame, 7 in the builder's
        if f[25] == 3:
            check_default(f)
            kinds.append("d")
        else:
            check_lldp(f, ref)
            kinds.append("u")
    assert "d" in kinds[1:] and "u" in kinds, f"frame kinds {kinds}"
    assert await bench.rd(TX_COUNT) == len(bench.sink.frames)


@cocotb.test()
async def lldp_period_zero_test(dut):
    """PeriodMs = 0: no periodic frames, SendNow still sends one; a non-zero
    period sends right away again."""
    bench = Bench(dut)
    await bench.start()
    ref = full_frame()
    await bench.load(ref)
    await bench.wr(PERIOD, 0)
    await bench.wr(ENABLE, 1)
    await ClockCycles(dut.clk, 4 * TICK)
    assert await bench.rd(TX_COUNT) == 0
    await bench.wr(SEND_NOW, 1)
    check_lldp((await bench.frames(1))[0], ref)
    await ClockCycles(dut.clk, 4 * TICK)
    assert len(bench.sink.frames) == 1 and await bench.rd(TX_COUNT) == 1
    await bench.wr(PERIOD, 2)
    frames = await bench.frames(3, cycles=5 * TICK)
    for f in frames:
        check_lldp(f, ref)
    await bench.wr(ENABLE, 0)


PARAMETER_SWEEP = [
    parameter_case("w8", MAC_BYTES_G=8, CLK_HZ_G=64000),
    parameter_case("w16", MAC_BYTES_G=16, CLK_HZ_G=64000),
    parameter_case("w32", MAC_BYTES_G=32, CLK_HZ_G=64000),
    parameter_case("w64", MAC_BYTES_G=64, CLK_HZ_G=64000),
    parameter_case("w16_quiet", MAC_BYTES_G=16, CLK_HZ_G=64000, EN_INIT_G="'0'"),
]


@pytest.mark.parametrize("parameters", PARAMETER_SWEEP)
def test_LldpEngine(parameters):
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.LldpEngineFlatWrapper",
        parameters=hdl_parameters_from(parameters),
        extra_env=parameters,
        extra_vhdl_sources={"surf": [RTL_PATH, WRAPPER_PATH]},
    )


# --------------------------------------------------------------------------
# The LLDPDU builder of the PyRogue device (no simulator)
# --------------------------------------------------------------------------
def test_LldpEngine_builder():
    mac = mac_bytes(FPGA_MAC)
    frame = full_frame()
    assert frame[:14] == bytes(14)
    pdu = frame[14:]
    expect = (bytes([0x02, 0x07, 4]) + mac +                         # chassis ID, MAC address subtype
              bytes([0x04, 0x06, 7]) + b"qsfp0" +                    # port ID, locally assigned
              bytes([0x06, 0x02, 0, 120]) +                          # TTL
              bytes([0x08, 11]) + b"100G port 0" +                   # port description
              bytes([0x0A, 9]) + b"lldp-test" +                      # system name
              bytes([0x0C, 15]) + b"SURF LldpEngine" +             # system description
              bytes([0x10, 12, 5, 1]) + ip_bytes("10.0.0.10") + bytes([1, 0, 0, 0, 0, 0]) +  # management address
              bytes([0xFE, 4 + len(ORG_INFO), 0x08, 0x00, 0x56, 1]) + ORG_INFO.encode() +  # organizationally specific
              bytes([0, 0]))                                         # end
    assert pdu == expect
    tlvs, end = decode_tlvs(pdu)
    check_lldpdu(tlvs)
    assert end == len(pdu)
    # optional TLVs left out; limits of 802.1AB
    assert builder.lldpdu(mac, "x") == bytes([0x02, 0x07, 4]) + mac + bytes([0x04, 0x02, 7]) + b"x" + \
        bytes([0x06, 0x02, 0, 120, 0, 0])
    with pytest.raises(ValueError):
        builder.lldpdu(mac, "")
    with pytest.raises(ValueError):
        builder.lldpdu(mac, "p", systemDesc="d" * 256)
    with pytest.raises(ValueError):
        builder.lldpFrame(mac, "p", portDesc="a" * 255, systemName="b" * 255)  # over 512 bytes
    # organizationally specific TLV: 9-bit length (info string up to 507 bytes), OUI forms
    org = builder.lldpOrgTlv(0x080056, 0xFF, b"i" * 507)
    assert org[:6] == bytes([0xFF, 0xFF, 0x08, 0x00, 0x56, 0xFF]) and len(org) == 2 + 511
    assert builder.lldpOrgTlv(bytes([8, 0, 0x56]), 0, "") == builder.lldpOrgTlv("08-00-56", 0, b"")
    with pytest.raises(ValueError):
        builder.lldpOrgTlv(ORG_OUI, 1, b"i" * 508)
    with pytest.raises(ValueError):
        builder.lldpOrgTlv(ORG_OUI, 256, b"")
    with pytest.raises(ValueError):
        builder.lldpOrgTlv("08:00", 1, b"")
    assert builder.frameWords(b"\x01\x02\x03\x04\x05") == [0x04030201, 0x05]
    # cross-check with scapy's decoder when available
    try:
        from scapy.contrib import lldp as slldp
        from scapy.layers.l2 import Ether
    except ImportError:
        return
    p = Ether(NEAREST_BRIDGE + mac + b"\x88\xcc" + pdu)
    assert p[slldp.LLDPDUChassisID].subtype == 4 and p[slldp.LLDPDUChassisID].id == FPGA_MAC
    assert p[slldp.LLDPDUPortID].subtype == 7 and p[slldp.LLDPDUPortID].id == b"qsfp0"
    assert p[slldp.LLDPDUTimeToLive].ttl == 120
    assert p[slldp.LLDPDUPortDescription].description == b"100G port 0"
    assert p[slldp.LLDPDUSystemName].system_name == b"lldp-test"
    assert p[slldp.LLDPDUSystemDescription].description == b"SURF LldpEngine"
    m = p[slldp.LLDPDUManagementAddress]
    assert m.management_address_subtype == 1 and m.management_address == ip_bytes("10.0.0.10")
    assert m.interface_numbering_subtype == 1 and m.interface_number == 0 and m.object_id == b""
    o = p[slldp.LLDPDUGenericOrganisationSpecific]
    assert o.org_code == 0x080056 and o.subtype == 1 and o.data == ORG_INFO.encode()
    assert p.haslayer(slldp.LLDPDUEndOfLLDPDU)
