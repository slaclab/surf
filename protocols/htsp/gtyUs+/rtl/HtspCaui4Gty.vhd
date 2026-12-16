-------------------------------------------------------------------------------
-- Title      : HTSP: https://confluence.slac.stanford.edu/x/pQmODw
-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Wrapper for HTSP Ethernet with GTY-based CAUI4 PHY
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
use ieee.std_logic_arith.all;
use ieee.std_logic_unsigned.all;

library surf;
use surf.StdRtlPkg.all;
use surf.AxiStreamPkg.all;
use surf.AxiLitePkg.all;
use surf.HtspPkg.all;

library unisim;
use unisim.vcomponents.all;

entity HtspCaui4Gty is
   generic (
      TPD_G                 : time                        := 1 ns;
      SIM_SPEEDUP_G         : boolean                     := false;
      ROGUE_SIM_EN_G        : boolean                     := false;
      ROGUE_SIM_SIDEBAND_G  : boolean                     := false;
      ROGUE_SIM_PORT_NUM_G  : natural range 1024 to 49151 := 9000;
      REFCLK_TYPE_G         : string                      := "161MHz";  -- or "156.25MHz"
      -- HTSP Settings
      NUM_VC_G              : integer range 1 to 16       := 4;
      TX_MAX_PAYLOAD_SIZE_G : positive                    := 8192;  -- Must be a multiple of 64B (in units of bytes)
      -- Misc Debug Settings
      LOOPBACK_G            : slv(2 downto 0)             := (others => '0');
      RX_POLARITY_G         : slv(3 downto 0)             := (others => '0');
      TX_POLARITY_G         : slv(3 downto 0)             := (others => '0');
      TX_DIFF_CTRL_G        : Slv5Array(3 downto 0)       := (others => "11000");
      TX_PRE_CURSOR_G       : Slv5Array(3 downto 0)       := (others => "00011");
      TX_POST_CURSOR_G      : Slv5Array(3 downto 0)       := (others => "00011");
      -- AXI-Lite Settings
      AXIL_WRITE_EN_G       : boolean                     := false;  -- Set to false when on remote end of a link
      AXIL_CLK_FREQ_G       : real                        := 156.25E+6;
      -- DRP Settings
      DRP_EN_G              : boolean                     := false;
      AXIL_BASE_ADDR_G      : slv(31 downto 0)            := x"0000_0000");
   port (
      -- Stable Clock and Reset
      stableClk       : in  sl;         -- GT needs a stable clock to "boot up"
      stableRst       : in  sl;
      -- HTSP Clock and Reset
      htspClk         : out sl;
      htspRst         : out sl;
      -- Non VC Rx Signals
      htspRxIn        : in  HtspRxInType                             := HTSP_RX_IN_INIT_C;
      htspRxOut       : out HtspRxOutType;
      -- Non VC Tx Signals
      htspTxIn        : in  HtspTxInType                             := HTSP_TX_IN_INIT_C;
      htspTxOut       : out HtspTxOutType;
      -- Frame Transmit Interface
      htspTxMasters   : in  AxiStreamMasterArray(NUM_VC_G-1 downto 0);
      htspTxSlaves    : out AxiStreamSlaveArray(NUM_VC_G-1 downto 0);
      -- Frame Receive Interface
      htspRxMasters   : out AxiStreamMasterArray(NUM_VC_G-1 downto 0);
      htspRxCtrl      : in  AxiStreamCtrlArray(NUM_VC_G-1 downto 0);
      htspRxSlaves    : in  AxiStreamSlaveArray(NUM_VC_G-1 downto 0) := (others => AXI_STREAM_SLAVE_INIT_C);  -- Simulation Only
      -- AXI-Lite Register Interface (axilClk domain)
      axilClk         : in  sl                                       := '0';
      axilRst         : in  sl                                       := '0';
      axilReadMaster  : in  AxiLiteReadMasterType                    := AXI_LITE_READ_MASTER_INIT_C;
      axilReadSlave   : out AxiLiteReadSlaveType;
      axilWriteMaster : in  AxiLiteWriteMasterType                   := AXI_LITE_WRITE_MASTER_INIT_C;
      axilWriteSlave  : out AxiLiteWriteSlaveType;
      -- Ethernet MAC
      localMac        : in  slv(47 downto 0)                         := x"01_02_03_56_44_00";  -- 00:44:56:03:02:01
      -- GT Ports
      gtRefClkP       : in  sl;
      gtRefClkN       : in  sl;
      gtRefClkOut     : out sl;
      gtRxP           : in  slv(3 downto 0);
      gtRxN           : in  slv(3 downto 0);
      gtTxP           : out slv(3 downto 0);
      gtTxN           : out slv(3 downto 0));

