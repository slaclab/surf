-------------------------------------------------------------------------------
-- Title      : RSSI Protocol: https://confluence.slac.stanford.edu/x/1IyfD
-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description:
--  Handles RSSI counters, timeouts, and statuses:
--  - Re-transmission timeout and request,
--  - NULL segment transmission (Client),
--  - Receive-silence timeout detection (both roles),
--  - Periodic ACK/BUSY status with an ACK fallback for blocked client NULLs,
--  - Acknowledgment timeout and request,
--  - Valid segment counter,
--  - Dropped segment counter.
--
--  Status register:
--    statusReg_o(0) : Connection Active
--    statusReg_o(1) : Retained TX entry exhausted its retransmission budget
--    statusReg_o(2) : Receive-silence timeout reached r.nullTout;
--    statusReg_o(3) : Error in acknowledgment mechanism
--    statusReg_o(4) : SSI Frame length too long
--    statusReg_o(5) : Connection to peer timed out
--    statusReg_o(6) : Client rejected the connection (parameters out of range)
--                     Server proposed new parameters (parameters out of range)
--    statusReg_o(7) : Local busy
--    statusReg_o(8) : Remote busy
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
use surf.RssiPkg.all;

entity RssiMonitor is
   generic (
      TPD_G               : time     := 1 ns;
      TIMEOUT_UNIT_G      : real     := 1.0E-6;  -- us
      CLK_FREQUENCY_G     : real     := 100.0E6;
      SERVER_G            : boolean  := true;
      WINDOW_ADDR_SIZE_G  : positive := 7;
      STATUS_WIDTH_G      : positive := 8;
      CNT_WIDTH_G         : positive := 32;
      RETRANSMIT_ENABLE_G : boolean  := true
   --
   );
   port (
      clk_i : in sl;
      rst_i : in sl;

      -- Connection FSM indicating active connection
      connActive_i : in sl;

      -- Local Busy Flag
      localBusy_i : in sl;

      -- Timeout and counter values
      rssiParam_i : in RssiParamType;

      -- Flags from Rx module
      rxFlags_i : in FlagsType;

      --
      rxLastSeqN_i   : in slv(7 downto 0);
      -- Same frozen ACK value used by RssiHeaderReg during header construction.
      txAckSeqN_i    : in slv(7 downto 0);
      txBusy_i       : in sl;
      rxWindowSize_i : in integer range 1 to 2 ** (WINDOW_ADDR_SIZE_G);

      -- Do not request resend if tx buffer empty
      txBufferEmpty_i  : in sl;
      retryExhausted_i : in sl;
      remoteBusy_o     : out sl;

      -- Valid received packet
      rxValid_i     : in sl;
      rxDuplicate_i : in sl;
      rxDrop_i      : in sl;

      --
      ackHeadSt_i  : in sl;
      rstHeadSt_i  : in sl;
      dataHeadSt_i : in sl;
      nullHeadSt_i : in sl;

      -- Internal Errors and Timeouts
      lenErr_i       : in sl;
      ackErr_i       : in sl;
      peerConnTout_i : in sl;
      paramReject_i  : in sl;

      -- Packet transmission requests
      sndResend_o : out sl;
      sndNull_o   : out sl;
      sndAck_o    : out sl;

      -- Connection close request
      closeRq_o : out sl;

      -- Internal statuses
      statusReg_o : out slv(STATUS_WIDTH_G downto 0);
      dropCnt_o   : out slv(CNT_WIDTH_G-1 downto 0);
      validCnt_o  : out slv(CNT_WIDTH_G-1 downto 0);
      resendCnt_o : out slv(CNT_WIDTH_G-1 downto 0);
      reconCnt_o  : out slv(CNT_WIDTH_G-1 downto 0)
      );
end entity RssiMonitor;

