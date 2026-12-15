-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: ARP Engine
--
-- Address conflict detection and probing (RFC 5227), built when PROBE_EN_G
-- (else probeBusy, conflict, probed, conflictMac and conflictCnt stay zero):
--   * any received ARP frame from another MAC that uses our IP as sender is
--     a conflict (section 2.4): conflict is set, conflictMac and conflictCnt
--     updated;
--   * a probe for our IP from another MAC (request, sender IP 0.0.0.0,
--     target our IP) sets probed: a conflict only while we probe ourselves
--     (section 2.1.1), otherwise e.g. a switch tracking devices, so software
--     decides;
--   * probeReq sends probeNum probes (sender IP 0.0.0.0, target our IP),
--     probeMs apart, the first right away, and clears conflict and probed;
--     probeBusy stays high until probeMs after the last probe, so a reply
--     to it is seen before it falls;
--   * announceReq sends one announcement (gratuitous request, sender and
--     target IP ours);
--   * conflictClr clears conflict and probed;
--   * without an IP address (localIp = 0, e.g. before DHCP) probeReq and
--     announceReq send nothing and conflicts are not checked.
-- Software sequence: probe, wait for probeBusy low, announce only if
-- neither conflict nor probed is set.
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
use ieee.std_logic_unsigned.all;
use ieee.std_logic_arith.all;

library surf;
use surf.StdRtlPkg.all;
use surf.AxiStreamPkg.all;
use surf.SsiPkg.all;
use surf.EthMacPkg.all;

entity ArpEngine is
   generic (
      TPD_G          : time     := 1 ns;
      RST_POLARITY_G : sl       := '1';  -- '1' for active HIGH reset, '0' for active LOW reset
      RST_ASYNC_G    : boolean  := false;
      CLIENT_SIZE_G  : positive := 1;
      PROBE_EN_G     : boolean  := false;  -- Address conflict detection and probing (RFC 5227)
      CLK_FREQ_G     : real     := 156.25E+06);  -- In units of Hz
   port (
      -- Local Configuration
      localMac      : in  slv(47 downto 0);
      localIp       : in  slv(31 downto 0);
      -- Interface to Client Engine(s)
      arpReqMasters : in  AxiStreamMasterArray(CLIENT_SIZE_G-1 downto 0);  -- Request via IP address
      arpReqSlaves  : out AxiStreamSlaveArray(CLIENT_SIZE_G-1 downto 0);
      arpAckMasters : out AxiStreamMasterArray(CLIENT_SIZE_G-1 downto 0);  -- Respond with MAC address
      arpAckSlaves  : in  AxiStreamSlaveArray(CLIENT_SIZE_G-1 downto 0);
      -- Address conflict detection and probing (RFC 5227)
      probeReq      : in  sl               := '0';  -- pulse: send probeNum probes
      announceReq   : in  sl               := '0';  -- pulse: send one announcement
      conflictClr   : in  sl               := '0';  -- pulse: clear conflict and probed
      probeNum      : in  slv(3 downto 0)  := x"3";
      probeMs       : in  slv(15 downto 0) := toSlv(1000, 16);
      probeBusy     : out sl;
      conflict      : out sl;
      probed        : out sl;
      conflictMac   : out slv(47 downto 0);
      conflictCnt   : out slv(31 downto 0);
      -- Interface to Ethernet Frame MUX/DEMUX
      ibArpMaster   : in  AxiStreamMasterType;
      ibArpSlave    : out AxiStreamSlaveType;
      obArpMaster   : out AxiStreamMasterType;
      obArpSlave    : in  AxiStreamSlaveType;
      -- Clock and Reset
      clk           : in  sl;
      rst           : in  sl);
end ArpEngine;

