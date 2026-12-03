# I2C register tables and monitoring drivers

Implemented on `i2c-register-tables`, based on `pre-release` at `c50df1c9d`,
for Warm TDM BICEP monitoring. Extend the existing bridge,
core and wrapper with optional compile-time register tables; reuse the current
wire engine. Preserve default fixed-width behavior. Add PAC1954 policy and
PyRogue PAC1954/TMP451 drivers. The intended PR base is `pre-release`.
The earlier BICEP integration commit `49c1168c6` is not part of this branch;
its unmerged RSSI RX work remains on `fix/rssi-rx-keepalive-integration`.

The [transport contract](../../../protocols/i2c/README.md) and
[PAC device notes](../../../devices/Microchip/pac1954/README.md) describe access
widths, permissions, commands, calibration and unsupported modes. Seven-byte
accumulators are deliberately excluded. TMP451 uses byte-wide transport and
consecutive high/fractional reads, with separate write aliases. A reserved PAC
range fails explicit snapshot acquisition and displays NaN without killing
Rogue's background update worker.

Validation: real AXI/I2C wire regression exercises widths, short-after-long
zero extension, concurrent directions, backpressure, NACK/timeout and reset
recovery. Eight actual-Rogue driver tests exercise readout ordering and delay,
signed/unsigned conversions, disabled channels, write aliases and error
propagation. VSG passes for edited/new HDL; ruckus import includes the new
package. Local GHDL used cocotb 2.0.1 with `GPI_USERS=unused` to bypass the
checkout's cocotb 2.1 initialization hook. Driver tests ran with
`--confcutdir=tests/devices` because the Rogue environment lacks simulator-only
dependencies. Revalidation on the `pre-release` base passes the wire regression
and all eight driver cases, ruckus import, Python Flake8, and the pinned VSG
3.36.0 checks for all six edited/new HDL files. These are simulator/memory-model
results, not hardware acceptance.

Remaining: Vivado 2024.1 integration build, bench addressing/timing/error checks,
fitted shunt/range confirmation and temperature calibration. Parent Warm TDM
plan tracks full board-tree integration and board acceptance. Warm TDM's
parent-repository integration changes remain separate from this SURF branch.