architecture rtl of RssiMonitor is

   constant SAMPLES_PER_TIME_C : integer := integer(TIMEOUT_UNIT_G * CLK_FREQUENCY_G);

   -- Preserve floor(value * samples / divisor) without an integer-sized
   -- product or a second arithmetic package. Split the constant factor into
   -- quotient and remainder: value * (samples / divisor) +
   -- (value * (samples mod divisor)) / divisor. With divisors 1..3, only
   -- the remainder product uses integer arithmetic and is at most 131070.
   function timeoutTicks (value : slv(15 downto 0); divisor : positive range 1 to 3 := 1) return slv is
      variable ticks : slv(15 + bitSize(SAMPLES_PER_TIME_C) downto 0);
   begin
      ticks := value * toSlv(SAMPLES_PER_TIME_C / divisor, bitSize(SAMPLES_PER_TIME_C));
      ticks := ticks + (conv_integer(value) * (SAMPLES_PER_TIME_C mod divisor)) / divisor;
      if (ticks = 0) then
         ticks := toSlv(1, ticks'length);
      end if;
      return ticks;
   end function timeoutTicks;

   constant MAX_TOUT_CNT_C     : slv(rssiParam_i.retransTout'left + bitSize(SAMPLES_PER_TIME_C) downto 0)  := (others => '1');
   constant MAX_NULL_CNT_C     : slv(rssiParam_i.nullSegTout'left + bitSize(SAMPLES_PER_TIME_C) downto 0)  := (others => '1');
   constant MAX_ACK_TOUT_CNT_C : slv(rssiParam_i.cumulAckTout'left + bitSize(SAMPLES_PER_TIME_C) downto 0) := (others => '1');

   type RegType is record
      -- BUSY is retained only after complete RX admission.
      remoteBusy : sl;

      -- Retransmission
      retransToutCnt : slv(rssiParam_i.retransTout'left + bitSize(SAMPLES_PER_TIME_C) downto 0);
      sndResend      : sl;
      sndResendD1    : sl;
      retransMax     : sl;

      -- Null packet send/timeout
      nullToutCnt : slv(rssiParam_i.nullSegTout'left + bitSize(SAMPLES_PER_TIME_C) downto 0);
      sndNull     : sl;
      nullTout    : sl;

      statusCnt      : slv(rssiParam_i.nullSegTout'left + bitSize(SAMPLES_PER_TIME_C) downto 0);
      advertisedBusy : sl;

      -- Ack packet cumulative/timeout
      ackToutCnt     : slv(rssiParam_i.cumulAckTout'left + bitSize(SAMPLES_PER_TIME_C) downto 0);
      lastAckSeqN    : slv(7 downto 0);
      sndAck         : sl;
      ackRefresh     : sl;
      refreshAckN    : slv(7 downto 0);
      headerActiveD1 : sl;

      -- For detecting rising edge
      connActiveD1 : sl;

      --
      status    : slv(STATUS_WIDTH_G - 1 downto 0);
      validCnt  : slv(CNT_WIDTH_G - 1 downto 0);
      dropCnt   : slv(CNT_WIDTH_G - 1 downto 0);
      reconCnt  : slv(CNT_WIDTH_G - 1 downto 0);
      resendCnt : slv(CNT_WIDTH_G - 1 downto 0);
   --
   end record RegType;

   constant REG_INIT_C : RegType := (
      remoteBusy     => '0',
      statusCnt      => (others => '0'),
      advertisedBusy => '0',

      -- Retransmission
      retransToutCnt => (others => '0'),
      sndResend      => '0',
      sndResendD1    => '0',
      retransMax     => '0',

      -- Null packet send/timeout
      nullToutCnt => (others => '0'),
      sndnull     => '0',
      nullTout    => '0',

      -- Ack packet cumulative/timeout
      ackToutCnt     => (others => '0'),
      lastAckSeqN    => (others => '0'),
      sndAck         => '0',
      ackRefresh     => '0',
      refreshAckN    => (others => '0'),
      headerActiveD1 => '0',

      -- For detecting rising edge
      connActiveD1 => '0',

      -- Statuses
      status    => (others => '0'),
      validCnt  => (others => '0'),
      dropCnt   => (others => '0'),
      reconCnt  => (others => '0'),
      resendCnt => (others => '0')
      );

   signal r        : RegType := REG_INIT_C;
   signal rin      : RegType;
   signal s_status : slv(STATUS_WIDTH_G - 1 downto 0);
--

begin

   -- Status assignment
   s_status(0) <= r.retransMax;
   s_status(1) <= r.nullTout;
   s_status(2) <= ackErr_i;
   s_status(3) <= lenErr_i;
   s_status(4) <= peerConnTout_i;
   s_status(5) <= paramReject_i;
   s_status(6) <= localBusy_i;
   s_status(7) <= r.remoteBusy;       -- Remote busy

   comb : process (ackHeadSt_i, connActive_i, dataHeadSt_i, localBusy_i,
                   nullHeadSt_i, r, rssiParam_i, rstHeadSt_i, rst_i, rxDrop_i,
                   rxFlags_i, rxLastSeqN_i, rxValid_i, rxWindowSize_i,
                   s_status, txAckSeqN_i, txBufferEmpty_i, retryExhausted_i,
                   rxDuplicate_i, txBusy_i) is
      variable v            : RegType;
      variable headerActive : sl;
      variable statusPeriod : slv(MAX_NULL_CNT_C'range);
      variable headerStart  : boolean;
   begin
      v := r;
      headerActive := ackHeadSt_i or dataHeadSt_i or nullHeadSt_i or rstHeadSt_i;
      v.headerActiveD1 := headerActive;
      headerStart := (headerActive = '1' and r.headerActiveD1 = '0');
      statusPeriod := timeoutTicks(rssiParam_i.nullSegTout, 3);
      if (localBusy_i = '1' and timeoutTicks(rssiParam_i.retransTout, 2) < statusPeriod) then
         statusPeriod := timeoutTicks(rssiParam_i.retransTout, 2);
      end if;

      -- Parser flags can change before checksum, framing and payload checks
      -- finish. A rejected segment must not alter retained peer flow control.
      if (connActive_i = '0') then
         v.remoteBusy := '0';
      elsif (rxValid_i = '1') then
         v.remoteBusy := rxFlags_i.busy;
      end if;

      -- DFF for rising edge detection
      v.connActiveD1 := connActive_i;

      -- /////////////////////////////////////////////////////////
      ------------------------------------------------------------
      -- Retransmission timeout
      ------------------------------------------------------------
      -- /////////////////////////////////////////////////////////

      -- Retransmission Timeout counter
      if (connActive_i = '0' or
          r.sndResend = '1' or
          v.remoteBusy = '1' or
          dataHeadSt_i = '1' or
          rstHeadSt_i = '1' or
          nullHeadSt_i = '1' or
          txBufferEmpty_i = '1' or
          RETRANSMIT_ENABLE_G = false   -- Disable retransmissions
          ) then
         v.retransToutCnt := (others => '0');
      elsif (r.retransToutCnt /= MAX_TOUT_CNT_C) then
         v.retransToutCnt := r.retransToutCnt+1;
      end if;

      -- Resend request SRFF
      if (connActive_i = '0' or
          v.remoteBusy = '1' or
          dataHeadSt_i = '1' or
          rstHeadSt_i = '1' or
          nullHeadSt_i = '1' or
          txBufferEmpty_i = '1'
          ) then
         v.sndResend := '0';
      elsif (r.retransToutCnt >= timeoutTicks(rssiParam_i.retransTout)) then
         v.sndResend := '1';

      end if;

      -- Pipeline sndResend for edge detection
      v.sndResendD1 := r.sndResend;

      -- /////////////////////////////////////////////////////////
      ------------------------------------------------------------
      -- Retransmission exhaustion
      ------------------------------------------------------------
      -- /////////////////////////////////////////////////////////
      -- The TX window owns per-entry budgets; ACK traffic cannot erase them.
      if (connActive_i = '0') then
         v.retransMax := '0';
      else
         v.retransMax := retryExhausted_i;
      end if;

      -- /////////////////////////////////////////////////////////
      ------------------------------------------------------------
      -- Null Segment transmit/timeout
      ------------------------------------------------------------
      -- /////////////////////////////////////////////////////////

      -- Receive silence is independent of our own transmissions, in both
      -- roles. Only a fully accepted peer segment restarts this deadline.
      if (connActive_i = '0' or r.connActiveD1 = '0' or RETRANSMIT_ENABLE_G = false) then
         v.nullToutCnt := (others => '0');
         v.nullTout := '0';
      elsif (rxValid_i = '1') then
         v.nullToutCnt := (others => '0');
      else
         if (r.nullToutCnt /= MAX_NULL_CNT_C) then
            v.nullToutCnt := r.nullToutCnt + 1;
         end if;
         if (v.nullToutCnt >= timeoutTicks(rssiParam_i.nullSegTout)) then
            v.nullTout := '1';
         end if;
      end if;

      -- A received ACK never restarts the transmit-status deadline. Count
      -- through held headers; local transport delay belongs to the service
      -- bound, not an indefinitely restarted timer.
      if (connActive_i = '0' or r.connActiveD1 = '0' or headerStart or
          RETRANSMIT_ENABLE_G = false) then
         v.statusCnt := (others => '0');
         v.sndNull := '0';
      elsif (r.statusCnt /= MAX_NULL_CNT_C) then
         v.statusCnt := r.statusCnt + 1;
      end if;

      if (connActive_i = '0') then
         v.advertisedBusy := '0';
      elsif (headerStart) then
         v.advertisedBusy := txBusy_i;
      end if;

      -- /////////////////////////////////////////////////////////
      ------------------------------------------------------------
      -- Acknowledgment cumulative/timeout
      ------------------------------------------------------------
      -- /////////////////////////////////////////////////////////

      -- Retire only the ACK snapshot encoded in the header. RX delivery may
      -- advance during this multi-cycle strobe and must remain pending.
      if (connActive_i = '0') then
         v.lastAckSeqN := rxLastSeqN_i;
      elsif (
         ackHeadSt_i = '1' or
         dataHeadSt_i = '1' or
         rstHeadSt_i = '1' or
         nullHeadSt_i = '1'
         ) then
         v.lastAckSeqN := txAckSeqN_i;
      else
         v.lastAckSeqN := r.lastAckSeqN;
      end if;

      -- Timeout counter
      if (connActive_i = '0' or
          ackHeadSt_i = '1' or
          dataHeadSt_i = '1' or
          rstHeadSt_i = '1' or
          nullHeadSt_i = '1' or
          ((rxLastSeqN_i - r.lastAckSeqN) = 0 and localBusy_i = '0')
          ) then
         v.ackToutCnt := (others => '0');
      elsif ((rxLastSeqN_i - r.lastAckSeqN) > 0 and (rxLastSeqN_i - r.lastAckSeqN) <= rxWindowSize_i) or (localBusy_i = '1') then
         if (r.ackToutCnt /= MAX_ACK_TOUT_CNT_C) then
            v.ackToutCnt := r.ackToutCnt+1;
         end if;
      end if;

      -- Ack packet request SRFF
      if (connActive_i = '0' or
          ackHeadSt_i = '1' or
          dataHeadSt_i = '1' or
          nullHeadSt_i = '1' or
          rstHeadSt_i = '1'
          ) then
         v.sndAck := '0';

      -- Timeout acknowledgment request
      elsif ((rxLastSeqN_i - r.lastAckSeqN) > 0 and
             r.ackToutCnt >= timeoutTicks(rssiParam_i.cumulAckTout)) then
         v.sndAck := '1';

      -- Cumulative acknowledgment request
      elsif ((rxLastSeqN_i - r.lastAckSeqN) >= rssiParam_i.maxCumAck) then
         v.sndAck := '1';
      end if;

      -- A replacement request is serviced only by a newly constructed
      -- covering header. A duplicate arriving during an older, frozen header
      -- must survive its remaining strobe cycles. Event wins on the same edge.
      if (connActive_i = '0') then
         v.ackRefresh := '0';
         v.refreshAckN := rxLastSeqN_i;
         v.headerActiveD1 := '0';
      else
         if (headerStart and
             (txAckSeqN_i - r.refreshAckN) <= rxWindowSize_i) then
            v.ackRefresh := '0';
         end if;
         if (rxValid_i = '1' and (rxDuplicate_i = '1' or rxFlags_i.nul = '1')) then
            v.ackRefresh := '1';
            v.refreshAckN := rxLastSeqN_i;
         end if;
         if (v.ackRefresh = '1') then
            v.sndAck := '1';
         end if;
      end if;

      -- Pressure changes survive a frozen header carrying the old BUSY bit.
      -- On expiry, clients may use NULL only while the TX window is empty;
      -- otherwise both roles use an ACK-only status update without credit.
      if (connActive_i = '1') then
         if (localBusy_i /= v.advertisedBusy) then
            v.sndAck := '1';
         end if;
         if (RETRANSMIT_ENABLE_G and v.statusCnt >= statusPeriod) then
            if (not SERVER_G and txBufferEmpty_i = '1' and v.remoteBusy = '0') then
               v.sndNull := '1';
            else
               v.sndNull := '0';
               v.sndAck := '1';
            end if;
         end if;
      end if;

      -- /////////////////////////////////////////////////////////
      ------------------------------------------------------------
      -- Status register and valid and drop counters
      ------------------------------------------------------------
      -- /////////////////////////////////////////////////////////

      -- Register statuses until new connection is established
      if (connActive_i = '1' and r.connActiveD1 = '0') then
         v.status := (others => '0');
      elsif (s_status /= (s_status'range => '0')) then
         v.status := r.status or s_status;
      end if;

      -- Count valid packets
      if (connActive_i = '1' and r.connActiveD1 = '0') then
         v.validCnt := (others => '0');
      elsif (rxValid_i = '1') then
         v.validCnt := r.validCnt+1;
      end if;

      -- Count dropped packets
      if (connActive_i = '1' and r.connActiveD1 = '0') then
         v.dropCnt := (others => '0');
      elsif (rxDrop_i = '1') then
         v.dropCnt := r.dropCnt+1;
      end if;

      -- Count all retransmissions within the active connection
      if (connActive_i = '1' and r.connActiveD1 = '0') then
         v.resendCnt := (others => '0');
      elsif (r.sndResend = '1' and r.sndResendD1 = '0') then  -- Rising edge
         v.resendCnt := r.resendCnt+1;
      end if;

      -- Count all reconnections from reset
      if (connActive_i = '1' and r.connActiveD1 = '0') then
         v.reconCnt := r.reconCnt+1;
      end if;

      -- /////////////////////////////////////////////////////////
      if (rst_i = '1') then
         v := REG_INIT_C;
      end if;

      rin <= v;
   -----------------------------------------------------------
   end process comb;

   seq : process (clk_i) is
   begin
      if (rising_edge(clk_i)) then
         r <= rin after TPD_G;
      end if;
   end process seq;
   ---------------------------------------------------------------------
   sndResend_o <= r.sndResend and not r.retransMax;  -- Request retransmission if max retransmissions not reached
   sndNull_o   <= r.sndNull;
   sndAck_o    <= r.sndAck;
   remoteBusy_o <= r.remoteBusy;
   closeRq_o   <= r.retransMax or  -- TX attempted a retry beyond its retained budget
                r.nullTout or           -- Close connection when null timeouts
                ackErr_i or             -- Close if acknowledgment error occurs
                lenErr_i;      -- Close if SSI input frame length error occurs
   statusReg_o <= r.status & connActive_i;
   dropCnt_o   <= r.dropCnt;
   validCnt_o  <= r.validCnt;
   resendCnt_o <= r.resendCnt;
   reconCnt_o  <= r.reconCnt;
---------------------------------------------------------------------

end architecture rtl;
