# Load RUCKUS library
source $::env(RUCKUS_PROC_TCL)

# Load Source Code
loadSource -lib surf -dir "$::DIR_PATH/fixed" -fileType "VHDL 2008"

# The ieee-fixed sources use the VHDL-2008 ieee.fixed_pkg, which is only
# verified with Vivado and GHDL. Keep them out of the other flows, which set a
# non-positive VIVADO_VERSION. GHDLFLAGS identifies GHDL with an older ruckus.
if { $::env(VIVADO_VERSION) > 2023.1 ||
     ([info exists ::env(RUCKUS_SIM_BACKEND)] && $::env(RUCKUS_SIM_BACKEND) eq {ghdl}) ||
     (![info exists ::env(RUCKUS_SIM_BACKEND)] && [info exists ::env(GHDLFLAGS)]) } {
   loadSource -lib surf -dir "$::DIR_PATH/ieee-fixed" -fileType "VHDL 2008"
}

# Load Simulation
loadSource -lib surf -sim_only -dir "$::DIR_PATH/tb" -fileType "VHDL 2008"
