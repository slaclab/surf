-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: cocotb wrapper exposing the DspFixedPkg functions on ports.
--              Combinational: the outputs follow a, b, n and rndMode. The
--              range constants are evaluated at elaboration.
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
use ieee.numeric_std.all;

library surf;
use surf.StdRtlPkg.all;
use surf.DspFixedPkg.all;

entity DspFixedPkgTestWrapper is
   port (
      a             : in  slv(15 downto 0);
      b             : in  slv(15 downto 0);
      n             : in  slv(4 downto 0);
      rndMode       : in  slv(2 downto 0);   -- RoundModeType'pos
      -- absMag(a), absSat(a), negSat(a)
      absMagOut     : out slv(16 downto 0);
      absSatOut     : out slv(15 downto 0);
      negSatOut     : out slv(15 downto 0);
      -- saturate(a, 8), inRange(a, 8)
      satS          : out slv(7 downto 0);
      satU          : out slv(7 downto 0);
      inRangeS      : out sl;
      inRangeU      : out sl;
      -- shiftRightRound(a, n, rndMode), shiftLeftSat(a, n), rescale(a, n, 8, rndMode)
      shrS          : out slv(15 downto 0);
      shrU          : out slv(15 downto 0);
      shlSatS       : out slv(15 downto 0);
      shlSatU       : out slv(15 downto 0);
      rescaleS      : out slv(7 downto 0);
      rescaleU      : out slv(7 downto 0);
      -- addSat/subSat(a, b), addSat(a, b(7 downto 0))
      addSatS       : out slv(15 downto 0);
      subSatS       : out slv(15 downto 0);
      addSatU       : out slv(15 downto 0);
      subSatU       : out slv(15 downto 0);
      addSatMix     : out slv(15 downto 0);
      -- clamp(a, -1000, 1000) and clamp(a, 100, 60000)
      clampS        : out slv(15 downto 0);
      clampU        : out slv(15 downto 0);
      -- magL1(a, b), magLinf(a, b)
      magL1Out      : out slv(16 downto 0);
      magLinfOut    : out slv(16 downto 0);
      -- Range constants
      maxS8         : out slv(7 downto 0);   -- maxSigned(8)   = 0x7F
      minS8         : out slv(7 downto 0);   -- minSigned(8)   = 0x80
      maxU8         : out slv(7 downto 0));  -- maxUnsigned(8) = 0xFF
end entity DspFixedPkgTestWrapper;

architecture rtl of DspFixedPkgTestWrapper is

   signal shift : natural range 0 to 31;
   signal mode  : RoundModeType;

begin

   shift <= to_integer(unsigned(n));
   mode  <= RoundModeType'val(clamp(to_integer(unsigned(rndMode)), 0, RoundModeType'pos(RoundModeType'high)));

   absMagOut <= absMag(a);
   absSatOut <= slv(absSat(signed(a)));
   negSatOut <= slv(negSat(signed(a)));

   satS     <= slv(saturate(signed(a), 8));
   satU     <= slv(saturate(unsigned(a), 8));
   inRangeS <= toSl(inRange(signed(a), 8));
   inRangeU <= toSl(inRange(unsigned(a), 8));

   shrS     <= slv(shiftRightRound(signed(a), shift, mode));
   shrU     <= slv(shiftRightRound(unsigned(a), shift, mode));
   shlSatS  <= slv(shiftLeftSat(signed(a), shift));
   shlSatU  <= slv(shiftLeftSat(unsigned(a), shift));
   rescaleS <= slv(rescale(signed(a), shift, 8, mode));
   rescaleU <= slv(rescale(unsigned(a), shift, 8, mode));

   addSatS   <= slv(addSat(signed(a), signed(b)));
   subSatS   <= slv(subSat(signed(a), signed(b)));
   addSatU   <= slv(addSat(unsigned(a), unsigned(b)));
   subSatU   <= slv(subSat(unsigned(a), unsigned(b)));
   addSatMix <= slv(addSat(signed(a), signed(b(7 downto 0))));

   clampS <= slv(clamp(signed(a), to_signed(-1000, 16), to_signed(1000, 16)));
   clampU <= slv(clamp(unsigned(a), to_unsigned(100, 16), to_unsigned(60000, 16)));

   magL1Out   <= slv(magL1(signed(a), signed(b)));
   magLinfOut <= slv(magLinf(signed(a), signed(b)));

   maxS8 <= slv(maxSigned(8));
   minS8 <= slv(minSigned(8));
   maxU8 <= slv(maxUnsigned(8));

end architecture rtl;
