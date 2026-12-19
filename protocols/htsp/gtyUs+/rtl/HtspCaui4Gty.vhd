-------------------------------------------------------------------------------
-- Title      : HTSP: https://confluence.slac.stanford.edu/x/pQmODw
-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Wrapper for HTSP Ethernet with GTY-based CAUI4 PHY
--
-- NOTE: stableClk is expected to be 156.25 MHz (see Caui4GtyIpWrapper). It is
--       also the DRP clock of the GT channel DRP bridges when EN_DRP_G = true.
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
      -- GT DRP and Eye Scan Control Settings:
      --    EN_DRP_G=false: HtspAxiL only (4 kB AXI-Lite window)
      --    EN_DRP_G=true:  adds the GT control and DRP registers (32 kB window).
      --                    They are writable independently of AXIL_WRITE_EN_G,
      --                    which only gates the HtspAxiL controls.
      EN_DRP_G              : boolean                     := false);
   port (
      -- Stable Clock and Reset
      stableClk       : in  sl;         -- GT needs a stable clock to "boot up", 156.25 MHz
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

   -------------------------------------------------------------------
   -- AXI-Lite address map when EN_DRP_G=true (offset within the 32 kB window;
   -- address bits 31:15 are ignored, so no base address generic is needed)
   --    0x0000:0x0FFF = HtspAxiL registers
   --    0x1000:0x1FFF = GT control registers (0x1100 = EyeScanReset[3:0])
   --    0x4000:0x4FFF = GT lane 0 DRP
   --    0x5000:0x5FFF = GT lane 1 DRP
   --    0x6000:0x6FFF = GT lane 2 DRP
   --    0x7000:0x7FFF = GT lane 3 DRP
   -------------------------------------------------------------------
   constant HTSP_INDEX_C       : natural := 0;
   constant CTRL_INDEX_C       : natural := 1;
   constant DRP_INDEX_C        : natural := 2;  -- 2 to 5 = GT lane 0 to 3 DRP
   constant NUM_AXIL_MASTERS_C : natural := 6;

   constant XBAR_CONFIG_C : AxiLiteCrossbarMasterConfigArray(NUM_AXIL_MASTERS_C-1 downto 0) := (
      0 => (baseAddr => x"0000_0000", addrBits => 12, connectivity => x"FFFF"),
      1 => (baseAddr => x"0000_1000", addrBits => 12, connectivity => x"FFFF"),
      2 => (baseAddr => x"0000_4000", addrBits => 12, connectivity => x"FFFF"),
      3 => (baseAddr => x"0000_5000", addrBits => 12, connectivity => x"FFFF"),
      4 => (baseAddr => x"0000_6000", addrBits => 12, connectivity => x"FFFF"),
      5 => (baseAddr => x"0000_7000", addrBits => 12, connectivity => x"FFFF"));

   signal xbarReadMaster  : AxiLiteReadMasterType  := AXI_LITE_READ_MASTER_INIT_C;
   signal xbarWriteMaster : AxiLiteWriteMasterType := AXI_LITE_WRITE_MASTER_INIT_C;

   signal axilReadMasters  : AxiLiteReadMasterArray(NUM_AXIL_MASTERS_C-1 downto 0)  := (others => AXI_LITE_READ_MASTER_INIT_C);
   signal axilReadSlaves   : AxiLiteReadSlaveArray(NUM_AXIL_MASTERS_C-1 downto 0)   := (others => AXI_LITE_READ_SLAVE_EMPTY_DECERR_C);
   signal axilWriteMasters : AxiLiteWriteMasterArray(NUM_AXIL_MASTERS_C-1 downto 0) := (others => AXI_LITE_WRITE_MASTER_INIT_C);
   signal axilWriteSlaves  : AxiLiteWriteSlaveArray(NUM_AXIL_MASTERS_C-1 downto 0)  := (others => AXI_LITE_WRITE_SLAVE_EMPTY_DECERR_C);

   signal gtCtrl       : Slv32Array(0 downto 0)  := (others => (others => '0'));
   signal gtEyeScanRst : slv(3 downto 0)         := (others => '0');
   signal gtDrpAddr    : Slv10Array(3 downto 0)  := (others => (others => '0'));
   signal gtDrpDi      : Slv16Array(3 downto 0)  := (others => (others => '0'));
   signal gtDrpEn      : slv(3 downto 0)         := (others => '0');
   signal gtDrpWe      : slv(3 downto 0)         := (others => '0');
   signal gtDrpDo      : Slv16Array(3 downto 0)  := (others => (others => '0'));
   signal gtDrpRdy     : slv(3 downto 0)         := (others => '0');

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

begin

   assert (isPowerOf2(TX_MAX_PAYLOAD_SIZE_G) = true)
      report "MAX_PAYLOAD_SIZE_G must be power of 2" severity failure;

   GEN_DRP : if (EN_DRP_G) generate

      -- Decode the 32 kB window only: clear address bits 31:15 ahead of the crossbar
      process (axilReadMaster, axilWriteMaster) is
         variable rdMaster : AxiLiteReadMasterType;
         variable wrMaster : AxiLiteWriteMasterType;
      begin
         rdMaster                      := axilReadMaster;
         rdMaster.araddr(31 downto 15) := (others => '0');
         wrMaster                      := axilWriteMaster;
         wrMaster.awaddr(31 downto 15) := (others => '0');
         xbarReadMaster                <= rdMaster;
         xbarWriteMaster               <= wrMaster;
      end process;

      U_XBAR : entity surf.AxiLiteCrossbar
         generic map (
            TPD_G              => TPD_G,
            NUM_SLAVE_SLOTS_G  => 1,
            NUM_MASTER_SLOTS_G => NUM_AXIL_MASTERS_C,
            MASTERS_CONFIG_G   => XBAR_CONFIG_C)
         port map (
            axiClk              => axilClk,
            axiClkRst           => axilRst,
            sAxiWriteMasters(0) => xbarWriteMaster,
            sAxiWriteSlaves(0)  => axilWriteSlave,
            sAxiReadMasters(0)  => xbarReadMaster,
            sAxiReadSlaves(0)   => axilReadSlave,
            mAxiWriteMasters    => axilWriteMasters,
            mAxiWriteSlaves     => axilWriteSlaves,
            mAxiReadMasters     => axilReadMasters,
            mAxiReadSlaves      => axilReadSlaves);

      -- AxiLiteRegs map: 0x100 = EyeScanReset[3:0] (RW, one bit per GT lane, GT EYESCANRESET
      -- port is async), 0x000 = read-only copy
      U_GtCtrl : entity surf.AxiLiteRegs
         generic map (
            TPD_G           => TPD_G,
            NUM_WRITE_REG_G => 1,
            NUM_READ_REG_G  => 1)
         port map (
            axiClk         => axilClk,
            axiClkRst      => axilRst,
            axiReadMaster  => axilReadMasters(CTRL_INDEX_C),
            axiReadSlave   => axilReadSlaves(CTRL_INDEX_C),
            axiWriteMaster => axilWriteMasters(CTRL_INDEX_C),
            axiWriteSlave  => axilWriteSlaves(CTRL_INDEX_C),
            writeRegister  => gtCtrl,
            readRegister   => gtCtrl);

      gtEyeScanRst <= gtCtrl(0)(3 downto 0);

      GEN_LANE : for i in 3 downto 0 generate
         -- DRP bridge is reset by stableRst only, so it stays usable across an HTSP RxReset
         U_GtDrp : entity surf.AxiLiteToDrp
            generic map (
               TPD_G        => TPD_G,
               COMMON_CLK_G => false,
               ADDR_WIDTH_G => 10,
               DATA_WIDTH_G => 16)
            port map (
               axilClk         => axilClk,
               axilRst         => axilRst,
               axilReadMaster  => axilReadMasters(DRP_INDEX_C+i),
               axilReadSlave   => axilReadSlaves(DRP_INDEX_C+i),
               axilWriteMaster => axilWriteMasters(DRP_INDEX_C+i),
               axilWriteSlave  => axilWriteSlaves(DRP_INDEX_C+i),
               drpClk          => stableClk,
               drpRst          => stableRst,
               drpRdy          => gtDrpRdy(i),
               drpEn           => gtDrpEn(i),
               drpWe           => gtDrpWe(i),
               drpAddr         => gtDrpAddr(i),
               drpDi           => gtDrpDi(i),
               drpDo           => gtDrpDo(i));
      end generate GEN_LANE;

   end generate GEN_DRP;

   NO_DRP : if (not EN_DRP_G) generate
      axilReadMasters(HTSP_INDEX_C)  <= axilReadMaster;
      axilReadSlave                  <= axilReadSlaves(HTSP_INDEX_C);
      axilWriteMasters(HTSP_INDEX_C) <= axilWriteMaster;
      axilWriteSlave                 <= axilWriteSlaves(HTSP_INDEX_C);
   end generate NO_DRP;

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
            axilReadMaster  => axilReadMasters(HTSP_INDEX_C),
            axilReadSlave   => axilReadSlaves(HTSP_INDEX_C),
            axilWriteMaster => axilWriteMasters(HTSP_INDEX_C),
            axilWriteSlave  => axilWriteSlaves(HTSP_INDEX_C));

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
            stableClk     => stableClk,
            stableRst     => stableReset,
            -- PHY Clock and Reset
            phyClk        => phyClk,
            phyRst        => phyRst,
            -- Rx PHY Interface
            phyRxMaster   => phyRxMaster,
            -- Tx PHY Interface
            phyTxMaster   => phyTxMaster,
            phyTxSlave    => phyTxSlave,
            -- Misc Debug Interfaces
            phyReady      => phyReady,
            rxFecCorInc   => rxFecCorInc,
            rxFecUnCorInc => rxFecUnCorInc,
            loopback      => loopback,
            rxPolarity    => rxPolarity,
            txPolarity    => txPolarity,
            txDiffCtrl    => txDiffCtrl,
            txPreCursor   => txPreCursor,
            txPostCursor  => txPostCursor,
            -- GT Eye Scan Reset and DRP
            gtEyeScanRst  => gtEyeScanRst,
            gtDrpAddr     => gtDrpAddr,
            gtDrpDi       => gtDrpDi,
            gtDrpEn       => gtDrpEn,
            gtDrpWe       => gtDrpWe,
            gtDrpDo       => gtDrpDo,
            gtDrpRdy      => gtDrpRdy,
            -- GT Ports
            gtRefClkP     => gtRefClkP,
            gtRefClkN     => gtRefClkN,
            gtRefClkOut   => gtRefClkOut,
            gtRxP         => gtRxP,
            gtRxN         => gtRxN,
            gtTxP         => gtTxP,
            gtTxN         => gtTxN);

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
            axilReadMaster  => axilReadMasters(HTSP_INDEX_C),
            axilReadSlave   => axilReadSlaves(HTSP_INDEX_C),
            axilWriteMaster => axilWriteMasters(HTSP_INDEX_C),
            axilWriteSlave  => axilWriteSlaves(HTSP_INDEX_C));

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
