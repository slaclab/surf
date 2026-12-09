# Device regressions

Follow the shared [test methodology](../README.md) and
[runner instructions](../common/README.md). From the SURF root, import sources
with `make MODULES=<directory-containing-ruckus> import`, then run:

```sh
python -m pytest -n 0 -q tests/devices/test_Pac1954Model.py
python -m pytest -n 0 -q tests/devices/test_Tmp451Model.py
```

Each device has an independent regression and a thin VHDL fixture beside its
model sources:

- [Pac1954ModelWrapper](../../devices/Microchip/pac1954/wrappers/Pac1954ModelWrapper.vhd)
  connects two PAC1954 instances (addresses 0x10/0x11) to check address and
  snapshot isolation, register widths/byte order, active/latched configuration,
  sample count and alert read-clear.
- [Tmp451ModelWrapper](../../devices/Ti/tmp451/wrappers/Tmp451ModelWrapper.vhd)
  connects one TMP451 to check temperature byte pairing, write aliases,
  standby, extended range, alert limits and masking.

Both fixtures use resolved I2C pins. The tests share only the independent
Python open-drain master in `i2c_model_test_utils.py`; no Warm TDM files are
required. Both regressions check power-on/reset defaults, absent-address and
injected NACKs, and reset recovery during a transaction. Each scenario
runs in a fresh simulator; power-on scenarios read defaults without ever
asserting reset, then change configuration and check reset restoration. The
TMP451 startup scenario uses a 10-MHz model clock so all four temperature bytes
can be read before its first conversion; it also checks startup alert state
and subsequent conversion of the supplied temperature.

Model limits are documented with [PAC1954](../../devices/Microchip/pac1954/README.md)
and [TMP451](../../devices/Ti/tmp451/README.md). These tests check the supported
simulation subset, not full chip compliance or physical sensor accuracy.
The independent AXI-master wire-contract tests are in
[`tests/protocols/i2c`](../protocols/i2c/README.md).

`test_Pac1954Tmp451.py` exercises the actual PyRogue drivers and requires a
Rogue environment. It uses a memory backend and does not connect the Python
drivers to the VHDL models.
