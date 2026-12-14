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
# - Sweep: One build. StdRtlPkgLogBWrapper evaluates logB at elaboration for a
#   fixed table of sixteen (base, number) pairs: the number <= base boundary,
#   exact powers, the documented logB(3, 8) example, and inputs whose integer
#   division drops a remainder at one or more recursion steps.
# - Stimulus: None. The wrapper has no inputs; the table and its results are
#   constants flattened into 16-bit lanes.
# - Checks: Each lane result equals the smallest k >= 1 with base**k >= number,
#   computed with exact Python integers rather than floating-point logarithms.
#   The table read back from the DUT must contain the remainder-dropping cases
#   so a degenerate table cannot pass vacuously, and every base must be >= 2.
#   The wrapper also asserts logB(integer'high/2 + 1, integer'high) = 2, a
#   boundary too wide for a lane; an overflow or wrong result there stops the
#   simulation and fails this test.
# - Timing: Combinational constants, sampled once after one nanosecond.

import cocotb
from cocotb.triggers import Timer

from tests.common.regression_utils import run_surf_vhdl_test

# Lane layout of the wrapper's flat outputs: lane i is bits 16*i+15 downto 16*i.
LANE_WIDTH = 16

# Pairs the wrapper table must contain: the documented example plus inputs
# where a truncating number/base recursion under-reports the ceiling.
REQUIRED_PAIRS = {(3, 8), (2, 5), (2, 9), (3, 10), (10, 101)}


def ceil_log(base, number):
    """Smallest k >= 1 such that base**k >= number, using exact integers.

    Matches the logB contract: number <= base returns 1, an exact power returns
    its exponent, and anything between two powers rounds up.
    """
    k = 1
    while base**k < number:
        k += 1
    return k


def lanes(flat, count):
    mask = (1 << LANE_WIDTH) - 1
    return [(flat >> (LANE_WIDTH*i)) & mask for i in range(count)]


@cocotb.test()
async def logb_table(dut):
    # The outputs are constants; wait once so the initial assignments settle.
    await Timer(1, unit="ns")
    count = len(dut.resultFlat) // LANE_WIDTH
    bases = lanes(int(dut.baseFlat.value), count)
    numbers = lanes(int(dut.numberFlat.value), count)
    results = lanes(int(dut.resultFlat.value), count)

    # Guard against a degenerate table before trusting the per-lane oracle.
    pairs = list(zip(bases, numbers))
    missing = REQUIRED_PAIRS - set(pairs)
    assert not missing, f"wrapper table is missing cases {sorted(missing)}"
    assert all(base >= 2 for base in bases), f"logB oracle requires base >= 2, table bases {bases}"

    # Compare every lane and report all mismatches together.
    mismatches = []
    for lane, ((base, number), result) in enumerate(zip(pairs, results)):
        expected = ceil_log(base, number)
        if result != expected:
            mismatches.append(f"lane {lane}: logB({base}, {number}) = {result}, expected {expected}")
    assert not mismatches, "\n".join(mismatches)


def test_StdRtlPkgLogB():
    run_surf_vhdl_test(
        test_file=__file__,
        toplevel="surf.stdrtlpkglogbwrapper",
        extra_vhdl_sources={
            "surf": ["base/general/wrappers/StdRtlPkgLogBWrapper.vhd"],
        },
    )
