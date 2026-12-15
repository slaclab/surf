# PAC1954

`Pac1954Pkg` supplies a per-register policy for the
[AXI I2C register master](../../../protocols/i2c/README.md): 1–4 byte accesses,
command-only REFRESH/REFRESH_V, explicit permissions and disabled reserved
addresses. Seven-byte accumulators and general-call REFRESH_G are unsupported.
Use big-endian data, eight-bit register pointers and repeated START in the
device map. Keep BYTE_COUNT and I2C_HISPEED disabled.

The Python model is `surf.devices.microchip.Pac1954` in
[`_Pac1954.py`](../../../python/surf/devices/microchip/_Pac1954.py). It uses
ordinary register-backed RemoteVariables and engineering LinkVariables.
A single measurement `get(read=True)` checks SMBus settings, sends REFRESH_V,
waits at least 1 ms, reads the latched control and range, then reads the
requested data register. Two explicit calls perform two fresh acquisitions.
For multiple channels, use `values = device.ReadMeasurements()` and access
`values['Current[0]']`, or read the device once and use `.value()` on the links.
Bulk acquisition reads all enabled channels, including averages.

Native polling uses `@pr.pollWithReadBlocks` from
[Rogue PR #1635](https://github.com/slaclab/rogue/pull/1635).
The driver acquires only the registers due together, sharing the refresh and
latched configuration. For example, polling two currents together takes six
transfers. Polling sense voltage and current for the same channel shares one
raw register. The chip lock protects acquisition and cached conversion.
Cached reads perform no I/O. A failed acquisition invalidates its selected
values. A changed range or disabled channel also invalidates older readings
on that channel. Invalid measurements yield NaN until successfully read.

Constructing `Pac1954` requires a Rogue build with `pyrogue.pollWithReadBlocks`.
Releases through 6.17.0 lack this decorator. Use a development build or a
later release that includes it. The constructor checks for the decorator
and reports the detected version on failure. Other devices in the package
remain importable.

Use the device's `setPollInterval()` to change or stop all
active raw dependency polls. Linked interval propagation only requests faster
polling. Acquisition is synchronous even when no completion wait is requested.
REFRESH_V preserves the running accumulators and can apply pending control
settings. `Refresh()` also resets accumulators. Whole-device reads
select measurement registers only; ALERT_STATUS remains an explicit read-clear
access. Raw measurement reads are also routed through the acquisition sequence.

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
the PAC1954-1 power-on defaults from DS20006539F table 7-1 and register 7-37,
both at simulation startup and on reset. `rst` is a simulation control for
restoring that state, not a modeled external reset pin or power-ramp sequence.
`nack` disables address acknowledgment for fault injection.

The modeled product ID is `0x7B`, the PAC1954-1 value in the part-specific list
of DS20006539F register 7-37 and in Microchip's
[Linux `pac1944` driver submission](https://lkml.rescloud.iu.edu/hypermail/linux/kernel/2605.1/14603.html).
The register's bit row still shows `0x74`, as does revision A; the model follows
the part-specific list and driver value.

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
