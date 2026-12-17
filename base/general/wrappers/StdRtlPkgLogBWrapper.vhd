-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Constant adapter for the StdRtlPkg logB ceiling-log function.
--
-- Evaluates logB(base, number) at elaboration for a fixed table of
-- (base, number) pairs and flattens the table and its results into 16-bit
-- lanes so cocotb can check every case against an exact integer oracle.
-- Lane i occupies bits 16*i+15 downto 16*i of each output. No clocks or state.
-- A concurrent assertion covers the integer'high boundary, which is too wide
-- for a lane.
-------------------------------------------------------------------------------
-- This file is part of 'SLAC Firmware Standard Library'.
-- It is subject to the license terms in the LICENSE.txt file found in the
-- top-level directory of this distribution and at:
--    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
-- No part of 'SLAC Firmware Standard Library', including this file,
-- may be copied, modified, propagated, or distributed except according to
-- the terms contained in the LICENSE.txt file.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;

library surf;
use surf.StdRtlPkg.all;

entity StdRtlPkgLogBWrapper is
   port (
      -- Sixteen 16-bit lanes: base, number and logB(base, number) per lane
      baseFlat   : out slv(255 downto 0);
      numberFlat : out slv(255 downto 0);
      resultFlat : out slv(255 downto 0));
end entity StdRtlPkgLogBWrapper;

architecture mapping of StdRtlPkgLogBWrapper is

   constant LANE_WIDTH_C : positive := 16;
   constant TABLE_SIZE_C : positive := baseFlat'length/LANE_WIDTH_C;

   -- Fixed (base, number) table: the number <= base boundary, exact powers,
   -- the documented logB(3, 8) example, and inputs where number/base drops a
   -- remainder at one or more recursion steps. The constrained ranges make a
   -- table length that disagrees with the port width an elaboration error.
   constant BASE_C : NaturalArray(0 to TABLE_SIZE_C-1) := (
      2, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3, 7, 10, 10, 10, 16);
   constant NUMBER_C : NaturalArray(0 to TABLE_SIZE_C-1) := (
      1, 2, 3, 5, 8, 9, 1025, 2, 8, 9, 10, 50, 100, 101, 1001, 257);

begin

   -- Upper boundary, which does not fit a 16-bit lane: rounding the quotient up
   -- must not overflow when number is integer'high
   assert logB(integer'high/2 + 1, integer'high) = 2
      report "logB failed at integer'high"
      severity failure;

   GEN_LANE : for i in 0 to TABLE_SIZE_C-1 generate
      baseFlat(LANE_WIDTH_C*i+LANE_WIDTH_C-1 downto LANE_WIDTH_C*i)   <= toSlv(BASE_C(i), LANE_WIDTH_C);
      numberFlat(LANE_WIDTH_C*i+LANE_WIDTH_C-1 downto LANE_WIDTH_C*i) <= toSlv(NUMBER_C(i), LANE_WIDTH_C);
      resultFlat(LANE_WIDTH_C*i+LANE_WIDTH_C-1 downto LANE_WIDTH_C*i) <= toSlv(logB(BASE_C(i), NUMBER_C(i)), LANE_WIDTH_C);
   end generate GEN_LANE;

end architecture mapping;
