# PAC1954

`Pac1954Pkg` supplies a per-register policy for the
[AXI I2C register master](../../../protocols/i2c/README.md): 1–4 byte accesses,
command-only REFRESH/REFRESH_V, explicit permissions and disabled reserved
addresses. Seven-byte accumulators and general-call REFRESH_G are unsupported.
Use big-endian data, eight-bit register pointers and repeated START in the
device map. Keep BYTE_COUNT and I2C_HISPEED disabled.

The Python model is `surf.devices.microchip.Pac1954` in
[`_Pac1954.py`](../../../python/surf/devices/microchip/_Pac1954.py). It uses
explicit `ReadMeasurements()` snapshots: REFRESH_V, at least 1 ms settling,
latched range/control reads, then enabled-channel values. `Refresh()` applies
configuration and resets accumulators. Raw registers are excluded from bulk
operations; ALERT_STATUS is read-clear. Engineering links use cached data.
Configuration registers also retain `bulkOpEn=False` and `NoConfig`: set them
explicitly and call `Refresh()` to apply pending settings. Generic YAML/bulk
restore is not a supported configuration sequence. `SlowStatus` exposes the
read-only SLOW pin bits; `SlowRefreshEnable` exposes the four writable edge
refresh enables, so write verification ignores asynchronous pin status.
Provide four positive `shuntResistors` in ohms; unknown values (`None`) yield
NaN current/power. `channelNames` supplies optional display labels.

Reference: [Microchip DS20006539](https://ww1.microchip.com/downloads/aemDocuments/documents/APID/ProductDocuments/DataSheets/PAC1951-2-3-4-Single-Multi-Channel-Power-Monitor-with-Accumulator-32V-Full-Scale-Range-DS20006539.pdf).
The table and conversions were checked against revision F. See also the
[device library](../../README.md) and [wire tests](../../../tests/protocols/i2c/README.md).

## Simulation model

`sim/Pac1954Model.vhd` is a simulation-only, pin-level model migrated from
Warm TDM. It uses [`surf.I2cRegSlave`](../../../protocols/i2c/rtl/I2cRegSlave.vhd)
and has no Warm TDM dependency. `ADDRESS_G` defaults to seven-bit address
`0x10`; instantiate it again at `0x11` for a second monitor on the same bus.
Drive `clk`, synchronous active-high `rst`, `sampleValue` and `nack`; provide
pull-ups on the resolved open-drain `scl`/`sda` signals. `REG_INIT_C` supplies
the PAC1954-1 power-on defaults from DS20006539A table 7-1 and register 7-37,
both at simulation startup and on reset. `rst` is a simulation control for
restoring that state, not a modeled external reset pin or power-ramp sequence.
`nack` disables address acknowledgment for fault injection.

The existing modeled product ID remains `0x74`, matching
[DS20006539A register 7-37](https://docs.rs-online.com/8b9c/A700000008496973.pdf#page=81).
Revision F's register 7-37 is inconsistent: its bit row still encodes `0x74`,
while its part-specific list gives `0x7B` for PAC1954-1. The model retains the
revision-A identity; this startup fix does not resolve that silicon/revision
ambiguity. The other nonzero defaults agree with revision F's table 7-1.

The model preserves the Warm TDM subset: 1/2/3/4-byte MSB-first accesses,
REFRESH/REFRESH_V snapshots, active/latched configuration, sample count,
identification, and unsigned overvoltage status with read-clear. `sampleValue`
supplies deterministic raw codes rather than physical rail measurements.
The counter advances every 10000 model-clock cycles (100 us at 100 MHz).
This fixed accelerated cadence does not implement the device sampling modes.

Seven-byte accumulators, general-call refresh, SMBus block/count mode,
high-speed mode, generalized alert filters and arbitrary register-increment
bursts are not modeled. Unsupported addresses are not a compliance oracle:
the model can ACK them; use the register table to reject unsupported accesses.
The model does not simulate refresh/conversion busy timing.

See the [monitor-model regression](../../../tests/devices/README.md) and
[device tree](../../README.md).
