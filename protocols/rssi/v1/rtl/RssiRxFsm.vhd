-------------------------------------------------------------------------------
-- Title      : RSSI Protocol: https://confluence.slac.stanford.edu/x/1IyfD
-------------------------------------------------------------------------------s
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Receiver FSM
--              Receiver has the following functionality:
--              Transport side FSM. Receive check and save segments to RX buffer.
--               - WAIT_SOF Waits for Transport side SOF,
--               - CHECK Determines the segment type and checks:
--                    ACK, NULL, DATA, or RST segment
--                    1. Validates checksum (when valid),
--                    2. Header length (number of bytes),
--                    3. Sequence number (Only current seqN or lastSeqN+1 allowed)
--                    4. Acknowledgment number (Valid range is lastAckN to lastAckN + txWindowSize)
--               - CHECK_SYN Toggles through SYN header addresses and saves the RSSI parameters
--                    Checks the following:
--                    1. Validates checksum (when valid),
--                    2. Validates Ack number if the ack is sent with the SYN segment
--               - DATA Receives the payload part of the DATA segment
--               - VALID Checks if next valid SEQn is received. If yes:
--                      1. increment the in order SEQn
--                      2. save seqN, type, and occupied to the window buffer at current rxBufferAddr
--                      3. increment rxBufferAddr
--               - DROP Just report dropped packet and go back to WAIT_SOF
--              Receiver side FSM. Send data to App side.
--                - CHECK_BUFFER and DATA Send the data frame to the Application
--                  when the data at the next txSegmentAddr is ready.
--                - SENT Release the windowbuffer at txBufferAddr.
--                       Increment txBufferAddr.
--                       Register the received SeqN for acknowledgment.
--
-- SYN parameters are staged until all three full words pass checksum and frame
-- boundary validation. A new SOF during an incomplete SYN is held until the
-- parser restarts at that frame.
-- DATA may carry BUSY for the peer's receive-side flow control. Duplicate
-- DATA is drained without buffer writes, but its validated ACK remains visible
-- through rxValidSeg_o. Payload bounds are checked before writes or acceptance.
-- Application delivery uses registered RAM read data and
-- pause flow control; connection closure cancels pending application delivery.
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
use surf.SsiPkg.all;
use surf.AxiStreamPkg.all;

entity RssiRxFsm is
   generic (
      TPD_G               : time     := 1 ns;
      WINDOW_ADDR_SIZE_G  : positive := 7;  -- 2^WINDOW_ADDR_SIZE_G  = Number of segments
      HEADER_CHKSUM_EN_G  : boolean  := true;
      SEGMENT_ADDR_SIZE_G : positive := 3  -- 2^SEGMENT_ADDR_SIZE_G = Number of 64 bit wide data words
   );
   port (
      clk_i : in sl;
      rst_i : in sl;

      -- Connection FSM indicating active connection
      connActive_i : in sl;

      -- Window size different for Rx and Tx
      rxWindowSize_i : in integer range 1 to 2 ** (WINDOW_ADDR_SIZE_G);
      rxBufferSize_i : in integer range 1 to 2 ** (SEGMENT_ADDR_SIZE_G);
      txWindowSize_i : in integer range 1 to 2 ** (WINDOW_ADDR_SIZE_G);

      -- Last acknowledged Sequence number connected to TX module
      lastAckN_i : in slv(7 downto 0);

      -- Current received seqN
      rxSeqN_o : out slv(7 downto 0);

      -- Current received ackN
      rxAckN_o : out slv(7 downto 0);

      -- Last seqN received and sent to application (this is the ackN transmitted)
      rxLastSeqN_o : out slv(7 downto 0);

      -- Valid Segment received (1 c-c)
      rxValidSeg_o : out sl;
      -- Accepted duplicate DATA/NULL already covered by the delivery frontier.
      rxDuplicate_o : out sl;

      -- Segment dropped (1 c-c)
      rxDropSeg_o : out sl;

      -- Last segment received flags (active until next segment is received)
      rxFlags_o : out flagsType;

      -- Parameters received from peer SYN packet
      rxParam_o : out RssiParamType;

      -- Debug
      rxTspState_o : out slv(3 downto 0);
      rxAppState_o : out slv(3 downto 0);

      -- Checksum control
      chksumValid_i  : in  sl;
      chksumOk_i     : in  sl;
      chksumEnable_o : out sl;
      chksumStrobe_o : out sl;
      chksumLength_o : out positive;

      -- Buffer write
      wrBuffWe_o   : out sl;
      wrBuffAddr_o : out slv((SEGMENT_ADDR_SIZE_G+WINDOW_ADDR_SIZE_G)-1 downto 0);
      wrBuffData_o : out slv(RSSI_WORD_WIDTH_C*8-1 downto 0);

      -- Buffer read
      rdBuffAddr_o : out slv((SEGMENT_ADDR_SIZE_G+WINDOW_ADDR_SIZE_G)-1 downto 0);
      rdBuffData_i : in  slv(RSSI_WORD_WIDTH_C*8-1 downto 0);

      -- SSI Transport side interface IN
      tspSsiMaster_i : in  SsiMasterType;
      tspSsiSlave_o  : out SsiSlaveType;

      -- SSI Application side interface OUT
      appSsiMaster_o : out SsiMasterType;
      appSsiSlave_i  : in  SsiSlaveType;

      -- Negotiated bytes beyond the complete words in rxBufferSize_i
      rxTailBytes_i : in slv(2 downto 0) := "000"
   );
