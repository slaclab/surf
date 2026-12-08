-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Pin-level connection fixture for the PAC1954 simulation model.
--
-- The test drives open-drain SCL/SDA and synchronous clk/rst. Resolved bus
-- pins are normalized for cocotb; the two PAC instances have distinct stimulus.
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

entity Pac1954ModelWrapper is
   port (
      clk         : in  sl;
      rst         : in  sl;
      nack        : in  sl;
      sampleValue : in  slv(15 downto 0);
      sclDrive    : in  sl;
      sdaDrive    : in  sl;
      sclSense    : out sl;
      sdaSense    : out sl);
end entity Pac1954ModelWrapper;

architecture rtl of Pac1954ModelWrapper is

   signal scl : sl;
   signal sda : sl;

begin

   -- Pull-ups and open-drain master drive, normalized only on observation.
   scl      <= '0' when sclDrive = '0' else 'H';
   sda      <= '0' when sdaDrive = '0' else 'H';
   sclSense <= to_x01(scl);
   sdaSense <= to_x01(sda);

   U_Pac : entity surf.Pac1954Model
      port map (
         clk         => clk,            -- [in]
         rst         => rst,            -- [in]
         nack        => nack,           -- [in]
         sampleValue => sampleValue,    -- [in]
         scl         => scl,            -- [inout]
         sda         => sda);           -- [inout]

   U_PacOther : entity surf.Pac1954Model
      generic map (
         ADDRESS_G => 16#11#)
      port map (
         clk         => clk,            -- [in]
         rst         => rst,            -- [in]
         nack        => nack,           -- [in]
         sampleValue => x"5678",        -- [in]
         scl         => scl,            -- [inout]
         sda         => sda);           -- [inout]

end architecture rtl;
