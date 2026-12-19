##############################################################################
## This file is part of 'SLAC Firmware Standard Library'.
## It is subject to the license terms in the LICENSE.txt file found in the
## top-level directory of this distribution and at:
##    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
## No part of 'SLAC Firmware Standard Library', including this file,
## may be copied, modified, propagated, or distributed except according to
## the terms contained in the LICENSE.txt file.
##############################################################################

from __future__ import annotations

import ipaddress
import random
from collections import deque

import cocotb
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time


def mac_bytes(mac: str) -> bytes:
    return bytes(int(x, 16) for x in mac.split(":"))


def ip_bytes(ip: str) -> bytes:
    return ipaddress.IPv4Address(ip).packed


class FrameSink:
    """Collects frames from <prefix>TValid/TData/TKeep/TLast; ready drops
    randomly with p_stall. Records an error for a gap inside a frame when
    no_gaps, and for a wrong <prefix>Sof flag when the port exists."""

    def __init__(self, dut, clk, prefix: str, width: int, p_stall: float = 0.0, no_gaps: bool = False,
                 rng: random.Random | None = None):
        self.clk, self.width = clk, width
        self.valid = getattr(dut, f"{prefix}TValid")
        self.data = getattr(dut, f"{prefix}TData")
        self.keep = getattr(dut, f"{prefix}TKeep")
        self.last = getattr(dut, f"{prefix}TLast")
        self.ready = getattr(dut, f"{prefix}TReady")
        self.sof = getattr(dut, f"{prefix}Sof", None)
        self.rst = getattr(dut, "rst", None)
        self.p_stall, self.no_gaps = p_stall, no_gaps
        self.rng = rng or random.Random(2)
        self.frames: deque = deque()
        self.errors: list[str] = []
        self.ready.value = 1
        self.task = cocotb.start_soon(self._run())

    def _valid(self) -> int:
        try:
            return int(self.valid.value)
        except ValueError:
            return 0

    async def _run(self):
        """Lifetime agent: collects frames until the bench ends."""
        cur = bytearray()
        busy = False
        rdy = 1
        while True:
            if not busy and not self._valid():
                await RisingEdge(self.valid)
            await RisingEdge(self.clk)
            if self.rst is not None and int(self.rst.value):
                # in reset: what was on the way (the end of an earlier test) is no frame
                cur, busy = bytearray(), False
                continue
            valid = self._valid()
            if busy and self.no_gaps and not valid:
                self.errors.append(f"gap inside a frame at {get_sim_time('ns'):.1f} ns after {len(cur)} bytes")
            if valid and rdy:
                n = bin(int(self.keep.value)).count("1")
                if self.sof is not None and int(self.sof.value) != int(not busy):
                    self.errors.append(f"SOF {int(self.sof.value)} on a {'middle' if busy else 'first'} beat at "
                                       f"{get_sim_time('ns'):.1f} ns")
                cur += int(self.data.value).to_bytes(self.width, "little")[:n]
                busy = True
                if int(self.last.value):
                    self.frames.append(bytes(cur))
                    cur = bytearray()
                    busy = False
            rdy = int(not (self.p_stall and self.rng.random() < self.p_stall))
            self.ready.value = rdy