end entity RssiRxFsm;

architecture rtl of RssiRxFsm is

   -- Init SSI bus
   constant SSI_MASTER_INIT_C  : SsiMasterType := axis2SsiMaster(RSSI_AXIS_CONFIG_C, AXI_STREAM_MASTER_INIT_C);
   constant SSI_SLAVE_NOTRDY_C : SsiSlaveType  := axis2SsiSlave(RSSI_AXIS_CONFIG_C, AXI_STREAM_SLAVE_INIT_C, AXI_STREAM_CTRL_UNUSED_C);
   constant SSI_SLAVE_RDY_C    : SsiSlaveType  := axis2SsiSlave(RSSI_AXIS_CONFIG_C, AXI_STREAM_SLAVE_FORCE_C, AXI_STREAM_CTRL_UNUSED_C);
   constant FULL_KEEP_C        : slv(RSSI_WORD_WIDTH_C-1 downto 0) := (others => '1');

   type TspStateType is (
      --
      WAIT_SOF_S,
      CHECK_S,
      SYN_CHECK_S,
      VALID_S,
      DROP_S,
      DATA_S
   );

   type AppStateType is (
      --
      CHECK_BUFFER_S,
      READ_S,
      DATA_S,
      SENT_S
   );

   type RegType is record
      -- Reception buffer window
      windowArray : WindowTypeArray(0 to 2 ** WINDOW_ADDR_SIZE_G-1);

      -- Transport side FSM (Receive and check segments)
      -----------------------------------------------------------

      -- Counters
      inorderSeqN   : slv(7 downto 0);  -- Next expected seqN
      rxHeaderAddr  : slv(7 downto 0);
      rxSegmentAddr : slv(SEGMENT_ADDR_SIZE_G downto 0);
      rxBufferAddr  : slv(WINDOW_ADDR_SIZE_G-1 downto 0);
      --
      segmentWe     : sl;
      duplicateData : sl;
      duplicateAck  : sl;

      -- Packet flags
      rxF : flagsType;

      -- Received RSSI parameters
      rxParam  : RssiParamType;
      synParam : RssiParamType;

      rxHeadLen : slv(7 downto 0);
      rxSeqN    : slv(7 downto 0);      -- Received seqN
      rxAckN    : slv(7 downto 0);      -- Received ackN
      synEof    : sl;
      synEofe   : sl;
      synLast   : sl;

      --
      chkEn      : sl;
      chkStb     : sl;
      chkLen     : positive;
      --
      segValid   : sl;
      segDrop    : sl;
      --
      headerData : slv(RSSI_WORD_WIDTH_C*8-1 downto 0);

      -- SSI
      tspSsiMaster : SsiMasterType;
      tspSsiSlave  : SsiSlaveType;

      -- State Machine
      tspState   : TspStateType;
      rxTspState : slv(3 downto 0);

      -- Application side FSM (Send segments when next in order received)
      -----------------------------------------------------------
      txSegmentAddr : slv(SEGMENT_ADDR_SIZE_G downto 0);
      txBufferAddr  : slv(WINDOW_ADDR_SIZE_G-1 downto 0);
      rxLastSeqN    : slv(7 downto 0);

      -- SSI
      appSsiMaster : SsiMasterType;
      appSsiSlave  : SsiSlaveType;

      -- State Machine
      appState   : AppStateType;
      rxAppState : slv(3 downto 0);
   end record RegType;

   constant REG_INIT_C : RegType := (

      -- Rx buffer window
      windowArray => (0 to 2 ** WINDOW_ADDR_SIZE_G-1 => WINDOW_INIT_C),

      -- Transport side FSM (Receive and check segments)
      -----------------------------------------------------------
      inorderSeqN   => (others => '0'),  -- Next expected seqN
      rxHeaderAddr  => (others => '0'),
      rxSegmentAddr => (others => '0'),
      rxBufferAddr  => (others => '0'),

      --
      segmentWe     => '0',
      duplicateData => '0',
      duplicateAck  => '0',

      -- Packet flags
      rxF => (others => ('0')),

      -- Received RSSI parameters
      rxParam  => RSSI_PARAM_INIT_C,
      synParam => RSSI_PARAM_INIT_C,

      rxHeadLen => (others => '0'),     -- Received seqN
      rxSeqN    => (others => '0'),     -- Received seqN
      rxAckN    => (others => '0'),     -- Received ackN
      synEof    => '0',
      synEofe   => '0',
      synLast   => '0',

      --
      chkEn      => '0',
      chkStb     => '0',
      chkLen     => 1,
      --
      segValid   => '0',
      segDrop    => '0',
      --
      headerData => (others => '0'),

      -- SSI
      tspSsiMaster => SSI_MASTER_INIT_C,
      tspSsiSlave  => SSI_SLAVE_NOTRDY_C,

      -- Transport side state
      tspState   => WAIT_SOF_S,
      rxTspState => (others => '0'),

      -- Application side FSM (Send segments when received next in order received)
      -----------------------------------------------------------
      txBufferAddr  => (others => '0'),
      txSegmentAddr => (others => '0'),
      rxLastSeqN    => (others => '0'),

      -- SSI
      appSsiMaster => SSI_MASTER_INIT_C,
      appSsiSlave  => SSI_SLAVE_NOTRDY_C,

      -- Application side state
      appState   => CHECK_BUFFER_S,
      rxAppState => (others => '0')
      );

   signal r          : RegType := REG_INIT_C;
   signal rin        : RegType;
   signal s_chksumOk : sl;