architecture rtl of ArpEngine is

   -- ARP Constants
   constant BROADCAST_MAC_C  : slv(47 downto 0) := (others => '1');
   constant HARDWWARE_TYPE_C : slv(15 downto 0) := x"0100";  -- HardwareType = ETH = 0x0001
   constant PROTOCOL_TYPE_C  : slv(15 downto 0) := x"0008";  -- ProtocolType = IP  = 0x0800
   constant HARDWWARE_LEN_C  : slv(7 downto 0)  := x"06";  -- HardwareLength = 6 (6 Bytes/MAC)
   constant PROTOCOL_LEN_C   : slv(7 downto 0)  := x"04";  -- ProtocolLength = 4 (6 Bytes/IP)
   constant ARP_REQ_C        : slv(15 downto 0) := x"0100";  -- OpCode = ARP Request  = 0x0001
   constant ARP_REPLY_C      : slv(15 downto 0) := x"0200";  -- OpCode = ARP Reply    = 0x0002
   constant TIMER_1_SEC_C    : natural          := getTimeRatio(CLK_FREQ_G, 1.0);
   constant TIMER_1_MS_C     : positive         := maximum(getTimeRatio(CLK_FREQ_G, 1.0E+3), 1);

   type StateType is (
      IDLE_S,
      RX_S,
      CHECK_S,
      SCAN_S,
      TX_S);

   type RegType is record
      cnt           : natural range 0 to 3;
      tData         : Slv128Array(2 downto 0);
      ibArpSlave    : AxiStreamSlaveType;
      txArpMaster   : AxiStreamMasterType;
      arpReqSlaves  : AxiStreamSlaveArray(CLIENT_SIZE_G-1 downto 0);
      arpAckMasters : AxiStreamMasterArray(CLIENT_SIZE_G-1 downto 0);
      arpTimers     : NaturalArray(CLIENT_SIZE_G-1 downto 0);
      reqCnt        : natural range 0 to CLIENT_SIZE_G-1;
      ackCnt        : natural range 0 to CLIENT_SIZE_G-1;
      msCnt         : natural range 0 to TIMER_1_MS_C-1;
      probeCnt      : slv(3 downto 0);
      probeTimer    : slv(15 downto 0);
      announce      : sl;
      conflict      : sl;
      probed        : sl;
      conflictMac   : slv(47 downto 0);
      conflictCnt   : slv(31 downto 0);
      state         : StateType;
   end record RegType;
   constant REG_INIT_C : RegType := (
      cnt           => 0,
      tData         => (others => (others => '0')),
      ibArpSlave    => AXI_STREAM_SLAVE_INIT_C,
      txArpMaster   => AXI_STREAM_MASTER_INIT_C,
      arpReqSlaves  => (others => AXI_STREAM_SLAVE_INIT_C),
      arpAckMasters => (others => AXI_STREAM_MASTER_INIT_C),
      arpTimers     => (others => 0),
      reqCnt        => 0,
      ackCnt        => 0,
      msCnt         => 0,
      probeCnt      => (others => '0'),
      probeTimer    => (others => '0'),
      announce      => '0',
      conflict      => '0',
      probed        => '0',
      conflictMac   => (others => '0'),
      conflictCnt   => (others => '0'),
      state         => IDLE_S);

   signal r   : RegType := REG_INIT_C;
   signal rin : RegType;

   -- attribute dont_touch      : string;
   -- attribute dont_touch of r : signal is "TRUE";

