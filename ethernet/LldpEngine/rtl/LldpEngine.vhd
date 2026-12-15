-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: LLDP transmitter (IEEE 802.1AB)
--
-- After reset the engine announces a firmware default frame on its own:
-- chassis ID and port ID localMac (MAC address subtypes), TTL 120 s, the
-- build string of ruckus.BuildInfoPkg as system description and its git hash
-- in an organizationally specific TLV (SLAC OUI 08:00:56, subtype 1).
-- Software can replace it: it writes the frame into a 512-byte buffer (the
-- LLDPDU from byte 14, TLVs built by the PyRogue device), sets its length and
-- UserFrame. The frame is sent every PeriodMs while enabled, the first one
-- right away, and on the send now command. Bytes 0-13 are replaced by the
-- Ethernet header (nearest bridge address 01:80:C2:00:00:0E, localMac,
-- EtherType 0x88CC); bytes past the length are zero and frames shorter than
-- 60 bytes are zero padded. The frame shape (UserFrame, Length) is taken
-- between frames. Nothing is sent while phyReady is low: the period restarts
-- at link up (first frame right away) and a send now request is dropped.
--
-- The output is an EMAC stream (SOF on the first beat) to merge into the MAC
-- transmit path, e.g. with an AxiStreamMux next to the IpV4Engine.
--
-- Registers (32-bit words, byte offsets, 4 KiB, decoded on address bits 11:0):
--   0x000 Enable   RW  [0] send every PeriodMs while the link is up (reset
--                      EN_INIT_G)
--   0x004 PeriodMs RW  [15:0] ms between frames (30000), 0: no periodic
--                      frames (send now still sends one); a new value is
--                      taken when the running interval ends
--   0x008 Length   RW  [9:0] frame length in bytes, header included (at most
--                      512), used with user frame
--   0x00C TxCount  RO  frames sent
--   0x010 SendNow  WO  [0] send one frame now (reads 0)
--   0x014 UserFrame RW [0] send the buffer, not the default frame
--   (each written bit in its own word: a whole-word write of one never
--   rewrites another)
--   0x200-0x3FF    RW  frame buffer: byte 4k+i in bits 8i+7:8i of word k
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
use surf.AxiLitePkg.all;
use surf.AxiStreamPkg.all;
use surf.EthMacPkg.all;

library ruckus;
use ruckus.BuildInfoPkg.all;

entity LldpEngine is
   generic (
      TPD_G          : time                := 1 ns;
      RST_POLARITY_G : sl                  := '1';  -- '1' for active HIGH reset, '0' for active LOW reset
      RST_ASYNC_G    : boolean             := false;
      CLK_FREQ_G     : real                := 156.25E+06;  -- In units of Hz
      EN_INIT_G      : sl                  := '1';  -- Enable after reset ('0': quiet until software sets Enable)
      AXIS_CONFIG_G  : AxiStreamConfigType := EMAC_AXIS_CONFIG_C);
   port (
      -- Local Configuration
      localMac        : in  slv(47 downto 0);  --  big-Endian configuration
      phyReady        : in  sl;
      -- LLDP Frames
      obLldpMaster    : out AxiStreamMasterType;
      obLldpSlave     : in  AxiStreamSlaveType;
      -- AXI-Lite Interface
      axilReadMaster  : in  AxiLiteReadMasterType;
      axilReadSlave   : out AxiLiteReadSlaveType;
      axilWriteMaster : in  AxiLiteWriteMasterType;
      axilWriteSlave  : out AxiLiteWriteSlaveType;
      -- Clock and Reset
      clk             : in  sl;
      rst             : in  sl);
end LldpEngine;