begin

   -- Override checksum check if checksum disabled
   s_chksumOk <= ite(HEADER_CHKSUM_EN_G, chksumOk_i, '1');

   -----------------------------------------------------------------------------------------------
   comb : process (appSsiSlave_i, chksumValid_i, connActive_i, lastAckN_i, r,
                   rdBuffData_i, rst_i, rxBufferSize_i, rxTailBytes_i, rxWindowSize_i,
                   s_chksumOk, tspSsiMaster_i, txWindowSize_i) is

      variable v        : RegType;
      variable tailFits : boolean;
      variable pureAck  : boolean;

   begin
      v := r;
      v.duplicateAck := '0';

      ------------------------------------------------------------
      -- RX Transport side FSM:
      -- Receive the segment from the peer
      -- Check the segment:
      -- - register the parameters from SYN header
      -- - seqN, ackN
      -- - check header checksum
      -- - increment in order received SeqN
      ------------------------------------------------------------

      case r.tspState is
         ----------------------------------------------------------------------
         when WAIT_SOF_S =>
            v.rxTspState := x"0";

            -- Counters to 0
            v.rxHeaderAddr  := (others => '0');
            v.rxSegmentAddr := (others => '1');  -- "-1" so the first address after increment to be 0
            v.segmentWe     := '0';
            v.duplicateData := '0';
            v.synParam      := RSSI_PARAM_INIT_C;
            v.synEof        := '0';
            v.synEofe       := '0';
            v.synLast       := '0';

            -- Ready until SOF received
            -- Also flush any dropped or non SOF segments
            v.tspSsiSlave := SSI_SLAVE_RDY_C;

            -- Checksum commands
            v.chkEn    := '0';
            v.chkStb   := '0';
            v.chkLen   := 1;
            --
            v.segValid := '0';
            v.segDrop  := '0';

            -- Next state condition
            if (tspSsiMaster_i.sof = '1' and tspSsiMaster_i.valid = '1') then
               v.chkEn  := '1';
               v.chkStb := '1';

               -- When SOF has been received deassert ready until package is checked
               v.tspSsiSlave := SSI_SLAVE_RDY_C;

               -- If the packet is longer than one set the data flag
               if (tspSsiMaster_i.eof = '1') then
                  v.rxF.data := '0';
               else
                  v.rxF.data := '1';
               end if;
               --
               v.tspState := CHECK_S;
            --
            end if;
         ----------------------------------------------------------------------
         when CHECK_S =>
            v.rxTspState := x"1";

            v.segValid      := '0';
            v.segDrop       := '0';
            v.rxSegmentAddr := (others => '1');

            -- Hold incoming AXI stream
            v.tspSsiSlave := SSI_SLAVE_NOTRDY_C;

            if (r.tspSsiMaster.valid = '1' and r.tspSsiMaster.sof = '1') then
               -- Register flags, header length and SEQn
               v.rxF.syn  := r.headerData (63);
               v.rxF.ack  := r.headerData (62);
               v.rxF.eack := r.headerData (61);
               v.rxF.rst  := r.headerData (60);
               v.rxF.nul  := r.headerData (59);
               v.rxF.busy := r.headerData (56);

               v.rxHeadLen := r.headerData (55 downto 48);
               v.rxSeqN    := r.headerData (47 downto 40);
               v.rxAckN    := r.headerData (39 downto 32);
            end if;

            -- Checksum commands
            v.chkEn  := '1';
            v.chkStb := '0';

            -- Syn header received (header is 3 c-c long)
            if (v.rxF.syn = '1') then

               -- Register SYN header word 0 parameters
               v.chkLen              := 3;  -- TODO make generic
               v.synParam.version    := r.headerData (31 downto 28);
               v.synParam.chksumEn   := r.headerData (26 downto 26);
               v.synParam.maxOutsSeg := r.headerData (23 downto 16);
               v.synParam.maxSegSize := r.headerData (15 downto 0);

               --
               if (r.tspSsiMaster.keep(FULL_KEEP_C'range) /= FULL_KEEP_C or
                   r.tspSsiMaster.eof = '1' or r.tspSsiMaster.eofe = '1') then
                  -- A SYN must start with a complete, non-final word.
                  v.tspState := DROP_S;
               elsif (v.rxF.ack = '1' and v.rxAckN /= lastAckN_i) then
                  -- Acknowledgment not valid
                  v.tspState := DROP_S;
               elsif (v.rxF.eack = '1' or v.rxF.rst = '1' or v.rxF.nul = '1' or v.rxF.busy = '1') then
                  -- Wrong flags
                  v.tspState := DROP_S;
               else
                  -- Go to SYN_CHECK_S
                  v.tspState := SYN_CHECK_S;
               end if;

            -- Segment is ACK, DATA, RST, or NULL
            elsif (v.rxF.syn = '0' and chksumValid_i = '1') then  --

               pureAck := (r.rxF.data = '0' and v.rxF.ack = '1' and
                           v.rxF.nul = '0' and v.rxF.rst = '0');

               -- Check header
               if (
                  -- Checksum
                  s_chksumOk = '1' and
                  -- Every non-SYN header must occupy a clean, complete word.
                  r.tspSsiMaster.keep(FULL_KEEP_C'range) = FULL_KEEP_C and
                  r.tspSsiMaster.eofe = '0' and
                  -- EACK is not supported by this RSSI profile
                  v.rxF.eack = '0' and
                  -- Check length
                  r.rxHeadLen = toSlv(8, 8) and
                  -- An established pure ACK reports next-send SEQ without
                  -- consuming it, including when earlier DATA was lost.
                  ((pureAck and connActive_i = '1') or
                   (r.rxSeqN - r.inOrderSeqN) <= 1) and
                  -- Check AckN range
                  (r.rxAckN - lastAckN_i)    <= txWindowSize_i
                  ) then
                  if (pureAck) then
                     -- Only a complete, clean one-word ACK can bypass SEQ.
                     if (r.tspSsiMaster.keep(FULL_KEEP_C'range) = FULL_KEEP_C and
                         r.tspSsiMaster.eof = '1' and r.tspSsiMaster.eofe = '0') then
                        v.tspState := VALID_S;
                     else
                        v.tspState := DROP_S;
                     end if;
                  -- Valid data segment
                  elsif (r.rxF.data = '1' and
                      v.rxF.ack = '1' and
                      v.rxF.nul = '0' and
                      v.rxF.rst = '0') then
                     -- BUSY describes the peer's receiver, not this DATA payload.
                     -- Only the next in-order DATA segment may enter the payload buffer.
                     if (r.rxSeqN - r.inOrderSeqN = 1) then
                        -- Wait if the buffer full
                        -- Note: Deadlock possibility! If the peer is not accepting data!
                        if (r.windowArray(conv_integer(r.rxBufferAddr)).occupied = '0') then
                           -- Go to data segment
                           v.tspState := DATA_S;
                        else
                           -- Buffer is full -> drop segment
                           v.tspState := DROP_S;
                        end if;
                     else
                        -- Drain the duplicate without writes. A clean EOF still
                        -- validates its ACK for traffic in the opposite direction.
                        v.duplicateData := '1';
                        v.tspState      := DATA_S;
                     end if;
                  elsif (r.rxF.data = '0' and v.rxF.nul = '1' and
                         r.rxSeqN - r.inOrderSeqN = 1 and
                         r.windowArray(conv_integer(r.rxBufferAddr)).occupied = '1') then
                     -- A new NULL consumes a slot and must preserve unread DATA.
                     v.tspState := DROP_S;
                  elsif (r.rxF.data = '0') then
                     -- Valid non data segment
                     v.tspState := VALID_S;
                  else
                     -- Error: Data is attached to NUL or RST segment
                     v.tspState := DROP_S;
                  end if;
               else
                  -- Header not valid
                  v.tspState := DROP_S;
               end if;
            end if;


            -- Check for drop
            if (v.tspState = DROP_S) then
               -- no change
               v.rxParam := r.rxParam;
            end if;
         ----------------------------------------------------------------------
         when SYN_CHECK_S =>
            v.rxTspState := x"2";

            v.segValid      := '0';
            v.segDrop       := '0';
            v.rxSegmentAddr := (others => '1');

            -- Ready to receive further header data
            v.tspSsiSlave := SSI_SLAVE_RDY_C;

            -- Get the rest of the SYN header
            if (tspSsiMaster_i.valid = '1') then
               v.chkStb       := '1';
               v.rxHeaderAddr := r.rxHeaderAddr + 1;

               if (r.rxHeaderAddr < 2) then
                  if (tspSsiMaster_i.sof = '1') then
                     -- Do not consume a new frame as SYN continuation. Hold
                     -- it until DROP_S returns the parser to WAIT_SOF_S.
                     v.tspSsiSlave := SSI_SLAVE_NOTRDY_C;
                     v.chkStb      := '0';
                     v.tspState    := DROP_S;
                  elsif (tspSsiMaster_i.keep(FULL_KEEP_C'range) /= FULL_KEEP_C or
                         tspSsiMaster_i.eofe = '1' or
                         (r.rxHeaderAddr = 0 and tspSsiMaster_i.eof = '1')) then
                     -- Both continuation words must be complete, including the checksum.
                     v.chkStb   := '0';
                     v.tspState := DROP_S;
                  end if;
               end if;
            else
               v.chkStb       := '0';
               v.rxHeaderAddr := r.rxHeaderAddr;
            end if;

            -- Register SYN header word 1 parameters
            if (r.rxHeaderAddr = x"01" and r.tspSsiMaster.valid = '1') then
               -- Syn parameters
               v.synParam.retransTout  := r.headerData (63 downto 48);
               v.synParam.cumulAckTout := r.headerData (47 downto 32);
               v.synParam.nullSegTout  := r.headerData (31 downto 16);
               v.synParam.maxRetrans   := r.headerData (15 downto 8);
               v.synParam.maxCumAck    := r.headerData (7 downto 0);
            --
            end if;

            -- Register SYN header word 2 parameters
            if (r.rxHeaderAddr = x"02") then
               v.chkStb       := '0';
               v.rxHeaderAddr := r.rxHeaderAddr;
               v.tspSsiSlave  := r.tspSsiSlave;

               if (r.tspSsiMaster.valid = '1' and r.synLast = '0') then

                  -- Syn parameters
                  v.synParam.maxOutofseq               := r.headerData (63 downto 56);
                  v.synParam.timeoutUnit               := r.headerData (55 downto 48);
                  v.synParam.connectionId(31 downto 0) := r.headerData (47 downto 16);
                  v.synEof                             := r.tspSsiMaster.eof;
                  v.synEofe                            := r.tspSsiMaster.eofe;
                  -- Freeze this accepted word while checksum completion is
                  -- pending; the input may already hold the next stalled frame.
                  v.synLast                            := '1';

                  -- Tsp parameters
                  v.tspSsiSlave := SSI_SLAVE_NOTRDY_C;
               end if;

               -- Wait for checksum
               if (chksumValid_i = '1' and r.synLast = '1') then
                  -- Check received data header

                  if (
                     -- Checksum
                     s_chksumOk = '1' and
                     -- Check length
                     r.rxHeadLen = toSlv(24, 8) and
                     -- Check frame boundary
                     r.synEof = '1' and
                     r.synEofe = '0'
                     ) then
                     -- Header is valid
                     v.rxParam  := r.synParam;
                     v.tspState := VALID_S;
                  else
                     -- Header not valid
                     v.tspState := DROP_S;
                  end if;
               end if;
            end if;

            -- Check for drop
            if (v.tspState = DROP_S) then
               -- no change
               v.rxParam := r.rxParam;
            end if;
         ----------------------------------------------------------------------
         when DATA_S =>
            v.rxTspState := x"3";

            v.segValid := '0';
            v.segDrop  := '0';
            --
            v.chkEn    := '0';
            v.chkStb   := '0';

            -- Ready to receive further header data
            v.tspSsiSlave := SSI_SLAVE_RDY_C;

            -- Only a final partial word may follow the negotiated full words.
            -- Check physical depth independently in case the word count was clamped.
            v.segmentWe := '0';
            if (tspSsiMaster_i.valid = '1') then
               v.rxSegmentAddr := r.rxSegmentAddr + 1;
               -- RSSI uses contiguous TKEEP masks starting at byte zero.
               tailFits := (v.rxSegmentAddr = rxBufferSize_i and
                            tspSsiMaster_i.eof = '1' and tspSsiMaster_i.keep(0) = '1' and
                            tspSsiMaster_i.keep(FULL_KEEP_C'range) <= genTKeep(rxTailBytes_i)(FULL_KEEP_C'range));
               if (tspSsiMaster_i.sof = '1') then
                  -- A new SOF terminates a truncated segment. Leave that beat
                  -- unconsumed so WAIT_SOF_S can start its own checksum.
                  v.tspSsiSlave := SSI_SLAVE_NOTRDY_C;
                  v.tspState := DROP_S;
               elsif (tspSsiMaster_i.eofe = '1' or
                      tspSsiMaster_i.keep(FULL_KEEP_C'range) = 0 or
                      (tspSsiMaster_i.keep(FULL_KEEP_C'range) and
                       (tspSsiMaster_i.keep(FULL_KEEP_C'range) + 1)) /= 0 or
                      (tspSsiMaster_i.eof = '0' and
                       tspSsiMaster_i.keep(FULL_KEEP_C'range) /= FULL_KEEP_C)) then
                  -- Partial byte enables are legal only at a clean final word.
                  v.tspState := DROP_S;
               elsif (v.rxSegmentAddr(SEGMENT_ADDR_SIZE_G) = '1' or
                   (v.rxSegmentAddr >= rxBufferSize_i and not tailFits)) then
                  -- An oversized duplicate must not validate its ACK either.
                  v.tspState := DROP_S;
               else
                  v.segmentWe := not r.duplicateData;

                  if (tspSsiMaster_i.eof = '1') then
                     if (r.duplicateData = '0') then
                        -- Save the final keep mask and payload word address.
                        v.windowArray(conv_integer(r.rxBufferAddr)).keep := tspSsiMaster_i.keep(RSSI_WORD_WIDTH_C-1 downto 0);
                        v.windowArray(conv_integer(r.rxBufferAddr)).segSize := conv_integer(v.rxSegmentAddr(SEGMENT_ADDR_SIZE_G-1 downto 0));
                     end if;

                     if (tspSsiMaster_i.eofe = '0') then
                        v.tspState := VALID_S;
                     else
                        v.tspState := DROP_S;
                     end if;
                  end if;
               end if;
            end if;
         ----------------------------------------------------------------------
         when VALID_S =>
            v.rxTspState := x"4";

            v.segValid    := '1';
            v.segDrop     := '0';
            --
            v.chkEn       := '0';
            v.chkStb      := '0';
            v.segmentWe   := '0';
            --
            v.tspSsiSlave := SSI_SLAVE_NOTRDY_C;

            -- Initialize when valid SYN segment received
            -- 1. Set the initial SeqN
            -- 2. Initialize the buffer address
            -- 3. Initialize window
            if (connActive_i = '0' and r.rxF.syn = '1') then
               v.rxF.ack      := r.rxF.ack;
               v.inOrderSeqN  := r.rxSeqN;
               v.rxBufferAddr := (others => '0');
               v.windowArray  := REG_INIT_C.windowArray;

            -- Check if next valid SEQn is received. If yes:
            -- 1. increment the in order SEQn
            -- 2. save seqN, type, and occupied to the current buffer address
            -- 3. increase buffer
            elsif ((r.rxF.data = '1' or r.rxF.nul = '1' or r.rxF.rst = '1') and
                   -- Next seqN absolute difference is one
                   r.rxSeqN - r.inOrderSeqN = 1
                   ) then
               --
               v.windowArray(conv_integer(r.rxBufferAddr)).seqN       := r.rxSeqN;
               v.windowArray(conv_integer(r.rxBufferAddr)).segType(0) := r.rxF.data;
               v.windowArray(conv_integer(r.rxBufferAddr)).segType(1) := r.rxF.nul;
               v.windowArray(conv_integer(r.rxBufferAddr)).segType(2) := r.rxF.rst;
               v.windowArray(conv_integer(r.rxBufferAddr)).occupied   := '1';
               --
               v.inOrderSeqN                                          := r.rxSeqN;
               --
               if r.rxBufferAddr < (rxWindowSize_i-1) then
                  v.rxBufferAddr := r.rxBufferAddr +1;
               else
                  v.rxBufferAddr := (others => '0');
               end if;
            --
            else
               v.rxBufferAddr := r.rxBufferAddr;
               v.inOrderSeqN  := r.inOrderSeqN;
            end if;

            -- Get ready to receive new packet
            v.tspState := WAIT_SOF_S;

         ----------------------------------------------------------------------
         when DROP_S =>
            v.rxTspState := x"5";

            v.segValid    := '0';
            v.segDrop     := '1';
            --
            v.chkEn       := '0';
            v.chkStb      := '0';
            v.segmentWe   := '0';
            --
            v.tspSsiSlave := SSI_SLAVE_NOTRDY_C;

            -- Get ready to receive new packet
            v.tspState := WAIT_SOF_S;

         ----------------------------------------------------------------------
         when others =>
            --
            v := REG_INIT_C;

      ----------------------------------------------------------------------
      end case;

      ------------------------------------------------------------
      -- Capture the same beat that generated the checksum or RAM write strobe.
      -- CHECK_S stalls the input while the preceding header is being checked.
      -- A pending SOF must not replace that header's flags or sequence numbers.
      v.tspSsiMaster.valid := '0';
      if (v.tspSsiSlave.ready = '1' and tspSsiMaster_i.valid = '1') then
         v.tspSsiMaster := tspSsiMaster_i;
         v.headerData   := endianSwap64(tspSsiMaster_i.data(63 downto 0));
      end if;

      ------------------------------------------------------------
      -- TX Application side FSM:
      -- Transmit the segments in correct order
      -- Check the buffer if the next slot is available and send the buffer to APP
      ------------------------------------------------------------

      -- Reset flags
      -- These flags will hold if not overridden
      v.appSsiMaster := SSI_MASTER_INIT_C;

      -- Pipeline incoming slave
      v.appSsiSlave := appSsiSlave_i;

      case r.appState is
         ----------------------------------------------------------------------
         when CHECK_BUFFER_S =>
            v.rxAppState := x"0";

            -- Counters to 0
            v.txSegmentAddr := (others => '0');
            v.rxLastSeqN    := r.rxLastSeqN;

            --
            if connActive_i = '0' then
               v.txBufferAddr := (others => '0');
               v.rxLastSeqN   := r.inOrderSeqN;
            -- Data segment in buffer only one word long take TKEEP and apply EOF
            elsif (r.windowArray(conv_integer(r.txBufferAddr)).occupied = '1' and
                   r.windowArray(conv_integer(r.txBufferAddr)).segType = "001" and  -- Data segment type
                   r.windowArray(conv_integer(r.txBufferAddr)).segSize = 0
                   ) then
               --
               v.txBufferAddr := r.txBufferAddr;
               v.appState     := READ_S;
            -- Data segment in buffer longer than one word go to DATA_S
            elsif (r.windowArray(conv_integer(r.txBufferAddr)).occupied = '1' and
                   r.windowArray(conv_integer(r.txBufferAddr)).segType = "001"  -- Data segment type
                   ) then
               --
               v.txBufferAddr := r.txBufferAddr;
               v.appState     := READ_S;
            -- None data segment type  (Go directly to SENT_S)
            elsif (r.windowArray(conv_integer(r.txBufferAddr)).occupied = '1') then
               --
               v.txBufferAddr := r.txBufferAddr;
               v.appState     := SENT_S;
            --
            else
               --
               v.txBufferAddr       := r.txBufferAddr;
               v.appSsiMaster.valid := '0';
               v.appState           := CHECK_BUFFER_S;
            end if;
         ----------------------------------------------------------------------
         when READ_S =>
            v.rxAppState := x"3";

            -- Counters
            v.txBufferAddr := r.txBufferAddr;
            v.rxLastSeqN   := r.rxLastSeqN;

            if (appSsiSlave_i.pause = '0') then
               v.appSsiMaster.sof                                  := '1';
               v.appSsiMaster.valid                                := '1';
               v.appSsiMaster.strb                                 := (others => '1');
               v.appSsiMaster.dest                                 := (others => '0');
               v.appSsiMaster.eofe                                 := '0';
               v.appSsiMaster.data(RSSI_WORD_WIDTH_C*8-1 downto 0) := rdBuffData_i;

               if (r.windowArray(conv_integer(r.txBufferAddr)).segSize = 0) then
                  v.appSsiMaster.keep(RSSI_WORD_WIDTH_C-1 downto 0) := r.windowArray(conv_integer(r.txBufferAddr)).keep;
                  v.appSsiMaster.eof                                := '1';
                  v.txSegmentAddr                                   := r.txSegmentAddr;
                  v.appState                                        := SENT_S;
               else
                  v.appSsiMaster.keep(RSSI_WORD_WIDTH_C-1 downto 0) := (others => '1');
                  v.appSsiMaster.eof                                := '0';
                  v.txSegmentAddr                                   := r.txSegmentAddr + 1;
                  v.appState                                        := DATA_S;
               end if;
            else
               v.appSsiMaster.valid := '0';
               v.txSegmentAddr      := r.txSegmentAddr;
            end if;
         ----------------------------------------------------------------------
         when DATA_S =>
            v.rxAppState := x"1";

            -- Counters
            v.txBufferAddr := r.txBufferAddr;
            v.rxLastSeqN   := r.rxLastSeqN;

            -- SSI parameters
            v.appSsiMaster.sof                                  := '0';
            v.appSsiMaster.strb                                 := (others => '1');
            v.appSsiMaster.keep(RSSI_WORD_WIDTH_C-1 downto 0)   := (others => '1');
            v.appSsiMaster.dest                                 := (others => '0');
            v.appSsiMaster.eof                                  := '0';
            v.appSsiMaster.eofe                                 := '0';
            v.appSsiMaster.data(RSSI_WORD_WIDTH_C*8-1 downto 0) := rdBuffData_i;

            -- Next state condition
            -- When segment address reaches segment size then go to SENT_S
            if (r.txSegmentAddr >= r.windowArray(conv_integer(r.txBufferAddr)).segSize and appSsiSlave_i.pause = '0') then

               -- Send EOF at the end of the segment
               v.appSsiMaster.valid                              := '1';
               v.appSsiMaster.eof                                := '1';
               v.appSsiMaster.keep(RSSI_WORD_WIDTH_C-1 downto 0) := r.windowArray(conv_integer(r.txBufferAddr)).keep;
               v.appSsiMaster.eofe                               := '0';
               v.txSegmentAddr                                   := r.txSegmentAddr;

               v.appState := SENT_S;

            -- Increment segment address only when not pausing
            elsif (appSsiSlave_i.pause = '0') then
               v.appSsiMaster.valid := '1';
               v.txSegmentAddr      := r.txSegmentAddr + 1;
            elsif (connActive_i = '0') then
               v.appSsiMaster.valid := '0';
               v.appSsiMaster.eof   := '1';
               v.appState           := CHECK_BUFFER_S;
            else
               v.appSsiMaster.valid := '0';
               v.txSegmentAddr      := r.txSegmentAddr;
            end if;
         ----------------------------------------------------------------------
         when SENT_S =>
            v.rxAppState := x"2";

            -- Register the sent SeqN (this means that the place has been freed and the SeqN can be Acked)
            v.rxLastSeqN := r.windowArray(conv_integer(r.txBufferAddr)).seqN;

            -- Counters
            if r.txBufferAddr < (rxWindowSize_i-1) then
               v.txBufferAddr := r.txBufferAddr+1;  -- Increment once
            else
               v.txBufferAddr := (others => '0');
            end if;
            --

            v.windowArray(conv_integer(r.txBufferAddr)).occupied := '0';  -- Release buffer

            v.txSegmentAddr := (others => '0');


            -- SSI parameters
            -- Init the master no SSI communication
            v.appSsiMaster := SSI_MASTER_INIT_C;

            -- The next address is already presented to the synchronous RAM
            -- during SENT_S. An already committed DATA slot can therefore
            -- enter READ_S directly, avoiding another buffer-check cycle.
            -- Use r to exclude a slot being published on this same edge;
            -- its final write may still collide with the first RAM read.
            if (v.txBufferAddr /= r.txBufferAddr and
                r.windowArray(conv_integer(v.txBufferAddr)).occupied = '1' and
                r.windowArray(conv_integer(v.txBufferAddr)).segType = "001") then
               v.appState := READ_S;
            else
               v.appState := CHECK_BUFFER_S;
            end if;

         ----------------------------------------------------------------------
         when others =>
            --
            v := REG_INIT_C;

      ----------------------------------------------------------------------
      end case;

      -- Connection closure has priority in every application state, including
      -- a paused first or final beat. A later SYN reinitializes the RX window.
      if (connActive_i = '0') then
         v.appState      := CHECK_BUFFER_S;
         v.rxAppState    := x"0";
         v.appSsiMaster  := SSI_MASTER_INIT_C;
         v.txBufferAddr  := (others => '0');
         v.txSegmentAddr := (others => '0');
         v.rxLastSeqN    := r.inOrderSeqN;
      end if;

      -- Only a completely accepted, already delivered duplicate requests a
      -- replacement ACK. Retained but undelivered DATA must not advance ACKs.
      if (connActive_i = '1' and r.tspState = VALID_S and
          (r.rxF.data = '1' or r.rxF.nul = '1') and
          r.rxSeqN = r.inOrderSeqN and r.rxSeqN = v.rxLastSeqN) then
         v.duplicateAck := '1';
      end if;

      -- Combinatorial outputs before the reset
      rdBuffAddr_o  <= v.txBufferAddr & v.txSegmentAddr(SEGMENT_ADDR_SIZE_G-1 downto 0);
      -- Transport side SSI output
      tspSsiSlave_o <= v.tspSsiSlave;

      -- Synchronous Reset
      if (rst_i = '1') then
         v := REG_INIT_C;
      end if;

      rin <= v;

      ---------------------------------------------------------------------
      -- Write and read ports
      wrBuffAddr_o <= r.rxBufferAddr & r.rxSegmentAddr(SEGMENT_ADDR_SIZE_G-1 downto 0);
      wrBuffWe_o   <= r.segmentWe;
      wrBuffData_o <= r.tspSsiMaster.data(RSSI_WORD_WIDTH_C*8-1 downto 0);

      -- Assign outputs
      rxFlags_o      <= r.rxF;
      rxSeqN_o       <= r.rxSeqN;
      rxLastSeqN_o   <= r.rxLastSeqN;
      rxAckN_o       <= r.rxAckN;
      rxValidSeg_o   <= r.segValid;
      rxDuplicate_o  <= r.duplicateAck;
      rxDropSeg_o    <= r.segDrop;
      chksumEnable_o <= r.chkEn;
      chksumStrobe_o <= r.chkStb;
      chksumLength_o <= r.chkLen;
      rxParam_o      <= r.rxParam;

      -- Application side SSI output
      appSsiMaster_o <= r.appSsiMaster;
      rxTspState_o   <= r.rxTspState;
      rxAppState_o   <= r.rxAppState;
   -----------------------------------------------------------
   end process comb;

   seq : process (clk_i) is
   begin
      if (rising_edge(clk_i)) then
         r <= rin after TPD_G;
      end if;
   end process seq;

---------------------------------------------------------------------

end architecture rtl;