begin

   comb : process (announceReq, arpAckSlaves, arpReqMasters, conflictClr,
                   ibArpMaster, localIp, localMac, obArpSlave, probeMs,
                   probeNum, probeReq, r, rst) is
      variable v : RegType;
   begin
      -- Latch the current value
      v := r;

      -- Reset the flags
      v.ibArpSlave := AXI_STREAM_SLAVE_INIT_C;
      if obArpSlave.tReady = '1' then
         v.txArpMaster := AXI_STREAM_MASTER_INIT_C;
      end if;
      for i in CLIENT_SIZE_G-1 downto 0 loop
         v.arpReqSlaves(i) := AXI_STREAM_SLAVE_INIT_C;
         if arpAckSlaves(i).tReady = '1' then
            v.arpAckMasters(i) := AXI_STREAM_MASTER_INIT_C;
         end if;
      end loop;

      -- Update the timers
      for i in CLIENT_SIZE_G-1 downto 0 loop
         if r.arpTimers(i) /= 0 then
            -- Decrement the timers
            v.arpTimers(i) := r.arpTimers(i) - 1;
         end if;
      end loop;

      -- Probe interval timer (ms)
      if r.msCnt = TIMER_1_MS_C-1 then
         v.msCnt := 0;
         if r.probeTimer /= 0 then
            v.probeTimer := r.probeTimer - 1;
         end if;
      else
         v.msCnt := r.msCnt + 1;
      end if;

      -- Conflict clear, also on a probe request (a conflict seen below wins)
      if (probeReq = '1') or (conflictClr = '1') then
         v.conflict := '0';
         v.probed   := '0';
      end if;

      -- State Machine
      case r.state is
         ----------------------------------------------------------------------
         when IDLE_S =>
            -- Reset the counter
            v.cnt := 0;
            -- Check for inbound data
            if (ibArpMaster.tValid = '1') then
               -- Next state
               v.state := RX_S;
            -- Check for an announcement or a probe to send
            elsif PROBE_EN_G and ((r.announce = '1') or ((r.probeCnt /= 0) and (r.probeTimer = 0))) then
               -- ARP request: target MAC zero, target IP ours
               v.tData(0)(47 downto 0)    := BROADCAST_MAC_C;
               v.tData(0)(95 downto 48)   := localMac;
               v.tData(0)(111 downto 96)  := ARP_TYPE_C;
               v.tData(0)(127 downto 112) := HARDWWARE_TYPE_C;
               v.tData(1)(15 downto 0)    := PROTOCOL_TYPE_C;
               v.tData(1)(23 downto 16)   := HARDWWARE_LEN_C;
               v.tData(1)(31 downto 24)   := PROTOCOL_LEN_C;
               v.tData(1)(47 downto 32)   := ARP_REQ_C;
               v.tData(1)(95 downto 48)   := localMac;
               v.tData(2)(47 downto 0)    := (others => '0');
               v.tData(2)(79 downto 48)   := localIp;
               v.tData(2)(127 downto 80)  := (others => '0');
               if (r.announce = '1') then
                  -- Announcement: sender IP ours
                  v.tData(1)(127 downto 96) := localIp;
                  v.announce                := '0';
               else
                  -- Probe: sender IP 0.0.0.0
                  v.tData(1)(127 downto 96) := (others => '0');
                  v.probeCnt                := r.probeCnt - 1;
                  v.probeTimer              := probeMs;
                  v.msCnt                   := 0;  -- Restart the prescaler: a full probeMs to the next probe
               end if;
               -- Next state
               v.state := TX_S;
            else
               -- Increment the counter
               if r.reqCnt = (CLIENT_SIZE_G-1) then
                  v.reqCnt := 0;
               else
                  v.reqCnt := r.reqCnt + 1;
               end if;
               -- Check the tValid and timer
               if (arpReqMasters(r.reqCnt).tValid = '1') and (r.arpTimers(r.reqCnt) = 0) then
                  -- Set the timer
                  v.arpTimers(r.reqCnt) := TIMER_1_SEC_C;
                  -- Check if localhost
                  if localIp = arpReqMasters(r.reqCnt).tData(31 downto 0) then
                     -- ACK the request
                     v.arpReqSlaves(r.reqCnt).tReady              := '1';
                     v.arpAckMasters(r.reqCnt).tValid             := '1';
                     v.arpAckMasters(r.reqCnt).tData(47 downto 0) := localMac;
                  else
                     v.tData(0)(47 downto 0)    := BROADCAST_MAC_C;
                     v.tData(0)(95 downto 48)   := localMac;
                     v.tData(0)(111 downto 96)  := ARP_TYPE_C;
                     v.tData(0)(127 downto 112) := HARDWWARE_TYPE_C;
                     v.tData(1)(15 downto 0)    := PROTOCOL_TYPE_C;
                     v.tData(1)(23 downto 16)   := HARDWWARE_LEN_C;
                     v.tData(1)(31 downto 24)   := PROTOCOL_LEN_C;
                     v.tData(1)(47 downto 32)   := ARP_REQ_C;
                     v.tData(1)(95 downto 48)   := localMac;
                     v.tData(1)(127 downto 96)  := localIp;
                     v.tData(2)(47 downto 0)    := BROADCAST_MAC_C;
                     v.tData(2)(79 downto 48)   := arpReqMasters(r.reqCnt).tData(31 downto 0);  -- Known IP address
                     v.tData(2)(127 downto 80)  := (others => '0');
                     -- Next state
                     v.state                    := TX_S;
                  end if;
               end if;
            end if;
         ----------------------------------------------------------------------
         when RX_S =>
            -- Check for data
            if (ibArpMaster.tValid = '1') then
               -- Accept for data
               v.ibArpSlave.tReady := '1';
               -- Word[0]
               if r.cnt = 0 then
                  v.tData(0) := ibArpMaster.tData(127 downto 0);
                  if (ssiGetUserSof(EMAC_AXIS_CONFIG_C, ibArpMaster) = '1') then
                     -- Increment the counter
                     v.cnt := r.cnt + 1;
                  else
                     -- Next state
                     v.state := IDLE_S;
                  end if;
               -- Word[1]
               elsif r.cnt = 1 then
                  v.tData(1) := ibArpMaster.tData(127 downto 0);
                  if (ibArpMaster.tLast = '0') then
                     -- Increment the counter
                     v.cnt := r.cnt + 1;
                  else
                     -- Next state
                     v.state := IDLE_S;
                  end if;
               -- Word[2]
               elsif r.cnt = 2 then
                  v.tData(2) := ibArpMaster.tData(127 downto 0);
                  if (ibArpMaster.tLast = '0') then
                     -- Increment the counter
                     v.cnt := r.cnt + 1;
                  else
                     -- Check for EOFE error
                     if (ssiGetUserEofe(EMAC_AXIS_CONFIG_C, ibArpMaster) = '1') then
                        -- Next state
                        v.state := IDLE_S;
                     else
                        -- Next state
                        v.state := CHECK_S;
                     end if;
                  end if;
               -- Word[3] (or more)
               else
                  if ibArpMaster.tLast = '1' then
                     -- Check for EOFE error
                     if (ssiGetUserEofe(EMAC_AXIS_CONFIG_C, ibArpMaster) = '1') then
                        -- Next state
                        v.state := IDLE_S;
                     else
                        -- Next state
                        v.state := CHECK_S;
                     end if;
                  end if;
               end if;
            end if;
         ----------------------------------------------------------------------
         when CHECK_S =>
            -- Default next state
            v.state := IDLE_S;
            -- Reset the counter
            v.cnt   := 0;
            if (r.tData(0)(127 downto 112) = HARDWWARE_TYPE_C)  -- Check for valid Hardware type
               and (r.tData(1)(15 downto 0) = PROTOCOL_TYPE_C)  -- Check for valid Protocol type
               and (r.tData(1)(23 downto 16) = HARDWWARE_LEN_C)  -- Check for valid Hardware Length
               and (r.tData(1)(31 downto 24) = PROTOCOL_LEN_C) then  -- Check for valid Protocol Length
               if PROBE_EN_G and (localIp /= 0) and (r.tData(1)(95 downto 48) /= localMac) then
                  -- Another MAC using our IP address as sender: conflict (RFC 5227 section 2.4)
                  if (r.tData(1)(127 downto 96) = localIp) then
                     v.conflict    := '1';
                     v.conflictMac := r.tData(1)(95 downto 48);
                     v.conflictCnt := r.conflictCnt + 1;
                  -- Another MAC probing for our IP address (RFC 5227 section 2.1.1)
                  elsif (r.tData(1)(127 downto 96) = 0) and (r.tData(2)(79 downto 48) = localIp)
                     and (r.tData(1)(47 downto 32) = ARP_REQ_C) then
                     v.probed := '1';
                  end if;
               end if;
               -- Check OP-CODE = ARP Request
               if (r.tData(1)(47 downto 32) = ARP_REQ_C) then
                  -- Check if the target IP address matches local address
                  if r.tData(2)(79 downto 48) = localIp then
                     -- Modified the local buffer to become a reply packet
                     v.tData(0)(47 downto 0)   := r.tData(0)(95 downto 48);
                     v.tData(0)(95 downto 48)  := localMac;
                     v.tData(1)(47 downto 32)  := ARP_REPLY_C;
                     v.tData(1)(95 downto 48)  := localMac;
                     v.tData(1)(127 downto 96) := localIp;
                     v.tData(2)(47 downto 0)   := r.tData(1)(95 downto 48);
                     v.tData(2)(79 downto 48)  := r.tData(1)(127 downto 96);
                     v.tData(2)(127 downto 80) := (others => '0');
                     -- Next state
                     v.state                   := TX_S;
                  end if;
               -- Check OP-CODE = ARP Reply
               elsif (r.tData(1)(47 downto 32) = ARP_REPLY_C) then
                  -- Check if the target IP + MAC address matches local address
                  if (r.tData(2)(47 downto 0) = localMac) and (r.tData(2)(79 downto 48) = localIp) then
                     -- Next state
                     v.state := SCAN_S;
                  end if;
               end if;
            end if;
         ----------------------------------------------------------------------
         when SCAN_S =>
            -- Check the tValid
            if (arpReqMasters(r.ackCnt).tValid = '1') and (v.arpAckMasters(r.ackCnt).tValid = '0') then
               -- Check if Source's IP address match request IP address
               if arpReqMasters(r.ackCnt).tData(31 downto 0) = r.tData(1)(127 downto 96) then
                  -- ACK the request
                  v.arpReqSlaves(r.ackCnt).tReady              := '1';
                  v.arpAckMasters(r.ackCnt).tValid             := '1';
                  v.arpAckMasters(r.ackCnt).tData(47 downto 0) := r.tData(1)(95 downto 48);  -- Source's MAC address
                  -- Reset the timer
                  v.arpTimers(r.ackCnt)                        := 0;
               end if;
            end if;
            -- Check the counter
            if r.ackCnt = (CLIENT_SIZE_G-1) then
               -- Reset the counter
               v.ackCnt := 0;
               -- Next state
               v.state  := IDLE_S;
            else
               v.ackCnt := r.ackCnt + 1;
            end if;
         ----------------------------------------------------------------------
         when TX_S =>
            -- Check if ready to move data
            if v.txArpMaster.tValid = '0' then
               -- Move data
               v.txArpMaster.tValid              := '1';
               v.txArpMaster.tData(127 downto 0) := r.tData(r.cnt);
               -- Increment the counter
               v.cnt                             := r.cnt + 1;
               if r.cnt = 0 then
                  ssiSetUserSof(EMAC_AXIS_CONFIG_C, v.txArpMaster, '1');
               elsif r.cnt = 2 then
                  -- Set the EOF flag
                  v.txArpMaster.tLast              := '1';
                  -- Set the tKeep
                  v.txArpMaster.tKeep(15 downto 0) := x"03FF";
                  -- Next state
                  v.state                          := IDLE_S;
               end if;
            end if;
      ----------------------------------------------------------------------
      end case;

      -- Probe and announce requests (none without an IP address): after the
      -- state machine, so a request on the cycle a probe or an announcement
      -- is launched is not overwritten
      if (probeReq = '1') and (localIp /= 0) then
         v.probeCnt   := probeNum;
         v.probeTimer := (others => '0');
      end if;
      if (announceReq = '1') and (localIp /= 0) then
         v.announce := '1';
      end if;

      -- Combinatorial outputs before the reset
      arpReqSlaves <= v.arpReqSlaves;
      ibArpSlave   <= v.ibArpSlave;

      -- Conflict detection and probing not built
      if not PROBE_EN_G then
         v.msCnt       := REG_INIT_C.msCnt;
         v.probeCnt    := REG_INIT_C.probeCnt;
         v.probeTimer  := REG_INIT_C.probeTimer;
         v.announce    := REG_INIT_C.announce;
         v.conflict    := REG_INIT_C.conflict;
         v.probed      := REG_INIT_C.probed;
         v.conflictMac := REG_INIT_C.conflictMac;
         v.conflictCnt := REG_INIT_C.conflictCnt;
      end if;

      -- Reset
      if (RST_ASYNC_G = false and rst = RST_POLARITY_G) then
         v := REG_INIT_C;
      end if;

      -- Register the variable for next clock cycle
      rin <= v;

      -- Registered Outputs
      arpAckMasters <= r.arpAckMasters;
      obArpMaster   <= r.txArpMaster;
      probeBusy     <= toSl((r.probeCnt /= 0) or (r.probeTimer /= 0));  -- until probeMs after the last probe
      conflict      <= r.conflict;
      probed        <= r.probed;
      conflictMac   <= r.conflictMac;
      conflictCnt   <= r.conflictCnt;

   end process comb;

   seq : process (clk, rst) is
   begin
      if (RST_ASYNC_G and rst = RST_POLARITY_G) then
         r <= REG_INIT_C after TPD_G;
      elsif rising_edge(clk) then
         r <= rin after TPD_G;
      end if;
   end process seq;

end rtl;
