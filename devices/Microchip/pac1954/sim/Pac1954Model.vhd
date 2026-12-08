-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Functional PAC1954 register and snapshot model.
--
-- The I2C adapter supplies byte events in clk; startup and synchronous rst use
-- the same POR register defaults. REFRESH/REFRESH_V snapshot deterministic codes.
-- The sample counter advances every 10000 clk cycles (100 us at 100 MHz).
-- Register widths follow DS20006539 table 7-1; seven-byte accumulators and
-- SMBus block mode are excluded. Reads are combinational to supply the next
-- wire byte without adding device latency to the serial model.
-- Reference: https://ww1.microchip.com/downloads/aemDocuments/documents/APID/ProductDocuments/DataSheets/PAC1951-2-3-4-Single-Multi-Channel-Power-Monitor-with-Accumulator-32V-Full-Scale-Range-DS20006539.pdf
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

entity Pac1954Model is
   generic (
      ADDRESS_G : natural := 16#10#);
   port (
      clk         : in    sl;
      rst         : in    sl;
      nack        : in    sl;
      sampleValue : in    slv(15 downto 0);
      scl         : inout sl;
      sda         : inout sl);
end entity Pac1954Model;

architecture rtl of Pac1954Model is

   constant SAMPLE_CYCLES_C : positive := 10000;

   type RegisterArray is array(0 to 255) of slv(31 downto 0);

   type RegType is record
      registers   : RegisterArray;
      sampleTicks : natural range 0 to SAMPLE_CYCLES_C-1;
      sampleCount : unsigned(31 downto 0);
   end record RegType;

   -- DS20006539F table 7-1 and register 7-37 part-specific list: PAC1954-1.
   constant REG_INIT_C : RegType := (
      registers   => (
         16#01#   => x"00000700",       -- CTRL
         16#1C#   => x"00000010",       -- SMBUS_SETTINGS
         16#21#   => x"00000700",       -- CTRL_ACT
         16#23#   => x"00000700",       -- CTRL_LAT
         16#29#   => x"00005540",       -- ACC_FULLNESS_LIMITS
         16#FD#   => x"0000007B",       -- PRODUCT_ID
         16#FE#   => x"00000054",       -- MANUFACTURER_ID
         16#FF#   => x"00000002",       -- REVISION_ID
         others   => (others => '0')),
      sampleTicks => 0,
      sampleCount => (others => '0'));

   signal r   : RegType := REG_INIT_C;
   signal rin : RegType;

   signal enable  : sl;
   signal pinsIn  : i2c_in_type;
   signal pinsOut : i2c_out_type;

   signal address   : slv(7 downto 0);
   signal writeData : slv(7 downto 0);
   signal readData  : slv(7 downto 0);
   signal byteIndex : natural range 0 to 7;
   signal command   : sl;
   signal writeByte : sl;
   signal readByte  : sl;

   function registerBytes(registerAddress : natural) return positive is
   begin
      case registerAddress is
         when 2 | 16#17# to 16#1A# =>
            return 4;
         when 16#26# to 16#28# | 16#38# to 16#3B# | 16#49# =>
            return 3;
         when 1 | 7 to 16#16# | 16#1D# | 16#21# to 16#24# | 16#29# | 16#30# to 16#37# | 16#3C# to 16#43# =>
            return 2;
         when others =>
            return 1;
      end case;
   end function;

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
         I2C_ADDR_G      => ADDRESS_G,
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
         rdEn      => readByte,         -- [out]
         rdData    => readData,         -- [in]
         i2ci      => pinsIn,           -- [in]
         i2co      => pinsOut,          -- [out]
         enable    => enable,           -- [in]
         addrValid => command,          -- [out]
         txnStart  => open,             -- [out]
         byteIndex => byteIndex);       -- [out]

   -- Continuous byte selection models the device register read path.
   readout : process (all) is
      variable data            : slv(7 downto 0);
      variable registerAddress : natural;
      variable byteShift       : natural;
   begin
      registerAddress := to_integer(unsigned(address));
      byteShift       := 8*(registerBytes(registerAddress)-1-(byteIndex mod registerBytes(registerAddress)));
      data            := r.registers(registerAddress)(byteShift+7 downto byteShift);
      readData        <= data;
   end process readout;

   comb : process (all) is
      variable v               : RegType;
      variable registerAddress : natural;
      variable byteShift       : natural;
   begin
      v := r;

      registerAddress := to_integer(unsigned(address));
      byteShift       := 8*(registerBytes(registerAddress)-1-(byteIndex mod registerBytes(registerAddress)));

      v.sampleTicks := (r.sampleTicks+1) mod SAMPLE_CYCLES_C;
      if r.sampleTicks = SAMPLE_CYCLES_C-1 then
         v.sampleCount := r.sampleCount+1;
      end if;

      if writeByte = '1' and (
         registerAddress = 1 or registerAddress = 16#1C# or
         registerAddress = 16#1D# or registerAddress = 16#20# or
         registerAddress = 16#25# or registerAddress = 16#27# or
         registerAddress = 16#28# or registerAddress = 16#29# or
         (registerAddress >= 16#30# and registerAddress <= 16#49#)) then
         v.registers(registerAddress)(byteShift+7 downto byteShift) := writeData;
      end if;

      if command = '1' and (registerAddress = 0 or registerAddress = 16#1F#) then
         for i in 7 to 16#16# loop
            v.registers(i) := x"0000" & slv(unsigned(sampleValue)+to_unsigned((i-7) mod 4, 16));
         end loop;
         for i in 16#17# to 16#1A# loop
            v.registers(i) := sampleValue & x"0000";
         end loop;
         -- Latched configuration captures the previous active snapshot.
         v.registers(16#23#) := r.registers(16#21#);
         v.registers(16#24#) := r.registers(16#22#);
         v.registers(16#4B#) := r.registers(16#4A#);
         v.registers(2)      := slv(r.sampleCount);
         v.registers(16#21#) := r.registers(1);
         v.registers(16#22#) := r.registers(16#1D#);
         v.registers(16#4A#) := r.registers(16#25#);
         if registerAddress = 0 then
            v.sampleCount := (others => '0');
         end if;
         -- Unsigned OV comparator subset, evaluated at the snapshot boundary.
         -- Alert-enable bits use the same layout as ALERT_STATUS (table 7-20).
         for i in 0 to 3 loop
            if r.registers(16#49#)(15-i) = '1' and
               unsigned(sampleValue) > unsigned(r.registers(16#3C#+i)(15 downto 0)) then
               v.registers(16#26#)(15-i) := '1';
            end if;
         end loop;
      end if;

      if readByte = '1' and registerAddress = 16#26# and byteIndex = 2 then
         v.registers(16#26#) := (others => '0');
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