architecture rtl of LldpEngine is

   constant BEAT_BYTES_C : positive := AXIS_CONFIG_G.TDATA_BYTES_C;
   constant BUF_BYTES_C  : positive := 512;
   constant BEATS_C      : positive := BUF_BYTES_C / BEAT_BYTES_C;
   constant LANE_BITS_C  : positive := log2(BEAT_BYTES_C / 4);  -- 32-bit word within a beat
   constant ADDR_WIDTH_C : positive := 7 - LANE_BITS_C;          -- beats in the buffer
   constant HDR_BYTES_C  : positive := 14;
   constant HDR_BEATS_C  : positive := (HDR_BYTES_C + BEAT_BYTES_C - 1) / BEAT_BYTES_C;
   constant MIN_FRAME_C  : positive := 60;  -- bytes, without FCS
   constant TIMEOUT_C    : positive := getTimeRatio(CLK_FREQ_G, 1.0E+3);  -- 1 ms

   -- Ethernet header, first byte in bits 7:0: nearest bridge, source MAC
   -- (from localMac) and EtherType 0x88CC
   constant LLDP_MAC_C      : slv(47 downto 0) := x"0E0000C28001";
   constant ETH_TYPE_LLDP_C : slv(15 downto 0) := x"CC88";

   -- Appends bytes to a frame image (byte k in bits 8k+7:8k); the first byte
   -- on the wire is the most significant byte of the argument
   procedure addBytes (
      frame : inout slv;
      idx   : inout natural;
      bytes : in    slv) is
      variable b : slv(bytes'length-1 downto 0);
   begin
      b := bytes;
      for i in 0 to b'length/8-1 loop
         frame(8*idx+7 downto 8*idx) := b(b'high-8*i downto b'high-8*i-7);
         idx                         := idx + 1;
      end loop;
   end procedure addBytes;

   type FrameType is record
      data : slv(8*BUF_BYTES_C-1 downto 0);
      len  : natural range 0 to BUF_BYTES_C;
   end record FrameType;

   -- Firmware default frame: chassis ID and port ID (MAC addresses, from
   -- localMac at bytes 17 and 26), TTL, build string, git hash, end
   function genDefaultFrame return FrameType is
      variable ret : FrameType;
      variable idx : natural                := HDR_BYTES_C;
      variable len : natural range 0 to 255 := 0;
   begin
      ret.data := (others => '0');
      -- build string: null terminated, at most 255 bytes in a TLV
      for i in 0 to 254 loop
         exit when BUILD_INFO_C(2047-8*i downto 2040-8*i) = x"00";
         len := i + 1;
      end loop;
      addBytes(ret.data, idx, x"020704" & x"000000000000");  -- chassis ID: MAC address
      addBytes(ret.data, idx, x"040703" & x"000000000000");  -- port ID: MAC address
      addBytes(ret.data, idx, x"06020078");                  -- TTL: 120 s
      addBytes(ret.data, idx, x"0C" & toSlv(len, 8));        -- system description
      addBytes(ret.data, idx, BUILD_INFO_C(2047 downto 2048-8*len));
      addBytes(ret.data, idx, x"FE18" & x"080056" & x"01");  -- SLAC OUI, subtype 1: git hash
      addBytes(ret.data, idx, BUILD_INFO_C(2239 downto 2080));
      addBytes(ret.data, idx, x"0000");                      -- end of LLDPDU
      ret.len := idx;
      return ret;
   end function genDefaultFrame;

   constant DEFAULT_FRAME_C : FrameType := genDefaultFrame;
   constant DEFAULT_WIRE_C  : positive  := maximum(DEFAULT_FRAME_C.len, MIN_FRAME_C);

   type RegType is record
      -- configuration
      enable         : sl;
      sendNow        : sl;
      userFrame      : sl;
      periodMs       : slv(15 downto 0);
      length         : slv(9 downto 0);
      -- schedule
      tickCnt        : natural range 0 to TIMEOUT_C-1;
      tickMs         : sl;
      timer          : unsigned(15 downto 0);
      pending        : sl;
      txCount        : slv(31 downto 0);
      -- frame shape of UserFrame and Length (updated between frames)
      dflt           : sl;
      len            : natural range 0 to BUF_BYTES_C;
      lastBeat       : natural range 0 to BEATS_C-1;
      lastBytes      : natural range 1 to BEAT_BYTES_C;
      -- frame output
      busy           : sl;
      beat           : unsigned(ADDR_WIDTH_C-1 downto 0);
      txMaster       : AxiStreamMasterType;
      -- frame buffer port A (AXI-Lite)
      ramAddr        : slv(ADDR_WIDTH_C-1 downto 0);
      ramBe          : slv(BEAT_BYTES_C-1 downto 0);
      ramDin         : slv(8*BEAT_BYTES_C-1 downto 0);
      rdPend         : sl;
      -- registers
      axilReadSlave  : AxiLiteReadSlaveType;
      axilWriteSlave : AxiLiteWriteSlaveType;
   end record RegType;

   constant REG_INIT_C : RegType := (
      enable         => EN_INIT_G,
      sendNow        => '0',
      userFrame      => '0',
      periodMs       => toSlv(30000, 16),
      length         => (others => '0'),
      tickCnt        => 0,
      tickMs         => '0',
      timer          => (others => '0'),
      pending        => '0',
      txCount        => (others => '0'),
      -- the default frame, which can start on the first cycle after reset
      dflt           => '1',
      len            => DEFAULT_FRAME_C.len,
      lastBeat       => (DEFAULT_WIRE_C - 1) / BEAT_BYTES_C,
      lastBytes      => DEFAULT_WIRE_C - BEAT_BYTES_C*((DEFAULT_WIRE_C - 1) / BEAT_BYTES_C),
      busy           => '0',
      beat           => (others => '0'),
      txMaster       => AXI_STREAM_MASTER_INIT_C,
      ramAddr        => (others => '0'),
      ramBe          => (others => '0'),
      ramDin         => (others => '0'),
      rdPend         => '0',
      axilReadSlave  => AXI_LITE_READ_SLAVE_INIT_C,
      axilWriteSlave => AXI_LITE_WRITE_SLAVE_INIT_C);

   signal r   : RegType := REG_INIT_C;
   signal rin : RegType;

   signal ramDoutA : slv(8*BEAT_BYTES_C-1 downto 0);
   signal ramDoutB : slv(8*BEAT_BYTES_C-1 downto 0);

begin

   assert (BEAT_BYTES_C >= 8) and (BEAT_BYTES_C <= 64) and (BUF_BYTES_C mod BEAT_BYTES_C = 0)
      report "LldpEngine: TDATA_BYTES_C must be 8, 16, 32 or 64" severity failure;

   comb : process (axilReadMaster, axilWriteMaster, localMac, obLldpSlave, phyReady, r,
                   ramDoutA, ramDoutB, rst) is
      variable v       : RegType;
      variable regCon  : AxiLiteEndpointType;
      variable lane    : natural range 0 to 2**LANE_BITS_C-1;
      variable bufHold : sl;
      variable hdr     : slv(8*HDR_BYTES_C-1 downto 0);
      variable data    : slv(8*BEAT_BYTES_C-1 downto 0);
      variable frame   : slv(8*BUF_BYTES_C-1 downto 0);
      variable len     : natural range 0 to 1023;
      variable wire    : natural range 0 to 1023;
   begin
      -- Latch the current value
      v := r;

      -- Reset strobes
      v.sendNow := '0';
      v.tickMs  := '0';
      v.ramBe   := (others => '0');

      ------------------------------------------------------------------------
      -- Registers
      ------------------------------------------------------------------------
      axiSlaveWaitTxn(regCon, axilWriteMaster, axilReadMaster, v.axilWriteSlave, v.axilReadSlave);

      axiSlaveRegister(regCon, x"000", 0, v.enable);
      axiSlaveRegister(regCon, x"004", 0, v.periodMs);
      axiSlaveRegister(regCon, x"008", 0, v.length);
      axiSlaveRegisterR(regCon, x"00C", 0, r.txCount);
      axiSlaveRegister(regCon, x"010", 0, v.sendNow);
      axiSlaveRegister(regCon, x"014", 0, v.userFrame);

      -- Frame buffer (port A): a write lands on the next edge; a read sets
      -- the address and is answered on the next cycle (held meanwhile)
      bufHold := '0';
      if (regCon.axiStatus.writeEnable = '1') and (axilWriteMaster.awaddr(11 downto 9) = "001") then
         lane      := to_integer(unsigned(axilWriteMaster.awaddr(LANE_BITS_C+1 downto 2)));
         v.ramAddr := axilWriteMaster.awaddr(8 downto LANE_BITS_C+2);
         for i in 0 to BEAT_BYTES_C/4-1 loop
            v.ramDin(32*i+31 downto 32*i) := axilWriteMaster.wdata;
            if i = lane then
               v.ramBe(4*i+3 downto 4*i) := axilWriteMaster.wstrb;
            end if;
         end loop;
         axiSlaveWriteResponse(regCon.axiWriteSlave);
      end if;
      if (regCon.axiStatus.readEnable = '1') and (axilReadMaster.araddr(11 downto 9) = "001") then
         bufHold := '1';
         if r.rdPend = '1' then
            lane                      := to_integer(unsigned(axilReadMaster.araddr(LANE_BITS_C+1 downto 2)));
            regCon.axiReadSlave.rdata := ramDoutA(32*lane+31 downto 32*lane);
            axiSlaveReadResponse(regCon.axiReadSlave);
            v.rdPend                  := '0';
         elsif uOr(v.ramBe) = '0' then
            -- not on the cycle of a buffer write (same port A address)
            v.ramAddr := axilReadMaster.araddr(8 downto LANE_BITS_C+2);
            v.rdPend  := '1';
         end if;
      end if;

      axiSlaveDefault(regCon, v.axilWriteSlave, v.axilReadSlave, AXI_RESP_DECERR_C, bufHold);

      ------------------------------------------------------------------------
      -- Schedule
      ------------------------------------------------------------------------
      -- 1 ms tick
      if r.tickCnt = TIMEOUT_C-1 then
         v.tickCnt := 0;
         v.tickMs  := '1';
      else
         v.tickCnt := r.tickCnt + 1;
      end if;

      -- PeriodMs = 0: no periodic frames
      if (r.enable = '1') and (phyReady = '1') and (uOr(r.periodMs) = '1') then
         if r.timer = 0 then
            v.pending := '1';
            v.timer   := unsigned(r.periodMs);
         elsif r.tickMs = '1' then
            v.timer := r.timer - 1;
         end if;
      else
         v.timer := (others => '0');
      end if;

      if v.sendNow = '1' then
         v.pending := '1';
      end if;

      if phyReady = '0' then
         v.pending := '0';
      end if;

      ------------------------------------------------------------------------
      -- Frame output: buffer beats (port B), header and padding applied
      ------------------------------------------------------------------------
      if obLldpSlave.tReady = '1' then
         v.txMaster.tValid := '0';
      end if;

      -- Ethernet header (bytes 0-13)
      hdr               := (others => '0');
      hdr(47 downto 0)  := LLDP_MAC_C;
      hdr(95 downto 48) := localMac;
      hdr(111 downto 96) := ETH_TYPE_LLDP_C;

      -- r.beat is 0 between frames: the first beat is read right away
      if (r.busy = '0') and (v.pending = '1') then
         v.pending := '0';
         v.busy    := '1';
      end if;

      if (v.busy = '1') and (v.txMaster.tValid = '0') then
         data := ramDoutB;
         if r.dflt = '1' then
            -- firmware default frame, localMac as chassis ID and port ID
            frame                      := DEFAULT_FRAME_C.data;
            frame(8*17+47 downto 8*17) := localMac;
            frame(8*26+47 downto 8*26) := localMac;
            for b in 0 to BEATS_C-1 loop
               if r.beat = b then
                  data := frame(8*BEAT_BYTES_C*(b+1)-1 downto 8*BEAT_BYTES_C*b);
               end if;
            end loop;
         end if;
         for i in 0 to BEAT_BYTES_C-1 loop
            if to_integer(r.beat)*BEAT_BYTES_C + i >= r.len then
               data(8*i+7 downto 8*i) := x"00";
            end if;
         end loop;
         for b in 0 to HDR_BEATS_C-1 loop
            for i in 0 to BEAT_BYTES_C-1 loop
               if (r.beat = b) and (b*BEAT_BYTES_C + i < HDR_BYTES_C) then
                  data(8*i+7 downto 8*i) := hdr(8*(b*BEAT_BYTES_C+i)+7 downto 8*(b*BEAT_BYTES_C+i));
               end if;
            end loop;
         end loop;

         v.txMaster                                  := axiStreamMasterInit(AXIS_CONFIG_G);
         v.txMaster.tValid                           := '1';
         v.txMaster.tData(8*BEAT_BYTES_C-1 downto 0) := data;
         v.txMaster.tKeep                            := genTKeep(BEAT_BYTES_C);
         axiStreamSetUserBit(AXIS_CONFIG_G, v.txMaster, EMAC_SOF_BIT_C, toSl(r.beat = 0), 0);
         if r.beat = r.lastBeat then
            v.txMaster.tLast := '1';
            v.txMaster.tKeep := genTKeep(r.lastBytes);
            v.busy           := '0';
            v.beat           := (others => '0');
            v.txCount        := slv(unsigned(r.txCount) + 1);
         else
            v.beat := r.beat + 1;
         end if;
      end if;

      -- Frame shape of UserFrame and Length, at least 60 bytes on the wire
      if v.busy = '0' then
         v.dflt := not v.userFrame;
         len    := to_integer(unsigned(v.length));
         if len > BUF_BYTES_C then
            len := BUF_BYTES_C;
         end if;
         if v.dflt = '1' then
            len := DEFAULT_FRAME_C.len;
         end if;
         wire := len;
         if wire < MIN_FRAME_C then
            wire := MIN_FRAME_C;
         end if;
         v.len       := len;
         v.lastBeat  := (wire - 1) / BEAT_BYTES_C;
         v.lastBytes := wire - BEAT_BYTES_C*v.lastBeat;
      end if;

      -- Outputs
      axilReadSlave  <= r.axilReadSlave;
      axilWriteSlave <= r.axilWriteSlave;
      obLldpMaster   <= r.txMaster;

      -- Reset
      if (RST_ASYNC_G = false and rst = RST_POLARITY_G) then
         v := REG_INIT_C;
      end if;

      -- Register the variable for next clock cycle
      rin <= v;

   end process comb;

   seq : process (clk, rst) is
   begin
      if (RST_ASYNC_G and rst = RST_POLARITY_G) then
         r <= REG_INIT_C after TPD_G;
      elsif rising_edge(clk) then
         r <= rin after TPD_G;
      end if;
   end process seq;

   ---------------------------
   -- Frame buffer: LUT RAM with asynchronous reads, one row per beat;
   -- port A written and read back over AXI-Lite, port B read by the output
   -- (the output reads a beat on the cycle it starts, hence no BRAM)
   ---------------------------
   U_Buffer : entity surf.LutRam
      generic map (
         TPD_G        => TPD_G,
         REG_EN_G     => false,         -- asynchronous reads on both ports
         BYTE_WR_EN_G => true,
         DATA_WIDTH_G => 8*BEAT_BYTES_C,
         BYTE_WIDTH_G => 8,
         ADDR_WIDTH_G => ADDR_WIDTH_C,
         NUM_PORTS_G  => 2)
      port map (
         clka    => clk,                -- [in]
         weaByte => r.ramBe,            -- [in]
         addra   => r.ramAddr,          -- [in]
         dina    => r.ramDin,           -- [in]
         douta   => ramDoutA,           -- [out]
         clkb    => clk,                -- [in]
         addrb   => slv(r.beat),        -- [in]
         doutb   => ramDoutB);          -- [out]

end rtl;
