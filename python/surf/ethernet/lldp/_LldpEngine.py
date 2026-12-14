#-----------------------------------------------------------------------------
# Title      : PyRogue LLDP transmitter (ethernet/LldpEngine/rtl/LldpEngine.vhd)
#-----------------------------------------------------------------------------
# Description:
# Register map of LldpEngine and an LLDPDU builder (IEEE 802.1AB). After
# reset the firmware sends its own default frame (build string and git hash);
# with UserFrame it sends the frame buffer as is after replacing bytes 0-13
# with the Ethernet header, so the frames built here start with 14
# placeholder bytes.
#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------

import ipaddress

import pyrogue as pr

# TLV types (IEEE 802.1AB clause 8.4.1)
TLV_END         = 0
TLV_CHASSIS_ID  = 1
TLV_PORT_ID     = 2
TLV_TTL         = 3
TLV_PORT_DESC   = 4
TLV_SYSTEM_NAME = 5
TLV_SYSTEM_DESC = 6
TLV_SYSTEM_CAP  = 7
TLV_MGMT_ADDR   = 8
TLV_ORG         = 127  # organizationally specific (clause 8.6)

CHASSIS_ID_MAC = 4      # chassis ID subtype: MAC address
PORT_ID_LOCAL  = 7      # port ID subtype: locally assigned
ADDR_FAMILY_IPV4 = 1    # management address subtype (IANA address family)
IF_NUM_UNKNOWN = 1      # interface numbering subtype: unknown (interface number 0)

HDR_BYTES = 14          # Ethernet header, filled in by the firmware
BUF_BYTES = 512         # frame buffer


def _hexBytes(name, v, n):
    """n bytes from 'aa:bb:..', an int or bytes (a MAC address or an OUI)."""
    if isinstance(v, str):
        b = bytes(int(x, 16) for x in v.replace('-', ':').split(':'))
    elif isinstance(v, int):
        b = v.to_bytes(n, 'big')
    else:
        b = bytes(v)
    if len(b) != n:
        raise ValueError(f'bad {name} {v!r}')
    return b


def lldpTlv(kind, value):
    """One TLV: 7-bit type, 9-bit length, value."""
    if not 0 <= kind < 128 or len(value) > 511:
        raise ValueError(f'bad TLV type {kind} or length {len(value)}')
    return (kind << 9 | len(value)).to_bytes(2, 'big') + bytes(value)


def _string(name, s, minLen=0, maxLen=255):
    b = s.encode() if isinstance(s, str) else bytes(s)
    if not minLen <= len(b) <= maxLen:
        raise ValueError(f'{name}: {len(b)} bytes, {minLen} to {maxLen} allowed')
    return b


def lldpOrgTlv(oui, subtype, info):
    """Organizationally specific TLV: OUI, subtype, information string
    (at most 507 bytes)."""
    if not 0 <= subtype <= 0xFF:
        raise ValueError(f'org TLV subtype {subtype} out of range')
    return lldpTlv(TLV_ORG, _hexBytes('OUI', oui, 3) + bytes([subtype]) + _string('org TLV info', info, maxLen=507))


def lldpdu(chassisMac, portId, ttl=120, portDesc=None, systemName=None, systemDesc=None, mgmtIp=None,
           orgTlvs=None):
    """LLDPDU: chassis ID (MAC), port ID (locally assigned), TTL (s), the
    optional port description, system name, system description, IPv4
    management address (interface number 0, no OID) and organizationally
    specific TLVs (orgTlvs: list of (oui, subtype, info)), end."""
    if not 0 <= ttl <= 0xFFFF:
        raise ValueError(f'TTL {ttl} out of range')
    pdu  = lldpTlv(TLV_CHASSIS_ID, bytes([CHASSIS_ID_MAC]) + _hexBytes('MAC address', chassisMac, 6))
    pdu += lldpTlv(TLV_PORT_ID, bytes([PORT_ID_LOCAL]) + _string('portId', portId, 1))
    pdu += lldpTlv(TLV_TTL, ttl.to_bytes(2, 'big'))
    if portDesc is not None:
        pdu += lldpTlv(TLV_PORT_DESC, _string('portDesc', portDesc))
    if systemName is not None:
        pdu += lldpTlv(TLV_SYSTEM_NAME, _string('systemName', systemName))
    if systemDesc is not None:
        pdu += lldpTlv(TLV_SYSTEM_DESC, _string('systemDesc', systemDesc))
    if mgmtIp is not None:
        addr = ipaddress.IPv4Address(mgmtIp).packed
        # address string length (subtype + address), subtype, address,
        # interface numbering subtype, interface number, OID string length
        pdu += lldpTlv(TLV_MGMT_ADDR, bytes([1 + len(addr), ADDR_FAMILY_IPV4]) + addr +
                       bytes([IF_NUM_UNKNOWN]) + bytes(4) + bytes([0]))
    for oui, subtype, info in orgTlvs or []:
        pdu += lldpOrgTlv(oui, subtype, info)
    pdu += lldpTlv(TLV_END, b'')
    return pdu


