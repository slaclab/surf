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