end HtspCaui4Gty;

architecture mapping of HtspCaui4Gty is

   signal phyClk     : sl;
   signal phyRst     : sl;
   signal phyUsrRst  : sl;
   signal htspRefClk : sl;

   signal phyRxMaster     : AxiStreamMasterType := AXI_STREAM_MASTER_INIT_C;
   signal phyRxMasterReg0 : AxiStreamMasterType := AXI_STREAM_MASTER_INIT_C;
   signal phyRxMasterReg1 : AxiStreamMasterType := AXI_STREAM_MASTER_INIT_C;

   signal phyTxMaster : AxiStreamMasterType;
   signal phyTxSlave  : AxiStreamSlaveType;

   signal loopback     : slv(2 downto 0);
   signal rxPolarity   : slv(3 downto 0);
   signal txPolarity   : slv(3 downto 0);
   signal txDiffCtrl   : Slv5Array(3 downto 0);
   signal txPreCursor  : Slv5Array(3 downto 0);
   signal txPostCursor : Slv5Array(3 downto 0);

   signal stableReset : sl;
   signal phyReady    : sl;

   signal rxFecCorInc   : sl;
   signal rxFecUnCorInc : sl;

   -- DRP signals
   signal gtDrpAddr      : Slv10Array(3 downto 0) := (others => (others => '0'));
   signal gtDrpDi        : Slv16Array(3 downto 0) := (others => (others => '0'));
   signal gtDrpDo        : Slv16Array(3 downto 0) := (others => (others => '0'));
   signal gtDrpEn        : slv(3 downto 0)        := (others => '0');
   signal gtDrpWe        : slv(3 downto 0)        := (others => '0');
   signal gtDrpRdy       : slv(3 downto 0)        := (others => '0');
   signal common0DrpAddr : slv(15 downto 0)       := (others => '0');
   signal common0DrpDi   : slv(15 downto 0)       := (others => '0');
   signal common0DrpDo   : slv(15 downto 0)       := (others => '0');
   signal common0DrpEn   : sl                     := '0';
   signal common0DrpWe   : sl                     := '0';
   signal common0DrpRdy  : sl                     := '0';
   signal coreDrpAddr    : slv(9 downto 0)        := (others => '0');  -- Upper 2 bits always '0' (ADDR_WIDTH_G=8)
   signal coreDrpDi      : slv(15 downto 0)       := (others => '0');
   signal coreDrpDo      : slv(15 downto 0)       := (others => '0');
   signal coreDrpEn      : sl                     := '0';
   signal coreDrpWe      : sl                     := '0';
   signal coreDrpRdy     : sl                     := '0';

   -- AXI-Lite signals for HtspCore (intermediated when DRP_EN_G=true)
   signal coreAxilReadMaster  : AxiLiteReadMasterType  := AXI_LITE_READ_MASTER_INIT_C;
   signal coreAxilReadSlave   : AxiLiteReadSlaveType   := AXI_LITE_READ_SLAVE_EMPTY_DECERR_C;
   signal coreAxilWriteMaster : AxiLiteWriteMasterType := AXI_LITE_WRITE_MASTER_INIT_C;
   signal coreAxilWriteSlave  : AxiLiteWriteSlaveType  := AXI_LITE_WRITE_SLAVE_EMPTY_DECERR_C;

   -- Eye scan reset signal
   signal gtEyeScanReset    : slv(3 downto 0) := (others => '0');
   signal eyeScanCtrlRegOut : slv(31 downto 0) := (others => '0');

   -- Internal crossbar signals (used when DRP_EN_G=true)
   constant DRP_NUM_AXIL_C : natural := 8;
   constant DRP_AXIL_CFG_C : AxiLiteCrossbarMasterConfigArray(DRP_NUM_AXIL_C-1 downto 0) := (
      0 => (baseAddr => AXIL_BASE_ADDR_G(31 downto 15) & "000" & x"000", addrBits => 13, connectivity => x"FFFF"),  -- HtspCore (8KB)
      1 => (baseAddr => AXIL_BASE_ADDR_G(31 downto 15) & "010" & x"000", addrBits => 12, connectivity => x"FFFF"),  -- GT0 DRP
      2 => (baseAddr => AXIL_BASE_ADDR_G(31 downto 15) & "011" & x"000", addrBits => 12, connectivity => x"FFFF"),  -- GT1 DRP
      3 => (baseAddr => AXIL_BASE_ADDR_G(31 downto 15) & "100" & x"000", addrBits => 12, connectivity => x"FFFF"),  -- GT2 DRP
      4 => (baseAddr => AXIL_BASE_ADDR_G(31 downto 15) & "101" & x"000", addrBits => 12, connectivity => x"FFFF"),  -- GT3 DRP
      5 => (baseAddr => AXIL_BASE_ADDR_G(31 downto 15) & "110" & x"000", addrBits => 12, connectivity => x"FFFF"),  -- Common0 DRP
      6 => (baseAddr => AXIL_BASE_ADDR_G(31 downto 15) & "11100" & "0000000000", addrBits => 10, connectivity => x"FFFF"),  -- Core DRP (1KB) @ 0x7000
      7 => (baseAddr => AXIL_BASE_ADDR_G(31 downto 15) & "11101" & "0000000000", addrBits => 10, connectivity => x"FFFF")); -- Eye Scan Ctrl (1KB) @ 0x7400

   signal drpAxilWriteMasters : AxiLiteWriteMasterArray(DRP_NUM_AXIL_C-1 downto 0) := (others => AXI_LITE_WRITE_MASTER_INIT_C);
   signal drpAxilWriteSlaves  : AxiLiteWriteSlaveArray(DRP_NUM_AXIL_C-1 downto 0)  := (others => AXI_LITE_WRITE_SLAVE_EMPTY_SLVERR_C);
   signal drpAxilReadMasters  : AxiLiteReadMasterArray(DRP_NUM_AXIL_C-1 downto 0)  := (others => AXI_LITE_READ_MASTER_INIT_C);
   signal drpAxilReadSlaves   : AxiLiteReadSlaveArray(DRP_NUM_AXIL_C-1 downto 0)   := (others => AXI_LITE_READ_SLAVE_EMPTY_SLVERR_C);

   -- Intermediate common0 DRP address (10-bit from bridge, zero-extended to 16-bit)
   signal common0DrpAddrBridge : slv(9 downto 0) := (others => '0');

