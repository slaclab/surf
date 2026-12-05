# I2C register tables and monitoring drivers

Extend the existing bridge, core and wrapper with optional compile-time register
tables; reuse the current wire engine. Preserve default fixed-width behavior.
Add PAC1954 policy and PyRogue PAC1954/TMP451 drivers.

The [transport contract](../../../protocols/i2c/README.md) and
[PAC device notes](../../../devices/Microchip/pac1954/README.md) describe access
widths, permissions, commands, calibration and unsupported modes. Seven-byte
accumulators are deliberately excluded. TMP451 uses byte-wide transport and
consecutive high/fractional reads, with separate write aliases. A reserved PAC
range fails explicit snapshot acquisition and displays NaN without killing
Rogue's background update worker.

Validation: real AXI/I2C wire regression exercises widths, short-after-long
zero extension, concurrent directions, backpressure, NACK/timeout and reset
recovery. Twelve actual-Rogue driver tests exercise readout ordering and delay,
signed/unsigned conversions, disabled channels, write aliases, error propagation
and SLOW write verification; they run in the CI Rogue job. Consistent synthetic
power samples also check P = V * I. VSG passes for edited/new HDL; ruckus import
includes the new package. The first review revision passed Vivado 2024.1
out-of-context synthesis for table-enabled and legacy configurations and the
SystemVerilog RAM slave. These are simulator, memory-model and synthesis
results, not hardware acceptance.

The second review adds single-device base-address handling and regression cases
for 8/16-bit legacy pointers, 8-bit table pointers and invalid indices in a
three-device map. The new regression reproduced DECERR at `0x480` on the
unfixed bridge. All five wire/addressing cases and twelve actual-Rogue cases
pass with the fix. Ruckus import, VSG 3.36.0 for the edited bridge/testbench,
Python Flake8, the I2C regression compliance audit and whitespace checks pass.
These checks used GHDL 6.0.0/cocotb 2.1.0 and Rogue
`v6.15.0-70-g07abf8187`; driver tests used `--confcutdir=tests/devices`.

Remaining: synthesis of the second-review addressing change, full-board Vivado
implementation and timing, bench addressing/timing/error checks, fitted
shunt/range confirmation and temperature calibration. Retain this plan as the
hardware-validation handoff until those checks are complete.
