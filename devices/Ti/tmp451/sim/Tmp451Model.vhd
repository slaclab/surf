-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Nominal TMP451 conversion and coherent temperature-read model.
--
-- temperature is unsigned Q8.8 degrees C. Conversion occurs every 10000 clk
-- cycles (100 us at 100 MHz). Startup and synchronous rst use the same POR
-- register defaults; temperature reads remain zero until the first conversion.
-- A high-byte pointer command captures the temperature for later fraction
-- reads. The register read mux and alert comparator model asynchronous device
-- outputs; they do not add clock cycles to the I2C transaction interface.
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
use surf.I2cPkg.all;

entity Tmp451Model is
   port (
      clk         : in    sl;
      rst         : in    sl;
      nack        : in    sl;
      temperature : in    slv(15 downto 0);
      scl         : inout sl;
      sda         : inout sl;
      alertL      : out   sl);
end entity Tmp451Model;

architecture rtl of Tmp451Model is

   constant CONVERSION_CYCLES_C : positive := 10000;

   type RegisterArray is array(0 to 255) of slv(7 downto 0);

   type RegType is record
      registers       : RegisterArray;
      converted       : slv(15 downto 0);
      fractionLatch   : slv(15 downto 0);
      conversionTicks : natural range 0 to CONVERSION_CYCLES_C-1;
   end record RegType;

   -- TI SBOS686A table 3: nonzero power-on defaults at their read addresses.
   constant REG_INIT_C : RegType := (
      registers       => (
         16#04#       => x"08",         -- Conversion rate
         16#05#       => x"55",         -- Local high limit (85 C)
         16#07#       => x"55",         -- Remote high limit (85 C)
         16#19#       => x"6C",         -- Remote THERM limit (108 C)
         16#20#       => x"55",         -- Local THERM limit (85 C)
         16#21#       => x"0A",         -- THERM hysteresis (10 C)
         16#22#       => x"01",         -- Consecutive ALERT
         others       => (others => '0')),
      converted       => x"0000",
      fractionLatch   => x"0000",
      conversionTicks => 0);

   signal r   : RegType := REG_INIT_C;
   signal rin : RegType;

   signal enable  : sl;
   signal pinsIn  : i2c_in_type;
   signal pinsOut : i2c_out_type;

   signal address   : slv(7 downto 0);
   signal writeData : slv(7 downto 0);
   signal readData  : slv(7 downto 0);
   signal command   : sl;
   signal writeByte : sl;

begin

   enable <= not nack;

   -- Open-drain device pins; release the bus when the slave is not driving.
   pinsIn.scl <= to_x01(scl);
   pinsIn.sda <= to_x01(sda);
   scl        <= '0' when pinsOut.scloen = '0' else 'Z';
   sda        <= '0' when pinsOut.sdaoen = '0' else 'Z';

   -- Byte transfers leave register widths, byte ordering and side effects here.
   U_Bus : entity surf.I2cRegSlave
      generic map (
         I2C_ADDR_G      => 16#4C#,
         FILTER_G        => 2,
         ADDR_SIZE_G     => 1,
         DATA_SIZE_G     => 1,
         ADDR_AUTO_INC_G => false)
      port map (
         sRst      => rst,              -- [in]
         clk       => clk,              -- [in]
         addr      => address,          -- [out]
         wrEn      => writeByte,        -- [out]
         wrData    => writeData,        -- [out]
         rdEn      => open,             -- [out]
         rdData    => readData,         -- [in]
         i2ci      => pinsIn,           -- [in]
         i2co      => pinsOut,          -- [out]
         enable    => enable,           -- [in]
         addrValid => command,          -- [out]
         txnStart  => open,             -- [out]
         byteIndex => open);            -- [out]

   -- The device read mux and alert pin are continuous functions of the
   -- retained register state; no additional I2C handshake cycle is introduced.
   readout : process (all) is
      variable registerAddress : natural;
      variable data            : slv(7 downto 0);
      variable alert           : sl;
   begin
      alert := '1';
      if unsigned(r.converted(15 downto 8)) > unsigned(r.registers(5)) and r.registers(3)(7) = '0' then
         alert := '0';
      end if;

      registerAddress := to_integer(unsigned(address));
      data            := r.registers(registerAddress);
      case registerAddress is
         when 0 | 1 =>
            data := r.fractionLatch(15 downto 8);
         when 16#10# | 16#15# =>
            data := r.fractionLatch(7 downto 4) & "0000";
         when 2 =>
            data := "0" & not alert & "000000";
         when 16#FE# =>
            data := x"55";
         when others =>
            null;
      end case;

      readData <= data;
      alertL   <= alert;
   end process readout;

   comb : process (all) is
      variable v               : RegType;
      variable registerAddress : natural;
   begin
      v := r;

      v.conversionTicks := (r.conversionTicks+1) mod CONVERSION_CYCLES_C;
      if r.conversionTicks = CONVERSION_CYCLES_C-1 and r.registers(3)(6) = '0' then
         v.converted := temperature;
         if r.registers(3)(2) = '1' then
            v.converted := slv(unsigned(temperature)+16#4000#);
         end if;
      end if;

      registerAddress := to_integer(unsigned(address));
      if command = '1' and (registerAddress = 0 or registerAddress = 1) then
         v.fractionLatch := r.converted;
      end if;

      if writeByte = '1' then
         if registerAddress >= 9 and registerAddress <= 15 then
            v.registers(registerAddress-6) := writeData;
         else
            v.registers(registerAddress) := writeData;
         end if;
      end if;

      if rst = '1' then
         v := REG_INIT_C;
      end if;

      rin <= v;
   end process comb;

   seq : process (clk) is
   begin
      if rising_edge(clk) then
         r <= rin;
      end if;
   end process seq;

end architecture rtl;
