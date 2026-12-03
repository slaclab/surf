-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: PAC1954 register access policy (DS20006539F, Table 7-1)
-------------------------------------------------------------------------------
-- This file is part of 'SLAC Firmware Standard Library'.
-- It is subject to the license terms in the LICENSE.txt file found in the
-- top-level directory of this distribution and at:
--    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
-- No part of 'SLAC Firmware Standard Library', including this file,
-- may be copied, modified, propagated, or distributed except according to
-- the terms contained in the LICENSE.txt file.
-------------------------------------------------------------------------------

library surf;
use surf.I2cPkg.all;

package Pac1954Pkg is

   constant PAC1954_REG_TABLE_C : I2cAxiLiteRegTable := (
      16#00# | 16#1F# => (
         readEnable  => false,
         writeEnable => true,
         dataBytes   => 1,
         sendByte    => true),  -- REFRESH / REFRESH_V
      16#01# | 16#1D# | 16#29# => (
         readEnable  => true,
         writeEnable => true,
         dataBytes   => 2,
         sendByte    => false),
      16#02# => (
         readEnable  => true,
         writeEnable => false,
         dataBytes   => 4,
         sendByte    => false),  -- ACC_COUNT
      16#07# to 16#16# => (
         readEnable  => true,
         writeEnable => false,
         dataBytes   => 2,
         sendByte    => false),  -- VBUS/VSENSE/averages
      16#17# to 16#1A# => (
         readEnable  => true,
         writeEnable => false,
         dataBytes   => 4,
         sendByte    => false),  -- VPOWER
      16#1C# | 16#20# | 16#25# => (
         readEnable  => true,
         writeEnable => true,
         dataBytes   => 1,
         sendByte    => false),
      16#21# to 16#24# => (
         readEnable  => true,
         writeEnable => false,
         dataBytes   => 2,
         sendByte    => false),
      16#26# => (
         readEnable  => true,
         writeEnable => false,
         dataBytes   => 3,
         sendByte    => false),  -- ALERT_STATUS (read clears)
      16#27# to 16#28# => (
         readEnable  => true,
         writeEnable => true,
         dataBytes   => 3,
         sendByte    => false),
      16#30# to 16#37# => (
         readEnable  => true,
         writeEnable => true,
         dataBytes   => 2,
         sendByte    => false),
      16#38# to 16#3B# => (
         readEnable  => true,
         writeEnable => true,
         dataBytes   => 3,
         sendByte    => false),
      16#3C# to 16#43# => (
         readEnable  => true,
         writeEnable => true,
         dataBytes   => 2,
         sendByte    => false),
      16#44# to 16#48# => (
         readEnable  => true,
         writeEnable => true,
         dataBytes   => 1,
         sendByte    => false),
      16#49# => (
         readEnable  => true,
         writeEnable => true,
         dataBytes   => 3,
         sendByte    => false),
      16#4A# to 16#4B# => (
         readEnable  => true,
         writeEnable => false,
         dataBytes   => 1,
         sendByte    => false),
      16#FD# to 16#FF# => (
         readEnable  => true,
         writeEnable => false,
         dataBytes   => 1,
         sendByte    => false),
      -- Seven-byte accumulators and general-call REFRESH_G are unsupported.
      others => I2C_AXIL_REG_DISABLED_C);

end package Pac1954Pkg;
