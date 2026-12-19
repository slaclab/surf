#-----------------------------------------------------------------------------
# Title      : HtspCaui4Gty GT control and DRP
#-----------------------------------------------------------------------------
# Description:
# GT control registers and the four GTYE4 channel DRP windows of an
# HtspCaui4Gty built with EN_DRP_G=true. The HtspAxiL registers sit at the
# HtspCaui4Gty base (+0x0000); this device sits at the base + 0x1000:
#    +0x0000 = GT control (AxiLiteRegs, EyeScanReset at +0x0100)
#    +0x3000 = GT lane 0 DRP (GtDrp[0])
#    +0x4000 = GT lane 1 DRP (GtDrp[1])
#    +0x5000 = GT lane 2 DRP (GtDrp[2])
#    +0x6000 = GT lane 3 DRP (GtDrp[3])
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

import surf.xilinx as xil

class HtspCaui4GtyGt(pr.Device):
    def __init__(self, eyeScan=True, **kwargs):
        super().__init__(**kwargs)

        for i in range(4):
            self.add(pr.RemoteVariable(
                name        = f'EyeScanReset[{i}]',
                description = f'GT EYESCANRESET of lane {i} (GtDrp[{i}])',
                offset      = 0x0100,
                bitOffset   = i,
                bitSize     = 1,
                base        = pr.Bool,
                mode        = 'RW',
                groups      = ['NoConfig'],
            ))

        for i in range(4):
            self.add(xil.Gtye4Channel(
                name    = f'GtDrp[{i}]',
                offset  = 0x3000 + (0x1000*i),
                eyeScan = eyeScan,
                expand  = False,
            ))
