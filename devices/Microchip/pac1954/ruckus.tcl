#-----------------------------------------------------------------------------
# This file is part of the 'SLAC Firmware Standard Library'. It is subject to
# the license terms in the LICENSE.txt file found in the top-level directory
# of this distribution and at:
#    https://confluence.slac.stanford.edu/display/ppareg/LICENSE.html.
# No part of the 'SLAC Firmware Standard Library', including this file, may be
# copied, modified, propagated, or distributed except according to the terms
# contained in the LICENSE.txt file.
#-----------------------------------------------------------------------------
source $::env(RUCKUS_PROC_TCL)
loadSource -lib surf -dir "$::DIR_PATH/rtl"
loadSource -lib surf -sim_only -dir "$::DIR_PATH/sim" -fileType "VHDL 2008"
