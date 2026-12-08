-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: AXI and open-drain pin wrapper for register-table regression.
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
use surf.AxiLitePkg.all;
use surf.I2cPkg.all;
use surf.Pac1954Pkg.all;

entity I2cRegTableTb is
   generic (
      DEVICE_COUNT_G     : positive range 1 to 4 := 4;
      SINGLE_ADDR_SIZE_G : positive              := 8;
      SINGLE_TABLE_G     : boolean               := false);
   port (
      S_AXI_ACLK    : in  std_logic;
      S_AXI_ARESETN : in  std_logic;
      S_AXI_AWADDR  : in  std_logic_vector(31 downto 0);
      S_AXI_AWPROT  : in  std_logic_vector(2 downto 0);
      S_AXI_AWVALID : in  std_logic;
      S_AXI_AWREADY : out std_logic;
      S_AXI_WDATA   : in  std_logic_vector(31 downto 0);
      S_AXI_WSTRB   : in  std_logic_vector(3 downto 0);
      S_AXI_WVALID  : in  std_logic;
      S_AXI_WREADY  : out std_logic;
      S_AXI_BRESP   : out std_logic_vector(1 downto 0);
      S_AXI_BVALID  : out std_logic;
      S_AXI_BREADY  : in  std_logic;
      S_AXI_ARADDR  : in  std_logic_vector(31 downto 0);
      S_AXI_ARPROT  : in  std_logic_vector(2 downto 0);
      S_AXI_ARVALID : in  std_logic;
      S_AXI_ARREADY : out std_logic;
      S_AXI_RDATA   : out std_logic_vector(31 downto 0);
      S_AXI_RRESP   : out std_logic_vector(1 downto 0);
      S_AXI_RVALID  : out std_logic;
      S_AXI_RREADY  : in  std_logic;
      peerSda       : in  sl := '1';
      peerScl       : in  sl := '1';
      scl           : out sl;
      sda           : out sl);
end entity I2cRegTableTb;

architecture rtl of I2cRegTableTb is

   function testTable return I2cAxiLiteRegTable is
      variable ret : I2cAxiLiteRegTable := PAC1954_REG_TABLE_C;
   begin
      -- Synthetic entry exercises generic four-byte writes; PAC has none.
      ret(16#70#) := (true, true, 4, false);
      return ret;
   end function;

   constant FULL_DEVICE_MAP_C : I2cAxiLiteDevArray(0 to 3) := (
      0 => MakeI2cAxiLiteDevType("1101111", 8, 8, '0', '1'),
      1 => MakeI2cAxiLiteDevType("1101010", 8, 8, '0', '1'),
      2 => MakeI2cAxiLiteDevType("0010000", 32, 8, '1', '1'),
      3 => MakeI2cAxiLiteDevType("0010001", 32, 8, '1', '1'));

   function deviceMap return I2cAxiLiteDevArray is
      variable ret : I2cAxiLiteDevArray(0 to DEVICE_COUNT_G-1) := FULL_DEVICE_MAP_C(0 to DEVICE_COUNT_G-1);
   begin
      if DEVICE_COUNT_G = 1 then
         ret(0) := MakeI2cAxiLiteDevType("0010000", ite(SINGLE_TABLE_G, 32, 8), SINGLE_ADDR_SIZE_G, '1', '1');
      end if;
      return ret;
   end function;

   function tableEnable return BooleanArray is
      constant FULL_ENABLE_C : BooleanArray(0 to 3)                := (false, false, true, true);
      variable ret           : BooleanArray(0 to DEVICE_COUNT_G-1) := FULL_ENABLE_C(0 to DEVICE_COUNT_G-1);
   begin
      if DEVICE_COUNT_G = 1 then
         ret(0) := SINGLE_TABLE_G;
      end if;
      return ret;
   end function;

   constant DEVICE_MAP_C   : I2cAxiLiteDevArray(0 to DEVICE_COUNT_G-1) := deviceMap;
   constant REG_TABLE_EN_C : BooleanArray(DEVICE_MAP_C'range)          := tableEnable;
   constant FULL_TABLE_C : I2cAxiLiteRegTableArray(0 to 3) := (
      3      => testTable,
      others => PAC1954_REG_TABLE_C);
   constant REG_TABLE_C : I2cAxiLiteRegTableArray(DEVICE_MAP_C'range) := FULL_TABLE_C(DEVICE_MAP_C'range);

   signal clk  : sl;
   signal rst  : sl;
   signal wm   : AxiLiteWriteMasterType;
   signal ws   : AxiLiteWriteSlaveType;
   signal rm   : AxiLiteReadMasterType;
   signal rs   : AxiLiteReadSlaveType;
   signal i2ci : i2c_in_type;
   signal i2co : i2c_out_type;

begin

   U_Axi : entity surf.SlaveAxiLiteIpIntegrator
      generic map (
         ADDR_WIDTH => 32, HAS_WSTRB => 1, EN_ERROR_RESP => true)
      port map (
         S_AXI_ACLK      => S_AXI_ACLK,
         S_AXI_ARESETN   => S_AXI_ARESETN,
         S_AXI_AWADDR    => S_AXI_AWADDR,
         S_AXI_AWPROT    => S_AXI_AWPROT,
         S_AXI_AWVALID   => S_AXI_AWVALID,
         S_AXI_AWREADY   => S_AXI_AWREADY,
         S_AXI_WDATA     => S_AXI_WDATA,
         S_AXI_WSTRB     => S_AXI_WSTRB,
         S_AXI_WVALID    => S_AXI_WVALID,
         S_AXI_WREADY    => S_AXI_WREADY,
         S_AXI_BRESP     => S_AXI_BRESP,
         S_AXI_BVALID    => S_AXI_BVALID,
         S_AXI_BREADY    => S_AXI_BREADY,
         S_AXI_ARADDR    => S_AXI_ARADDR,
         S_AXI_ARPROT    => S_AXI_ARPROT,
         S_AXI_ARVALID   => S_AXI_ARVALID,
         S_AXI_ARREADY   => S_AXI_ARREADY,
         S_AXI_RDATA     => S_AXI_RDATA,
         S_AXI_RRESP     => S_AXI_RRESP,
         S_AXI_RVALID    => S_AXI_RVALID,
         S_AXI_RREADY    => S_AXI_RREADY,
         axilClk         => clk,
         axilRst         => rst,
         axilReadMaster  => rm,
         axilReadSlave   => rs,
         axilWriteMaster => wm,
         axilWriteSlave  => ws);

   U_DUT : entity surf.AxiI2cRegMasterCore
      generic map (
         AXI_CLK_FREQ_G  => 10.0E6,
         I2C_SCL_FREQ_G  => 100.0E3,
         I2C_MIN_PULSE_G => 100.0E-9,
         DEVICE_MAP_G    => DEVICE_MAP_C,
         REG_TABLE_EN_G  => REG_TABLE_EN_C,
         REG_TABLE_G     => REG_TABLE_C)
      port map (
         axiClk         => clk,
         axiRst         => rst,
         axiReadMaster  => rm,
         axiReadSlave   => rs,
         axiWriteMaster => wm,
         axiWriteSlave  => ws,
         sel            => open,
         i2ci           => i2ci,
         i2co           => i2co);

   -- Wired-AND open-drain bus, including peer clock stretching.
   i2ci.scl <= peerScl and (i2co.scl or i2co.scloen);
   i2ci.sda <= peerSda and (i2co.sda or i2co.sdaoen);
   scl      <= i2ci.scl;
   sda      <= i2ci.sda;

end architecture rtl;
