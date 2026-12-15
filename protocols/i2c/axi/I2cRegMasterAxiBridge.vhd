-------------------------------------------------------------------------------
-- Company    : SLAC National Accelerator Laboratory
-------------------------------------------------------------------------------
-- Description: Maps a number of I2C devices on an I2C bus onto an AXI Bus.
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
use surf.AxiLitePkg.all;
use surf.I2cPkg.all;

entity I2cRegMasterAxiBridge is

   generic (
      TPD_G          : time                                        := 1 ns;
      DEVICE_MAP_G   : I2cAxiLiteDevArray                          := I2C_AXIL_DEV_ARRAY_DEFAULT_C;
      REG_TABLE_EN_G : BooleanArray(DEVICE_MAP_G'range)            := (others => false);
      REG_TABLE_G    : I2cAxiLiteRegTableArray(DEVICE_MAP_G'range) := (others => (others => I2C_AXIL_REG_DISABLED_C)));
   port (
      axiClk : in sl;
      axiRst : in sl;

      axiReadMaster  : in  AxiLiteReadMasterType;
      axiReadSlave   : out AxiLiteReadSlaveType;
      axiWriteMaster : in  AxiLiteWriteMasterType;
      axiWriteSlave  : out AxiLiteWriteSlaveType;

      i2cSelectOut    : out slv(DEVICE_MAP_G'length-1 downto 0);
      i2cRegMasterIn  : out I2cRegMasterInType;
      i2cRegMasterOut : in  I2cRegMasterOutType);

end entity I2cRegMasterAxiBridge;

architecture rtl of I2cRegMasterAxiBridge is

   constant READ_C  : boolean := false;
   constant WRITE_C : boolean := true;

   constant DEVICE_MAP_LENGTH_C : natural := DEVICE_MAP_G'length;

   -- Number of device register space address bits maped into axi bus is determined by
   -- the maximum address size of all the devices.
   constant I2C_REG_ADDR_SIZE_C : natural := maxAddrSize(DEVICE_MAP_G);

   constant I2C_REG_AXI_ADDR_LOW_C  : natural := 2;
   constant I2C_REG_AXI_ADDR_HIGH_C : natural :=
      ite(I2C_REG_ADDR_SIZE_C = 0,
          2,
          I2C_REG_AXI_ADDR_LOW_C + I2C_REG_ADDR_SIZE_C-1);

   subtype I2C_REG_AXI_ADDR_RANGE_C is natural range
      I2C_REG_AXI_ADDR_HIGH_C downto I2C_REG_AXI_ADDR_LOW_C;

   -- Number of device address bits mapped into axi bus space is determined by number of devices
   constant I2C_DEV_AXI_ADDR_LOW_C : natural := I2C_REG_AXI_ADDR_HIGH_C + 1;
   constant I2C_DEV_AXI_ADDR_HIGH_C : natural := ite(
      (DEVICE_MAP_LENGTH_C = 1),
      I2C_DEV_AXI_ADDR_LOW_C,
      (I2C_DEV_AXI_ADDR_LOW_C + log2(DEVICE_MAP_LENGTH_C) - 1));

   subtype I2C_DEV_AXI_ADDR_RANGE_C is natural range
      I2C_DEV_AXI_ADDR_HIGH_C downto I2C_DEV_AXI_ADDR_LOW_C;

   type RegType is record
      axiReadSlave   : AxiLiteReadSlaveType;
      axiWriteSlave  : AxiLiteWriteSlaveType;
      i2cSelectOut   : slv(DEVICE_MAP_G'length-1 downto 0);
      i2cRegMasterIn : I2cRegMasterInType;
   end record RegType;

   constant REG_INIT_C : RegType := (
      axiReadSlave   => AXI_LITE_READ_SLAVE_INIT_C,
      axiWriteSlave  => AXI_LITE_WRITE_SLAVE_INIT_C,
      i2cSelectOut   => (others => '0'),
      i2cRegMasterIn => I2C_REG_MASTER_IN_INIT_C);

   signal r   : RegType := REG_INIT_C;
   signal rin : RegType;

begin

   GEN_TABLE_CHECK : for i in DEVICE_MAP_G'range generate
      assert not REG_TABLE_EN_G(i) or
         (DEVICE_MAP_G(i).addrSize = 8 and DEVICE_MAP_G(i).dataSize = 32)
         report "I2C register tables require an 8-bit address and 32-bit data map"
         severity failure;
      GEN_COMMAND_CHECK : for j in 0 to 255 generate
         assert not REG_TABLE_EN_G(i) or not REG_TABLE_G(i)(j).sendByte or
            (not REG_TABLE_G(i)(j).readEnable and REG_TABLE_G(i)(j).dataBytes = 1)
            report "I2C send-byte entries must be write-only and one byte"
            severity failure;
      end generate GEN_COMMAND_CHECK;
   end generate GEN_TABLE_CHECK;

   -------------------------------------------------------------------------------------------------
   -- Main Comb Process
   -------------------------------------------------------------------------------------------------
   comb : process (axiReadMaster, axiRst, axiWriteMaster, i2cRegMasterOut, r) is
      variable v         : RegType;
      variable devInt    : integer;
      variable axiStatus : AxiLiteStatusType;
      variable axiResp   : slv(1 downto 0);
      variable address   : slv(31 downto 0);
      variable writeOp   : boolean;
      variable accessOk  : boolean;
      variable regIndex  : natural;
      variable entry     : I2cAxiLiteRegType;

      impure function setI2cRegMaster (i : integer; readN : boolean) return I2cRegMasterInType is
         variable ret : I2cRegMasterInType := I2C_REG_MASTER_IN_INIT_C;
      begin
         ret.i2cAddr := DEVICE_MAP_G(i).i2cAddress;
         ret.tenbit  := DEVICE_MAP_G(i).i2cTenbit;

         if (readN = READ_C) then
            ret.regAddr(I2C_REG_ADDR_SIZE_C-1 downto 0) := axiReadMaster.araddr(I2C_REG_AXI_ADDR_RANGE_C);
         else
            ret.regAddr(I2C_REG_ADDR_SIZE_C-1 downto 0) := axiWriteMaster.awaddr(I2C_REG_AXI_ADDR_RANGE_C);
         end if;

         ret.regWrData(DEVICE_MAP_G(i).dataSize-1 downto 0) := axiWriteMaster.wData(DEVICE_MAP_G(i).dataSize-1 downto 0);

         ret.regAddrSize := toSlv(wordCount(DEVICE_MAP_G(i).addrSize, 8) - 1, 2);
         ret.regAddrSkip := toSl(DEVICE_MAP_G(i).addrSize = 0);
         ret.regDataSize := toSlv(wordCount(DEVICE_MAP_G(i).dataSize, 8) - 1, 2);
         ret.endianness  := DEVICE_MAP_G(i).endianness;
         ret.repeatStart := DEVICE_MAP_G(i).repeatStart;
         return ret;
      end function;

   begin
      v := r;

      axiSlaveWaitTxn(axiWriteMaster, axiReadMaster, v.axiWriteSlave, v.axiReadSlave, axiStatus);

      -- Serialize reads and writes onto the single register master. AXI ready
      -- is asserted only at completion; an unselected request remains pending.
      if r.i2cRegMasterIn.regReq = '0' and i2cRegMasterOut.regAck = '0' then
         if axiStatus.writeEnable = '1' or axiStatus.readEnable = '1' then
            writeOp := axiStatus.writeEnable = '1';
            address := axiReadMaster.araddr;
            if writeOp then
               address := axiWriteMaster.awaddr;
            end if;
            devInt := conv_integer(address(I2C_DEV_AXI_ADDR_RANGE_C));
            if DEVICE_MAP_LENGTH_C = 1 then
               -- Above the register span, address bits belong to the parent
               -- crossbar base; a single device needs no selection bits.
               devInt := DEVICE_MAP_G'low;
            end if;
            accessOk := devInt >= DEVICE_MAP_G'low and devInt <= DEVICE_MAP_G'high;
            axiResp  := AXI_RESP_DECERR_C;
            if accessOk then
               v.i2cRegMasterIn := setI2cRegMaster(devInt, writeOp);
               if REG_TABLE_EN_G(devInt) then
                  regIndex := conv_integer(address(9 downto 2));
                  entry    := REG_TABLE_G(devInt)(regIndex);
                  accessOk := address(1 downto 0) = "00" and
                              ((writeOp and entry.writeEnable) or (not writeOp and entry.readEnable));
                  v.i2cRegMasterIn.regDataSize := toSlv(entry.dataBytes-1, 2);
                  if writeOp then
                     -- No read-modify-write on the physical I2C device. Require
                     -- all meaningful payload bytes; upper AXI lanes are ignored.
                     for byte in 0 to 3 loop
                        if byte < entry.dataBytes and axiWriteMaster.wstrb(byte) = '0' then
                           accessOk := false;
                           axiResp  := AXI_RESP_SLVERR_C;
                        end if;
                     end loop;
                     if entry.sendByte then
                        v.i2cRegMasterIn.regAddrSkip := '1';
                        v.i2cRegMasterIn.regWrData   := x"000000" & address(9 downto 2);
                     end if;
                  end if;
               end if;
            end if;
            if accessOk then
               v.i2cRegMasterIn.regOp  := toSl(writeOp);
               v.i2cRegMasterIn.regReq := '1';
               v.i2cSelectOut(devInt)  := '1';
            elsif writeOp then
               axiSlaveWriteResponse(v.axiWriteSlave, axiResp);
            else
               v.axiReadSlave.rdata := (others => '0');
               axiSlaveReadResponse(v.axiReadSlave, axiResp);
            end if;
         end if;
      end if;

      if (i2cRegMasterOut.regAck = '1' and r.i2cRegMasterIn.regReq = '1') then
         v.i2cRegMasterIn.regReq := '0';
         v.i2cSelectOut          := (others => '0');
         axiResp                 := ite(i2cRegMasterOut.regFail = '1', AXI_RESP_SLVERR_C, AXI_RESP_OK_C);
         if (r.i2cRegMasterIn.regOp = '1') then
            axiSlaveWriteResponse(v.axiWriteSlave, axiResp);
         else
            -- The register master retains unread bytes from its previous value. Clear
            -- unused lanes when a short read follows a longer transaction.
            v.axiReadSlave.rdata := (others => '0');
            for byte in 0 to 3 loop
               if byte <= conv_integer(r.i2cRegMasterIn.regDataSize) then
                  v.axiReadSlave.rdata(8*byte+7 downto 8*byte) :=
                     i2cRegMasterOut.regRdData(8*byte+7 downto 8*byte);
               end if;
            end loop;
            if (i2cRegMasterOut.regFail = '1') then
               v.axiReadSlave.rdata := X"000000" & i2cRegMasterOut.regFailCode;
            end if;
            axiSlaveReadResponse(v.axiReadSlave, axiResp);
         end if;

      end if;

      ----------------------------------------------------------------------------------------------
      -- Reset
      ----------------------------------------------------------------------------------------------
      if (axiRst = '1') then
         v := REG_INIT_C;
      end if;

      rin <= v;

      axiReadSlave   <= r.axiReadSlave;
      axiWriteSlave  <= r.axiWriteSlave;
      i2cSelectOut   <= r.i2cSelectOut;
      i2cRegMasterIn <= r.i2cRegMasterIn;

   end process comb;

   -------------------------------------------------------------------------------------------------
   -- Sequential Process
   -------------------------------------------------------------------------------------------------
   seq : process (axiClk) is
   begin
      if (rising_edge(axiClk)) then
         r <= rin after TPD_G;
      end if;
   end process seq;

end architecture rtl;

