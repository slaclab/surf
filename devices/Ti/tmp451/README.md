# TMP451 simulation model

`sim/Tmp451Model.vhd` is a simulation-only pin-level model migrated from Warm
TDM, using [`surf.I2cRegSlave`](../../../protocols/i2c/rtl/I2cRegSlave.vhd).
The matching PyRogue device is `surf.devices.ti.Tmp451`.

Drive `clk`, synchronous active-high `rst`, `nack` and unsigned Q8.8 degrees C
on `temperature`. Provide pull-ups on open-drain `scl`/`sda`; the fixed seven-bit
device address is `0x4C`. `nack` disables address
acknowledgment. `alertL` is a logic-level active-low output, not an open-drain
pad model.

Startup and synchronous reset share `REG_INIT_C`, using the power-on defaults
in [TI SBOS686A table 3](https://www.ti.com/lit/ds/symlink/tmp451.pdf#page=16).
Temperature results start at zero until the first modeled conversion. Local
and remote high limits default to `0x55` (85 C), conversion-rate readback to
`0x08`, remote/local THERM limits to `0x6C`/`0x55`, hysteresis to `0x0A`, and
consecutive ALERT to `0x01`. Manufacturer ID reads return the constant `0x55`.
`rst` is a simulation control for restoring POR state; the model does not
implement the chip's general-call reset transaction or power-ramp timing.

Conversions occur every 10000 clk cycles (100 us at 100 MHz). Both local and
remote readings use the same stimulus. Selecting either high-byte register
latches the temperature for coherent high/fractional reads; fractional reads
expose the upper four fractional bits. The model includes write aliases,
standby, extended-range offset, a local high-limit alert and alert masking.

This is the nominal Warm TDM subset, not a complete TMP451 implementation:
conversion-rate timing, one-shot behavior, signed/negative temperatures,
independent remote sensing, diode faults, full alert/status behavior and
THERM/hysteresis are not modeled. Their register defaults and writable
readback do not imply that the corresponding functions are implemented. Do not
treat writable backing storage at other addresses as evidence of real-device
semantics.

See the [monitor-model regression](../../../tests/devices/README.md) and
[device tree](../../README.md).