def lldpFrame(*args, **kwargs):
    """Frame buffer contents: 14 placeholder bytes and the LLDPDU (lldpdu() arguments)."""
    frame = bytes(HDR_BYTES) + lldpdu(*args, **kwargs)
    if len(frame) > BUF_BYTES:
        raise ValueError(f'LLDP frame of {len(frame)} bytes, at most {BUF_BYTES}')
    return frame


def frameWords(frame):
    """32-bit buffer words of a frame (byte 4k+i in bits 8i+7:8i of word k)."""
    data = bytes(frame) + bytes(-len(frame) % 4)
    return [int.from_bytes(data[i:i + 4], 'little') for i in range(0, len(data), 4)]


class LldpEngine(pr.Device):
    """LLDP transmitter (LldpEngine.vhd): sends the firmware default frame
    (or the frame buffer with UserFrame) every PeriodMs while Enable and
    phyReady, and on SendNow."""

    def __init__(self, description='LLDP transmitter (IEEE 802.1AB)', **kwargs):
        super().__init__(description=description, **kwargs)

        self.add(pr.RemoteVariable(
            name        = 'Enable',
            description = ('Send the frame every PeriodMs (the first one right away) while the link is up '
                           '(after reset: EN_INIT_G, on by default)'),
            offset      = 0x000,
            bitSize     = 1,
            bitOffset   = 0,
            mode        = 'RW',
            base        = pr.Bool,
            groups      = ['NoConfig'],  # only valid together with Buffer, which is not in the config
        ))

        self.add(pr.RemoteCommand(
            name        = 'SendNow',
            description = 'Send the frame once (ignored while the link is down)',
            offset      = 0x010,  # own word: the strobe never rewrites Enable or UserFrame
            bitSize     = 1,
            bitOffset   = 0,
            function    = pr.BaseCommand.toggle,
        ))

        self.add(pr.RemoteVariable(
            name        = 'UserFrame',
            description = ('Send the Buffer (Length bytes) instead of the firmware default frame '
                           '(chassis and port ID our MAC, build string, git hash); taken between frames'),
            offset      = 0x014,  # own word: setting it never rewrites Enable
            bitSize     = 1,
            bitOffset   = 0,
            mode        = 'RW',
            base        = pr.Bool,
            groups      = ['NoConfig'],  # only valid together with Buffer, which is not in the config
        ))

        self.add(pr.RemoteVariable(
            name        = 'PeriodMs',
            description = ('Interval between frames (ms); 0: no periodic frames (SendNow still sends one). '
                           'A new value is taken when the running interval ends; toggle Enable to apply it now'),
            offset      = 0x004,
            bitSize     = 16,
            mode        = 'RW',
        ))

        self.add(pr.RemoteVariable(
            name        = 'Length',
            description = 'Frame length in bytes, Ethernet header included (at most 512; shorter than 60: zero padded), with UserFrame',
            offset      = 0x008,
            bitSize     = 10,
            mode        = 'RW',
            groups      = ['NoConfig'],  # only valid together with Buffer, which is not in the config
        ))

        self.add(pr.RemoteVariable(
            name        = 'TxCount',
            description = 'Frames sent',
            offset      = 0x00C,
            bitSize     = 32,
            mode        = 'RO',
            pollInterval = 1,
        ))

        self.add(pr.RemoteVariable(
            name        = 'Buffer',
            description = 'Frame buffer: byte 4k+i in bits 8i+7:8i of word k (bytes 0-13 replaced by the Ethernet header)',
            offset      = 0x200,
            bitSize     = 32*128,
            numValues   = 128,
            valueBits   = 32,
            valueStride = 32,
            mode        = 'RW',
            hidden      = True,
            bulkOpEn    = False,
            groups      = ['NoStream', 'NoState', 'NoConfig'],
        ))

    def loadFrame(self, frame):
        """Write a frame (from lldpFrame) into the buffer, set Length and
        UserFrame. The periodic transmit is paused during the update so that
        a frame cannot go out with a mix of old and new bytes."""
        if len(frame) > BUF_BYTES:
            raise ValueError(f'LLDP frame of {len(frame)} bytes, at most {BUF_BYTES}')
        enable = self.Enable.get()
        self.Enable.set(False)
        words = frameWords(frame)
        self.Buffer.set(words + [0] * (BUF_BYTES // 4 - len(words)))
        self.Length.set(len(frame))
        self.UserFrame.set(True)
        self.Enable.set(enable)

    def configure(self, chassisMac, portId, ttl=120, portDesc=None, systemName=None, systemDesc=None,
                  mgmtIp=None, orgTlvs=None, periodMs=30000, enable=True):
        """Build the LLDPDU (lldpdu() arguments), load it and start sending
        every periodMs (TTL is usually 4 times the period)."""
        self.Enable.set(False)
        self.loadFrame(lldpFrame(chassisMac, portId, ttl=ttl, portDesc=portDesc, systemName=systemName,
                                 systemDesc=systemDesc, mgmtIp=mgmtIp, orgTlvs=orgTlvs))
        self.PeriodMs.set(periodMs)
        self.Enable.set(enable)