begin

   assert (isPowerOf2(TX_MAX_PAYLOAD_SIZE_G) = true)
      report "MAX_PAYLOAD_SIZE_G must be power of 2" severity failure;

   REAL_HTSP : if (not ROGUE_SIM_EN_G) generate

      htspClk <= phyClk;

      U_htspRst : entity surf.RstPipeline
         generic map (
            TPD_G => TPD_G)
         port map (
            clk    => phyClk,
            rstIn  => phyRst,
            rstOut => htspRst);

      stableReset <= stableRst or phyUsrRst;

      U_Core : entity surf.HtspCore
         generic map (
            TPD_G                 => TPD_G,
            -- HTSP Settings
            NUM_VC_G              => NUM_VC_G,
            TX_MAX_PAYLOAD_SIZE_G => TX_MAX_PAYLOAD_SIZE_G,
            -- Misc Debug Settings
            LOOPBACK_G            => LOOPBACK_G,
            RX_POLARITY_G         => RX_POLARITY_G,
            TX_POLARITY_G         => TX_POLARITY_G,
            TX_DIFF_CTRL_G        => TX_DIFF_CTRL_G,
            TX_PRE_CURSOR_G       => TX_PRE_CURSOR_G,
            TX_POST_CURSOR_G      => TX_POST_CURSOR_G,
            -- HTSP Settings
            AXIL_WRITE_EN_G       => AXIL_WRITE_EN_G,
            AXIL_CLK_FREQ_G       => AXIL_CLK_FREQ_G)
         port map (
            -- Clock and Reset
            htspClk         => phyClk,
            htspRst         => phyRst,
            -- Tx User interface
            htspTxIn        => htspTxIn,
            htspTxOut       => htspTxOut,
            htspTxMasters   => htspTxMasters,
            htspTxSlaves    => htspTxSlaves,
            -- Rx User interface
            htspRxIn        => htspRxIn,
            htspRxOut       => htspRxOut,
            htspRxMasters   => htspRxMasters,
            htspRxCtrl      => htspRxCtrl,
            -- Tx PHY Interface
            phyTxRdy        => phyReady,
            phyTxMaster     => phyTxMaster,
            phyTxSlave      => phyTxSlave,
            -- Rx PHY Interface
            phyRxRdy        => phyReady,
            phyRxMaster     => phyRxMasterReg1,
            -- Debug Interface
            localMacIn      => localMac,
            rxFecCorInc     => rxFecCorInc,
            rxFecUnCorInc   => rxFecUnCorInc,
            loopback        => loopback,
            rxPolarity      => rxPolarity,
            txPolarity      => txPolarity,
            txDiffCtrl      => txDiffCtrl,
            txPreCursor     => txPreCursor,
            txPostCursor    => txPostCursor,
            phyUsrRst       => phyUsrRst,
            -- AXI-Lite Register Interface (axilClk domain)
            axilClk         => axilClk,
            axilRst         => axilRst,
            axilReadMaster  => coreAxilReadMaster,
            axilReadSlave   => coreAxilReadSlave,
            axilWriteMaster => coreAxilWriteMaster,
            axilWriteSlave  => coreAxilWriteSlave);

      ----------------------------------------
      -- DRP AXI-Lite Crossbar and Bridges
      ----------------------------------------
      GEN_DRP : if (DRP_EN_G) generate

         U_DRP_XBAR : entity surf.AxiLiteCrossbar
            generic map (
               TPD_G              => TPD_G,
               NUM_SLAVE_SLOTS_G  => 1,
               NUM_MASTER_SLOTS_G => DRP_NUM_AXIL_C,
               MASTERS_CONFIG_G   => DRP_AXIL_CFG_C)
            port map (
               axiClk              => axilClk,
               axiClkRst           => axilRst,
               sAxiWriteMasters(0) => axilWriteMaster,
               sAxiWriteSlaves(0)  => axilWriteSlave,
               sAxiReadMasters(0)  => axilReadMaster,
               sAxiReadSlaves(0)   => axilReadSlave,
               mAxiWriteMasters    => drpAxilWriteMasters,
               mAxiWriteSlaves     => drpAxilWriteSlaves,
               mAxiReadMasters     => drpAxilReadMasters,
               mAxiReadSlaves      => drpAxilReadSlaves);

         -- Slot 0: HtspCore
         coreAxilReadMaster            <= drpAxilReadMasters(0);
         drpAxilReadSlaves(0)          <= coreAxilReadSlave;
         coreAxilWriteMaster           <= drpAxilWriteMasters(0);
         drpAxilWriteSlaves(0)         <= coreAxilWriteSlave;

         -- Slots 1-4: GT Lane DRP Bridges
         GEN_GT_DRP : for i in 3 downto 0 generate
            U_GtDrp : entity surf.AxiLiteToDrp
               generic map (
                  TPD_G        => TPD_G,
                  COMMON_CLK_G => false,
                  ADDR_WIDTH_G => 10,
                  DATA_WIDTH_G => 16)
               port map (
                  axilClk         => axilClk,
                  axilRst         => axilRst,
                  axilReadMaster  => drpAxilReadMasters(i+1),
                  axilReadSlave   => drpAxilReadSlaves(i+1),
                  axilWriteMaster => drpAxilWriteMasters(i+1),
                  axilWriteSlave  => drpAxilWriteSlaves(i+1),
                  drpClk          => stableClk,
                  drpRst          => stableRst,
                  drpRdy          => gtDrpRdy(i),
                  drpEn           => gtDrpEn(i),
                  drpWe           => gtDrpWe(i),
                  drpAddr         => gtDrpAddr(i),
                  drpDi           => gtDrpDi(i),
                  drpDo           => gtDrpDo(i));
         end generate;

         -- Slot 5: Common Block DRP Bridge
         common0DrpAddr <= "000000" & common0DrpAddrBridge;

         U_Common0Drp : entity surf.AxiLiteToDrp
            generic map (
               TPD_G        => TPD_G,
               COMMON_CLK_G => false,
               ADDR_WIDTH_G => 10,
               DATA_WIDTH_G => 16)
            port map (
               axilClk         => axilClk,
               axilRst         => axilRst,
               axilReadMaster  => drpAxilReadMasters(5),
               axilReadSlave   => drpAxilReadSlaves(5),
               axilWriteMaster => drpAxilWriteMasters(5),
               axilWriteSlave  => drpAxilWriteSlaves(5),
               drpClk          => stableClk,
               drpRst          => stableRst,
               drpRdy          => common0DrpRdy,
               drpEn           => common0DrpEn,
               drpWe           => common0DrpWe,
               drpAddr         => common0DrpAddrBridge,
               drpDi           => common0DrpDi,
               drpDo           => common0DrpDo);

         -- Slot 6: Core DRP Bridge (1KB, ADDR_WIDTH_G=8 = 256 DRP words)
         U_CoreDrp : entity surf.AxiLiteToDrp
            generic map (
               TPD_G        => TPD_G,
               COMMON_CLK_G => false,
               ADDR_WIDTH_G => 8,
               DATA_WIDTH_G => 16)
            port map (
               axilClk         => axilClk,
               axilRst         => axilRst,
               axilReadMaster  => drpAxilReadMasters(6),
               axilReadSlave   => drpAxilReadSlaves(6),
               axilWriteMaster => drpAxilWriteMasters(6),
               axilWriteSlave  => drpAxilWriteSlaves(6),
               drpClk          => stableClk,
               drpRst          => stableRst,
               drpRdy          => coreDrpRdy,
               drpEn           => coreDrpEn,
               drpWe           => coreDrpWe,
               drpAddr         => coreDrpAddr(7 downto 0),
               drpDi           => coreDrpDi,
               drpDo           => coreDrpDo);

         -- Slot 7: Eye Scan Control Register
         gtEyeScanReset <= eyeScanCtrlRegOut(3 downto 0);

         U_EyeScanCtrl : entity surf.AxiLiteRegs
            generic map (
               TPD_G           => TPD_G,
               NUM_WRITE_REG_G => 1,
               NUM_READ_REG_G  => 1)
            port map (
               axiClk             => axilClk,
               axiClkRst          => axilRst,
               axiReadMaster      => drpAxilReadMasters(7),
               axiReadSlave       => drpAxilReadSlaves(7),
               axiWriteMaster     => drpAxilWriteMasters(7),
               axiWriteSlave      => drpAxilWriteSlaves(7),
               writeRegister(0)   => eyeScanCtrlRegOut,
               readRegister(0)    => eyeScanCtrlRegOut);

      end generate GEN_DRP;

      NO_DRP : if (not DRP_EN_G) generate
         coreAxilReadMaster  <= axilReadMaster;
         axilReadSlave       <= coreAxilReadSlave;
         coreAxilWriteMaster <= axilWriteMaster;
         axilWriteSlave      <= coreAxilWriteSlave;
      end generate NO_DRP;

      --------------------------
      -- Help with making timing
      --------------------------
      process(phyClk)
      begin
         if rising_edge(phyClk) then
            phyRxMasterReg1 <= phyRxMasterReg0 after TPD_G;
            phyRxMasterReg0 <= phyRxMaster     after TPD_G;
         end if;
      end process;

      --------------------------
      -- Wrapper for GT IP core
      --------------------------
      U_IP : entity surf.Caui4GtyIpWrapper
         generic map (
            TPD_G              => TPD_G,
            REFCLK_TYPE_G      => REFCLK_TYPE_G,
            MAX_PAYLOAD_SIZE_G => TX_MAX_PAYLOAD_SIZE_G,
            SIM_SPEEDUP_G      => SIM_SPEEDUP_G)
         port map (
            -- Stable Clock and Reset Reference
            stableClk      => stableClk,
            stableRst      => stableReset,
            -- PHY Clock and Reset
            phyClk         => phyClk,
            phyRst         => phyRst,
            -- Rx PHY Interface
            phyRxMaster    => phyRxMaster,
            -- Tx PHY Interface
            phyTxMaster    => phyTxMaster,
            phyTxSlave     => phyTxSlave,
            -- Misc Debug Interfaces
            phyReady       => phyReady,
            rxFecCorInc    => rxFecCorInc,
            rxFecUnCorInc  => rxFecUnCorInc,
            loopback       => loopback,
            rxPolarity     => rxPolarity,
            txPolarity     => txPolarity,
            txDiffCtrl     => txDiffCtrl,
            txPreCursor    => txPreCursor,
            txPostCursor   => txPostCursor,
            -- GT Eye Scan Reset
            gtEyeScanReset => gtEyeScanReset,
            -- GT Lane DRP
            gtDrpAddr      => gtDrpAddr,
            gtDrpDi        => gtDrpDi,
            gtDrpEn        => gtDrpEn,
            gtDrpWe        => gtDrpWe,
            gtDrpDo        => gtDrpDo,
            gtDrpRdy       => gtDrpRdy,
            -- Common Block DRP
            common0DrpAddr => common0DrpAddr,
            common0DrpDi   => common0DrpDi,
            common0DrpEn   => common0DrpEn,
            common0DrpWe   => common0DrpWe,
            common0DrpDo   => common0DrpDo,
            common0DrpRdy  => common0DrpRdy,
            -- Core DRP
            coreDrpAddr    => coreDrpAddr,
            coreDrpDi      => coreDrpDi,
            coreDrpEn      => coreDrpEn,
            coreDrpWe      => coreDrpWe,
            coreDrpDo      => coreDrpDo,
            coreDrpRdy     => coreDrpRdy,
            -- GT Ports
            gtRefClkP      => gtRefClkP,
            gtRefClkN      => gtRefClkN,
            gtRefClkOut    => gtRefClkOut,
            gtRxP          => gtRxP,
            gtRxN          => gtRxN,
            gtTxP          => gtTxP,
            gtTxN          => gtTxN);

   end generate REAL_HTSP;

   SIM_HTSP : if (ROGUE_SIM_EN_G) generate

      U_Rogue : entity surf.RogueHtspSim
         generic map(
            TPD_G         => TPD_G,
            PORT_NUM_G    => ROGUE_SIM_PORT_NUM_G,
            NUM_VC_G      => NUM_VC_G,
            EN_SIDEBAND_G => ROGUE_SIM_SIDEBAND_G)
         port map(
            -- GT Ports
            htspRefClk      => htspRefClk,
            -- HTSP Clock and Reset
            htspClk         => htspClk,
            htspRst         => htspRst,
            -- Non VC Rx Signals
            htspRxIn        => htspRxIn,
            htspRxOut       => htspRxOut,
            -- Non VC Tx Signals
            htspTxIn        => htspTxIn,
            htspTxOut       => htspTxOut,
            -- Frame Transmit Interface
            htspTxMasters   => htspTxMasters,
            htspTxSlaves    => htspTxSlaves,
            -- Frame Receive Interface
            htspRxMasters   => htspRxMasters,
            htspRxSlaves    => htspRxSlaves,
            -- AXI-Lite Register Interface (axilClk domain)
            axilClk         => axilClk,
            axilRst         => axilRst,
            axilReadMaster  => axilReadMaster,
            axilReadSlave   => axilReadSlave,
            axilWriteMaster => axilWriteMaster,
            axilWriteSlave  => axilWriteSlave);

      U_htspRefClk : IBUFDS_GTE4
         generic map (
            REFCLK_EN_TX_PATH  => '0',
            REFCLK_HROW_CK_SEL => "00",  -- 2'b00: ODIV2 = O
            REFCLK_ICNTL_RX    => "00")
         port map (
            I     => gtRefClkP,
            IB    => gtRefClkN,
            CEB   => '0',
            ODIV2 => htspRefClk,
            O     => open);

      gtTxP <= x"0";
      gtTxN <= x"F";

   end generate SIM_HTSP;

end mapping;
