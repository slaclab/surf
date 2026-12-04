# DSP

This tree contains reusable signal-processing support blocks.

## Layout

- `generic/`: portable DSP RTL intended to work across FPGA families.
  - `generic/ieee-fixed/`: helpers built on the VHDL-2008 `ieee.fixed_pkg`. Loaded only for Vivado newer than 2023.1 and for GHDL.
- `xilinx/`: Xilinx-specific DSP implementations and wrappers.

Prefer generic implementations unless the design needs a family primitive, timing path, or vendor IP wrapper. Keep family-specific assumptions isolated under the vendor-specific subtree and guarded by ruckus logic when necessary.
