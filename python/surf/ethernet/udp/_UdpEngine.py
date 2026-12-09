#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------

import pyrogue as pr
from surf.ethernet import udp

class UdpEngine(pr.Device):
    def __init__(
            self,
            numSrv = 0,
            numClt = 0,
            numIgmp = 0,
            arpProbe = False,  # ARP conflict detection and probing registers (firmware ARP_PROBE_EN_G)
            **kwargs):
        super().__init__(**kwargs)

        #############
        # UDP Clients
        #############

        for i in range(numClt):

            self.add(pr.RemoteVariable(
                name        = f'ClientRemotePortRaw[{i}]',
                description = 'ClientRemotePort (big-Endian configuration)',
                offset      = (0x000+8*i),
                bitSize     = 16,
                mode        = 'RW',
                hidden      = True,
            ))

            self.add(pr.LinkVariable(
                name         = f'ClientRemotePort[{i}]',
                description  = 'ClientRemotePort (human readable & little-Endian configuration)',
                mode         = 'RW',
                linkedGet    = udp.getPortValue,
                linkedSet    = udp.setPortValue,
                dependencies = [self.variables[f'ClientRemotePortRaw[{i}]']],
            ))

            self.add(pr.RemoteVariable(
                name        = f'ClientRemoteIpRaw[{i}]',
                description = 'ClientRemoteIp (big-Endian configuration)',
                offset      = (0x004+8*i),
                bitSize     = 32,
                mode        = 'RW',
                hidden      = True,
            ))

            self.add(pr.LinkVariable(
                name         = f'ClientRemoteIp[{i}]',
                description  = 'ClientRemoteIp (human readable string)',
                mode         = 'RW',
                linkedGet    = udp.getIpValue,
                linkedSet    = udp.setIpValue,
                dependencies = [self.variables[f'ClientRemoteIpRaw[{i}]']],
            ))

        #############
        # UDP Servers
        #############

        for i in range(numSrv):

            self.add(pr.RemoteVariable(
                name        = f'ServerRemotePortRaw[{i}]',
                description = 'ServerRemotePort (big-Endian configuration)',
                offset      = (0x800+8*i),
                bitSize     = 16,
                mode        = 'RO',
                hidden      = True,
            ))

            self.add(pr.LinkVariable(
                name         = f'ServerRemotePort[{i}]',
                description  = 'ServerRemotePort (human readable)',
                mode         = 'RO',
                linkedGet    = udp.getPortValue,
                dependencies = [self.variables[f'ServerRemotePortRaw[{i}]']],
            ))

            self.add(pr.RemoteVariable(
                name        = f'ServerRemoteIpRaw[{i}]',
                description = 'ServerRemoteIp (big-Endian configuration)',
                offset      = (0x804+8*i),
                bitSize     = 32,
                mode        = 'RO',
                hidden      = True,
            ))

            self.add(pr.LinkVariable(
                name         = f'ServerRemoteIp[{i}]',
                description  = 'ServerRemoteIp (human readable)',
                mode         = 'RO',
                linkedGet    = udp.getIpValue,
                dependencies = [self.variables[f'ServerRemoteIpRaw[{i}]']],
            ))

        ######################
        # IGMP Group Addresses
        ######################

        for i in range(numIgmp):

            self.add(pr.RemoteVariable(
                name        = f'IgmpIpRaw[{i}]',
                description = 'IgmpIp (big-Endian configuration)',
                offset      = (0xFD0+4*i),
                bitSize     = 32,
                mode        = 'RW',
                hidden      = True,
            ))

            self.add(pr.LinkVariable(
                name         = f'IgmpIp[{i}]',
                description  = 'IgmpIp (human readable)',
                mode         = 'RW',
                linkedGet    = udp.getIpValue,
                linkedSet    = udp.setIpValue,
                dependencies = [self.variables[f'IgmpIpRaw[{i}]']],
            ))

        ##############
        # Local Config
        ##############

        self.add(pr.RemoteVariable(
            name        = 'EcnFlag',
            description = 'Runtime IP-header ECN field for all TX IP packets (resets to the ECN_G generic). '
                          '0=Not-ECT, 1=ECT(1), 2=ECT(0), 3=CE. Set to 0 (Not-ECT) on a switchless '
                          'point-to-point link to keep the host NIC from engaging RoCEv2 DCQCN.',
            offset      = 0xFFC,
            bitOffset   = 16,
            bitSize     = 2,
            mode        = 'RW',
            enum        = {0: 'Not-ECT', 1: 'ECT(1)', 2: 'ECT(0)', 3: 'CE'},
        ))

        self.add(pr.RemoteVariable(
            name        = 'Dscp',
            description = 'Runtime IP-header DSCP field for all TX IP packets (resets to the DSCP_G generic). '
                          'On a managed fabric, set to match the switch lossless/ECN traffic class.',
            offset      = 0xFFC,
            bitOffset   = 18,
            bitSize     = 6,
            mode        = 'RW',
        ))

        self.add(pr.RemoteVariable(
            name        = 'SoftIpRaw',
            description = 'software configurable IP used when softIp connected to localIp in firmware (big-Endian configuration)',
            offset      = 0xFE4,
            bitSize     = 32,
            mode        = 'RW',
            hidden      = True,
        ))

        self.add(pr.LinkVariable(
            name         = 'SoftIp',
            description  = 'Ip (human readable string)',
            mode         = 'RW',
            linkedGet    = udp.getIpValue,
            linkedSet    = udp.setIpValue,
            dependencies = [self.variables['SoftIpRaw']],
        ))

        self.add(pr.RemoteVariable(
            name        = 'SoftMacRaw',
            description = 'software configurable MAC used when softMac connected to localMac in firmware (big-Endian configuration)',
            offset      = 0xFE8,
            bitSize     = 48,
            mode        = 'RW',
            hidden      = True,
        ))

        self.add(pr.LinkVariable(
            name         = 'SoftMac',
            description  = 'MacAddress (human readable)',
            mode         = 'RW',
            linkedGet    = udp.getMacValue,
            linkedSet    = udp.setMacValue,
            dependencies = [self.variables['SoftMacRaw']],
        ))

        self.add(pr.RemoteVariable(
            name        = 'BroadcastIpRaw',
            description = 'BroadcastIp (big-Endian configuration)',
            offset      = 0xFF0,
            bitSize     = 32,
            mode        = 'RW',
            hidden      = True,
        ))

        self.add(pr.LinkVariable(
            name         = 'BroadcastIp',
            description  = 'BroadcastIp (human readable string)',
            mode         = 'RW',
            linkedGet    = udp.getIpValue,
            linkedSet    = udp.setIpValue,
            dependencies = [self.variables['BroadcastIpRaw']],
        ))

        self.add(pr.RemoteVariable(
            name        = 'LocalIpRaw',
            description = 'LocalIp (big-Endian configuration)',
            offset      = 0xFF4,
            bitSize     = 32,
            mode        = 'RO',
            hidden      = True,
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalIp',
            description  = 'LocalIp (human readable)',
            mode         = 'RO',
            linkedGet    = udp.getIpValue,
            dependencies = [self.variables['LocalIpRaw']],
        ))

        self.add(pr.RemoteVariable(
            name        = 'LocalMacRaw',
            description = 'MacAddress (big-Endian configuration)',
            offset      = 0xFF8,
            bitSize     = 48,
            mode        = 'RO',
            hidden      = True,
        ))

        self.add(pr.LinkVariable(
            name         = 'LocalMac',
            description  = 'MacAddress (human readable)',
            mode         = 'RO',
            linkedGet    = udp.getMacValue,
            dependencies = [self.variables['LocalMacRaw']],
        ))

        if arpProbe:
            self.add(pr.RemoteCommand(
                name        = 'ArpProbe',
                description = ('Send ArpProbeNum ARP probes for our IP, ArpProbeMs apart (RFC 5227), none without an IP; '
                               'clears ArpConflict and ArpProbed'),
                offset      = 0xF80,
                bitSize     = 1,
                bitOffset   = 0,
                function    = pr.BaseCommand.toggle,  # strobe: 1 then 0, so the shadow never re-triggers it
            ))

            self.add(pr.RemoteCommand(
                name        = 'ArpAnnounce',
                description = 'Send one ARP announcement (gratuitous request for our IP), none without an IP',
                offset      = 0xF80,
                bitSize     = 1,
                bitOffset   = 1,
                function    = pr.BaseCommand.toggle,  # strobe: 1 then 0, so the shadow never re-triggers it
            ))

            self.add(pr.RemoteCommand(
                name        = 'ArpConflictClear',
                description = 'Clear ArpConflict and ArpProbed',
                offset      = 0xF80,
                bitSize     = 1,
                bitOffset   = 2,
                function    = pr.BaseCommand.toggle,  # strobe: 1 then 0, so the shadow never re-triggers it
            ))

            self.add(pr.RemoteVariable(
                name         = 'ArpProbeBusy',
                description  = 'Probing: probes still to send, or within ArpProbeMs of the last one',
                offset       = 0xF84,
                bitSize      = 1,
                bitOffset    = 0,
                mode         = 'RO',
                base         = pr.Bool,
                pollInterval = 1,
            ))

            self.add(pr.RemoteVariable(
                name         = 'ArpConflict',
                description  = 'Another MAC used our IP as sender (RFC 5227 section 2.4), since the last probe or clear',
                offset       = 0xF84,
                bitSize      = 1,
                bitOffset    = 1,
                mode         = 'RO',
                base         = pr.Bool,
                pollInterval = 1,
            ))

            self.add(pr.RemoteVariable(
                name         = 'ArpProbed',
                description  = ('Another MAC probed for our IP (sender IP 0.0.0.0), since the last probe or clear: '
                                'a conflict while we probe (RFC 5227 section 2.1.1), else e.g. a switch tracking devices'),
                offset       = 0xF84,
                bitSize      = 1,
                bitOffset    = 2,
                mode         = 'RO',
                base         = pr.Bool,
                pollInterval = 1,
            ))

            self.add(pr.RemoteVariable(
                name        = 'ArpProbeMs',
                description = 'Interval between probes, also the time ArpProbeBusy stays high after the last one',
                offset      = 0xF88,
                bitSize     = 16,
                mode        = 'RW',
                units       = 'ms',
                minimum     = 1,
            ))

            self.add(pr.RemoteVariable(
                name        = 'ArpProbeNum',
                description = 'Probes sent by ArpProbe',
                offset      = 0xF8C,
                bitSize     = 4,
                mode        = 'RW',
                minimum     = 1,
            ))

            self.add(pr.RemoteVariable(
                name         = 'ArpConflictCnt',
                description  = 'ARP frames from another MAC using our IP as sender',
                offset       = 0xF90,
                bitSize      = 32,
                mode         = 'RO',
                pollInterval = 1,
            ))

            self.add(pr.RemoteVariable(
                name         = 'ArpConflictMacRaw',
                description  = 'MAC of the last conflict (big-Endian configuration)',
                offset       = 0xF98,
                bitSize      = 48,
                mode         = 'RO',
                hidden       = True,
                pollInterval = 1,
            ))

            self.add(pr.LinkVariable(
                name         = 'ArpConflictMac',
                description  = 'MAC of the last conflict (human readable)',
                mode         = 'RO',
                linkedGet    = udp.getMacValue,
                dependencies = [self.variables['ArpConflictMacRaw']],
            ))
