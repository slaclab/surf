-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Cocotb wrapper of LldpEngine with flat ports: the beat width
-- (MAC_BYTES_G), the clock frequency (CLK_HZ_G, integer) and EN_INIT_G as
-- scalar generics, the frame stream and the AXI-Lite bus as plain signals.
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
use surf.AxiStreamPkg.all;
use surf.EthMacPkg.all;

entity LldpEngineFlatWrapper is
   generic (
      TPD_G       : time     := 1 ns;
      CLK_HZ_G    : positive := 156250000;
      EN_INIT_G   : sl       := '1';
      MAC_BYTES_G : positive := 16);
   port (
      clk           : in  sl;
      rst           : in  sl;
      localMac      : in  slv(47 downto 0);
      phyReady      : in  sl;
      -- Frames to the MAC
      mMacTValid    : out sl;
      mMacTData     : out slv(8*MAC_BYTES_G-1 downto 0);
      mMacTKeep     : out slv(MAC_BYTES_G-1 downto 0);
      mMacTLast     : out sl;
      mMacSof       : out sl;
      mMacTReady    : in  sl;
      -- AXI-Lite
      S_AXI_AWADDR  : in  slv(31 downto 0);
      S_AXI_AWPROT  : in  slv(2 downto 0);
      S_AXI_AWVALID : in  sl;
      S_AXI_AWREADY : out sl;
      S_AXI_WDATA   : in  slv(31 downto 0);
      S_AXI_WSTRB   : in  slv(3 downto 0);
      S_AXI_WVALID  : in  sl;
      S_AXI_WREADY  : out sl;
      S_AXI_BRESP   : out slv(1 downto 0);
      S_AXI_BVALID  : out sl;
      S_AXI_BREADY  : in  sl;
      S_AXI_ARADDR  : in  slv(31 downto 0);
      S_AXI_ARPROT  : in  slv(2 downto 0);
      S_AXI_ARVALID : in  sl;
      S_AXI_ARREADY : out sl;
      S_AXI_RDATA   : out slv(31 downto 0);
      S_AXI_RRESP   : out slv(1 downto 0);
      S_AXI_RVALID  : out sl;
      S_AXI_RREADY  : in  sl);
end entity LldpEngineFlatWrapper;

architecture mapping of LldpEngineFlatWrapper is

   constant AXIS_CONFIG_C : AxiStreamConfigType := (
      TSTRB_EN_C    => EMAC_AXIS_CONFIG_C.TSTRB_EN_C,
      TDATA_BYTES_C => MAC_BYTES_G,
      TDEST_BITS_C  => EMAC_AXIS_CONFIG_C.TDEST_BITS_C,
      TID_BITS_C    => EMAC_AXIS_CONFIG_C.TID_BITS_C,
      TKEEP_MODE_C  => EMAC_AXIS_CONFIG_C.TKEEP_MODE_C,
      TUSER_BITS_C  => EMAC_AXIS_CONFIG_C.TUSER_BITS_C,
      TUSER_MODE_C  => EMAC_AXIS_CONFIG_C.TUSER_MODE_C);

   signal obLldpMaster : AxiStreamMasterType := AXI_STREAM_MASTER_INIT_C;
   signal obLldpSlave  : AxiStreamSlaveType  := AXI_STREAM_SLAVE_INIT_C;

   signal axilClk         : sl;
   signal axilRst         : sl;
   signal axilReadMaster  : AxiLiteReadMasterType;
   signal axilReadSlave   : AxiLiteReadSlaveType;
   signal axilWriteMaster : AxiLiteWriteMasterType;
   signal axilWriteSlave  : AxiLiteWriteSlaveType;

begin

   -- AXI-Lite shim layer
   U_ShimLayer : entity surf.SlaveAxiLiteIpIntegrator
      generic map (
         EN_ERROR_RESP => true,
         HAS_PROT      => 1,
         HAS_WSTRB     => 1,
         FREQ_HZ       => CLK_HZ_G,
         ADDR_WIDTH    => 32)
      port map (
         S_AXI_ACLK      => clk,
         S_AXI_ARESETN   => not rst,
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
         axilClk         => axilClk,
         axilRst         => axilRst,
         axilReadMaster  => axilReadMaster,
         axilReadSlave   => axilReadSlave,
         axilWriteMaster => axilWriteMaster,
         axilWriteSlave  => axilWriteSlave);

   -- DUT
   U_DUT : entity surf.LldpEngine
      generic map (
         TPD_G         => TPD_G,
         CLK_FREQ_G    => real(CLK_HZ_G),
         EN_INIT_G     => EN_INIT_G,
         AXIS_CONFIG_G => AXIS_CONFIG_C)
      port map (
         localMac        => localMac,
         phyReady        => phyReady,
         obLldpMaster    => obLldpMaster,
         obLldpSlave     => obLldpSlave,
         axilReadMaster  => axilReadMaster,
         axilReadSlave   => axilReadSlave,
         axilWriteMaster => axilWriteMaster,
         axilWriteSlave  => axilWriteSlave,
         clk             => clk,
         rst             => rst);

   -- Output flattening
   mMacTValid         <= obLldpMaster.tValid;
   mMacTData          <= obLldpMaster.tData(8*MAC_BYTES_G-1 downto 0);
   mMacTKeep          <= obLldpMaster.tKeep(MAC_BYTES_G-1 downto 0);
   mMacTLast          <= obLldpMaster.tLast;
   mMacSof            <= axiStreamGetUserBit(AXIS_CONFIG_C, obLldpMaster, EMAC_SOF_BIT_C, 0);
   obLldpSlave.tReady <= mMacTReady;

end mapping;
